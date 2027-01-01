"""View HTML modul IoT: manajemen perangkat dan panel Kumbung."""

from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_POST

from production.models import Kumbung
from tenancy.access import tenant_role

from .access import IOT_DEVICE_ROLES, IOT_MANAGER_ROLES, iot_roles_required
from .alerts import acknowledge_alert, open_alerts_queryset
from .device_auth import generate_device_token
from .forms import DeviceForm, IoTThresholdForm, WateringScheduleForm
from .models import (
    ACTIVE_CONTROLLER_MESSAGE,
    IoTAlert,
    IoTDevice,
    IoTReading,
    IoTThreshold,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from .services import create_command


def _validation_message(error: ValidationError) -> str:
    """Ambil satu pesan manusiawi dari ValidationError tanpa repr list Python."""
    messages_list = getattr(error, "messages", None)
    if messages_list:
        return " ".join(str(part) for part in messages_list)
    return str(error)


def _attach_validation_error(form, error: ValidationError) -> None:
    """Salin ValidationError (mis. hasil race database) ke error form."""
    message_dict = getattr(error, "message_dict", None)
    if message_dict:
        for field, field_messages in message_dict.items():
            target = None if field == NON_FIELD_ERRORS else field
            for text in field_messages:
                form.add_error(target, text)
    else:
        form.add_error(None, _validation_message(error))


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


@iot_roles_required(*IOT_MANAGER_ROLES)
def iot_dashboard(request):
    tenant = request.tenant
    if request.method == "POST":
        kumbung_id = request.POST.get("kumbung")
        kumbung = get_object_or_404(Kumbung, pk=kumbung_id, tenant=tenant)
        action = (request.POST.get("action") or "").strip()
        kind = CONTROL_ACTIONS.get(action)
        if kind is None:
            messages.error(request, "Jenis perintah tidak valid.")
            return redirect("iot-dashboard")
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
            messages.error(request, _validation_message(error))
            return redirect("iot-dashboard")
        messages.success(request, CONTROL_SUCCESS_MESSAGES[kind])
        return redirect("iot-dashboard")

    kumbungs = Kumbung.objects.filter(tenant=tenant).order_by("name", "id")
    kumbung_data = []
    offline_threshold = timezone.now() - timedelta(minutes=15)

    for kumbung in kumbungs:
        last_reading = (
            IoTReading.objects.filter(tenant=tenant, kumbung=kumbung)
            .order_by("-occurred_at")
            .first()
        )
        controller = (
            IoTDevice.objects.filter(
                tenant=tenant,
                kumbung=kumbung,
                is_active=True,
                is_controller=True,
            )
            .first()
        )
        if controller is None:
            device_status = "Tidak ada controller"
        elif controller.last_seen_at and controller.last_seen_at >= offline_threshold:
            device_status = "Online"
        else:
            device_status = "Offline"

        open_alerts_count = IoTAlert.objects.filter(
            tenant=tenant, kumbung=kumbung, acknowledged_at__isnull=True
        ).count()
        schedules = WateringSchedule.objects.filter(
            tenant=tenant, kumbung=kumbung, enabled=True
        )
        last_execution = (
            IrrigationExecution.objects.filter(tenant=tenant, kumbung=kumbung)
            .order_by("-started_at")
            .first()
        )
        threshold = IoTThreshold.objects.filter(
            tenant=tenant, kumbung=kumbung
        ).first()

        threshold_status = "OK"
        if not threshold or not threshold.enabled:
            threshold_status = "Wait"
        elif last_reading:
            temp = last_reading.temperature_c
            humidity = last_reading.humidity_pct
            if threshold.temp_max is not None and temp is not None and temp > threshold.temp_max:
                threshold_status = "High"
            elif threshold.temp_min is not None and temp is not None and temp < threshold.temp_min:
                threshold_status = "Low"
            elif (
                threshold.humidity_max is not None
                and humidity is not None
                and humidity > threshold.humidity_max
            ):
                threshold_status = "High"
            elif (
                threshold.humidity_min is not None
                and humidity is not None
                and humidity < threshold.humidity_min
            ):
                threshold_status = "Low"

        kumbung_data.append(
            {
                "kumbung": kumbung,
                "last_reading": last_reading,
                "device_status": device_status,
                "threshold_status": threshold_status,
                "open_alerts_count": open_alerts_count,
                "schedules": schedules,
                "last_execution": last_execution,
                "controller": controller,
            }
        )

    alerts = open_alerts_queryset(tenant)
    return render(
        request,
        "iot/dashboard.html",
        {
            **_base_context(request, page_title="Dashboard IoT"),
            "kumbungs": kumbung_data,
            "alerts": alerts,
        },
    )


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_GET
def iot_command_list(request):
    tenant = request.tenant
    commands = (
        IrrigationCommand.objects.filter(tenant=tenant)
        .select_related("kumbung", "created_by")
        .order_by("-created_at", "-id")
    )

    raw_kumbung = (request.GET.get("kumbung") or "").strip()
    selected_kumbung = ""
    if raw_kumbung:
        try:
            kumbung_pk = int(raw_kumbung)
        except (TypeError, ValueError):
            kumbung_pk = None
        if kumbung_pk is not None and kumbung_pk > 0:
            commands = commands.filter(kumbung_id=kumbung_pk)
            selected_kumbung = str(kumbung_pk)

    status = (request.GET.get("status") or "").strip()
    valid_statuses = {value for value, _label in IrrigationCommand.Status.choices}
    if status in valid_statuses:
        commands = commands.filter(status=status)
    else:
        status = ""

    raw_date = (request.GET.get("tanggal") or "").strip()
    selected_date = ""
    if raw_date:
        try:
            parsed_date = parse_date(raw_date)
        except (ValueError, TypeError):
            parsed_date = None
        if parsed_date is not None:
            commands = commands.filter(created_at__date=parsed_date)
            selected_date = parsed_date.isoformat()

    page_obj = _paginate(commands, request)
    kumbungs = Kumbung.objects.filter(tenant=tenant).order_by("name")
    return render(
        request,
        "iot/command_list.html",
        {
            **_base_context(request, page_title="Riwayat Perintah"),
            "commands": list(page_obj.object_list),
            "page_obj": page_obj,
            "kumbungs": kumbungs,
            "selected_kumbung": selected_kumbung,
            "selected_status": status,
            "selected_date": selected_date,
            "status_choices": IrrigationCommand.Status.choices,
        },
    )


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_POST
def iot_alert_ack(request, pk):
    tenant = request.tenant
    alert = get_object_or_404(IoTAlert, pk=pk, tenant=tenant)
    acknowledge_alert(alert, user=request.user)
    messages.success(request, "Alert berhasil diakui.")
    return redirect(request.META.get("HTTP_REFERER", "iot-dashboard"))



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
            try:
                device, raw_token = form.save(user=request.user)
            except ValidationError as error:
                # Race constraint controller: jangan sampai 500, tampilkan di form.
                _attach_validation_error(form, error)
            else:
                return render(
                    request,
                    "iot/device_detail.html",
                    _device_detail_context(request, device, new_token=raw_token),
                )
        if form.errors:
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
            messages.error(request, ACTIVE_CONTROLLER_MESSAGE)
            return redirect("iot-device-detail", pk=device.pk)
    device.is_active = not device.is_active
    try:
        with transaction.atomic():
            device.save(update_fields=["is_active", "updated_at"])
    except IntegrityError:
        # Backstop race: controller aktif lain baru saja dibuat bersamaan.
        messages.error(request, ACTIVE_CONTROLLER_MESSAGE)
        return redirect("iot-device-detail", pk=device.pk)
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
        messages.success(request, f"Ambang Kumbung {kumbung.name} berhasil disimpan.")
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
        messages.success(
            request,
            f"Jadwal penyiraman berhasil diperbarui. "
            f"Kumbung {kumbung.name}, mulai pukul {schedule.start_time:%H:%M}.",
        )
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
        messages.error(request, _validation_message(error))
        return redirect("iot-kumbung-detail", pk=kumbung.pk)
    messages.success(request, CONTROL_SUCCESS_MESSAGES[kind])
    return redirect("iot-kumbung-detail", pk=kumbung.pk)
