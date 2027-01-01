from datetime import time, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from iot.device_auth import generate_device_token, hash_device_token
from iot.models import (
    IoTAlert,
    IoTDevice,
    IoTReading,
    IoTThreshold,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from production.models import Kumbung

pytestmark = pytest.mark.django_db


def _device_kwargs(tenant, kumbung, *, code="IOT-X-1", controller=False):
    raw, token_hash, last4 = generate_device_token()
    return {
        "tenant": tenant,
        "name": "Sensor Uji",
        "code": code,
        "token_hash": token_hash,
        "token_last4": last4,
        "kumbung": kumbung,
        "is_controller": controller,
    }


def test_generate_and_hash_device_token():
    raw, token_hash, last4 = generate_device_token()

    assert raw
    assert token_hash == hash_device_token(raw)
    assert len(token_hash) == 64
    assert last4 == raw[-4:]


def test_device_requires_kumbung_same_tenant(tenant, other_tenant):
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")
    device = IoTDevice(
        **_device_kwargs(tenant, other_kumbung, code="IOT-X-TENANT", controller=True)
    )

    with pytest.raises(ValidationError) as exc:
        device.full_clean()

    assert "kumbung" in exc.value.message_dict


def test_device_controller_unique_per_kumbung(tenant, kumbung, device_creds):
    second_controller = IoTDevice(
        **_device_kwargs(tenant, kumbung, code="IOT-X-2", controller=True)
    )
    with pytest.raises(ValidationError) as exc:
        second_controller.full_clean()

    assert (
        "Maksimal satu perangkat pengendali aktif per Kumbung."
        in exc.value.message_dict["is_controller"]
    )

    sensor = IoTDevice(
        **_device_kwargs(tenant, kumbung, code="IOT-X-SENSOR", controller=False)
    )
    sensor.full_clean()


def test_reading_idempotency_constraint(tenant, kumbung, device_creds):
    device, _ = device_creds
    now = timezone.now()
    payload = {
        "tenant": tenant,
        "device": device,
        "kumbung": kumbung,
        "device_log_id": "log-1",
        "occurred_at": now,
        "temperature_c": Decimal("28.50"),
    }
    IoTReading.objects.create(**payload)

    with pytest.raises(IntegrityError), transaction.atomic():
        IoTReading.objects.create(**payload)


def test_reading_requires_one_metric(tenant, kumbung, device_creds):
    device, _ = device_creds
    reading = IoTReading(
        tenant=tenant,
        device=device,
        kumbung=kumbung,
        device_log_id="log-kosong",
        occurred_at=timezone.now(),
    )

    with pytest.raises(ValidationError):
        reading.full_clean()


def test_threshold_min_lt_max(tenant, kumbung):
    threshold = IoTThreshold(
        tenant=tenant,
        kumbung=kumbung,
        temp_min=Decimal("30.00"),
        temp_max=Decimal("28.00"),
    )

    with pytest.raises(ValidationError):
        threshold.full_clean()


def test_alert_dedup_query(tenant, kumbung, device_creds):
    device, _ = device_creds
    open_alert = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        device=device,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu Kumbung A melebihi batas maksimum.",
    )
    IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        device=device,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu Kumbung A melebihi batas maksimum.",
        acknowledged_at=timezone.now(),
    )
    IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        device=device,
        kind=IoTAlert.Kind.TEMP_LOW,
        message="Suhu Kumbung A di bawah batas minimum.",
    )
    IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        device=device,
        kind=IoTAlert.Kind.HUMIDITY_HIGH,
        message="Kelembapan Kumbung A melebihi batas maksimum.",
        acknowledged_at=timezone.now(),
    )

    unacked_same_kind = IoTAlert.objects.filter(
        kumbung=kumbung, kind=IoTAlert.Kind.TEMP_HIGH
    ).open()
    assert list(unacked_same_kind) == [open_alert]
    assert IoTAlert.objects.has_open(kumbung, IoTAlert.Kind.TEMP_HIGH) is True
    assert IoTAlert.objects.has_open(kumbung, IoTAlert.Kind.HUMIDITY_HIGH) is False
    assert IoTAlert.objects.has_open(kumbung, IoTAlert.Kind.SCHEDULE_MISSED) is False


def test_schedule_overlap_validation(tenant, kumbung):
    WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Pagi",
        start_time=time(6, 0),
        duration_seconds=600,
    )
    overlapping = WateringSchedule(
        tenant=tenant,
        kumbung=kumbung,
        name="Tumpang tindih",
        start_time=time(6, 5),
        duration_seconds=600,
    )

    with pytest.raises(ValidationError) as exc:
        overlapping.full_clean()

    assert "Jadwal penyiraman tidak boleh tumpang tindih" in str(exc.value)


def test_schedule_weekdays_valid(tenant, kumbung):
    invalid_day = WateringSchedule(
        tenant=tenant,
        kumbung=kumbung,
        name="Hari tidak valid",
        start_time=time(7, 0),
        duration_seconds=60,
        daily=False,
        weekdays="0,7",
    )
    with pytest.raises(ValidationError):
        invalid_day.full_clean()

    missing_days = WateringSchedule(
        tenant=tenant,
        kumbung=kumbung,
        name="Tanpa hari",
        start_time=time(8, 0),
        duration_seconds=60,
        daily=False,
        weekdays="",
    )
    with pytest.raises(ValidationError):
        missing_days.full_clean()


def test_command_open_requires_duration(tenant, kumbung):
    without_duration = IrrigationCommand(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
    )
    with pytest.raises(ValidationError):
        without_duration.full_clean()

    for duration in (5, 3601):
        invalid = IrrigationCommand(
            tenant=tenant,
            kumbung=kumbung,
            kind=IrrigationCommand.Kind.OPEN,
            duration_seconds=duration,
        )
        with pytest.raises(ValidationError):
            invalid.full_clean()


def test_active_controller_partial_unique_constraint(
    tenant, kumbung, device_creds
):
    # device_creds sudah membuat satu controller aktif di Kumbung ini.
    _controller, _raw = device_creds
    raw, token_hash, last4 = generate_device_token()

    # Controller aktif kedua harus ditolak constraint database (tanpa full_clean).
    with pytest.raises(IntegrityError), transaction.atomic():
        IoTDevice.objects.create(
            tenant=tenant,
            name="Controller Kedua",
            code="IOT-DB-CONTROLLER-2",
            token_hash=token_hash,
            token_last4=last4,
            kumbung=kumbung,
            is_controller=True,
            is_active=True,
        )

    # Controller nonaktif tidak masuk index parsial, jadi boleh lebih dari satu.
    raw2, hash2, last42 = generate_device_token()
    inactive = IoTDevice.objects.create(
        tenant=tenant,
        name="Controller Cadangan Mati",
        code="IOT-DB-CONTROLLER-3",
        token_hash=hash2,
        token_last4=last42,
        kumbung=kumbung,
        is_controller=True,
        is_active=False,
    )
    assert inactive.pk is not None
    active_count = IoTDevice.objects.filter(
        tenant=tenant, kumbung=kumbung, is_controller=True, is_active=True
    ).count()
    assert active_count == 1


def test_execution_idempotency_constraint(tenant, kumbung, device_creds):
    device, _ = device_creds
    schedule = WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Pagi",
        start_time=time(6, 0),
        duration_seconds=600,
    )
    now = timezone.now()
    payload = {
        "tenant": tenant,
        "schedule": schedule,
        "device": device,
        "kumbung": kumbung,
        "device_log_id": "exec-1",
        "started_at": now,
        "ended_at": now + timedelta(seconds=600),
        "status": IrrigationExecution.Status.COMPLETED,
    }
    IrrigationExecution.objects.create(**payload)

    with pytest.raises(IntegrityError), transaction.atomic():
        IrrigationExecution.objects.create(**payload)
