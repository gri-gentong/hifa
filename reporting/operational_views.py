"""Halaman rekap operasional bulanan."""

from functools import wraps

from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from core.periods import month_value, parse_month, shift_month
from tenancy.access import tenant_roles_required
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .operational import build_operational_report

REPORT_ROLES = (Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER)
OPERATIONAL_FORBIDDEN_MESSAGE = "Fitur Rekap Operasional belum aktif untuk tenant ini."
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
