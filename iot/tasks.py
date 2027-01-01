"""Task Celery beat modul IoT: watchdog pengawasan dan retensi pembacaan."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from iot.alerts import create_alert
from iot.models import (
    IoTAlert,
    IoTDevice,
    IoTReading,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from production.models import Kumbung

LOCAL_TZ = ZoneInfo("Asia/Jakarta")

PENDING_COMMAND_TIMEOUT = timedelta(minutes=5)
DISPATCHED_COMMAND_GRACE = timedelta(minutes=5)
SCHEDULE_MISSED_GRACE = timedelta(hours=2)
DEVICE_OFFLINE_AFTER = timedelta(minutes=15)
DEFAULT_READING_RETENTION_DAYS = 90


def _parse_weekdays(raw) -> set[int]:
    days: set[int] = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            value = int(part)
            if 0 <= value <= 6:
                days.add(value)
    return days


def _fail_command(command, now, *, result_note: str, alert_message: str):
    """Tandai perintah gagal secara atomik lalu buat alert command_failed."""
    with transaction.atomic():
        updated = IrrigationCommand.objects.filter(
            pk=command.pk,
            tenant_id=command.tenant_id,
            status=command.status,
        ).update(
            status=IrrigationCommand.Status.FAILED,
            completed_at=now,
            result_note=result_note[:200],
        )
        if not updated:
            return 0, 0
        alert = create_alert(
            command.kumbung,
            IoTAlert.Kind.COMMAND_FAILED,
            message=alert_message[:200],
        )
        return 1, 1 if alert is not None else 0


def _watchdog_commands(now) -> tuple[int, int]:
    commands_failed = 0
    alerts_created = 0

    pending_cutoff = now - PENDING_COMMAND_TIMEOUT
    pending_commands = (
        IrrigationCommand.objects.select_related("kumbung")
        .filter(
            status=IrrigationCommand.Status.PENDING,
            created_at__lt=pending_cutoff,
            kumbung__is_active=True,
        )
        .order_by("id")
    )
    for command in pending_commands:
        note = (
            f"Perintah #{command.id} ({command.kind}) gagal: "
            "tidak diklaim perangkat dalam 5 menit."
        )
        message = (
            f"Perintah {command.kind} #{command.id} gagal: "
            "tidak diklaim perangkat dalam 5 menit."
        )
        failed, alerted = _fail_command(
            command, now, result_note=note, alert_message=message
        )
        commands_failed += failed
        alerts_created += alerted

    dispatched_commands = (
        IrrigationCommand.objects.select_related("kumbung")
        .filter(
            status=IrrigationCommand.Status.DISPATCHED,
            dispatched_at__isnull=False,
            kumbung__is_active=True,
        )
        .order_by("id")
    )
    for command in dispatched_commands:
        if command.kind == IrrigationCommand.Kind.OPEN:
            duration = timedelta(seconds=command.duration_seconds or 0)
            deadline = (
                command.dispatched_at + duration + DISPATCHED_COMMAND_GRACE
            )
            note = (
                f"Perintah #{command.id} (open) gagal: perangkat tidak "
                "menyelesaikan dalam durasi + 5 menit."
            )
        else:
            deadline = command.dispatched_at + DISPATCHED_COMMAND_GRACE
            note = (
                f"Perintah #{command.id} ({command.kind}) gagal: "
                "perangkat tidak menyelesaikan dalam 5 menit."
            )
        if deadline >= now:
            continue
        message = (
            f"Perintah {command.kind} #{command.id} gagal dijalankan (timeout)."
        )
        failed, alerted = _fail_command(
            command, now, result_note=note, alert_message=message
        )
        commands_failed += failed
        alerts_created += alerted

    return commands_failed, alerts_created


def _watchdog_kumbung(kumbung, now, local_today, local_yesterday) -> int:
    alerts_created = 0
    tenant_id = kumbung.tenant_id

    schedules = list(
        WateringSchedule.objects.filter(
            tenant_id=tenant_id,
            kumbung=kumbung,
            enabled=True,
        ).order_by("id")
    )

    for schedule in schedules:
        weekdays = _parse_weekdays(schedule.weekdays)
        for slot_date in (local_yesterday, local_today):
            if not schedule.daily and slot_date.weekday() not in weekdays:
                continue
            slot_datetime = datetime.combine(
                slot_date, schedule.start_time, tzinfo=LOCAL_TZ
            )
            if now < slot_datetime + SCHEDULE_MISSED_GRACE:
                continue
            day_start = datetime.combine(slot_date, time.min, tzinfo=LOCAL_TZ)
            day_end = day_start + timedelta(days=1)
            has_execution = IrrigationExecution.objects.filter(
                tenant_id=tenant_id,
                kumbung=kumbung,
                schedule=schedule,
                started_at__gte=day_start,
                started_at__lt=day_end,
            ).exists()
            if has_execution:
                continue
            message = (
                f"Jadwal penyiraman {schedule.name} tanggal "
                f"{slot_date.isoformat()} pukul "
                f"{schedule.start_time.strftime('%H:%M')} tidak dilaporkan."
            )
            alert = create_alert(
                kumbung,
                IoTAlert.Kind.SCHEDULE_MISSED,
                message=message[:200],
            )
            if alert is not None:
                alerts_created += 1

    if schedules:
        has_controller = IoTDevice.objects.filter(
            tenant_id=tenant_id,
            kumbung=kumbung,
            is_active=True,
            is_controller=True,
        ).exists()
        if not has_controller:
            alert = create_alert(
                kumbung,
                IoTAlert.Kind.CONTROLLER_MISSING,
                message=(
                    f"Jadwal penyiraman aktif di {kumbung.name} tidak "
                    "memiliki perangkat pengendali aktif."
                )[:200],
            )
            if alert is not None:
                alerts_created += 1

    offline_before = now - DEVICE_OFFLINE_AFTER
    offline_devices = IoTDevice.objects.filter(
        tenant_id=tenant_id,
        kumbung=kumbung,
        is_active=True,
        last_seen_at__isnull=False,
        last_seen_at__lt=offline_before,
    ).order_by("id")
    for device in offline_devices:
        alert = create_alert(
            kumbung,
            IoTAlert.Kind.DEVICE_OFFLINE,
            device=device,
            message=(
                f"Perangkat {device.name} di Kumbung {kumbung.name} tidak "
                "mengirim sinyal lebih dari 15 menit."
            )[:200],
        )
        if alert is not None:
            alerts_created += 1

    return alerts_created


@shared_task(name="iot.tasks.run_watchdog")
def run_watchdog() -> dict:
    """Jalankan pengawasan perintah override, slot jadwal, controller, perangkat."""
    now = timezone.now()
    local_now = timezone.localtime(now, LOCAL_TZ)
    local_today = local_now.date()
    local_yesterday = local_today - timedelta(days=1)

    commands_failed, alerts_created = _watchdog_commands(now)

    active_kumbungs = (
        Kumbung.objects.filter(is_active=True)
        .select_related("tenant")
        .order_by("id")
    )
    for kumbung in active_kumbungs:
        alerts_created += _watchdog_kumbung(
            kumbung, now, local_today, local_yesterday
        )

    return {
        "commands_failed": commands_failed,
        "alerts_created": alerts_created,
    }


@shared_task(name="iot.tasks.cleanup_readings")
def cleanup_readings() -> int:
    """Hapus pembacaan IoT yang lebih tua dari batas retensi."""
    retention_days = getattr(
        settings,
        "IOT_READING_RETENTION_DAYS",
        DEFAULT_READING_RETENTION_DAYS,
    )
    cutoff = timezone.now() - timedelta(days=retention_days)
    deleted, _ = IoTReading.objects.filter(received_at__lt=cutoff).delete()
    return deleted
