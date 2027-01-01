"""View HTML modul HR: dashboard, master data, perangkat, dan pengaturan komponen."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from tenancy.access import tenant_role

from .access import HR_MANAGER_ROLES, HR_WAGE_ROLES, hr_roles_required
from .attendance import (
    daily_recap,
    rotate_device_token,
    set_device_active,
    toggle_worker_identity,
    unmapped_events_queryset,
)
from .audit import record_hr_read
from .forms import (
    HR_SETTING_FLAGS,
    DeviceForm,
    HrSettingForm,
    PayScheduleForm,
    WorkerDeviceIdentityForm,
    WorkerForm,
)
from .models import (
    AttendanceCorrection,
    AttendanceDevice,
    EmployeeAdvance,
    PayrollRun,
    PaySchedule,
    Worker,
    WorkerDeviceIdentity,
)
from .periods import format_period_range, period_bounds_for

PAGE_SIZE = 25
UNMAPPED_EVENT_LIMIT = 50


def _base_context(request, *, page_title):
    role = tenant_role(request.user, request.tenant)
    return {
        "page_title": page_title,
        "module": "hr",
        "is_wage_manager": role in HR_WAGE_ROLES,
    }


def _paginate(items, request, *, page_size=PAGE_SIZE):
    return Paginator(items, page_size).get_page(request.GET.get("page"))


# ---------- dashboard ----------

@hr_roles_required(*HR_MANAGER_ROLES)
@require_GET
def hr_dashboard(request):
    tenant = request.tenant
    is_wage_manager = tenant_role(request.user, tenant) in HR_WAGE_ROLES

    active_workers = Worker.objects.filter(
        tenant=tenant, is_active=True
    ).count()
    pending_corrections = AttendanceCorrection.objects.filter(
        tenant=tenant,
        status=AttendanceCorrection.Status.PENDING,
    ).count()

    today = timezone.localdate()
    schedule_rows = []
    for schedule in PaySchedule.objects.filter(
        tenant=tenant, is_active=True
    ).order_by("name", "id"):
        start, end = period_bounds_for(schedule, today)
        rows = daily_recap(tenant, schedule, today, today)
        schedule_rows.append(
            {
                "schedule": schedule,
                "period_range": format_period_range(start, end),
                "worker_count": len({row.worker_id for row in rows}),
                "present_today": sum(1 for row in rows if row.is_present),
            }
        )

    context = {
        **_base_context(request, page_title="SDM / HR"),
        "active_workers": active_workers,
        "pending_corrections": pending_corrections,
        "schedule_rows": schedule_rows,
        "today": today,
    }
    if is_wage_manager:
        advance_total = (
            EmployeeAdvance.objects.filter(
                tenant=tenant,
                status=EmployeeAdvance.Status.ACTIVE,
            ).aggregate(total=Sum("remaining_balance"))["total"]
            or 0
        )
        context.update(
            {
                "advance_balance_total": advance_total,
                "draft_runs": PayrollRun.objects.filter(
                    tenant=tenant, status=PayrollRun.Status.DRAFT
                ).count(),
                "final_runs": PayrollRun.objects.filter(
                    tenant=tenant, status=PayrollRun.Status.FINAL
                ).count(),
            }
        )
    return render(request, "hr/dashboard.html", context)


# ---------- jadwal gaji ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_schedule_list(request):
    tenant = request.tenant
    schedules = PaySchedule.objects.filter(tenant=tenant).order_by(
        "name", "id"
    )
    page_obj = _paginate(schedules, request)
    return render(
        request,
        "hr/schedule_list.html",
        {
            **_base_context(request, page_title="Jadwal Gaji"),
            "schedules": list(page_obj.object_list),
            "page_obj": page_obj,
        },
    )


def _schedule_form_context(request, *, form, schedule=None):
    return {
        **_base_context(
            request,
            page_title="Ubah Jadwal Gaji" if schedule else "Tambah Jadwal Gaji",
        ),
        "form": form,
        "schedule": schedule,
    }


@hr_roles_required(*HR_WAGE_ROLES)
def hr_schedule_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = PayScheduleForm(request.POST, tenant=tenant)
        if form.is_valid():
            schedule = form.save()
            messages.success(
                request,
                f'Jadwal gaji "{schedule.name}" berhasil disimpan.',
            )
            return redirect("hr-schedule-list")
        messages.error(
            request,
            "Jadwal gaji belum tersimpan. Periksa kembali data pada formulir.",
        )
        return render(
            request,
            "hr/schedule_form.html",
            _schedule_form_context(request, form=form),
        )
    form = PayScheduleForm(tenant=tenant)
    return render(
        request,
        "hr/schedule_form.html",
        _schedule_form_context(request, form=form),
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_schedule_update(request, pk):
    tenant = request.tenant
    schedule = get_object_or_404(PaySchedule, pk=pk, tenant=tenant)
    if request.method == "POST":
        form = PayScheduleForm(request.POST, instance=schedule, tenant=tenant)
        if form.is_valid():
            schedule = form.save()
            messages.success(
                request,
                f'Jadwal gaji "{schedule.name}" berhasil diperbarui.',
            )
            return redirect("hr-schedule-list")
        messages.error(
            request,
            "Perubahan jadwal gaji belum tersimpan. Periksa kembali data.",
        )
        return render(
            request,
            "hr/schedule_form.html",
            _schedule_form_context(request, form=form, schedule=schedule),
        )
    form = PayScheduleForm(instance=schedule, tenant=tenant)
    return render(
        request,
        "hr/schedule_form.html",
        _schedule_form_context(request, form=form, schedule=schedule),
    )


# ---------- pekerja ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_worker_list(request):
    tenant = request.tenant
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.worker",
        object_label="Daftar pekerja",
        request=request,
    )
    search = (request.GET.get("q") or "").strip()
    workers = Worker.objects.filter(tenant=tenant).select_related(
        "pay_schedule"
    )
    if search:
        workers = workers.filter(
            Q(full_name__icontains=search) | Q(employee_code__icontains=search)
        )
    status_filter = (request.GET.get("status") or "").strip()
    if status_filter == "aktif":
        workers = workers.filter(is_active=True)
    elif status_filter == "nonaktif":
        workers = workers.filter(is_active=False)
    schedule_id = (request.GET.get("schedule") or "").strip()
    if schedule_id.isdigit():
        workers = workers.filter(pay_schedule_id=int(schedule_id))
    page_obj = _paginate(
        workers.order_by("full_name", "id"), request
    )
    return render(
        request,
        "hr/worker_list.html",
        {
            **_base_context(request, page_title="Pekerja"),
            "workers": list(page_obj.object_list),
            "page_obj": page_obj,
            "search_query": search,
            "status_filter": status_filter,
            "schedules": PaySchedule.objects.filter(
                tenant=tenant
            ).order_by("name", "id"),
        },
    )


def _worker_form_context(request, *, form, worker=None):
    return {
        **_base_context(
            request,
            page_title="Ubah Pekerja" if worker else "Tambah Pekerja",
        ),
        "form": form,
        "worker": worker,
    }


@hr_roles_required(*HR_WAGE_ROLES)
def hr_worker_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = WorkerForm(request.POST, tenant=tenant)
        if form.is_valid():
            worker = form.save()
            messages.success(
                request, f'Pekerja "{worker.full_name}" berhasil disimpan.'
            )
            return redirect("hr-worker-list")
        messages.error(
            request,
            "Pekerja belum tersimpan. Periksa kembali data pada formulir.",
        )
        return render(
            request,
            "hr/worker_form.html",
            _worker_form_context(request, form=form),
        )
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.worker",
        object_label="Form pekerja baru",
        request=request,
    )
    form = WorkerForm(tenant=tenant)
    return render(
        request,
        "hr/worker_form.html",
        _worker_form_context(request, form=form),
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_worker_update(request, pk):
    tenant = request.tenant
    worker = get_object_or_404(Worker, pk=pk, tenant=tenant)
    if request.method == "POST":
        form = WorkerForm(request.POST, instance=worker, tenant=tenant)
        if form.is_valid():
            worker = form.save()
            messages.success(
                request, f'Pekerja "{worker.full_name}" berhasil diperbarui.'
            )
            return redirect("hr-worker-list")
        messages.error(
            request,
            "Perubahan pekerja belum tersimpan. Periksa kembali data.",
        )
        return render(
            request,
            "hr/worker_form.html",
            _worker_form_context(request, form=form, worker=worker),
        )
    record_hr_read(
        tenant,
        request.user,
        object_type="hr.worker",
        object_id=worker.pk,
        object_label=worker.full_name,
        request=request,
    )
    form = WorkerForm(instance=worker, tenant=tenant)
    return render(
        request,
        "hr/worker_form.html",
        _worker_form_context(request, form=form, worker=worker),
    )


# ---------- perangkat ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_device_list(request):
    tenant = request.tenant
    devices = AttendanceDevice.objects.filter(tenant=tenant).order_by(
        "name", "id"
    )
    page_obj = _paginate(devices, request)
    return render(
        request,
        "hr/device_list.html",
        {
            **_base_context(request, page_title="Perangkat Absensi"),
            "devices": list(page_obj.object_list),
            "page_obj": page_obj,
        },
    )


def _device_detail_context(request, device, *, new_token=None):
    tenant = request.tenant
    return {
        **_base_context(request, page_title=device.name),
        "device": device,
        "identities": WorkerDeviceIdentity.objects.filter(
            tenant=tenant, device=device
        ).select_related("worker").order_by("device_user_id", "id"),
        "unmapped_events": (
            unmapped_events_queryset(tenant)
            .filter(device=device)
            .order_by("-occurred_at", "-id")[:UNMAPPED_EVENT_LIMIT]
        ),
        "identity_form": WorkerDeviceIdentityForm(
            tenant=tenant, device=device
        ),
        "new_token": new_token,
    }


@hr_roles_required(*HR_WAGE_ROLES)
def hr_device_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = DeviceForm(request.POST, tenant=tenant)
        if form.is_valid():
            device = form.save(user=request.user)
            return render(
                request,
                "hr/device_detail.html",
                _device_detail_context(
                    request, device, new_token=form.new_token
                ),
            )
        messages.error(
            request,
            "Perangkat belum tersimpan. Periksa kembali data pada formulir.",
        )
    else:
        form = DeviceForm(tenant=tenant)
    return render(
        request,
        "hr/device_form.html",
        {
            **_base_context(request, page_title="Tambah Perangkat"),
            "form": form,
        },
    )


@hr_roles_required(*HR_WAGE_ROLES)
def hr_device_detail(request, pk):
    tenant = request.tenant
    device = get_object_or_404(AttendanceDevice, pk=pk, tenant=tenant)
    return render(
        request,
        "hr/device_detail.html",
        _device_detail_context(request, device),
    )


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_device_rotate_token(request, pk):
    tenant = request.tenant
    device = get_object_or_404(AttendanceDevice, pk=pk, tenant=tenant)
    new_token = rotate_device_token(device, user=request.user)
    messages.success(
            request,
            f"Token perangkat {device.name} berhasil diperbarui. "
            "Salin token baru yang tampil sekarang; token lama sudah tidak berlaku.",
        )
    return render(
        request,
        "hr/device_detail.html",
        _device_detail_context(request, device, new_token=new_token),
    )


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_device_toggle(request, pk):
    tenant = request.tenant
    device = get_object_or_404(AttendanceDevice, pk=pk, tenant=tenant)
    set_device_active(device, not device.is_active, user=request.user)
    if device.is_active:
        messages.success(request, f"Perangkat {device.name} berhasil diaktifkan.")
    else:
        messages.success(request, f"Perangkat {device.name} berhasil dinonaktifkan.")
    return redirect("hr-device-detail", pk=device.pk)


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_device_identity_create(request, pk):
    tenant = request.tenant
    device = get_object_or_404(AttendanceDevice, pk=pk, tenant=tenant)
    form = WorkerDeviceIdentityForm(
        request.POST, tenant=tenant, device=device
    )
    if form.is_valid():
        form.save(user=request.user)
        messages.success(
            request,
            f"Pemetaan identitas perangkat {device.name} berhasil disimpan.",
        )
    else:
        for error_list in form.errors.values():
            for error in error_list:
                messages.error(request, str(error))
    return redirect("hr-device-detail", pk=device.pk)


@hr_roles_required(*HR_WAGE_ROLES)
@require_POST
def hr_device_identity_toggle(request, pk):
    tenant = request.tenant
    identity = get_object_or_404(
        WorkerDeviceIdentity, pk=pk, tenant=tenant
    )
    toggle_worker_identity(
        identity, not identity.is_active, user=request.user
    )
    if identity.is_active:
        messages.success(
            request,
            f"Pemetaan identitas perangkat {identity.device.name} berhasil diaktifkan.",
        )
    else:
        messages.success(
            request,
            f"Pemetaan identitas perangkat {identity.device.name} berhasil dinonaktifkan.",
        )
    return redirect("hr-device-detail", pk=identity.device_id)


# ---------- pengaturan komponen ----------

@hr_roles_required(*HR_WAGE_ROLES)
def hr_component_settings(request):
    tenant = request.tenant
    if request.method == "POST":
        form = HrSettingForm(request.POST, tenant=tenant)
        if form.is_valid():
            form.save(user=request.user)
            enabled_count = sum(
                1 for flag in HR_SETTING_FLAGS if form.cleaned_data.get(flag)
            )
            messages.success(
                request,
                f"Pengaturan komponen gaji berhasil disimpan: {enabled_count} "
                f"dari {len(HR_SETTING_FLAGS)} komponen diaktifkan.",
            )
            return redirect("hr-component-settings")
        messages.error(
            request,
            "Pengaturan komponen gaji belum tersimpan. Periksa kembali formulir.",
        )
    else:
        form = HrSettingForm(tenant=tenant)
    return render(
        request,
        "hr/component_settings.html",
        {
            **_base_context(request, page_title="Pengaturan Komponen Gaji"),
            "form": form,
        },
    )