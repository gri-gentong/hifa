from datetime import UTC, datetime, time

import pytest

from iot.device_auth import generate_device_token
from iot.errors import IoTPayloadError
from iot.models import (
    IoTAlert,
    IoTDevice,
    IrrigationExecution,
    WateringSchedule,
)
from iot.services import fetch_active_schedules, report_executions
from production.models import Kumbung

pytestmark = pytest.mark.django_db


def _make_schedule(tenant, kumbung, *, name="Siram Pagi", start_time=None, **overrides):
    defaults = {
        "tenant": tenant,
        "kumbung": kumbung,
        "name": name,
        "start_time": start_time or time(6, 0),
        "duration_seconds": 60,
        "daily": True,
    }
    defaults.update(overrides)
    return WateringSchedule.objects.create(**defaults)


def _make_device(tenant, kumbung, *, is_controller=False, code="IOT-TEST-SENSOR"):
    raw, token_hash, last4 = generate_device_token()
    return IoTDevice.objects.create(
        tenant=tenant,
        name="Perangkat Uji",
        code=code,
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=is_controller,
    )


def _execution_payload(schedule, log_id="exec-1", **overrides):
    data = {
        "device_log_id": log_id,
        "schedule_id": schedule.id,
        "started_at": datetime(2026, 12, 31, 1, 0, tzinfo=UTC),
        "ended_at": datetime(2026, 12, 31, 1, 1, tzinfo=UTC),
        "status": IrrigationExecution.Status.COMPLETED,
    }
    data.update(overrides)
    return data


def test_fetch_schedules_controller_only(tenant, kumbung, device_creds):
    controller, _ = device_creds
    sensor = _make_device(tenant, kumbung, is_controller=False)

    evening = _make_schedule(
        tenant, kumbung, name="Siram Sore", start_time=time(17, 0)
    )
    morning = _make_schedule(
        tenant, kumbung, name="Siram Pagi", start_time=time(6, 0)
    )

    result = fetch_active_schedules(controller)

    assert [schedule.id for schedule in result] == [morning.id, evening.id]
    assert fetch_active_schedules(sensor) == []


def test_fetch_schedules_excludes_inactive(tenant, kumbung, device_creds):
    device, _ = device_creds
    active = _make_schedule(tenant, kumbung, name="Aktif")
    _make_schedule(tenant, kumbung, name="Mati", start_time=time(12, 0), enabled=False)

    result = fetch_active_schedules(device)

    assert [schedule.id for schedule in result] == [active.id]


def test_fetch_schedules_cross_kumbung_isolation(
    tenant, kumbung, device_creds, other_tenant
):
    device, _ = device_creds
    own = _make_schedule(tenant, kumbung, name="Milik Sendiri")
    other_kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung B")
    _make_schedule(tenant, other_kumbung, name="Kumbung Lain")
    other, _ = other_tenant
    tenant_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Tenant Lain")
    _make_schedule(other, tenant_kumbung, name="Tenant Lain")

    result = fetch_active_schedules(device)

    assert [schedule.id for schedule in result] == [own.id]


def test_report_executions_idempotent(tenant, kumbung, device_creds):
    device, _ = device_creds
    schedule = _make_schedule(tenant, kumbung)
    payload = [
        _execution_payload(
            schedule,
            "exec-1",
            status=IrrigationExecution.Status.FAILED,
            note="Katup macet",
        ),
        _execution_payload(
            schedule,
            "exec-2",
            started_at="2026-12-31T08:05:00+07:00",
            ended_at="2026-12-31T08:06:00+07:00",
        ),
    ]

    first = report_executions(device, payload)
    retry = report_executions(device, payload)

    assert first == {"accepted": 2, "duplicates": 0}
    assert retry == {"accepted": 0, "duplicates": 2}
    stored = IrrigationExecution.objects.filter(tenant=tenant, device=device)
    assert stored.count() == 2
    failed = stored.get(device_log_id="exec-1")
    assert failed.schedule_id == schedule.id
    assert failed.kumbung_id == kumbung.id
    assert failed.status == IrrigationExecution.Status.FAILED
    assert failed.note == "Katup macet"


def test_report_execution_unknown_schedule_rejected(tenant, kumbung, device_creds):
    device, _ = device_creds
    own_schedule = _make_schedule(tenant, kumbung)
    other_kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung B")
    foreign_schedule = _make_schedule(tenant, other_kumbung, name="Lain")

    with pytest.raises(IoTPayloadError):
        report_executions(
            device,
            [
                _execution_payload(own_schedule, "exec-valid"),
                _execution_payload(foreign_schedule, "exec-foreign"),
            ],
        )

    assert not IrrigationExecution.objects.filter(tenant=tenant).exists()


def test_report_resolves_schedule_missed(tenant, kumbung, device_creds):
    device, _ = device_creds
    schedule = _make_schedule(tenant, kumbung, name="Siram Pagi")
    # 2026-12-30T18:00Z = 2026-12-31 01:00 waktu Asia/Jakarta.
    started_at = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
    alert = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        device=device,
        kind=IoTAlert.Kind.SCHEDULE_MISSED,
        message="Jadwal Siram Pagi 2026-12-31 tidak terlapor.",
    )
    other_alert = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        device=device,
        kind=IoTAlert.Kind.SCHEDULE_MISSED,
        message="Jadwal Siram Pagi 2026-12-30 tidak terlapor.",
    )

    result = report_executions(
        device,
        [
            _execution_payload(
                schedule,
                "exec-late",
                started_at=started_at,
                ended_at=datetime(2026, 12, 30, 18, 1, tzinfo=UTC),
            )
        ],
    )

    assert result == {"accepted": 1, "duplicates": 0}
    alert.refresh_from_db()
    other_alert.refresh_from_db()
    assert alert.acknowledged_at is not None
    assert "Siram Pagi" in alert.resolved_note
    assert "2026-12-31" in alert.resolved_note
    assert other_alert.acknowledged_at is None

    # Retry duplikat tidak menjalankan ulang side effect resolve.
    alert.acknowledged_at = None
    alert.resolved_note = ""
    alert.save(update_fields=["acknowledged_at", "resolved_note"])
    retry = report_executions(
        device,
        [_execution_payload(schedule, "exec-late", started_at=started_at)],
    )
    assert retry == {"accepted": 0, "duplicates": 1}
    alert.refresh_from_db()
    assert alert.acknowledged_at is None


def test_report_batch_over_500_rejected(tenant, kumbung, device_creds):
    device, _ = device_creds
    schedule = _make_schedule(tenant, kumbung)
    payload = [
        _execution_payload(schedule, f"exec-{index}") for index in range(501)
    ]

    with pytest.raises(IoTPayloadError):
        report_executions(device, payload)

    assert not IrrigationExecution.objects.filter(tenant=tenant).exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {"started_at": "2026-12-31T01:00:00"},
        {"ended_at": datetime(2026, 12, 31, 0, 59, tzinfo=UTC)},
        {"status": "pending"},
        {"note": "x" * 201},
        {"device_log_id": "x" * 101},
        {"schedule_id": None},
    ],
)
def test_report_invalid_item_rejects_whole_batch(
    tenant, kumbung, device_creds, overrides
):
    device, _ = device_creds
    schedule = _make_schedule(tenant, kumbung)

    with pytest.raises(IoTPayloadError):
        report_executions(
            device,
            [
                _execution_payload(schedule, "exec-valid"),
                _execution_payload(schedule, "exec-invalid", **overrides),
            ],
        )

    assert not IrrigationExecution.objects.filter(tenant=tenant).exists()
