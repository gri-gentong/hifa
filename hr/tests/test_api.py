"""Test API ingest absensi."""

from datetime import date

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from hr.attendance import (
    create_device,
    create_worker_identity,
    set_device_active,
)
from hr.models import AttendanceEvent, PaySchedule, Worker
from tenancy.models import Tenant

pytestmark = pytest.mark.django_db

ENDPOINT = "/api/v1/hr/attendance-events/"


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def schedule(tenant):
    return PaySchedule.objects.create(
        tenant=tenant,
        name="Mingguan Senin",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )


@pytest.fixture
def worker(tenant, schedule):
    return Worker.objects.create(
        tenant=tenant,
        full_name="Budi Santoso",
        employee_code="K-001",
        pay_type=Worker.PayType.DAILY,
        daily_rate="120000",
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )


@pytest.fixture
def device_creds(tenant):
    return create_device(tenant, name="Perangkat Pintu Utama")


def _payload(
    log_id="log-1",
    device_user_id="12",
    occurred_at="2026-01-06T08:00:00+07:00",
    direction="in",
    count=1,
):
    events = [
        {
            "device_log_id": f"{log_id}-{index}",
            "device_user_id": device_user_id,
            "occurred_at": occurred_at,
            "direction": direction,
            "verification_mode": "fingerprint",
        }
        for index in range(count)
    ]
    return {"events": events}


def _post(client, payload, code, token):
    return client.post(
        ENDPOINT,
        payload,
        format="json",
        HTTP_X_DEVICE_CODE=code,
        HTTP_X_DEVICE_TOKEN=token,
    )


def test_endpoint_url_name(client):
    assert reverse("api-hr-attendance-events") == ENDPOINT


def test_ingest_success_response_shape(
    client, tenant, device_creds, worker
):
    device, raw = device_creds
    create_worker_identity(
        tenant, worker=worker, device=device, device_user_id="12"
    )
    response = _post(client, _payload(), device.code, raw)
    assert response.status_code == 200
    assert response.json() == {"accepted": 1, "duplicates": 0, "late": 0}
    event = AttendanceEvent.objects.get(tenant=tenant)
    assert event.worker == worker
    assert event.device == device


def test_ingest_duplicate_retry_counts_duplicates(
    client, tenant, device_creds, worker
):
    device, raw = device_creds
    create_worker_identity(
        tenant, worker=worker, device=device, device_user_id="12"
    )
    first = _post(client, _payload(), device.code, raw)
    assert first.json() == {"accepted": 1, "duplicates": 0, "late": 0}
    second = _post(client, _payload(), device.code, raw)
    assert second.status_code == 200
    assert second.json() == {"accepted": 0, "duplicates": 1, "late": 0}
    assert AttendanceEvent.objects.filter(tenant=tenant).count() == 1


def test_ingest_without_headers_401(client, tenant, device_creds):
    device, _raw = device_creds
    response = client.post(ENDPOINT, _payload(), format="json")
    assert response.status_code == 401
    assert "detail" in response.json()
    assert AttendanceEvent.objects.count() == 0


def test_ingest_wrong_token_401_without_leaking_hash(
    client, tenant, device_creds
):
    device, _raw = device_creds
    response = _post(client, _payload(), device.code, "token-salah")
    assert response.status_code == 401
    body = response.content.decode()
    assert response.json()["detail"] == "Kredensial perangkat tidak valid."
    assert device.token_hash not in body
    assert "token_hash" not in body


def test_ingest_unknown_code_401(client, tenant, device_creds):
    _device, raw = device_creds
    response = _post(client, _payload(), "DEV-TIDAKADA", raw)
    assert response.status_code == 401
    assert response.json()["detail"] == "Kredensial perangkat tidak valid."


def test_ingest_inactive_device_403(client, tenant, device_creds):
    device, raw = device_creds
    set_device_active(device, False)
    response = _post(client, _payload(), device.code, raw)
    assert response.status_code == 403
    assert response.json()["detail"] == "Perangkat tidak diizinkan."
    assert AttendanceEvent.objects.count() == 0


def test_ingest_hr_feature_disabled_403(client, owner):
    bare = Tenant.objects.create(
        name="Tanpa Fitur",
        slug="tanpa-fitur",
        status=Tenant.Status.ACTIVE,
        email=owner.email,
    )
    device, raw = create_device(bare, name="Perangkat Tanpa Fitur")
    response = _post(client, _payload(), device.code, raw)
    assert response.status_code == 403
    assert response.json()["detail"] == "Perangkat tidak diizinkan."
    assert AttendanceEvent.objects.filter(tenant=bare).count() == 0


def test_ingest_invalid_payloads_400_and_nothing_stored(
    client, tenant, device_creds, worker
):
    device, raw = device_creds
    create_worker_identity(
        tenant, worker=worker, device=device, device_user_id="12"
    )

    # lebih dari 500 event
    response = _post(
        client, _payload(count=501), device.code, raw
    )
    assert response.status_code == 400
    assert "detail" in response.json()

    # datetime naive
    response = _post(
        client,
        _payload(log_id="naive", occurred_at="2026-01-06T08:00:00"),
        device.code,
        raw,
    )
    assert response.status_code == 400

    # field kurang (tanpa direction)
    response = client.post(
        ENDPOINT,
        {
            "events": [
                {
                    "device_log_id": "kurang-1",
                    "device_user_id": "12",
                    "occurred_at": "2026-01-06T08:00:00+07:00",
                }
            ]
        },
        format="json",
        HTTP_X_DEVICE_CODE=device.code,
        HTTP_X_DEVICE_TOKEN=raw,
    )
    assert response.status_code == 400

    assert AttendanceEvent.objects.count() == 0


def test_ingest_tenant_isolation(
    client, tenant, owner, other_tenant, schedule, worker
):
    other, _other_user = other_tenant
    schedule_b = PaySchedule.objects.create(
        tenant=other,
        name="Mingguan B",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )
    worker_b = Worker.objects.create(
        tenant=other,
        full_name="Worker B",
        employee_code="B-001",
        pay_type=Worker.PayType.DAILY,
        daily_rate="50000",
        pay_schedule=schedule_b,
        start_date=date(2026, 1, 1),
    )
    device_a, raw_a = create_device(tenant, name="Perangkat A")
    device_b, raw_b = create_device(other, name="Perangkat B")
    create_worker_identity(
        tenant, worker=worker, device=device_a, device_user_id="u1"
    )
    create_worker_identity(
        other, worker=worker_b, device=device_b, device_user_id="u1"
    )

    # kredensial perangkat B tidak pernah menulis ke tenant A
    response = _post(
        client, _payload(device_user_id="u1"), device_b.code, raw_b
    )
    assert response.status_code == 200
    assert response.json()["accepted"] == 1

    assert AttendanceEvent.objects.filter(tenant=tenant).count() == 0
    event_b = AttendanceEvent.objects.get(tenant=other)
    assert event_b.worker == worker_b
    assert event_b.device == device_b


def test_ingest_updates_last_seen(client, tenant, device_creds, worker):
    device, raw = device_creds
    create_worker_identity(
        tenant, worker=worker, device=device, device_user_id="12"
    )
    assert device.last_seen_at is None
    response = _post(client, _payload(), device.code, raw)
    assert response.status_code == 200
    device.refresh_from_db()
    assert device.last_seen_at is not None


def test_ingest_late_event_when_period_locked(
    client, tenant, owner, schedule, worker, device_creds
):
    from hr.payroll import lock_period

    device, raw = device_creds
    create_worker_identity(
        tenant, worker=worker, device=device, device_user_id="12"
    )
    # periode mingguan 05-11 Jan 2026; event 06 Jan ada di dalamnya
    lock_period(tenant, schedule, date(2026, 1, 6), user=owner)

    response = _post(client, _payload(), device.code, raw)
    assert response.status_code == 200
    assert response.json() == {"accepted": 1, "duplicates": 0, "late": 1}
    event = AttendanceEvent.objects.get(tenant=tenant)
    assert event.is_late is True