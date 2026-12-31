"""View HTML modul IoT: manajemen perangkat dan panel Kumbung."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from production.models import Kumbung
from tenancy.access import tenant_role

from .access import IOT_DEVICE_ROLES, IOT_MANAGER_ROLES, iot_roles_required
from .device_auth import generate_device_token
from .forms import DeviceForm, IoTThresholdForm, WateringScheduleForm
from .models import (
    IoTAlert,
    IoTDevice,
    IoTThreshold,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from .services import create_command

PAGE_SIZE = 25


def _base_context(request, *, page_title):
    role = tenant_role(request.user, request.tenant)
    return {
        "page_title": page_title,
        "module": "iot",
        "is_device_manager": (
            getattr(request.user, "is_superuser", False)
            or role in IOT_DEVICE_ROLES
        ),
    }


def _paginate(items, request, *, page_size=PAGE_SIZE):
    return Paginator(items, page_size).get_page(request.GET.get("page"))


# ---------- placeholder ----------


def iot_dashboard(request):
    return HttpResponse("", status=200)


def iot_command_list(request):
    return HttpResponse("", status=200)


# ---------- perangkat ----------


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_GET
def iot_device_list(request):
    tenant = request.tenant
    devices = (
        IoTDevice.objects.filter(tenant=tenant)
        .select_related("kumbung")
        .order_by("name", "id")
    )
    page_obj = _paginate(devices, request)
    return render(
        request,
        "iot/device_list.html",
        {
            **_base_context(request, page_title="Perangkat"),
            "devices": list(page_obj.object_list),
            "page_obj": page_obj,
        },
    )


def _device_detail_context(request, device, *, new_token=None):
    return {
        **_base_context(request, page_title=device.name),
        "device": device,
        "new_token": new_token,
    }


@iot_roles_required(*IOT_DEVICE_ROLES)
def iot_device_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = DeviceForm(request.POST, tenant=tenant)
        if form.is_valid():
            device, raw_token = form.save(user=request.user)
            return render(
                request,
                "iot/device_detail.html",
                _device_detail_context(request, device, new_token=raw_token),
            )
        messages.error(
            request,
            "Perangkat belum tersimpan. Periksa kembali data pada formulir.",
        )
    else:
        form = DeviceForm(tenant=tenant)
    return render(
        request,
        "iot/device_form.html",
        {
            **_base_context(request, page_title="Tambah Perangkat"),
            "form": form,
        },
    )


@iot_roles_required(*IOT_MANAGER_ROLES)
def iot_device_detail(request, pk):
    tenant = request.tenant
    device = get_object_or_404(IoTDevice, pk=pk, tenant=tenant)
    return render(
        request,
        "iot/device_detail.html",
        _device_detail_context(request, device),
    )


@iot_roles_required(*IOT_DEVICE_ROLES)
@require_POST
def iot_device_rotate_token(request, pk):
    tenant = request.tenant
    device = get_object_or_404(IoTDevice, pk=pk, tenant=tenant)
    raw_token, token_hash, token_last4 = generate_device_token()
    device.token_hash = token_hash
    device.token_last4 = token_last4
    device.save(update_fields=["token_hash", "token_last4", "updated_at"])
    messages.success(request, "Token perangkat berhasil diperbarui.")
    return render(
        request,
        "iot/device_detail.html",
        _device_detail_context(request, device, new_token=raw_token),
    )


@iot_roles_required(*IOT_DEVICE_ROLES)
@require_POST
def iot_device_toggle(request, pk):
    tenant = request.tenant
    device = get_object_or_404(IoTDevice, pk=pk, tenant=tenant)
    if not device.is_active and device.is_controller:
        conflict = IoTDevice.objects.filter(
            tenant=tenant,
            kumbung=device.kumbung,
            is_active=True,
            is_controller=True,
        )
        if conflict.exclude(pk=device.pk).exists():
            messages.error(
                request,
                "Maksimal satu perangkat pengendali aktif per Kumbung.",
            )
            return redirect("iot-device-detail", pk=device.pk)
    device.is_active = not device.is_active
    device.save(update_fields=["is_active", "updated_at"])
    if device.is_active:
        messages.success(request, "Perangkat berhasil diaktifkan.")
    else:
        messages.success(request, "Perangkat berhasil dinonaktifkan.")
    return redirect("iot-device-detail", pk=device.pk)


# ---------- kumbung ----------

CONTROL_ACTIONS = {
    "open": IrrigationCommand.Kind.OPEN,
    "close": IrrigationCommand.Kind.CLOSE,
    "stop": IrrigationCommand.Kind.STOP,
}

CONTROL_SUCCESS_MESSAGES = {
    IrrigationCommand.Kind.OPEN: "Perintah buka dikirim ke perangkat controller.",
    IrrigationCommand.Kind.CLOSE: "Perintah tutup dikirim ke perangkat controller.",
    IrrigationCommand.Kind.STOP: "Perintah hentikan dikirim ke perangkat controller.",
}


def _angka_teks(value) -> str:
    """Format Decimal menjadi teks desimal Indonesia (koma)."""
    return f"{value:.2f}".replace(".", ",")


def _threshold_summary(threshold) -> str:
    """Ringkasan ambang untuk daftar Kumbung; 'Belum diset' bila belum ada/nonaktif."""
    if threshold is None or not threshold.enabled:
        return "Belum diset"
    temp_min = (
        _angka_teks(threshold.temp_min)
        if threshold.temp_min is not None
        else "–"
    )
    temp_max = (
        _angka_teks(threshold.temp_max)
        if threshold.temp_max is not None
        else "–"
    )
    humidity_min = (
        _angka_teks(threshold.humidity_min)
        if threshold.humidity_min is not None
        else "–"
    )
    humidity_max = (
        _angka_teks(threshold.humidity_max)
        if threshold.humidity_max is not None
        else "–"
    )
    return (
        f"Suhu {temp_min}–{temp_max}°C · "
        f"Kelembapan {humidity_min}–{humidity_max}%"
    )


def _form_errors(request, form):
    """Umpankan seluruh error formulir sebagai pesan flash (pola PRG)."""
    for error_list in form.errors.values():
        for error in error_list:
            messages.error(request, str(error))


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_GET
def iot_kumbung_list(request):
    tenant = request.tenant
    kumbungs = Kumbung.objects.filter(tenant=tenant).order_by("name", "id")
    page_obj = _paginate(kumbungs, request)
    kumbung_page = list(page_obj.object_list)
    kumbung_ids = [kumbung.pk for kumbung in kumbung_page]
    thresholds = {
        threshold.kumbung_id: threshold
        for threshold in IoTThreshold.objects.filter(
            tenant=tenant, kumbung_id__in=kumbung_ids
        )
    }
    schedule_counts = dict(
        WateringSchedule.objects.filter(
            tenant=tenant, kumbung_id__in=kumbung_ids, enabled=True
        )
        .values("kumbung_id")
        .annotate(total=Count("id"))
        .values_list("kumbung_id", "total")
    )
    rows = []
    for kumbung in kumbung_page:
        threshold = thresholds.get(kumbung.pk)
        rows.append(
            {
                "kumbung": kumbung,
                "threshold_summary": _threshold_summary(threshold),
                "active_schedules": schedule_counts.get(kumbung.pk, 0),
            }
        )
    return render(
        request,
        "iot/kumbung_list.html",
        {
            **_base_context(request, page_title="Kumbung"),
            "rows": rows,
            "page_obj": page_obj,
        },
    )


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_GET
def iot_kumbung_detail(request, pk):
    tenant = request.tenant
    kumbung = get_object_or_404(Kumbung, pk=pk, tenant=tenant)
    threshold = IoTThreshold.objects.filter(
        tenant=tenant, kumbung=kumbung
    ).first()
    schedules = WateringSchedule.objects.filter(
        tenant=tenant, kumbung=kumbung
    ).order_by("start_time", "id")
    schedule_edit = None
    schedule_edit_form = None
    edit_id = request.GET.get("edit")
    if edit_id:
        try:
            edit_pk = int(edit_id)
        except ValueError:
            edit_pk = None
        if edit_pk is not None:
            schedule_edit = schedules.filter(pk=edit_pk).first()
            if schedule_edit is not None:
                schedule_edit_form = WateringScheduleForm(
                    tenant=tenant, kumbung=kumbung, instance=schedule_edit
                )
    executions = (
        IrrigationExecution.objects.filter(tenant=tenant, kumbung=kumbung)
        .select_related("schedule", "device")
        .order_by("-started_at", "-id")[:10]
    )
    controller = (
        IoTDevice.objects.filter(
            tenant=tenant,
            kumbung=kumbung,
            is_active=True,
            is_controller=True,
        )
        .order_by("id")
        .first()
    )
    open_alerts = IoTAlert.objects.filter(
        tenant=tenant, kumbung=kumbung, acknowledged_at__isnull=True
    ).count()
    return render(
        request,
        "iot/kumbung_detail.html",
        {
            **_base_context(request, page_title=kumbung.name),
            "kumbung": kumbung,
            "threshold": threshold,
            "threshold_summary": _threshold_summary(threshold),
            "threshold_form": IoTThresholdForm(
                tenant=tenant, kumbung=kumbung, instance=threshold
            ),
            "schedules": schedules,
            "schedule_form": WateringScheduleForm(
                tenant=tenant, kumbung=kumbung
            ),
            "schedule_edit": schedule_edit,
            "schedule_edit_form": schedule_edit_form,
            "executions": executions,
            "controller": controller,
            "open_alerts": open_alerts,
        },
    )


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_POST
def iot_kumbung_threshold(request, pk):
    tenant = request.tenant
    kumbung = get_object_or_404(Kumbung, pk=pk, tenant=tenant)
    form = IoTThresholdForm(request.POST, tenant=tenant, kumbung=kumbung)
    if form.is_valid():
        form.save(user=request.user)
        messages.success(request, "Ambang Kumbung berhasil disimpan.")
    else:
        _form_errors(request, form)
    return redirect("iot-kumbung-detail", pk=kumbung.pk)


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_POST
def iot_schedule_create(request, pk):
    tenant = request.tenant
    kumbung = get_object_or_404(Kumbung, pk=pk, tenant=tenant)
    form = WateringScheduleForm(request.POST, tenant=tenant, kumbung=kumbung)
    if form.is_valid():
        form.save(user=request.user)
        messages.success(request, "Jadwal penyiraman berhasil ditambahkan.")
    else:
        _form_errors(request, form)
    return redirect("iot-kumbung-detail", pk=kumbung.pk)


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_POST
def iot_schedule_update(request, pk, schedule_id):
    tenant = request.tenant
    kumbung = get_object_or_404(Kumbung, pk=pk, tenant=tenant)
    schedule = get_object_or_404(
        WateringSchedule, pk=schedule_id, tenant=tenant, kumbung=kumbung
    )
    form = WateringScheduleForm(
        request.POST, tenant=tenant, kumbung=kumbung, instance=schedule
    )
    if form.is_valid():
        form.save(user=request.user)
        messages.success(request, "Jadwal penyiraman berhasil diperbarui.")
    else:
        _form_errors(request, form)
    return redirect("iot-kumbung-detail", pk=kumbung.pk)


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_POST
def iot_control(request, pk):
    tenant = request.tenant
    kumbung = get_object_or_404(Kumbung, pk=pk, tenant=tenant)
    action = (request.POST.get("action") or "").strip()
    kind = CONTROL_ACTIONS.get(action)
    if kind is None:
        messages.error(request, "Jenis perintah tidak valid.")
        return redirect("iot-kumbung-detail", pk=kumbung.pk)
    duration_seconds = None
    if kind == IrrigationCommand.Kind.OPEN:
        raw_duration = (request.POST.get("duration") or "").strip()
        if raw_duration:
            try:
                duration_seconds = int(raw_duration)
            except ValueError:
                duration_seconds = None
    try:
        create_command(
            kumbung,
            kind,
            duration_seconds=duration_seconds,
            user=request.user,
        )
    except ValidationError as error:
        messages.error(request, str(error))
        return redirect("iot-kumbung-detail", pk=kumbung.pk)
    messages.success(request, CONTROL_SUCCESS_MESSAGES[kind])
    return redirect("iot-kumbung-detail", pk=kumbung.pk)
