"""Slip gaji PDF dan ekspor Excel payroll."""

from __future__ import annotations

from decimal import Decimal

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from core.excel import (
    HEADER_FILL,
    HEADER_FONT,
    append_styled_header,
    sanitize_excel_text,
    set_auto_filter,
    set_column_widths,
)

from .advances import allocate_advance_deductions, deductible_advances
from .attendance import daily_recap
from .models import (
    AdvanceRepayment,
    EmployeeAdvance,
    PayrollRun,
    PieceWorkRecord,
)
from .payroll import payroll_items_queryset
from .periods import format_period_range

ZERO = Decimal("0")

XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)

SLIP_NOTE = (
    "Dokumen ini bukan bukti pembayaran atau perhitungan statutori resmi."
)

REKAP_HEADERS = [
    "Pekerja", "Kode", "Jenis", "Hari Hadir", "Upah Dasar", "Lembur",
    "Bonus", "Uang Makan", "Tunjangan Jabatan", "Tunjangan Hadir",
    "Penyesuaian Lain", "Upah Bruto", "Potongan PPh 21", "Potongan BPJS",
    "Potongan Kasbon", "Total Potongan", "Upah Bersih",
]

REKAP_ITEM_FIELDS = (
    "base_wage", "overtime_amount", "bonus_amount", "meal_allowance_amount",
    "position_allowance_amount", "attendance_allowance_amount",
    "adjustment_amount", "gross_wage", "pph21_deduction", "bpjs_deduction",
    "advance_deduction", "total_deductions", "net_wage",
)


def slip_context(item, tenant, generated_at) -> dict:
    """Konteks template slip gaji; mudah dites tanpa merender PDF."""
    run = item.payroll_run
    period = run.period
    return {
        "tenant": tenant,
        "item": item,
        "run": run,
        "period": period,
        "schedule": period.schedule,
        "generated_at": generated_at,
        "period_range": format_period_range(
            period.start_date, period.end_date
        ),
    }


def slip_pdf_response(request, item) -> HttpResponse:
    """Slip gaji PDF satu item payroll (A4 portrait, inline)."""
    from weasyprint import HTML

    tenant = item.tenant
    context = slip_context(item, tenant, timezone.localtime())
    html = render_to_string("hr/slip_pdf.html", context)
    pdf = HTML(
        string=html, base_url=request.build_absolute_uri("/")
    ).write_pdf()
    response = HttpResponse(pdf, content_type="application/pdf")
    period = context["period"]
    response["Content-Disposition"] = (
        f'inline; filename="slip-{period.start_date}'
        f'-{period.end_date}-{item.pk}.pdf"'
    )
    return response


def _period_deductions(run, period, items) -> dict[int, Decimal]:
    """Potongan kasbon per advance: repayment (final) atau alokasi draft."""
    is_final = PayrollRun.objects.filter(
        pk=run.pk, status=PayrollRun.Status.FINAL
    ).exists()
    if is_final:
        return {
            row["advance_id"]: row["amount"]
            for row in AdvanceRepayment.objects.filter(
                payroll_run=run
            ).values("advance_id", "amount")
        }
    deductions: dict[int, Decimal] = {}
    for item in items:
        available = item.gross_wage - item.pph21_deduction - item.bpjs_deduction
        advances = deductible_advances(item.worker, period.start_date)
        for advance, amount in allocate_advance_deductions(advances, available):
            deductions[advance.pk] = amount
    return deductions


def _money_totals(items) -> dict[str, Decimal]:
    totals = {}
    for field in REKAP_ITEM_FIELDS:
        totals[field] = sum(
            (getattr(item, field) for item in items), ZERO
        )
    return totals


def build_payroll_export(tenant, run) -> dict:
    """Kumpulkan data ekspor payroll: 4 lembar + total uang."""
    period = run.period
    schedule = period.schedule
    items = list(
        payroll_items_queryset(run).order_by(
            "worker_name", "employee_code", "id"
        )
    )
    attendance_rows = daily_recap(
        tenant, schedule, period.start_date, period.end_date
    )
    piecework_records = list(
        PieceWorkRecord.objects.filter(
            tenant=tenant,
            worker__pay_schedule=schedule,
            work_date__gte=period.start_date,
            work_date__lte=period.end_date,
        )
        .select_related("worker")
        .order_by("work_date", "worker__full_name", "id")
    )
    advances = list(
        EmployeeAdvance.objects.filter(
            tenant=tenant,
            worker__pay_schedule=schedule,
        )
        .select_related("worker")
        .order_by("worker__full_name", "id")
    )
    deductions = _period_deductions(run, period, items)
    return {
        "tenant": tenant,
        "items": items,
        "attendance_rows": attendance_rows,
        "piecework_records": piecework_records,
        "advances": [
            {
                "advance": advance,
                "period_deduction": deductions.get(advance.pk, ZERO),
            }
            for advance in advances
        ],
        "totals": _money_totals(items),
        "schedule": schedule,
        "period": period,
    }


def payroll_excel_response(run) -> HttpResponse:
    """Ekspor Excel payroll 4 lembar (attachment)."""
    data = build_payroll_export(run.tenant, run)
    workbook = Workbook()
    rekap = workbook.active
    rekap.title = "Rekap Payroll"
    _write_rekap_sheet(rekap, data)
    _write_kehadiran_sheet(workbook.create_sheet("Kehadiran"), data)
    _write_borongan_sheet(workbook.create_sheet("Borongan"), data)
    _write_kasbon_sheet(workbook.create_sheet("Kasbon"), data)
    response = HttpResponse(content_type=XLSX_CONTENT_TYPE)
    period = data["period"]
    response["Content-Disposition"] = (
        f'attachment; filename="payroll-{data["schedule"].pk}'
        f'-{period.start_date}-{period.end_date}.xlsx"'
    )
    workbook.save(response)
    return response


def _style_money_columns(sheet, row_number, columns):
    for column in columns:
        sheet.cell(row_number, column).number_format = "#,##0.00"


def _write_rekap_sheet(sheet, data):
    period = data["period"]
    schedule = data["schedule"]
    tenant = data["tenant"]
    column_count = len(REKAP_HEADERS)
    last_column = get_column_letter(column_count)

    sheet.merge_cells(
        start_row=1, start_column=1, end_row=1, end_column=column_count
    )
    sheet.cell(1, 1, "Rekap Payroll").font = Font(bold=True, size=14)
    sheet.merge_cells(
        start_row=2, start_column=1, end_row=2, end_column=column_count
    )
    sheet.cell(
        2, 1, sanitize_excel_text(f"{tenant.name} · {schedule.name}")
    )
    sheet.merge_cells(
        start_row=3, start_column=1, end_row=3, end_column=column_count
    )
    sheet.cell(
        3,
        1,
        sanitize_excel_text(
            f"Periode {format_period_range(period.start_date, period.end_date)}"
        ),
    )
    sheet.append([])
    sheet.append(REKAP_HEADERS)
    for cell in sheet[5]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )

    money_columns = range(5, column_count + 1)
    for item in data["items"]:
        sheet.append(
            [
                sanitize_excel_text(item.worker_name),
                sanitize_excel_text(item.employee_code),
                item.get_pay_type_display(),
                item.days_present,
                *[getattr(item, field) for field in REKAP_ITEM_FIELDS],
            ]
        )
        row_number = sheet.max_row
        sheet.cell(row_number, 4).number_format = "#,##0"
        _style_money_columns(sheet, row_number, money_columns)

    totals = data["totals"]
    sheet.append(
        [
            "Total",
            "",
            "",
            sum(item.days_present for item in data["items"]),
            *[totals[field] for field in REKAP_ITEM_FIELDS],
        ]
    )
    total_row = sheet.max_row
    for cell in sheet[total_row]:
        cell.font = Font(bold=True)
    sheet.cell(total_row, 4).number_format = "#,##0"
    _style_money_columns(sheet, total_row, money_columns)

    set_column_widths(
        sheet,
        [22, 10, 10, 10, 14, 12, 12, 12, 14, 14, 14, 14, 14, 14, 14, 14, 14],
    )
    sheet.freeze_panes = "A6"
    sheet.auto_filter.ref = f"A5:{last_column}{sheet.max_row}"
    sheet.sheet_view.showGridLines = False


def _write_kehadiran_sheet(sheet, data):
    append_styled_header(
        sheet,
        [
            "Pekerja", "Kode", "Tanggal", "Hadir", "Jam Masuk",
            "Jam Keluar", "Sumber",
        ],
    )
    for row in data["attendance_rows"]:
        worker = row.worker
        sheet.append(
            [
                sanitize_excel_text(worker.full_name),
                sanitize_excel_text(worker.employee_code),
                row.date,
                "Ya" if row.is_present else "Tidak",
                row.check_in,
                row.check_out,
                row.source_label,
            ]
        )
        row_number = sheet.max_row
        sheet.cell(row_number, 3).number_format = "DD-MM-YYYY"
        if row.check_in is not None:
            sheet.cell(row_number, 5).number_format = "HH:MM"
        if row.check_out is not None:
            sheet.cell(row_number, 6).number_format = "HH:MM"
    set_column_widths(sheet, [22, 10, 12, 8, 10, 10, 12])
    set_auto_filter(sheet, 7, sheet.max_row)
    sheet.sheet_view.showGridLines = False


def _write_borongan_sheet(sheet, data):
    append_styled_header(
        sheet,
        [
            "Tanggal", "Pekerja", "Kode", "Deskripsi", "Kuantitas",
            "Satuan", "Tarif", "Jumlah",
        ],
    )
    for record in data["piecework_records"]:
        worker = record.worker
        sheet.append(
            [
                record.work_date,
                sanitize_excel_text(worker.full_name),
                sanitize_excel_text(worker.employee_code),
                sanitize_excel_text(record.description),
                record.quantity,
                sanitize_excel_text(record.unit_label),
                record.unit_rate,
                record.amount,
            ]
        )
        row_number = sheet.max_row
        sheet.cell(row_number, 1).number_format = "DD-MM-YYYY"
        sheet.cell(row_number, 5).number_format = "#,##0.0000"
        _style_money_columns(sheet, row_number, (7, 8))
    set_column_widths(sheet, [12, 22, 10, 28, 12, 10, 12, 14])
    set_auto_filter(sheet, 8, sheet.max_row)
    sheet.sheet_view.showGridLines = False


def _write_kasbon_sheet(sheet, data):
    append_styled_header(
        sheet,
        [
            "Pekerja", "Kode", "Tanggal Mulai", "Alasan", "Pokok",
            "Sisa Saldo", "Cicilan", "Potongan Periode Ini", "Status",
        ],
    )
    for entry in data["advances"]:
        advance = entry["advance"]
        worker = advance.worker
        sheet.append(
            [
                sanitize_excel_text(worker.full_name),
                sanitize_excel_text(worker.employee_code),
                advance.start_date,
                sanitize_excel_text(advance.reason),
                advance.principal_amount,
                advance.remaining_balance,
                advance.installment_amount,
                entry["period_deduction"],
                advance.get_status_display(),
            ]
        )
        row_number = sheet.max_row
        sheet.cell(row_number, 3).number_format = "DD-MM-YYYY"
        _style_money_columns(sheet, row_number, (5, 6, 7, 8))
    set_column_widths(sheet, [22, 10, 12, 28, 14, 14, 12, 16, 10])
    set_auto_filter(sheet, 9, sheet.max_row)
    sheet.sheet_view.showGridLines = False