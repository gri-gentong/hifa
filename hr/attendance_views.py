"""View kehadiran, koreksi, borongan, entri komponen, dan kasbon."""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.pagination import paginate
from tenancy.access import tenant_role

from .access import HR_MANAGER_ROLES, HR_WAGE_ROLES, hr_roles_required
from .advances import (
    advance_queryset,
    approve_advance,
    reject_advance,
    submit_advance_request,
)
from .attendance import (
    approve_correction,
    attendance_events_for_period,
    daily_recap,
    reject_correction,
    unmapped_events_queryset,
)
from .audit import record_hr_read
from .errors import HRActionError
from .forms import (
    AdvanceRequestForm,
    AttendanceCorrectionForm,
    CorrectionRejectForm,
    EmployeeAdvanceForm,
    PayrollComponentEntryForm,
    PieceWorkRecordForm,
)
from .models import (
    AttendanceCorrection,
    EmployeeAdvance,
    PayPeriod,
    PayrollComponentEntry,
    PaySchedule,
    PieceWorkRecord,
    Worker,
)
from .payroll import lock_period, unlock_period
from .periods import ensure_period, format_period_range, period_bounds_for
from .records import (
    component_entries_queryset,
    piecework_queryset,
    update_component_entry,
)
from .views import PAGE_SIZE, _base_context

UNMAPPED_EVENT_LIMIT = 50
CORRECTION_LIST_LIMIT = 50


# ---------- helper ----------

def _service_error_message(error):
    """Pesan pertama dari error service/form untuk ditampilkan ke pengguna."""
    if isinstance(error, forms.ValidationError) and error.messages:
        return error.messages[0]
    return str(error)


def _selected_schedule(request, tenant):
    """Jadwal dari query/POST `schedule`; default jadwal aktif pertama tenant."""
    raw = (request.GET.get("schedule") or request.POST.get("schedule") or "").strip()
    if raw:
        if raw.isdigit():
            return get_object_or_404(PaySchedule, pk=int(raw), tenant=tenant)
        return None
    return (
        PaySchedule.objects.filter(tenant=tenant, is_active=True)
        .order_by("name", "id")
        .first()
    )


def _parse_date(value):
    value = (value or "").strip()
    if value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return timezone.localdate()


def _selected_schedule_and_date(request, tenant):
    schedule = _selected_schedule(request, tenant)
    target_date = _parse_date(
        request.GET.get("date") or request.POST.get("date")
    )
    return schedule, target_date


def _period_for(tenant, schedule, target_date):
    if schedule is None:
        return None
    start, _end = period_bounds_for(schedule, target_date)
    return PayPeriod.objects.filter(
        tenant=tenant, schedule=schedule, start_date=start
    ).first()


def _redirect_with_query(name, **params):
    """Redirect ke named URL dengan query string (bukan argumen path)."""
    params = {
        key: value
        for key, value in params.items()
        if value is not None and value != ""
    }
    url = reverse(name)
    if params:
        url = f"{url}?{urlencode(params)}"
    return redirect(url)


def _redirect_attendance(request, schedule, target_date):
    return _redirect_with_query(
        "hr-attendance",
        schedule=schedule,
        date=target_date.isoformat() if target_date else None,
    )


# ---------- halaman kehadiran ----------

@hr_roles_required(*HR_MANAGER_ROLES)
def hr_attendance(request):
    tenant = request.tenant
    schedule, target_date = _selected_schedule_and_date(request, tenant)
    context = {
        **_base_context(request, page_title="Kehadiran"),
        "schedules": PaySchedule.objects.filter(tenant=tenant).order_by(
            "name", "id"
        ),
        "schedule": schedule,
        "target_date": target_date,
        "is_wage_manager": tenant_role(request.user, tenant) in HR_WAGE_ROLES,
    }
    if schedule is not None:
        start, end = period_bounds_for(schedule, target_date)
        context.update(
            {
                "period": _period_for(tenant, schedule, target_date),
                "period_range": format_period_range(start, end),
                "recap_rows": daily_recap(tenant, schedule, start, end),
                "period_events": attendance_events_for_period(
                    tenant, schedule, start, end
                ),
                "unmapped_events": unmapped_events_queryset(
                    tenant, schedule=schedule
                )[:UNMAPPED_EVENT_LIMIT],
                "corrections": AttendanceCorrection.objects.filter(
                    tenant=tenant, worker__pay_schedule=schedule
                )
                .select_related("worker")
                .order_by("-date", "-id")[:CORRECTION_LIST_LIMIT],
            }
        )
    return render(request, "hr/attendance.html", context)


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_period_lock(request):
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
        return redirect("hr-attendance")
    try:
        period = lock_period(tenant, schedule, target_date, user=request.user)
    except HRActionError as error:
        messages.error(request, str(error))
        return _redirect_attendance(request, schedule.pk, target_date)
    messages.success(
        request,
        "Periode "
        + format_period_range(period.start_date, period.end_date)
        + " berhasil dikunci.",
    )
    return _redirect_attendance(request, schedule.pk, target_date)


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_period_unlock(request):
    tenant = request.tenant
    raw = (request.POST.get("period") or "").strip()
    period = (
        PayPeriod.objects.filter(pk=int(raw), tenant=tenant).first()
        if raw.isdigit()
        else None
    )
    if period is None:
        messages.error(request, "Periode tidak valid.")
        return redirect("hr-attendance")
    try:
        unlock_period(period, user=request.user)
    except HRActionError as error:
        messages.error(request, str(error))
        return _redirect_attendance(
            request, period.schedule_id, period.start_date
        )
    messages.success(request, "Periode berhasil dibuka kunci.")
    return _redirect_attendance(
        request, period.schedule_id, period.start_date
    )


# ---------- koreksi ----------

@hr_roles_required(*HR_MANAGER_ROLES)
def hr_correction_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = AttendanceCorrectionForm(request.POST, tenant=tenant)
        if form.is_valid():
            try:
                correction = form.save(user=request.user)
            except HRActionError as error:
                form.add_error(None, str(error))
            else:
                if (
                    correction.status
                    == AttendanceCorrection.Status.APPROVED
                ):
                    messages.success(request, "Kehadiran langsung dicatat.")
                else:
                    messages.success(
                        request,
                        "Pengajuan koreksi dikirim untuk persetujuan.",
                    )
                return _redirect_attendance(
                    request,
                    correction.worker.pay_schedule_id,
                    correction.date,
                )
    else:
        form = AttendanceCorrectionForm(tenant=tenant)
        worker_raw = (request.GET.get("worker") or "").strip()
        if worker_raw.isdigit():
            worker = Worker.objects.filter(
                pk=int(worker_raw), tenant=tenant
            ).first()
            if worker is not None:
                form.initial["worker"] = worker
        form.initial.setdefault("date", _parse_date(request.GET.get("date")))
    return render(
        request,
        "hr/correction_form.html",
        {
            **_base_context(request, page_title="Catat Koreksi Kehadiran"),
            "form": form,
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_correction_approve(request, pk):
    tenant = request.tenant
    correction = get_object_or_404(
        AttendanceCorrection, pk=pk, tenant=tenant
    )
    try:
        approve_correction(correction, user=request.user)
        messages.success(request, "Koreksi kehadiran disetujui.")
    except HRActionError as error:
        messages.error(request, str(error))
    return _redirect_attendance(
        request, correction.worker.pay_schedule_id, correction.date
    )


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_correction_reject(request, pk):
    tenant = request.tenant
    correction = get_object_or_404(
        AttendanceCorrection, pk=pk, tenant=tenant
    )
    form = CorrectionRejectForm(request.POST)
    if form.is_valid():
        try:
            reject_correction(
                correction,
                user=request.user,
                rejection_reason=form.cleaned_data["rejection_reason"],
            )
            messages.success(request, "Koreksi kehadiran ditolak.")
        except HRActionError as error:
            messages.error(request, str(error))
    else:
        for error_list in form.errors.values():
            for error in error_list:
                messages.error(request, str(error))
    return _redirect_attendance(
        request, correction.worker.pay_schedule_id, correction.date
    )


# ---------- borongan ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_piecework_list(request):
    tenant = request.tenant
    schedule, target_date = _selected_schedule_and_date(request, tenant)
    context = {
        **_base_context(request, page_title="Borongan"),
        "schedules": PaySchedule.objects.filter(tenant=tenant).order_by(
            "name", "id"
        ),
        "schedule": schedule,
        "target_date": target_date,
        "records": [],
        "page_obj": None,
        "period_range": None,
    }
    if schedule is not None:
        start, end = period_bounds_for(schedule, target_date)
        records = piecework_queryset(
            tenant, schedule_id=schedule.pk, start_date=start, end_date=end
        )
        page_obj = paginate(records, request, page_size=PAGE_SIZE)
        context.update(
            {
                "records": list(page_obj.object_list),
                "page_obj": page_obj,
                "period_range": format_period_range(start, end),
            }
        )
    return render(request, "hr/piecework_list.html", context)


def _piecework_form_context(request, *, form, record=None):
    return {
        **_base_context(
            request,
            page_title="Ubah Catatan Borongan"
            if record
            else "Tambah Catatan Borongan",
        ),
        "form": form,
        "record": record,
    }


@hr_roles_required(*HR_WAGE_ROLES)
def hr_piecework_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = PieceWorkRecordForm(request.POST, tenant=tenant)
        if form.is_valid():
            try:
                record = form.save(user=request.user)
            except (forms.ValidationError, HRActionError) as error:
                form.add_error(None, _service_error_message(error))
            else:
                messages.success(
                    request, "Catatan borongan berhasil disimpan."
                )
                return _redirect_with_query(
                    "hr-piecework-list",
                    schedule=record.worker.pay_schedule_id,
                    date=record.work_date.isoformat(),
                )
        else:
            messages.error(
                request,
                "Catatan borongan belum tersimpan. Periksa kembali data.",
            )
        return render(
            request,
            "hr/piecework_form.html",
            _piecework_form_context(request, form=form),
        )
    form = PieceWorkRecordForm(tenant=tenant)
    return render(
        request,
        "hr/piecework_form.html",
        _piecework_form_context(request, form=form),
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_piecework_update(request, pk):
    tenant = request.tenant
    record = get_object_or_404(PieceWorkRecord, pk=pk, tenant=tenant)
    if request.method == "POST":
        form = PieceWorkRecordForm(
            request.POST, tenant=tenant, instance=record
        )
        if form.is_valid():
            try:
                record = form.save(user=request.user)
            except (forms.ValidationError, HRActionError) as error:
                form.add_error(None, _service_error_message(error))
            else:
                messages.success(
                    request, "Catatan borongan berhasil diperbarui."
                )
                return _redirect_with_query(
                    "hr-piecework-list",
                    schedule=record.worker.pay_schedule_id,
                    date=record.work_date.isoformat(),
                )
        messages.error(
            request,
            "Perubahan borongan belum tersimpan. Periksa kembali data.",
        )
        return render(
            request,
            "hr/piecework_form.html",
            _piecework_form_context(request, form=form, record=record),
        )
    form = PieceWorkRecordForm(tenant=tenant, instance=record)
    return render(
        request,
        "hr/piecework_form.html",
        _piecework_form_context(request, form=form, record=record),
    )


# ---------- entri komponen ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_component_entry_list(request):
    tenant = request.tenant
    schedule, target_date = _selected_schedule_and_date(request, tenant)
    context = {
        **_base_context(request, page_title="Entri Komponen Gaji"),
        "schedules": PaySchedule.objects.filter(tenant=tenant).order_by(
            "name", "id"
        ),
        "schedule": schedule,
        "target_date": target_date,
        "period": None,
        "period_range": None,
        "entries": PayrollComponentEntry.objects.none(),
    }
    if schedule is not None:
        start, end = period_bounds_for(schedule, target_date)
        period = _period_for(tenant, schedule, target_date)
        context.update(
            {
                "period": period,
                "period_range": format_period_range(start, end),
            }
        )
        if period is not None:
            context["entries"] = component_entries_queryset(
                tenant, period_id=period.pk
            )
    return render(request, "hr/component_entry_list.html", context)


def _resolve_period_for_form(request, tenant):
    """Period dari `period` id; selain itu (schedule, tanggal) untuk ensure."""
    period_raw = (
        request.POST.get("period") or request.GET.get("period") or ""
    ).strip()
    if period_raw.isdigit():
        period = PayPeriod.objects.filter(
            pk=int(period_raw), tenant=tenant
        ).first()
        if period is not None:
            return period, None
    raw = (
        request.POST.get("schedule") or request.GET.get("schedule") or ""
    ).strip()
    schedule = (
        PaySchedule.objects.filter(pk=int(raw), tenant=tenant).first()
        if raw.isdigit()
        else None
    )
    if schedule is None:
        return None, None
    target_date = _parse_date(
        request.POST.get("date") or request.GET.get("date")
    )
    return None, (schedule, target_date)


@hr_roles_required(*HR_WAGE_ROLES)
def hr_component_entry_create(request):
    tenant = request.tenant
    if request.method == "POST":
        period, ensure = _resolve_period_for_form(request, tenant)
        if period is None and ensure is not None:
            schedule, target_date = ensure
            try:
                period = ensure_period(tenant, schedule, target_date)
            except DjangoValidationError as error:
                messages.error(
                    request,
                    error.messages[0] if error.messages else str(error),
                )
                return redirect("hr-component-entry-list")
        form = PayrollComponentEntryForm(
            request.POST, tenant=tenant, period=period
        )
        if period is None:
            form.add_error(
                None,
                "Pilih jadwal gaji dan tanggal, atau periode yang sudah ada.",
            )
        elif form.is_valid():
            try:
                entry = form.save(user=request.user)
            except (forms.ValidationError, HRActionError) as error:
                form.add_error(None, _service_error_message(error))
            else:
                messages.success(
                    request, "Entri komponen gaji berhasil disimpan."
                )
                return _redirect_with_query(
                    "hr-component-entry-list",
                    schedule=entry.period.schedule_id,
                    date=entry.period.start_date.isoformat(),
                )
        else:
            messages.error(
                request,
                "Entri komponen belum tersimpan. Periksa kembali data.",
            )
        return render(
            request,
            "hr/component_entry_form.html",
            {
                **_base_context(request, page_title="Tambah Entri Komponen"),
                "form": form,
                "period": period,
                "entry": None,
            },
        )
    period, _ensure = _resolve_period_for_form(request, tenant)
    form = PayrollComponentEntryForm(tenant=tenant, period=period)
    return render(
        request,
        "hr/component_entry_form.html",
        {
            **_base_context(request, page_title="Tambah Entri Komponen"),
            "form": form,
            "period": period,
            "entry": None,
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_component_entry_update(request, pk):
    tenant = request.tenant
    entry = get_object_or_404(PayrollComponentEntry, pk=pk, tenant=tenant)
    if request.method == "POST":
        form = PayrollComponentEntryForm(
            request.POST, tenant=tenant, period=entry.period
        )
        if form.is_valid():
            try:
                entry = update_component_entry(
                    entry,
                    entry_date=form.cleaned_data.get("entry_date"),
                    quantity=form.cleaned_data["quantity"],
                    rate=form.cleaned_data["rate"],
                    description=form.cleaned_data["description"],
                    user=request.user,
                )
            except (forms.ValidationError, HRActionError) as error:
                form.add_error(None, _service_error_message(error))
            else:
                messages.success(
                    request, "Entri komponen gaji berhasil diperbarui."
                )
                return _redirect_with_query(
                    "hr-component-entry-list",
                    schedule=entry.period.schedule_id,
                    date=entry.period.start_date.isoformat(),
                )
        messages.error(
            request,
            "Perubahan entri komponen belum tersimpan. Periksa kembali data.",
        )
        return render(
            request,
            "hr/component_entry_form.html",
            {
                **_base_context(request, page_title="Ubah Entri Komponen"),
                "form": form,
                "period": entry.period,
                "entry": entry,
            },
        )
    form = PayrollComponentEntryForm(
        tenant=tenant,
        period=entry.period,
        initial={
            "worker": entry.worker,
            "component": entry.component,
            "entry_date": entry.entry_date,
            "quantity": entry.quantity,
            "rate": entry.rate,
            "description": entry.description,
        },
    )
    return render(
        request,
        "hr/component_entry_form.html",
        {
            **_base_context(request, page_title="Ubah Entri Komponen"),
            "form": form,
            "period": entry.period,
            "entry": entry,
        },
    )


# ---------- kasbon ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_advance_list(request):
    tenant = request.tenant
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.advance",
        object_label="Daftar kasbon",
        request=request,
    )
    page_obj = paginate(advance_queryset(tenant), request, page_size=PAGE_SIZE)
    return render(
        request,
        "hr/advance_list.html",
        {
            **_base_context(request, page_title="Kasbon"),
            "advances": list(page_obj.object_list),
            "page_obj": page_obj,
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_advance_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = EmployeeAdvanceForm(request.POST, tenant=tenant)
        if form.is_valid():
            advance = form.save(user=request.user)
            messages.success(request, "Kasbon berhasil dibuat.")
            return redirect("hr-advance-detail", pk=advance.pk)
        messages.error(
            request,
            "Kasbon belum tersimpan. Periksa kembali data pada formulir.",
        )
    else:
        record_hr_read(
            tenant,
            request.user,
            object_type="hr.advance",
            object_label="Form kasbon baru",
            request=request,
        )
        form = EmployeeAdvanceForm(tenant=tenant)
    return render(
        request,
        "hr/advance_form.html",
        {
            **_base_context(request, page_title="Buat Kasbon"),
            "form": form,
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_advance_detail(request, pk):
    tenant = request.tenant
    advance = get_object_or_404(EmployeeAdvance, pk=pk, tenant=tenant)
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.advance",
        object_id=advance.pk,
        object_label=str(advance),
        request=request,
    )
    return render(
        request,
        "hr/advance_detail.html",
        {
            **_base_context(request, page_title="Detail Kasbon"),
            "advance": advance,
            "repayments": advance.repayments.select_related(
                "payroll_run", "payroll_run__period"
            ).order_by("-created_at", "-id"),
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_advance_approve(request, pk):
    tenant = request.tenant
    advance = get_object_or_404(EmployeeAdvance, pk=pk, tenant=tenant)
    try:
        approve_advance(advance, user=request.user)
        messages.success(request, "Kasbon disetujui.")
    except HRActionError as error:
        messages.error(request, str(error))
    return redirect("hr-advance-detail", pk=advance.pk)


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_advance_reject(request, pk):
    tenant = request.tenant
    advance = get_object_or_404(EmployeeAdvance, pk=pk, tenant=tenant)
    reason = (request.POST.get("rejection_reason") or "").strip()
    if not reason:
        messages.error(request, "Alasan penolakan wajib diisi.")
        return redirect("hr-advance-detail", pk=advance.pk)
    try:
        reject_advance(advance, user=request.user, rejection_reason=reason)
        messages.success(request, "Kasbon ditolak.")
    except HRActionError as error:
        messages.error(request, str(error))
    return redirect("hr-advance-detail", pk=advance.pk)


@hr_roles_required(*HR_MANAGER_ROLES)
def hr_advance_request(request):
    tenant = request.tenant
    if request.method == "POST":
        form = AdvanceRequestForm(request.POST, tenant=tenant)
        if form.is_valid():
            submit_advance_request(
                tenant,
                worker=form.cleaned_data["worker"],
                principal_amount=form.cleaned_data["principal_amount"],
                installment_amount=form.cleaned_data["installment_amount"],
                start_date=form.cleaned_data["start_date"],
                reason=form.cleaned_data["reason"],
                user=request.user,
            )
            messages.success(
                request, "Pengajuan kasbon dikirim untuk persetujuan."
            )
            return redirect("hr-dashboard")
        messages.error(
            request,
            "Pengajuan kasbon belum terkirim. Periksa kembali data.",
        )
    else:
        form = AdvanceRequestForm(tenant=tenant)
    return render(
        request,
        "hr/advance_request.html",
        {
            **_base_context(request, page_title="Ajukan Kasbon"),
            "form": form,
        },
    )