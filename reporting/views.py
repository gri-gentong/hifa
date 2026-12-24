"""Halaman dan ekspor laporan HPP produksi."""

from functools import wraps

from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from core.excel import (
    HEADER_FILL,
    HEADER_FONT,
    append_styled_header,
    sanitize_excel_text,
    set_column_widths,
)
from core.periods import month_label, month_value, parse_month, shift_month
from tenancy.access import tenant_roles_required
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .hpp import build_report
from .sales import build_sales_report

REPORT_ROLES = (Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER)
SALES_REPORT_ROLES = REPORT_ROLES
FORBIDDEN_MESSAGE = "Fitur Laporan HPP belum aktif untuk tenant ini."
SALES_FORBIDDEN_MESSAGE = "Fitur Laporan Penjualan belum aktif untuk tenant ini."
SALES_REPORT_NOTE = (
    "Late cost mengoreksi HPP tanpa mengubah snapshot awal. Tabel late cost "
    "difilter berdasarkan periode overhead bulan terpilih, sedangkan rincian "
    "tagihan memakai HPP snapshot awal agar total bulanan tetap rekonsiliasi."
)
REPORT_NOTE = (
    "HPP per lot adalah snapshot biaya saat Inokulasi selesai ditambah "
    "alokasi overhead produksi final; bila periode belum final, dipakai "
    "tarif final terakhir sebagai provisional. Tenaga kerja manual dan biaya "
    "setelah Inokulasi belum termasuk."
)
XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


def report_required(view_func):
    """Wajib fitur Laporan HPP aktif dan peran pengelola tenant."""

    @wraps(view_func)
    @tenant_roles_required(*REPORT_ROLES)
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "hpp-report"):
            return HttpResponseForbidden(FORBIDDEN_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def _report_context(request):
    month_start = parse_month(request.GET.get("month"))
    report = build_report(request.tenant, month_start)
    current_month = timezone.localdate().replace(day=1)
    return {
        "tenant": request.tenant,
        "page_title": "Laporan HPP",
        "report": report,
        "rows": report.rows,
        "summary": report.totals,
        "months": report.months,
        "month_start": report.month_start,
        "month_label": report.month_label,
        "month_value": month_value(report.month_start),
        "current_month_value": month_value(current_month),
        "previous_month_value": month_value(shift_month(report.month_start, -1)),
        "next_month_value": month_value(shift_month(report.month_start, 1)),
        "generated_at": timezone.localtime(),
        "report_note": REPORT_NOTE,
    }


@report_required
@require_GET
def hpp_report(request):
    return render(request, "reporting/hpp_report.html", _report_context(request))


@report_required
@require_GET
def hpp_report_pdf(request):
    from weasyprint import HTML

    context = _report_context(request)
    html = render_to_string("reporting/hpp_pdf.html", context, request=request)
    pdf = HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf()
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="hpp-{context["month_value"]}.pdf"'
    )
    return response


@report_required
@require_GET
def hpp_report_excel(request):
    context = _report_context(request)
    workbook = Workbook()
    lots = workbook.active
    lots.title = "HPP Lot"
    _write_lot_sheet(lots, context)
    monthly = workbook.create_sheet("Rekap Bulanan")
    _write_month_sheet(monthly, context)
    response = HttpResponse(content_type=XLSX_CONTENT_TYPE)
    response["Content-Disposition"] = (
        f'attachment; filename="hpp-{context["month_value"]}.xlsx"'
    )
    workbook.save(response)
    return response


def _write_lot_sheet(sheet, context):
    report = context["report"]
    headers = [
        "Tanggal",
        "Lot",
        "Varietas",
        "Baglog",
        "Reject",
        "Baglog Baik",
        "Biaya Sumber",
        "Bibit",
        "Bahan Pendukung",
        "Overhead Produksi",
        "Total HPP",
        "HPP/Baglog",
        "Memo Reject",
    ]
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    sheet.cell(1, 1, "Laporan HPP Produksi").font = Font(bold=True, size=14)
    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
    sheet.cell(
        2,
        1,
        sanitize_excel_text(f"{context['tenant'].name} · {context['month_label']}"),
    )
    sheet.merge_cells(start_row=3, start_column=1, end_row=3, end_column=len(headers))
    sheet.cell(3, 1, REPORT_NOTE).font = Font(italic=True, size=9, color="5C6B5F")
    sheet.append([])
    sheet.append(headers)
    for cell in sheet[5]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for row in report.rows:
        sheet.append(
            [
                row.process_date,
                sanitize_excel_text(row.lot_number),
                sanitize_excel_text(row.variety_name),
                row.baglog_count,
                row.reject_count,
                row.good_count,
                row.source_cost,
                row.seed_cost,
                row.material_cost,
                row.overhead_cost,
                row.total_cost,
                row.cost_per_baglog,
                row.reject_memo,
            ]
        )
        _style_lot_row(sheet, sheet.max_row)

    totals = report.totals
    sheet.append(
        [
            "Total",
            "",
            "",
            totals.baglog_count,
            totals.reject_count,
            totals.good_count,
            totals.source_cost,
            totals.seed_cost,
            totals.material_cost,
            totals.overhead_cost,
            totals.total_cost,
            totals.cost_per_baglog,
            totals.reject_memo,
        ]
    )
    total_row = sheet.max_row
    for cell in sheet[total_row]:
        cell.font = Font(bold=True)
    _style_lot_row(sheet, total_row)

    set_column_widths(
        sheet, [12, 18, 18, 10, 10, 12, 14, 14, 16, 16, 16, 14, 14]
    )
    sheet.freeze_panes = "A6"
    sheet.sheet_view.showGridLines = False


def _style_lot_row(sheet, row_number):
    sheet.cell(row_number, 1).number_format = "DD-MM-YYYY"
    for column in range(4, 7):
        sheet.cell(row_number, column).number_format = "#,##0"
    for column in range(7, 14):
        sheet.cell(row_number, column).number_format = "#,##0.0000"


def sales_report_required(view_func):
    """Wajib fitur Penjualan aktif dan peran pengelola tenant."""

    @wraps(view_func)
    @tenant_roles_required(*SALES_REPORT_ROLES)
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "sales"):
            return HttpResponseForbidden(SALES_FORBIDDEN_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def _sales_report_context(request):
    month_start = parse_month(request.GET.get("month"))
    report = build_sales_report(request.tenant, month_start)
    current_month = timezone.localdate().replace(day=1)
    return {
        "tenant": request.tenant,
        "page_title": "Laporan Penjualan",
        "module": "reporting",
        "report": report,
        "metrics": report.metrics,
        "by_product_type": report.by_product_type,
        "by_product": report.by_product,
        "by_customer": report.by_customer,
        "invoices": report.invoices,
        "late_costs": report.late_costs,
        "payments": report.payments,
        "receivables": report.receivables,
        "month_start": report.month_start,
        "month_label": month_label(month_start),
        "month_value": month_value(report.month_start),
        "current_month_value": month_value(current_month),
        "previous_month_value": month_value(shift_month(report.month_start, -1)),
        "next_month_value": month_value(shift_month(report.month_start, 1)),
        "generated_at": timezone.localtime(),
        "report_note": SALES_REPORT_NOTE,
    }


@sales_report_required
@require_GET
def sales_report(request):
    return render(
        request, "reporting/sales_report.html", _sales_report_context(request)
    )


def _write_month_sheet(sheet, context):
    headers = ["Bulan", "Baglog Baik", "Reject", "Total HPP", "HPP/Baglog"]
    append_styled_header(sheet, headers)
    for month in context["months"]:
        totals = month.totals
        sheet.append(
            [
                sanitize_excel_text(month.label),
                totals.good_count,
                totals.reject_count,
                totals.total_cost,
                totals.cost_per_baglog,
            ]
        )
        row = sheet.max_row
        sheet.cell(row, 2).number_format = "#,##0"
        sheet.cell(row, 3).number_format = "#,##0"
        sheet.cell(row, 4).number_format = "#,##0.0000"
        sheet.cell(row, 5).number_format = "#,##0.0000"
    set_column_widths(sheet, [18, 14, 12, 18, 16])
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
