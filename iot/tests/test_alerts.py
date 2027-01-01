from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from iot.alerts import (
    HYSTERESIS_BAND,
    RE_ALERT_INTERVAL,
    acknowledge_alert,
    create_alert,
    evaluate_reading,
    format_threshold_message,
    open_alerts_queryset,
    resolve_alert_late_report,
)
from iot.models import IoTAlert, IoTReading, IoTThreshold, WateringSchedule
from production.models import Kumbung

pytestmark = pytest.mark.django_db


def _make_threshold(tenant, kumbung, **overrides):
    defaults = {
        "tenant": tenant,
        "kumbung": kumbung,
        "temp_min": Decimal("18.00"),
        "temp_max": Decimal("28.00"),
        "humidity_min": Decimal("70.00"),
        "humidity_max": Decimal("90.00"),
    }
    defaults.update(overrides)
    return IoTThreshold.objects.create(**defaults)


def _make_reading(tenant, kumbung, device, *, temperature_c=None, humidity_pct=None):
    return IoTReading.objects.create(
        tenant=tenant,
        device=device,
        kumbung=kumbung,
        device_log_id=uuid4().hex,
        occurred_at=timezone.now(),
        temperature_c=(
            Decimal(temperature_c) if temperature_c is not None else None
        ),
        humidity_pct=(
            Decimal(humidity_pct) if humidity_pct is not None else None
        ),
    )


def test_constants():
    assert RE_ALERT_INTERVAL == timedelta(minutes=60)
    assert HYSTERESIS_BAND == {
        "temperature_c": Decimal("0.5"),
        "humidity_pct": Decimal("2"),
    }


def test_high_temp_fires(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)
    reading = _make_reading(tenant, kumbung, device, temperature_c="31.20")

    assert evaluate_reading(kumbung, reading) == ["temp_high"]

    message = format_threshold_message(
        kumbung,
        "temp_high",
        Decimal("31.20"),
        Decimal("28.00"),
    )
    assert message == "Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C"
    alert = create_alert(
        kumbung,
        "temp_high",
        device=device,
        message=message,
        value=Decimal("31.20"),
        threshold=Decimal("28.00"),
    )
    assert alert is not None
    assert alert.tenant_id == tenant.id
    assert alert.kumbung_id == kumbung.id
    assert alert.device_id == device.id
    assert "31.20" in alert.message
    assert "28.00" in alert.message


def test_low_humidity_fires(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)
    reading = _make_reading(tenant, kumbung, device, humidity_pct="60.00")

    assert evaluate_reading(kumbung, reading) == ["humidity_low"]


def test_low_temp_and_high_humidity_fire(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)
    reading = _make_reading(
        tenant,
        kumbung,
        device,
        temperature_c="15.00",
        humidity_pct="95.00",
    )

    assert evaluate_reading(kumbung, reading) == ["temp_low", "humidity_high"]


def test_in_range_no_alert(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)
    reading = _make_reading(
        tenant,
        kumbung,
        device,
        temperature_c="24.00",
        humidity_pct="80.00",
    )

    assert evaluate_reading(kumbung, reading) == []


def test_disabled_threshold_never_fires(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung, temp_max=None)
    reading = _make_reading(tenant, kumbung, device, temperature_c="45.00")
    assert evaluate_reading(kumbung, reading) == []

    IoTThreshold.objects.filter(tenant=tenant, kumbung=kumbung).update(enabled=False)
    reading = _make_reading(
        tenant,
        kumbung,
        device,
        temperature_c="45.00",
        humidity_pct="10.00",
    )
    assert evaluate_reading(kumbung, reading) == []


def test_dedup_unacked(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)
    reading = _make_reading(tenant, kumbung, device, temperature_c="31.20")
    assert evaluate_reading(kumbung, reading) == ["temp_high"]
    first = create_alert(
        kumbung,
        "temp_high",
        device=device,
        message="Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C",
        value=Decimal("31.20"),
        threshold=Decimal("28.00"),
    )
    assert first is not None

    second_reading = _make_reading(tenant, kumbung, device, temperature_c="32.00")
    assert evaluate_reading(kumbung, second_reading) == []
    second = create_alert(
        kumbung,
        "temp_high",
        device=device,
        message="Suhu Kumbung A 32.00°C melebihi batas maksimum 28.00°C",
        value=Decimal("32.00"),
        threshold=Decimal("28.00"),
    )
    assert second is None
    assert IoTAlert.objects.filter(tenant=tenant, kumbung=kumbung).count() == 1


def test_realert_interval(tenant, kumbung, device_creds, owner):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)
    _make_reading(tenant, kumbung, device, temperature_c="31.20")
    needle = "Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C"
    first = create_alert(
        kumbung,
        "temp_high",
        device=device,
        message=needle,
        value=Decimal("31.20"),
        threshold=Decimal("28.00"),
    )
    acknowledge_alert(first, user=owner)

    within = _make_reading(tenant, kumbung, device, temperature_c="31.50")
    assert evaluate_reading(kumbung, within) == []
    assert (
        create_alert(
            kumbung,
            "temp_high",
            device=device,
            message=needle,
            value=Decimal("31.50"),
            threshold=Decimal("28.00"),
        )
        is None
    )

    IoTAlert.objects.filter(pk=first.pk).update(
        acknowledged_at=timezone.now() - timedelta(minutes=61)
    )
    after = _make_reading(tenant, kumbung, device, temperature_c="31.50")
    assert evaluate_reading(kumbung, after) == ["temp_high"]
    second = create_alert(
        kumbung,
        "temp_high",
        device=device,
        message=needle,
        value=Decimal("31.50"),
        threshold=Decimal("28.00"),
    )
    assert second is not None
    assert second.pk != first.pk


def test_hysteresis_no_flapping(tenant, kumbung, device_creds, owner):
    device, _ = device_creds
    _make_threshold(tenant, kumbung, temp_min=None)
    first = _make_reading(tenant, kumbung, device, temperature_c="31.20")
    assert evaluate_reading(kumbung, first) == ["temp_high"]
    alert = create_alert(
        kumbung,
        "temp_high",
        device=device,
        message="Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C",
        value=Decimal("31.20"),
        threshold=Decimal("28.00"),
    )
    assert alert is not None

    previous = first
    # Open alert: nothing re-fires while oscillating around the threshold.
    for value in ("27.80", "28.20", "27.90"):
        reading = _make_reading(tenant, kumbung, device, temperature_c=value)
        assert evaluate_reading(kumbung, reading, previous) == []
        previous = reading

    acknowledge_alert(alert, user=owner)

    # Still within band and within re-alert interval: oscillating does not fire.
    for value in ("28.20", "27.80", "28.20"):
        reading = _make_reading(tenant, kumbung, device, temperature_c=value)
        assert evaluate_reading(kumbung, reading, previous) == []
        previous = reading

    # Returning inside the hysteresis band re-arms the alert.
    rearm = _make_reading(tenant, kumbung, device, temperature_c="27.50")
    assert evaluate_reading(kumbung, rearm, previous) == []
    previous = rearm

    breach = _make_reading(tenant, kumbung, device, temperature_c="28.20")
    assert evaluate_reading(kumbung, breach, previous) == ["temp_high"]


def test_acknowledge_sets_fields(tenant, kumbung, device_creds, owner):
    device, _ = device_creds
    alert = create_alert(
        kumbung,
        IoTAlert.Kind.TEMP_HIGH,
        device=device,
        message="Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C",
    )

    result = acknowledge_alert(alert, user=owner)

    assert result.pk == alert.pk
    alert.refresh_from_db()
    assert alert.acknowledged_at is not None
    assert alert.acknowledged_by_id == owner.id
    assert list(open_alerts_queryset(tenant)) == []


def test_open_alerts_queryset_scoped(tenant, other_tenant, kumbung, device_creds):
    device, _ = device_creds
    first = create_alert(
        kumbung,
        IoTAlert.Kind.TEMP_HIGH,
        device=device,
        message="Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C",
    )
    second = create_alert(
        kumbung,
        IoTAlert.Kind.HUMIDITY_LOW,
        device=device,
        message="Kelembapan Kumbung A 60.00% di bawah batas minimum 70.00%",
    )
    acked = create_alert(
        kumbung,
        IoTAlert.Kind.TEMP_LOW,
        device=device,
        message="Suhu Kumbung A 15.00°C di bawah batas minimum 18.00°C",
    )
    acknowledge_alert(acked, user=None)
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")
    foreign = IoTAlert.objects.create(
        tenant=other,
        kumbung=other_kumbung,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu Kumbung Lain 35.00°C melebihi batas maksimum 28.00°C",
    )

    result = list(open_alerts_queryset(tenant))

    assert [alert.pk for alert in result] == [second.pk, first.pk]
    assert foreign not in result
    assert acked not in result


def test_resolve_late_report(tenant, kumbung):
    schedule = WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Pagi",
        start_time=time(6, 0),
        duration_seconds=300,
    )
    target = create_alert(
        kumbung,
        IoTAlert.Kind.SCHEDULE_MISSED,
        message="Jadwal Pagi tanggal 2026-12-31 pukul 06:00 terlewat.",
    )
    other_date = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.SCHEDULE_MISSED,
        message="Jadwal Pagi tanggal 2026-12-30 pukul 06:00 terlewat.",
    )
    # 2026-12-30 23:30 UTC is 2026-12-31 06:30 Asia/Jakarta.
    started_at = datetime(2026, 12, 30, 23, 30, tzinfo=UTC)

    resolved = resolve_alert_late_report(kumbung, schedule, started_at)

    assert resolved is not None
    assert resolved.pk == target.pk
    target.refresh_from_db()
    other_date.refresh_from_db()
    assert target.acknowledged_at is not None
    assert "Pagi" in target.resolved_note
    assert "2026-12-31" in target.resolved_note
    assert len(target.resolved_note) <= 200
    assert other_date.acknowledged_at is None
    assert resolve_alert_late_report(kumbung, schedule, started_at) is None


def test_resolve_late_report_accepts_date(tenant, kumbung):
    schedule = WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Sore",
        start_time=time(16, 0),
        duration_seconds=300,
    )
    alert = create_alert(
        kumbung,
        IoTAlert.Kind.SCHEDULE_MISSED,
        message="Jadwal Sore tanggal 2026-12-31 pukul 16:00 terlewat.",
    )

    resolved = resolve_alert_late_report(kumbung, schedule, date(2026, 12, 31))

    assert resolved is not None
    assert resolved.pk == alert.pk
    alert.refresh_from_db()
    assert alert.acknowledged_at is not None
    assert "Sore" in alert.resolved_note
