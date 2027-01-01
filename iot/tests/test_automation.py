from datetime import UTC, datetime, time, timedelta

import pytest
from django.utils import timezone

from iot.device_auth import generate_device_token
from iot.models import (
    IoTAlert,
    IoTDevice,
    IoTReading,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from iot.services import report_executions

pytestmark = pytest.mark.django_db

# 2026-12-31 12:00 waktu Asia/Jakarta (Kamis).
FIXED_NOW = datetime(2026, 12, 31, 5, 0, tzinfo=UTC)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: FIXED_NOW)
    return FIXED_NOW


def _make_device(
    tenant,
    kumbung,
    *,
    code="IOT-AUTO-1",
    name="Perangkat Uji",
    is_controller=False,
    is_active=True,
    last_seen_at=None,
):
    raw, token_hash, last4 = generate_device_token()
    return IoTDevice.objects.create(
        tenant=tenant,
        name=name,
        code=code,
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=is_controller,
        is_active=is_active,
        last_seen_at=last_seen_at,
    )


def _make_schedule(
    tenant,
    kumbung,
    *,
    name="Siram Pagi",
    start_time=time(6, 0),
    daily=True,
    weekdays="",
    enabled=True,
):
    return WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name=name,
        start_time=start_time,
        duration_seconds=60,
        daily=daily,
        weekdays=weekdays,
        enabled=enabled,
    )


def test_watchdog_command_pending_timeout(tenant, kumbung, fixed_now):
    from iot.tasks import run_watchdog

    _make_device(
        tenant,
        kumbung,
        is_controller=True,
        last_seen_at=FIXED_NOW - timedelta(minutes=1),
    )
    command = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        duration_seconds=60,
        status=IrrigationCommand.Status.PENDING,
        created_at=FIXED_NOW - timedelta(minutes=6),
    )

    result = run_watchdog()

    assert result == {"commands_failed": 1, "alerts_created": 1}
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.FAILED
    assert command.completed_at == FIXED_NOW
    assert command.result_note
    alert = IoTAlert.objects.get(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.COMMAND_FAILED,
    )
    assert str(command.id) in alert.message
    assert command.kind in alert.message


def test_watchdog_dispatched_open_timeout(tenant, kumbung, fixed_now):
    from iot.tasks import run_watchdog

    _make_device(
        tenant,
        kumbung,
        is_controller=True,
        last_seen_at=FIXED_NOW - timedelta(minutes=1),
    )
    timed_out = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        duration_seconds=60,
        status=IrrigationCommand.Status.DISPATCHED,
        created_at=FIXED_NOW - timedelta(minutes=10),
        dispatched_at=FIXED_NOW - timedelta(minutes=6, seconds=1),
    )
    still_running = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        duration_seconds=60,
        status=IrrigationCommand.Status.DISPATCHED,
        created_at=FIXED_NOW - timedelta(minutes=5),
        dispatched_at=FIXED_NOW - timedelta(minutes=3),
    )

    result = run_watchdog()

    assert result == {"commands_failed": 1, "alerts_created": 1}
    timed_out.refresh_from_db()
    still_running.refresh_from_db()
    assert timed_out.status == IrrigationCommand.Status.FAILED
    assert timed_out.completed_at == FIXED_NOW
    assert timed_out.result_note
    assert still_running.status == IrrigationCommand.Status.DISPATCHED
    alert = IoTAlert.objects.get(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.COMMAND_FAILED,
    )
    assert str(timed_out.id) in alert.message


def test_watchdog_schedule_missed(tenant, kumbung, fixed_now):
    from iot.tasks import run_watchdog

    device = _make_device(
        tenant,
        kumbung,
        is_controller=True,
        last_seen_at=FIXED_NOW - timedelta(minutes=1),
    )
    # 2026-12-31 adalah Kamis (weekday 3). Slot 06:00 sudah lewat 2 jam;
    # slot 11:00 masih dalam grace 2 jam.
    missed = _make_schedule(
        tenant,
        kumbung,
        name="Siram Pagi",
        start_time=time(6, 0),
        daily=False,
        weekdays="3",
    )
    _make_schedule(
        tenant,
        kumbung,
        name="Siram Siang",
        start_time=time(11, 0),
        daily=False,
        weekdays="3",
    )

    result = run_watchdog()

    assert result == {"commands_failed": 0, "alerts_created": 1}
    alert = IoTAlert.objects.get(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.SCHEDULE_MISSED,
    )
    assert "Siram Pagi" in alert.message
    assert "2026-12-31" in alert.message
    assert "06:00" in alert.message
    assert "Siram Siang" not in alert.message

    # Laporan telat (06:00 WIB = 2026-12-30T23:00Z) otomatis resolve alert.
    report_executions(
        device,
        [
            {
                "device_log_id": "exec-late-1",
                "schedule_id": missed.id,
                "started_at": datetime(2026, 12, 30, 23, 0, tzinfo=UTC),
                "ended_at": datetime(2026, 12, 30, 23, 1, tzinfo=UTC),
                "status": IrrigationExecution.Status.COMPLETED,
            }
        ],
    )
    alert.refresh_from_db()
    assert alert.acknowledged_at == FIXED_NOW


def test_watchdog_skips_inactive_kumbung(tenant, fixed_now):
    from iot.tasks import run_watchdog
    from production.models import Kumbung

    inactive = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Mati", is_active=False
    )
    _make_device(
        tenant,
        inactive,
        code="IOT-OFF-1",
        last_seen_at=FIXED_NOW - timedelta(hours=2),
    )
    _make_schedule(tenant, inactive, name="Jadwal Mati", start_time=time(6, 0))
    pending = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=inactive,
        kind=IrrigationCommand.Kind.CLOSE,
        status=IrrigationCommand.Status.PENDING,
        created_at=FIXED_NOW - timedelta(minutes=10),
    )
    dispatched = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=inactive,
        kind=IrrigationCommand.Kind.OPEN,
        duration_seconds=60,
        status=IrrigationCommand.Status.DISPATCHED,
        created_at=FIXED_NOW - timedelta(minutes=10),
        dispatched_at=FIXED_NOW - timedelta(minutes=9),
    )

    result = run_watchdog()

    assert result == {"commands_failed": 0, "alerts_created": 0}
    pending.refresh_from_db()
    dispatched.refresh_from_db()
    assert pending.status == IrrigationCommand.Status.PENDING
    assert dispatched.status == IrrigationCommand.Status.DISPATCHED
    assert not IoTAlert.objects.filter(tenant=tenant, kumbung=inactive).exists()


def test_watchdog_controller_missing(tenant, kumbung, fixed_now):
    from iot.tasks import run_watchdog
    from production.models import Kumbung

    _make_device(
        tenant,
        kumbung,
        is_controller=False,
        is_active=True,
        last_seen_at=FIXED_NOW - timedelta(minutes=1),
    )
    _make_schedule(
        tenant,
        kumbung,
        name="Jadwal Butuh Controller",
        start_time=time(23, 0),
        daily=False,
        weekdays="3",
    )
    inactive_controller = _make_device(
        tenant,
        kumbung,
        code="IOT-CTRL-OFF",
        is_controller=True,
        is_active=False,
        last_seen_at=FIXED_NOW - timedelta(minutes=1),
    )
    assert not inactive_controller.is_active

    no_schedule_kumbung = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Tanpa Jadwal"
    )
    _make_schedule(
        tenant,
        no_schedule_kumbung,
        name="Jadwal Nonaktif",
        start_time=time(23, 0),
        daily=False,
        weekdays="3",
        enabled=False,
    )

    result = run_watchdog()

    assert result == {"commands_failed": 0, "alerts_created": 1}
    alert = IoTAlert.objects.get(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.CONTROLLER_MISSING,
    )
    assert kumbung.name in alert.message
    assert "controller" in alert.message.lower() or "pengendali" in alert.message.lower()
    assert not IoTAlert.objects.filter(
        tenant=tenant,
        kumbung=no_schedule_kumbung,
        kind=IoTAlert.Kind.CONTROLLER_MISSING,
    ).exists()


def test_watchdog_device_offline(tenant, kumbung, fixed_now):
    from iot.tasks import run_watchdog
    from production.models import Kumbung

    stale = _make_device(
        tenant,
        kumbung,
        name="Sensor Lama",
        is_controller=False,
        last_seen_at=FIXED_NOW - timedelta(minutes=16),
    )

    never_seen_kumbung = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Belum Terlihat"
    )
    _make_device(
        tenant,
        never_seen_kumbung,
        code="IOT-NEVER",
        name="Sensor Baru",
        last_seen_at=None,
    )

    fresh_kumbung = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Segar"
    )
    _make_device(
        tenant,
        fresh_kumbung,
        code="IOT-FRESH",
        name="Sensor Segar",
        last_seen_at=FIXED_NOW - timedelta(minutes=5),
    )

    result = run_watchdog()

    assert result == {"commands_failed": 0, "alerts_created": 1}
    alert = IoTAlert.objects.get(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.DEVICE_OFFLINE,
    )
    assert alert.device_id == stale.id
    assert "Sensor Lama" in alert.message
    assert kumbung.name in alert.message
    assert not IoTAlert.objects.filter(
        tenant=tenant, kumbung=never_seen_kumbung
    ).exists()
    assert not IoTAlert.objects.filter(
        tenant=tenant, kumbung=fresh_kumbung
    ).exists()


def test_watchdog_idempotent_dedup(tenant, kumbung, fixed_now):
    from iot.tasks import run_watchdog

    _make_device(
        tenant,
        kumbung,
        is_controller=False,
        last_seen_at=FIXED_NOW - timedelta(minutes=20),
    )
    _make_schedule(
        tenant,
        kumbung,
        name="Siram Pagi",
        start_time=time(6, 0),
        daily=False,
        weekdays="3",
    )
    command = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        duration_seconds=60,
        status=IrrigationCommand.Status.PENDING,
        created_at=FIXED_NOW - timedelta(minutes=6),
    )

    first = run_watchdog()
    alert_count = IoTAlert.objects.filter(tenant=tenant).count()
    second = run_watchdog()

    assert first == {"commands_failed": 1, "alerts_created": 4}
    assert alert_count == 4
    assert second == {"commands_failed": 0, "alerts_created": 0}
    assert IoTAlert.objects.filter(tenant=tenant).count() == alert_count
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.FAILED


def test_cleanup_readings_retention(tenant, kumbung, fixed_now):
    from iot.tasks import cleanup_readings

    device = _make_device(tenant, kumbung)
    old = IoTReading.objects.create(
        tenant=tenant,
        device=device,
        kumbung=kumbung,
        device_log_id="old-1",
        occurred_at=FIXED_NOW - timedelta(days=91),
        temperature_c="25.00",
    )
    boundary = IoTReading.objects.create(
        tenant=tenant,
        device=device,
        kumbung=kumbung,
        device_log_id="boundary-1",
        occurred_at=FIXED_NOW - timedelta(days=90),
        temperature_c="25.00",
    )
    young = IoTReading.objects.create(
        tenant=tenant,
        device=device,
        kumbung=kumbung,
        device_log_id="young-1",
        occurred_at=FIXED_NOW - timedelta(days=10),
        temperature_c="25.00",
    )
    IoTReading.objects.filter(pk=old.pk).update(
        received_at=FIXED_NOW - timedelta(days=91)
    )
    IoTReading.objects.filter(pk=boundary.pk).update(
        received_at=FIXED_NOW - timedelta(days=90)
    )
    IoTReading.objects.filter(pk=young.pk).update(
        received_at=FIXED_NOW - timedelta(days=10)
    )

    deleted = cleanup_readings()

    assert deleted == 1
    assert not IoTReading.objects.filter(pk=old.pk).exists()
    assert IoTReading.objects.filter(pk=boundary.pk).exists()
    assert IoTReading.objects.filter(pk=young.pk).exists()
