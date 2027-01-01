from datetime import time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from iot.device_auth import generate_device_token
from iot.models import (
    IoTDevice,
    IoTReading,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from production.models import Kumbung
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db


def _make_device(
    tenant,
    kumbung,
    *,
    code="IOT-SENSOR-1",
    is_controller=False,
    is_active=True,
):
    raw, token_hash, last4 = generate_device_token()
    device = IoTDevice.objects.create(
        tenant=tenant,
        name="Perangkat Uji",
        code=code,
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=is_controller,
        is_active=is_active,
    )
    return device, raw


def _client(device, raw):
    client = APIClient()
    client.credentials(
        HTTP_X_DEVICE_CODE=device.code,
        HTTP_X_DEVICE_TOKEN=raw,
    )
    return client


def _make_schedule(
    tenant,
    kumbung,
    *,
    name="Siram Pagi",
    start_time=None,
    duration_seconds=60,
    daily=True,
    weekdays="",
    enabled=True,
):
    return WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name=name,
        start_time=start_time or time(6, 0),
        duration_seconds=duration_seconds,
        daily=daily,
        weekdays=weekdays,
        enabled=enabled,
    )


def _make_command(
    tenant,
    kumbung,
    *,
    kind=IrrigationCommand.Kind.OPEN,
    duration_seconds=60,
    status=IrrigationCommand.Status.PENDING,
    created_at=None,
):
    return IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=kind,
        duration_seconds=duration_seconds,
        status=status,
        created_at=created_at or timezone.now(),
    )


def _reading(log_id="log-1", **overrides):
    data = {
        "device_log_id": log_id,
        "occurred_at": "2026-12-31T01:00:00+00:00",
        "temperature_c": "27.50",
        "humidity_pct": "80.00",
    }
    data.update(overrides)
    return data


def _execution(schedule, log_id="exec-1", **overrides):
    data = {
        "device_log_id": log_id,
        "schedule_id": schedule.id,
        "started_at": "2026-12-31T01:00:00+00:00",
        "ended_at": "2026-12-31T01:01:00+00:00",
        "status": IrrigationExecution.Status.COMPLETED,
    }
    data.update(overrides)
    return data


def test_readings_success_shape(device_creds):
    device, raw = device_creds
    client = _client(device, raw)

    response = client.post(
        reverse("api-iot-readings"),
        {"readings": [_reading()]},
        format="json",
    )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": 1,
        "duplicates": 0,
        "alerts_created": 0,
    }
    assert IoTReading.objects.filter(tenant=device.tenant, device=device).count() == 1


def test_readings_no_headers_401():
    client = APIClient()
    response = client.post(
        reverse("api-iot-readings"),
        {"readings": [_reading()]},
        format="json",
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Kredensial perangkat tidak valid."}


def test_wrong_token_401_no_hash_leak(device_creds):
    device, raw = device_creds
    client = APIClient()
    client.credentials(
        HTTP_X_DEVICE_CODE=device.code,
        HTTP_X_DEVICE_TOKEN="salah-" + raw,
    )

    response = client.post(
        reverse("api-iot-readings"),
        {"readings": [_reading()]},
        format="json",
    )

    assert response.status_code == 401
    body = response.content.decode()
    assert response.json() == {"detail": "Kredensial perangkat tidak valid."}
    assert raw not in body
    assert device.token_hash not in body
    assert "salah-" not in body


def test_readings_inactive_device_403(device_creds):
    device, raw = device_creds
    device.is_active = False
    device.save(update_fields=["is_active", "updated_at"])
    client = _client(device, raw)

    response = client.post(
        reverse("api-iot-readings"),
        {"readings": [_reading()]},
        format="json",
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Perangkat tidak diizinkan."}
    assert raw not in response.content.decode()


def test_feature_disabled_403(features, plan, device_creds):
    device, raw = device_creds
    PlanFeature.objects.filter(plan=plan, feature=features["iot"]).delete()
    client = _client(device, raw)

    response = client.post(
        reverse("api-iot-readings"),
        {"readings": [_reading()]},
        format="json",
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Perangkat tidak diizinkan."}
    assert raw not in response.content.decode()


def test_readings_idempotent_retry(device_creds):
    device, raw = device_creds
    client = _client(device, raw)
    url = reverse("api-iot-readings")
    payload = {"readings": [_reading()]}

    first = client.post(url, payload, format="json")
    second = client.post(url, payload, format="json")

    assert first.status_code == 200
    assert first.json() == {"accepted": 1, "duplicates": 0, "alerts_created": 0}
    assert second.status_code == 200
    assert second.json() == {"accepted": 0, "duplicates": 1, "alerts_created": 0}
    assert IoTReading.objects.filter(device=device).count() == 1


def test_readings_naive_400_nothing_stored(device_creds):
    device, raw = device_creds
    client = _client(device, raw)

    response = client.post(
        reverse("api-iot-readings"),
        {
            "readings": [
                _reading(occurred_at="2026-12-31T01:00:00"),
            ]
        },
        format="json",
    )

    assert response.status_code == 400
    assert "zona waktu" in response.json()["detail"]
    assert IoTReading.objects.filter(device=device).count() == 0


def test_readings_missing_body_key_400(device_creds):
    device, raw = device_creds
    client = _client(device, raw)

    response = client.post(reverse("api-iot-readings"), {}, format="json")

    assert response.status_code == 400
    assert "detail" in response.json()
    assert IoTReading.objects.filter(device=device).count() == 0


def test_readings_malformed_body_400_indonesian(device_creds):
    device, raw = device_creds
    client = _client(device, raw)
    url = reverse("api-iot-readings")

    malformed = client.post(
        url, data="{tidak valid", content_type="application/json"
    )
    wrong_shape = client.post(url, [_reading()], format="json")

    for response in (malformed, wrong_shape):
        assert response.status_code == 400
        assert response.json() == {"detail": "Payload permintaan tidak valid."}
    assert IoTReading.objects.filter(device=device).count() == 0


def test_schedules_controller_only(device_creds, tenant, kumbung):
    controller, raw = device_creds
    sensor, sensor_raw = _make_device(
        tenant, kumbung, code="IOT-SENSOR-2", is_controller=False
    )
    evening = _make_schedule(
        tenant, kumbung, name="Siram Sore", start_time=time(17, 0)
    )
    morning = _make_schedule(
        tenant, kumbung, name="Siram Pagi", start_time=time(6, 0)
    )
    _make_schedule(
        tenant,
        kumbung,
        name="Mati",
        start_time=time(12, 0),
        enabled=False,
    )
    other_kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung B")
    _make_schedule(
        other_kumbung.tenant,
        other_kumbung,
        name="Kumbung Lain",
        start_time=time(8, 0),
    )

    controller_response = _client(controller, raw).get(
        reverse("api-iot-schedules")
    )
    sensor_response = _client(sensor, sensor_raw).get(
        reverse("api-iot-schedules")
    )

    assert controller_response.status_code == 200
    assert controller_response.json() == [
        {
            "id": morning.id,
            "name": "Siram Pagi",
            "start_time": "06:00:00",
            "duration_seconds": 60,
            "daily": True,
            "weekdays": "",
        },
        {
            "id": evening.id,
            "name": "Siram Sore",
            "start_time": "17:00:00",
            "duration_seconds": 60,
            "daily": True,
            "weekdays": "",
        },
    ]
    assert sensor_response.status_code == 200
    assert sensor_response.json() == []


def test_schedules_auth_updates_last_seen(device_creds):
    device, raw = device_creds
    assert device.last_seen_at is None

    response = _client(device, raw).get(reverse("api-iot-schedules"))

    assert response.status_code == 200
    device.refresh_from_db()
    assert device.last_seen_at is not None


def test_executions_idempotent(device_creds, tenant, kumbung):
    device, raw = device_creds
    schedule = _make_schedule(tenant, kumbung)
    client = _client(device, raw)
    url = reverse("api-iot-executions")
    payload = {"executions": [_execution(schedule)]}

    first = client.post(url, payload, format="json")
    second = client.post(url, payload, format="json")

    assert first.status_code == 200
    assert first.json() == {"accepted": 1, "duplicates": 0}
    assert second.status_code == 200
    assert second.json() == {"accepted": 0, "duplicates": 1}
    assert IrrigationExecution.objects.filter(device=device).count() == 1


def test_executions_cross_kumbung_rejected(device_creds, tenant, other_tenant):
    device, raw = device_creds
    other_kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung B")
    foreign_schedule = _make_schedule(tenant, other_kumbung, name="Luar")
    other, _ = other_tenant
    other_tenant_kumbung = Kumbung.objects.create(
        tenant=other, name="Kumbung Tenant Lain"
    )
    other_tenant_schedule = _make_schedule(
        other, other_tenant_kumbung, name="Tenant Lain"
    )
    client = _client(device, raw)

    for schedule in (foreign_schedule, other_tenant_schedule):
        response = client.post(
            reverse("api-iot-executions"),
            {"executions": [_execution(schedule)]},
            format="json",
        )
        assert response.status_code == 400
        assert "detail" in response.json()

    assert IrrigationExecution.objects.count() == 0


def test_commands_list_pending(device_creds, tenant, kumbung, other_tenant):
    controller, raw = device_creds
    sensor, sensor_raw = _make_device(
        tenant, kumbung, code="IOT-SENSOR-2", is_controller=False
    )
    now = timezone.now()
    older = _make_command(
        tenant,
        kumbung,
        kind=IrrigationCommand.Kind.CLOSE,
        duration_seconds=None,
        created_at=now - timedelta(minutes=5),
    )
    newer = _make_command(
        tenant,
        kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        created_at=now,
    )
    _make_command(
        tenant,
        kumbung,
        kind=IrrigationCommand.Kind.STOP,
        duration_seconds=None,
        status=IrrigationCommand.Status.DISPATCHED,
    )
    other_kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung B")
    _make_command(tenant, other_kumbung, created_at=now)
    other, _ = other_tenant
    other_kumbung_b = Kumbung.objects.create(tenant=other, name="Kumbung B")
    _make_command(other, other_kumbung_b, created_at=now)

    response = _client(controller, raw).get(reverse("api-iot-commands"))
    sensor_response = _client(sensor, sensor_raw).get(reverse("api-iot-commands"))

    assert response.status_code == 200
    data = response.json()
    assert [item["id"] for item in data] == [older.id, newer.id]
    assert set(data[0]) == {"id", "kind", "duration_seconds", "created_at"}
    assert data[0]["kind"] == IrrigationCommand.Kind.CLOSE
    assert data[0]["duration_seconds"] is None
    assert data[1]["kind"] == IrrigationCommand.Kind.OPEN
    assert data[1]["duration_seconds"] == 60
    assert sensor_response.status_code == 200
    assert sensor_response.json() == []


def test_claim_then_result_flow(device_creds, tenant, kumbung):
    device, raw = device_creds
    command = _make_command(tenant, kumbung)
    client = _client(device, raw)

    claim_response = client.post(
        reverse("api-iot-command-claim", args=[command.id])
    )

    assert claim_response.status_code == 200
    claimed = claim_response.json()
    assert set(claimed) == {
        "id",
        "kind",
        "duration_seconds",
        "status",
        "created_at",
        "dispatched_at",
        "completed_at",
        "result_note",
    }
    assert claimed["id"] == command.id
    assert claimed["status"] == IrrigationCommand.Status.DISPATCHED
    assert claimed["dispatched_at"] is not None
    assert claimed["completed_at"] is None
    assert claimed["result_note"] == ""

    result_response = client.post(
        reverse("api-iot-command-result", args=[command.id]),
        {"status": "completed", "note": "Selesai disiram."},
        format="json",
    )

    assert result_response.status_code == 200
    completed = result_response.json()
    assert completed["status"] == IrrigationCommand.Status.COMPLETED
    assert completed["dispatched_at"] == claimed["dispatched_at"]
    assert completed["completed_at"] is not None
    assert completed["result_note"] == "Selesai disiram."
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.COMPLETED
    assert command.result_note == "Selesai disiram."
    assert command.completed_at is not None


def test_claim_twice_400(device_creds, tenant, kumbung):
    device, raw = device_creds
    command = _make_command(tenant, kumbung)
    client = _client(device, raw)
    url = reverse("api-iot-command-claim", args=[command.id])

    first = client.post(url)
    second = client.post(url)

    assert first.status_code == 200
    assert second.status_code == 400
    assert "detail" in second.json()
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.DISPATCHED


def test_result_from_pending_400(device_creds, tenant, kumbung):
    device, raw = device_creds
    command = _make_command(tenant, kumbung)
    client = _client(device, raw)

    response = client.post(
        reverse("api-iot-command-result", args=[command.id]),
        {"status": "completed"},
        format="json",
    )

    assert response.status_code == 400
    assert "detail" in response.json()
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.PENDING


def test_result_invalid_body_400(device_creds, tenant, kumbung):
    device, raw = device_creds
    command = _make_command(
        tenant,
        kumbung,
        status=IrrigationCommand.Status.DISPATCHED,
    )
    client = _client(device, raw)
    url = reverse("api-iot-command-result", args=[command.id])
    payloads = [
        {},
        {"note": "tanpa status"},
        {"status": "completed", "note": 123},
        {"status": "pending"},
    ]

    for payload in payloads:
        response = client.post(url, payload, format="json")
        assert response.status_code == 400
        assert "detail" in response.json()

    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.DISPATCHED
    assert command.completed_at is None


def test_claim_other_kumbung_same_tenant_400(
    device_creds, tenant, kumbung
):
    device, raw = device_creds
    other_kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung B")
    command = _make_command(tenant, other_kumbung)
    client = _client(device, raw)

    response = client.post(
        reverse("api-iot-command-claim", args=[command.id])
    )

    assert response.status_code == 400
    assert "detail" in response.json()
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.PENDING


def test_cross_tenant_device_cannot_access(
    device_creds, tenant, kumbung, other_tenant
):
    device, raw = device_creds
    own_schedule = _make_schedule(tenant, kumbung, name="Milik Sendiri")
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")
    other_device, other_raw = _make_device(
        other,
        other_kumbung,
        code="IOT-OTHER-1",
        is_controller=True,
    )
    foreign_schedule = _make_schedule(
        other, other_kumbung, name="Jadwal Tenant Lain"
    )
    foreign_command = _make_command(other, other_kumbung)
    client = _client(device, raw)

    schedules = client.get(reverse("api-iot-schedules"))
    assert schedules.status_code == 200
    assert [item["id"] for item in schedules.json()] == [own_schedule.id]

    commands = client.get(reverse("api-iot-commands"))
    assert commands.status_code == 200
    assert commands.json() == []

    claim = client.post(
        reverse("api-iot-command-claim", args=[foreign_command.id])
    )
    assert claim.status_code == 404
    assert claim.json() == {"detail": "Perintah tidak ditemukan."}
    assert other_device.code not in claim.content.decode()

    result = client.post(
        reverse("api-iot-command-result", args=[foreign_command.id]),
        {"status": "completed"},
        format="json",
    )
    assert result.status_code == 404
    assert result.json() == {"detail": "Perintah tidak ditemukan."}

    executions = client.post(
        reverse("api-iot-executions"),
        {"executions": [_execution(foreign_schedule)]},
        format="json",
    )
    assert executions.status_code == 400

    foreign_command.refresh_from_db()
    assert foreign_command.status == IrrigationCommand.Status.PENDING
    assert foreign_command.dispatched_at is None

    other_client = _client(other_device, other_raw)
    other_claim = other_client.post(
        reverse("api-iot-command-claim", args=[foreign_command.id])
    )
    assert other_claim.status_code == 200
    assert other_claim.json()["id"] == foreign_command.id
