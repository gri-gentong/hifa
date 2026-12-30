"""Halaman rekap operasional bulanan."""

from functools import wraps

from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET
from openpyxl import Workbook

from core.excel import (
    append_styled_header,
    sanitize_excel_text,
    set_column_widths,
)
from core.periods import month_value, parse_month, shift_month
from tenancy.access import tenant_roles_required
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .operational import build_operational_report

REPORT_ROLES = (Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER)
OPERATIONAL_FORBIDDEN_MESSAGE = "Fitur Rekap Operasional belum aktif untuk tenant ini."
XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)
OPERATIONAL_REPORT_NOTE = (
    "Stok rak adalah posisi saat laporan dibuat dan tidak difilter bulan. "
    "Aktivitas produksi dan panen mengikuti bulan terpilih."
)


def operational_report_required(view_func):
    """Wajib fitur Rekap Operasional aktif dan peran pengelola tenant."""

    @wraps(view_func)
    @tenant_roles_required(*REPORT_ROLES)
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "reporting"):
            return HttpResponseForbidden(OPERATIONAL_FORBIDDEN_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def _operational_report_context(request):
    month_start = parse_month(request.GET.get("month"))
    report = build_operational_report(request.tenant, month_start)
    current_month = timezone.localdate().replace(day=1)
    return {
        "tenant": request.tenant,
        "page_title": "Rekap Operasional",
        "module": "reporting",
        "report": report,
        "summary": report,
        "stage_rows": report.stage_rows,
        "stock_rows": report.stock_rows,
        "harvest_by_variety": report.harvest_by_variety,
        "harvest_details": report.harvest_details,
        "month_start": report.month_start,
        "month_label": report.month_label,
        "month_value": month_value(report.month_start),
        "current_month_value": month_value(current_month),
        "previous_month_value": month_value(shift_month(report.month_start, -1)),
        "next_month_value": month_value(shift_month(report.month_start, 1)),
        "generated_at": timezone.localtime(),
        "report_note": OPERATIONAL_REPORT_NOTE,
    }


@operational_report_required
@require_GET
def operational_report(request):
    return render(
        request,
        "reporting/operational_report.html",
        _operational_report_context(request),
    )


@operational_report_required
@require_GET
def operational_report_pdf(request):
    from weasyprint import HTML

    context = _operational_report_context(request)
    html = render_to_string(
        "reporting/operational_pdf.html", context, request=request
    )
    pdf = HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf()
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="operasional-{context["month_value"]}.pdf"'
    )
    return response


@operational_report_required
@require_GET
def operational_report_excel(request):
    context = _operational_report_context(request)
    workbook = Workbook()
    stages = workbook.active
    stages.title = "Rekap Produksi"
    _write_stage_sheet(stages, context)
    stock = workbook.create_sheet("Stok Rak")
    _write_stock_sheet(stock, context)
    harvest = workbook.create_sheet("Panen per Varietas")
    _write_harvest_sheet(harvest, context)
    details = workbook.create_sheet("Rincian Panen")
    _write_detail_sheet(details, context)
    response = HttpResponse(content_type=XLSX_CONTENT_TYPE)
    response["Content-Disposition"] = (
        f'attachment; filename="operasional-{context["month_value"]}.xlsx"'
    )
    workbook.save(response)
    return response


def _write_stage_sheet(sheet, context):
    append_styled_header(
        sheet,
        ["Tahap", "Dokumen", "Qty Masuk", "Reject", "Qty Baik", "Total Biaya"],
    )
    for row in context["stage_rows"]:
        sheet.append(
            [
                sanitize_excel_text(row.label),
                row.document_count,
                row.input_count,
                row.reject_count,
                row.good_count,
                row.total_cost,
            ]
        )
        row_number = sheet.max_row
        for column in range(2, 6):
            sheet.cell(row_number, column).number_format = "#,##0"
        sheet.cell(row_number, 6).number_format = "#,##0.0000"
    set_column_widths(sheet, [20, 12, 14, 12, 12, 18])
    sheet.sheet_view.showGridLines = False


def _write_stock_sheet(sheet, context):
    append_styled_header(
        sheet,
        [
            "Lokasi",
            "Rak",
            "Kapasitas",
            "Lot Aktif",
            "Stok Baglog",
            "Sisa Kapasitas",
        ],
    )
    for row in context["stock_rows"]:
        sheet.append(
            [
                sanitize_excel_text(row.location),
                sanitize_excel_text(row.rack_name),
                row.capacity if row.capacity is not None else "",
                row.active_lots,
                row.stock_count,
                (
                    row.remaining_capacity
                    if row.remaining_capacity is not None
                    else ""
                ),
            ]
        )
        row_number = sheet.max_row
        for column in range(3, 7):
            sheet.cell(row_number, column).number_format = "#,##0"
    set_column_widths(sheet, [14, 32, 12, 12, 14, 16])
    sheet.sheet_view.showGridLines = False


def _write_harvest_sheet(sheet, context):
    append_styled_header(
        sheet,
        ["Varietas", "Jumlah Catatan", "Total Panen (kg)"],
    )
    for row in context["harvest_by_variety"]:
        sheet.append(
            [
                sanitize_excel_text(row.variety_name),
                row.record_count,
                row.quantity_kg,
            ]
        )
        row_number = sheet.max_row
        sheet.cell(row_number, 2).number_format = "#,##0"
        sheet.cell(row_number, 3).number_format = "#,##0.0000"
    set_column_widths(sheet, [28, 16, 18])
    sheet.sheet_view.showGridLines = False


def _write_detail_sheet(sheet, context):
    append_styled_header(
        sheet,
        ["Tanggal", "Varietas", "Grade", "Rak", "Qty (kg)", "Catatan"],
    )
    for row in context["harvest_details"]:
        sheet.append(
            [
                row.harvest_date,
                sanitize_excel_text(row.variety_name),
                sanitize_excel_text(row.grade),
                sanitize_excel_text(row.rack_name),
                row.quantity_kg,
                sanitize_excel_text(row.notes),
            ]
        )
        row_number = sheet.max_row
        sheet.cell(row_number, 1).number_format = "DD-MM-YYYY"
        sheet.cell(row_number, 5).number_format = "#,##0.0000"
    set_column_widths(sheet, [12, 24, 10, 28, 12, 40])
    sheet.sheet_view.showGridLines = False
