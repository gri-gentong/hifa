"""Test form modul IoT: perangkat, jadwal penyiraman, dan ambang."""

from datetime import time
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from iot.device_auth import generate_device_token, hash_device_token
from iot.forms import DeviceForm, IoTThresholdForm, WateringScheduleForm
from iot.models import (
    ACTIVE_CONTROLLER_MESSAGE,
    IoTDevice,
    IoTThreshold,
    WateringSchedule,
)
from production.models import Kumbung

pytestmark = pytest.mark.django_db


def _create_device(tenant, kumbung, *, name="Sensor Pagi", controller=False):
    raw, token_hash, last4 = generate_device_token()
    return IoTDevice.objects.create(
        tenant=tenant,
        name=name,
        code=f"IOT-{raw[-10:].upper()}",
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=controller,
    )


def test_device_form_unique_name(tenant, kumbung):
    _create_device(tenant, kumbung, name="Sensor Pagi")

    duplicate = DeviceForm(
        data={
            "name": "sensor pagi",
            "kumbung": kumbung.pk,
            "notes": "",
        },
        tenant=tenant,
    )
    assert not duplicate.is_valid()
    assert "sudah digunakan" in str(duplicate.errors["name"]).lower()

    existing = IoTDevice.objects.get(tenant=tenant, name="Sensor Pagi")
    update = DeviceForm(
        data={
            "name": "Sensor Pagi",
            "kumbung": kumbung.pk,
            "notes": "Diperbarui",
        },
        tenant=tenant,
        instance=existing,
    )
    assert update.is_valid(), update.errors


def test_device_form_save_creates_with_token(tenant, kumbung, owner):
    form = DeviceForm(
        data={
            "name": "Perangkat Baru",
            "kumbung": kumbung.pk,
            "is_controller": "on",
            "notes": "Catatan perangkat",
        },
        tenant=tenant,
    )
    assert form.is_valid(), form.errors

    device, raw_token = form.save(user=owner)

    assert raw_token
    assert device.pk is not None
    assert device.tenant_id == tenant.pk
    assert device.kumbung_id == kumbung.pk
    assert device.is_controller is True
    assert device.notes == "Catatan perangkat"
    assert device.code.startswith("IOT-")
    assert len(device.code) <= 40
    assert device.token_hash == hash_device_token(raw_token)
    assert device.token_last4 == raw_token[-4:]
    assert device.token_hash != raw_token
    device.full_clean()

    original_code = device.code
    original_hash = device.token_hash
    original_last4 = device.token_last4

    update = DeviceForm(
        data={
            "name": "Perangkat Baru Diperbarui",
            "kumbung": kumbung.pk,
            "is_controller": "on",
            "notes": "Catatan baru",
        },
        tenant=tenant,
        instance=device,
    )
    assert update.is_valid(), update.errors
    updated, second_raw = update.save(user=owner)

    assert second_raw is None
    assert updated.pk == device.pk
    assert updated.code == original_code
    assert updated.token_hash == original_hash
    assert updated.token_last4 == original_last4
    assert updated.name == "Perangkat Baru Diperbarui"


def test_device_form_update_keeps_token(tenant, kumbung, owner):
    device = _create_device(tenant, kumbung, name="Sensor Lama")
    original_code = device.code
    original_hash = device.token_hash
    original_last4 = device.token_last4

    form = DeviceForm(
        data={
            "name": "Sensor Baru",
            "kumbung": kumbung.pk,
            "is_controller": "",
            "notes": "Catatan update",
        },
        tenant=tenant,
        instance=device,
    )
    assert form.is_valid(), form.errors
    updated, raw_token = form.save(user=owner)

    assert raw_token is None
    assert updated.pk == device.pk
    updated.refresh_from_db()
    assert updated.name == "Sensor Baru"
    assert updated.notes == "Catatan update"
    assert updated.is_controller is False
    assert updated.code == original_code
    assert updated.token_hash == original_hash
    assert updated.token_last4 == original_last4


def test_device_form_controller_unique_rejected(tenant, kumbung, device_creds):
    form = DeviceForm(
        data={
            "name": "Pengendali Kedua",
            "kumbung": kumbung.pk,
            "is_controller": "on",
            "notes": "",
        },
        tenant=tenant,
    )
    assert not form.is_valid()
    assert (
        "Maksimal satu perangkat pengendali aktif per Kumbung."
        in form.errors["is_controller"]
    )


def test_device_form_requires_kumbung_or_uses_fixed(tenant, kumbung):
    missing = DeviceForm(
        data={"name": "Tanpa Kumbung", "notes": ""},
        tenant=tenant,
    )
    assert not missing.is_valid()
    assert "kumbung" in missing.errors

    fixed = DeviceForm(
        data={"name": "Dengan Kumbung Tetap", "notes": ""},
        tenant=tenant,
        kumbung=kumbung,
    )
    assert fixed.is_valid(), fixed.errors
    device, raw_token = fixed.save(user=None)
    assert raw_token
    assert device.kumbung_id == kumbung.pk


def test_schedule_form_valid(tenant, kumbung, owner):
    form = WateringScheduleForm(
        data={
            "name": "Siram Pagi",
            "kumbung": kumbung.pk,
            "start_time": time(6, 0),
            "duration_seconds": 600,
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert form.is_valid(), form.errors

    schedule = form.save(user=owner)

    assert schedule.pk is not None
    assert schedule.tenant_id == tenant.pk
    assert schedule.kumbung_id == kumbung.pk
    assert schedule.name == "Siram Pagi"
    assert schedule.start_time == time(6, 0)
    assert schedule.duration_seconds == 600
    assert schedule.daily is True
    assert schedule.weekdays == ""
    assert schedule.enabled is True
    assert schedule.created_by_id == owner.pk

    fixed = WateringScheduleForm(
        data={
            "name": "Siram Sore",
            "start_time": time(16, 0),
            "duration_seconds": 300,
            "daily": "",
            "weekdays": " 1, 3, 5 ",
            "enabled": "on",
        },
        tenant=tenant,
        kumbung=kumbung,
    )
    assert fixed.is_valid(), fixed.errors
    weekly = fixed.save()
    assert weekly.kumbung_id == kumbung.pk
    assert weekly.daily is False
    assert weekly.weekdays == "1, 3, 5"
    assert weekly.created_by_id is None


def test_schedule_form_overlap_rejected(tenant, kumbung):
    WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Pagi",
        start_time=time(6, 0),
        duration_seconds=600,
    )

    form = WateringScheduleForm(
        data={
            "name": "Tumpang Tindih",
            "kumbung": kumbung.pk,
            "start_time": time(6, 5),
            "duration_seconds": 600,
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
        tenant=tenant,
    )

    assert not form.is_valid()
    assert "start_time" in form.errors
    assert "tumpang tindih" in str(form.errors["start_time"]).lower()


def test_schedule_form_weekdays_invalid(tenant, kumbung):
    out_of_range = WateringScheduleForm(
        data={
            "name": "Hari Salah",
            "kumbung": kumbung.pk,
            "start_time": time(7, 0),
            "duration_seconds": 60,
            "daily": "",
            "weekdays": "0,7",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert not out_of_range.is_valid()
    assert "Hari jadwal harus berupa angka 0 sampai 6" in str(
        out_of_range.errors["weekdays"]
    )

    daily_with_days = WateringScheduleForm(
        data={
            "name": "Harian Dengan Hari",
            "kumbung": kumbung.pk,
            "start_time": time(8, 0),
            "duration_seconds": 60,
            "daily": "on",
            "weekdays": "1",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert not daily_with_days.is_valid()
    assert "Jadwal harian tidak boleh mengisi hari khusus." in str(
        daily_with_days.errors["weekdays"]
    )

    weekly_without_days = WateringScheduleForm(
        data={
            "name": "Mingguan Tanpa Hari",
            "kumbung": kumbung.pk,
            "start_time": time(9, 0),
            "duration_seconds": 60,
            "daily": "",
            "weekdays": "",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert not weekly_without_days.is_valid()
    assert "Jadwal mingguan wajib memilih minimal satu hari." in str(
        weekly_without_days.errors["weekdays"]
    )


def test_threshold_form_valid(tenant, kumbung):
    form = IoTThresholdForm(
        data={
            "kumbung": kumbung.pk,
            "temp_min": "20",
            "temp_max": "30",
            "humidity_min": "60",
            "humidity_max": "80",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert form.is_valid(), form.errors

    threshold = form.save()

    assert threshold.pk is not None
    assert threshold.tenant_id == tenant.pk
    assert threshold.kumbung_id == kumbung.pk
    threshold.refresh_from_db()
    assert threshold.temp_min == Decimal("20.00")
    assert threshold.temp_max == Decimal("30.00")
    assert threshold.humidity_min == Decimal("60.00")
    assert threshold.humidity_max == Decimal("80.00")
    assert threshold.enabled is True

    second = IoTThresholdForm(
        data={
            "temp_min": "21",
            "temp_max": "31",
            "humidity_min": "61",
            "humidity_max": "81",
            "enabled": "on",
        },
        tenant=tenant,
        kumbung=kumbung,
    )
    assert second.is_valid(), second.errors
    updated = second.save()

    assert updated.pk == threshold.pk
    assert IoTThreshold.objects.filter(tenant=tenant, kumbung=kumbung).count() == 1
    updated.refresh_from_db()
    assert updated.temp_min == Decimal("21.00")
    assert updated.temp_max == Decimal("31.00")


def test_threshold_form_min_ge_max_rejected(tenant, kumbung):
    form = IoTThresholdForm(
        data={
            "kumbung": kumbung.pk,
            "temp_min": "30",
            "temp_max": "28",
            "humidity_min": "80",
            "humidity_max": "80",
            "enabled": "on",
        },
        tenant=tenant,
    )

    assert not form.is_valid()
    assert "Suhu minimum harus lebih kecil dari suhu maksimum." in str(
        form.errors["temp_max"]
    )
    assert "Kelembapan minimum harus lebih kecil dari kelembapan maksimum." in str(
        form.errors["humidity_max"]
    )


def test_forms_tenant_isolation(tenant, kumbung, other_tenant):
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")

    device_form = DeviceForm(tenant=tenant)
    assert list(device_form.fields["kumbung"].queryset) == [kumbung]

    device_cross = DeviceForm(
        data={
            "name": "Lintas Tenant",
            "kumbung": other_kumbung.pk,
            "notes": "",
        },
        tenant=tenant,
    )
    assert not device_cross.is_valid()
    assert "kumbung" in device_cross.errors

    device_fixed_cross = DeviceForm(
        data={"name": "Kumbung Tetap Lain", "notes": ""},
        tenant=tenant,
        kumbung=other_kumbung,
    )
    assert not device_fixed_cross.is_valid()
    assert "Kumbung harus berasal dari tenant yang sama." in str(
        device_fixed_cross.errors["kumbung"]
    )

    schedule_form = WateringScheduleForm(tenant=tenant)
    assert list(schedule_form.fields["kumbung"].queryset) == [kumbung]

    schedule_cross = WateringScheduleForm(
        data={
            "name": "Jadwal Lintas",
            "kumbung": other_kumbung.pk,
            "start_time": time(6, 0),
            "duration_seconds": 600,
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert not schedule_cross.is_valid()
    assert "kumbung" in schedule_cross.errors

    schedule_fixed_cross = WateringScheduleForm(
        data={
            "name": "Jadwal Tetap Lintas",
            "start_time": time(6, 0),
            "duration_seconds": 600,
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
        tenant=tenant,
        kumbung=other_kumbung,
    )
    assert not schedule_fixed_cross.is_valid()
    assert "Kumbung harus berasal dari tenant yang sama." in str(
        schedule_fixed_cross.errors["kumbung"]
    )

    threshold_form = IoTThresholdForm(tenant=tenant)
    assert list(threshold_form.fields["kumbung"].queryset) == [kumbung]

    threshold_cross = IoTThresholdForm(
        data={
            "kumbung": other_kumbung.pk,
            "temp_min": "20",
            "temp_max": "30",
            "enabled": "on",
        },
        tenant=tenant,
    )
    assert not threshold_cross.is_valid()
    assert "kumbung" in threshold_cross.errors

    threshold_fixed_cross = IoTThresholdForm(
        data={
            "temp_min": "20",
            "temp_max": "30",
            "enabled": "on",
        },
        tenant=tenant,
        kumbung=other_kumbung,
    )
    assert not threshold_fixed_cross.is_valid()
    assert "Kumbung harus berasal dari tenant yang sama." in str(
        threshold_fixed_cross.errors["kumbung"]
    )


def test_persist_device_race_translates_integrity_error(
    tenant, kumbung, device_creds
):
    # device_creds adalah controller aktif yang sudah ter-commit (pemenang race).
    _winner, _raw = device_creds
    raw, token_hash, last4 = generate_device_token()
    loser = IoTDevice(
        tenant=tenant,
        name="Controller Kalah Race",
        code="IOT-RACE-LOSER-1",
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=True,
        is_active=True,
    )

    # Simpan langsung (melewati full_clean) -> constraint parsial menolak,
    # lalu _persist_device menerjemahkannya menjadi ValidationError Indonesia.
    with pytest.raises(ValidationError) as exc_info:
        DeviceForm._persist_device(loser)

    assert exc_info.value.messages == [ACTIVE_CONTROLLER_MESSAGE]
    assert (
        IoTDevice.objects.filter(
            tenant=tenant, kumbung=kumbung, is_controller=True, is_active=True
        ).count()
        == 1
    )
