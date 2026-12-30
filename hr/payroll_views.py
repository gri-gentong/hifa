"""View payroll, penyesuaian, slip PDF, dan ekspor Excel."""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .access import HR_WAGE_ROLES, hr_roles_required
from .attendance_views import _parse_date, _redirect_with_query, _selected_schedule
from .audit import record_hr_read
from .errors import HRActionError
from .exports import payroll_excel_response, slip_pdf_response
from .forms import PayrollAdjustmentForm
from .models import PayPeriod, PayrollItem, PayrollRun, PaySchedule
from .payroll import (
    create_payroll_run,
    delete_payroll_run,
    finalize_payroll_run,
    payroll_items_queryset,
    payroll_summary,
    recalculate_payroll_run,
)
from .periods import ensure_period, format_period_range, period_bounds_for


def _service_error_message(error):
    if isinstance(error, forms.ValidationError) and error.messages:
        return error.messages[0]
    return str(error)


# ---------- daftar payroll ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_payroll_list(request):
    tenant = request.tenant
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.payroll",
        object_label="Daftar payroll",
        request=request,
    )
    schedule = _selected_schedule(request, tenant)
    target_date = _parse_date(request.GET.get("date"))
    context = {
        "page_title": "Payroll",
        "module": "hr",
        "is_wage_manager": True,
        "schedules": PaySchedule.objects.filter(tenant=tenant).order_by(
            "name", "id"
        ),
        "schedule": schedule,
        "target_date": target_date,
        "period_range": None,
        "periods": PayPeriod.objects.none(),
        "runs": PayrollRun.objects.none(),
    }
    if schedule is not None:
        start, end = period_bounds_for(schedule, target_date)
        context.update(
            {
                "period_range": format_period_range(start, end),
                "periods": PayPeriod.objects.filter(
                    tenant=tenant, schedule=schedule
                )
                .select_related("locked_by", "payroll_run")
                .order_by("-start_date", "-id"),
                "runs": PayrollRun.objects.filter(
                    tenant=tenant, period__schedule=schedule
                )
                .select_related("period", "created_by")
                .order_by("-created_at", "-id"),
            }
        )
    return render(request, "hr/payroll_list.html", context)


# ---------- buat draft ----------

@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_payroll_create(request):
    tenant = request.tenant
    raw = (request.POST.get("schedule") or "").strip()
    schedule = (
        PaySchedule.objects.filter(pk=int(raw), tenant=tenant).first()
        if raw.isdigit()
        else None
    )
    target_date = _parse_date(request.POST.get("date"))
    if schedule is None:
        messages.error(request, "Jadwal gaji tidak valid.")
        return redirect("hr-payroll-list")
    try:
        period = ensure_period(tenant, schedule, target_date)
        run = create_payroll_run(tenant, period, user=request.user)
    except (HRActionError, DjangoValidationError) as error:
        messages.error(
            request,
            error.messages[0]
            if isinstance(error, DjangoValidationError) and error.messages
            else str(error),
        )
        return _redirect_with_query(
            "hr-payroll-list",
            schedule=schedule.pk,
            date=target_date.isoformat(),
        )
    messages.success(request, "Payroll draft berhasil dibuat.")
    return redirect("hr-payroll-detail", pk=run.pk)


# ---------- detail & aksi ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_payroll_detail(request, pk):
    tenant = request.tenant
    run = get_object_or_404(
        PayrollRun.objects.select_related(
            "period", "period__schedule", "created_by"
        ),
        pk=pk,
        tenant=tenant,
    )
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.payroll_run",
        object_id=run.pk,
        object_label=str(run),
        request=request,
    )
    return render(
        request,
        "hr/payroll_detail.html",
        {
            "page_title": f"Payroll {run.period}",
            "module": "hr",
            "is_wage_manager": True,
            "run": run,
            "items": payroll_items_queryset(run),
            "summary": payroll_summary(run),
            "period": run.period,
            "schedule": run.period.schedule,
            "adjustment_form": PayrollAdjustmentForm(
                tenant=tenant, period=run.period
            ),
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_payroll_recalculate(request, pk):
    tenant = request.tenant
    run = get_object_or_404(PayrollRun, pk=pk, tenant=tenant)
    try:
        recalculate_payroll_run(run, user=request.user)
        messages.success(request, "Item payroll berhasil dihitung ulang.")
    except HRActionError as error:
        messages.error(request, str(error))
    return redirect("hr-payroll-detail", pk=run.pk)


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_payroll_delete(request, pk):
    tenant = request.tenant
    run = get_object_or_404(PayrollRun, pk=pk, tenant=tenant)
    try:
        delete_payroll_run(run, user=request.user)
        messages.success(request, "Payroll draft berhasil dihapus.")
    except HRActionError as error:
        messages.error(request, str(error))
    return redirect("hr-payroll-list")


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_payroll_finalize(request, pk):
    tenant = request.tenant
    run = get_object_or_404(PayrollRun, pk=pk, tenant=tenant)
    try:
        finalize_payroll_run(run, user=request.user)
        messages.success(request, "Payroll berhasil difinalisasi.")
    except HRActionError as error:
        messages.error(request, str(error))
    return redirect("hr-payroll-detail", pk=run.pk)


# ---------- penyesuaian ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_payroll_adjustment_create(request, pk):
    tenant = request.tenant
    run = get_object_or_404(PayrollRun, pk=pk, tenant=tenant)
    context = {
        "page_title": "Tambah Penyesuaian Payroll",
        "module": "hr",
        "is_wage_manager": True,
        "run": run,
    }
    if request.method == "POST":
        form = PayrollAdjustmentForm(
            request.POST, tenant=tenant, period=run.period
        )
        if form.is_valid():
            try:
                form.save(request.user, run.period)
            except (forms.ValidationError, HRActionError) as error:
                form.add_error(None, _service_error_message(error))
            else:
                messages.success(
                    request,
                    "Penyesuaian payroll tersimpan. "
                    "Hitung ulang draf untuk memuat perubahan.",
                )
                return redirect("hr-payroll-detail", pk=run.pk)
        messages.error(
            request,
            "Penyesuaian belum tersimpan. Periksa kembali data.",
        )
        context["form"] = form
        return render(request, "hr/adjustment_form.html", context)
    context["form"] = PayrollAdjustmentForm(
        tenant=tenant, period=run.period
    )
    return render(request, "hr/adjustment_form.html", context)


# ---------- slip PDF & ekspor Excel ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_payroll_slip_pdf(request, run_pk, item_pk):
    tenant = request.tenant
    item = get_object_or_404(
        PayrollItem, pk=item_pk, payroll_run_id=run_pk, tenant=tenant
    )
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.payroll_slip",
        object_id=item.pk,
        object_label=str(item),
        request=request,
    )
    return slip_pdf_response(request, item)


@hr_roles_required(*HR_WAGE_ROLES)
def hr_payroll_excel(request, pk):
    tenant = request.tenant
    run = get_object_or_404(PayrollRun, pk=pk, tenant=tenant)
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.payroll_export",
        object_id=run.pk,
        object_label=str(run),
        request=request,
    )
    return payroll_excel_response(run)