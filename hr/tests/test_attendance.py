import hashlib
from datetime import UTC, date, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from hr.attendance import (
    AttendancePayloadError,
    DeviceAuthError,
    authenticate_and_ingest,
    create_device,
    create_worker_identity,
    generate_device_token,
    hash_device_token,
    ingest_attendance_events,
    parse_event_payload,
    rotate_device_token,
    set_device_active,
    toggle_worker_identity,
    verify_device_credentials,
)
from hr.models import (
    AttendanceDevice,
    AttendanceEvent,
    PayPeriod,
    PaySchedule,
    Worker,
    WorkerDeviceIdentity,
)
from tenancy.models import Subscription, TenantAuditLog

pytestmark = pytest.mark.django_db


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
def device(tenant):
    device, _token = create_device(tenant, name="Perangkat Pintu Utama")
    return device


@pytest.fixture
def device_with_token(tenant):
    return create_device(tenant, name="Perangkat Pintu Utama")


def _payload(**overrides):
    item = {
        "device_log_id": "log-1",
        "device_user_id": "12",
        "occurred_at": "2026-01-06T08:00:00+07:00",
        "direction": "in",
        "verification_mode": "fingerprint",
    }
    item.update(overrides)
    return {"events": [item]}


def _locked_period(tenant, schedule, start=date(2026, 1, 5), end=date(2026, 1, 11)):
    return PayPeriod.objects.create(
        tenant=tenant,
        schedule=schedule,
        start_date=start,
        end_date=end,
        status=PayPeriod.Status.LOCKED,
        locked_at=timezone.now(),
    )


class TestTokenHelpers:
    def test_hash_device_token_stable_sha256_hex(self):
        digest = hash_device_token("rahasia-token")
        assert digest == hashlib.sha256(b"rahasia-token").hexdigest()
        assert len(digest) == 64
        assert hash_device_token("rahasia-token") == digest
        assert hash_device_token("rahasia-token-lain") != digest

    def test_generate_device_token_returns_raw_hash_last4(self):
        raw, token_hash, last4 = generate_device_token()
        assert isinstance(raw, str) and raw
        assert token_hash == hash_device_token(raw)
        assert token_hash != raw
        assert len(last4) == 4
        assert last4 == raw[-4:]

    def test_generate_device_token_is_random(self):
        first = generate_device_token()
        second = generate_device_token()
        assert first[0] != second[0]
        assert first[1] != second[1]


class TestCreateDevice:
    def test_creates_device_with_code_and_hashed_token(self, tenant):
        device, raw = create_device(
            tenant, name="  Perangkat Utara  ", notes="Pintu masuk"
        )
        assert device.pk is not None
        assert device.tenant_id == tenant.pk
        assert device.name == "Perangkat Utara"
        assert device.notes == "Pintu masuk"
        assert device.is_active is True
        assert device.code.startswith("DEV-")
        suffix = device.code[4:]
        assert suffix == suffix.upper()
        assert len(suffix) >= 6
        assert suffix.isalnum()
        assert device.token_hash == hash_device_token(raw)
        assert device.token_last4 == raw[-4:]
        assert len(device.token_last4) == 4
        assert device.token_hash != raw
        stored_values = [
            value
            for field in AttendanceDevice._meta.concrete_fields
            for value in [getattr(device, field.attname)]
        ]
        assert raw not in stored_values

    def test_raw_token_not_in_audit_log(self, tenant):
        _device, raw = create_device(tenant, name="Perangkat Audit")
        logs = list(TenantAuditLog.objects.values())
        assert logs
        assert all(raw not in repr(log) for log in logs)

    def test_codes_are_unique_globally(self, tenant):
        codes = set()
        for index in range(15):
            device, _raw = create_device(tenant, name=f"Perangkat {index}")
            codes.add(device.code)
        assert len(codes) == 15

    def test_name_required(self, tenant):
        for name in ("", "   ", None):
            with pytest.raises(ValidationError) as exc:
                create_device(tenant, name=name)
            assert "Nama perangkat wajib diisi." in str(exc.value)

    def test_name_unique_case_insensitive_per_tenant(self, tenant, other_tenant):
        create_device(tenant, name="Pintu Utara")
        with pytest.raises(ValidationError) as exc:
            create_device(tenant, name="  pintu utara ")
        assert "Nama perangkat sudah digunakan di tenant ini." in str(exc.value)
        other, _user = other_tenant
        device, _raw = create_device(other, name="pintu utara")
        assert device.pk is not None

    def test_rotate_token_revokes_old_token(self, tenant, device_with_token, features):
        device, old_raw = device_with_token
        assert verify_device_credentials(device.code, old_raw).pk == device.pk

        new_raw = rotate_device_token(device)
        device.refresh_from_db()
        assert new_raw != old_raw
        assert device.token_hash == hash_device_token(new_raw)
        assert device.token_last4 == new_raw[-4:]
        with pytest.raises(DeviceAuthError) as exc:
            verify_device_credentials(device.code, old_raw)
        assert exc.value.status_code == 401
        assert verify_device_credentials(device.code, new_raw).pk == device.pk

    def test_set_device_active(self, device):
        assert set_device_active(device, False).is_active is False
        device.refresh_from_db()
        assert device.is_active is False
        assert set_device_active(device, True).is_active is True
        device.refresh_from_db()
        assert device.is_active is True


class TestVerifyDeviceCredentials:
    def test_success_returns_device_with_tenant(self, device_with_token, features):
        device, raw = device_with_token
        verified = verify_device_credentials(device.code, raw)
        assert verified.pk == device.pk
        assert verified.tenant_id == device.tenant_id

    def test_unknown_code_or_empty_credentials_401(self, device_with_token):
        device, raw = device_with_token
        cases = [
            ("", raw),
            ("   ", raw),
            (device.code, ""),
            (device.code, "   "),
            (device.code, None),
            (None, raw),
            ("DEV-TIDAK-ADA", raw),
            (device.code, "token-salah"),
        ]
        for code, token in cases:
            with pytest.raises(DeviceAuthError) as exc:
                verify_device_credentials(code, token)
            assert exc.value.status_code == 401
            assert str(exc.value) == "Kredensial perangkat tidak valid."

    def test_wrong_token_message_does_not_leak_secret(self, device_with_token):
        device, raw = device_with_token
        with pytest.raises(DeviceAuthError) as exc:
            verify_device_credentials(device.code, "salah-" + raw)
        message = str(exc.value)
        assert raw not in message
        assert device.token_hash not in message
        assert device.code not in message

    def test_inactive_device_403(self, device_with_token):
        device, raw = device_with_token
        set_device_active(device, False)
        with pytest.raises(DeviceAuthError) as exc:
            verify_device_credentials(device.code, raw)
        assert exc.value.status_code == 403
        assert str(exc.value) == "Perangkat tidak diizinkan."

    def test_feature_disabled_403(self, tenant, device_with_token):
        device, raw = device_with_token
        Subscription.objects.filter(tenant=tenant).update(
            status=Subscription.Status.CANCELLED
        )
        with pytest.raises(DeviceAuthError) as exc:
            verify_device_credentials(device.code, raw)
        assert exc.value.status_code == 403
        assert str(exc.value) == "Perangkat tidak diizinkan."
        assert raw not in str(exc.value)


class TestParseEventPayload:
    def test_valid_payload_parses_datetime_and_normalizes_optional(self):
        payload = _payload()
        events = parse_event_payload(payload)
        assert len(events) == 1
        event = events[0]
        assert event["device_log_id"] == "log-1"
        assert event["device_user_id"] == "12"
        assert event["direction"] == "in"
        assert event["verification_mode"] == "fingerprint"
        assert event["occurred_at"].tzinfo is not None
        assert event["occurred_at"].utcoffset() is not None
        assert event["occurred_at"].isoformat() == "2026-01-06T08:00:00+07:00"

    def test_verification_mode_optional(self):
        item = _payload()["events"][0]
        item.pop("verification_mode")
        events = parse_event_payload({"events": [item]})
        assert events[0]["verification_mode"] == ""

    def test_utc_z_suffix_accepted(self):
        events = parse_event_payload(
            _payload(occurred_at="2026-01-06T01:00:00Z", direction="out")
        )
        assert events[0]["direction"] == "out"
        assert events[0]["occurred_at"].utcoffset() == timedelta(0)

    def test_payload_shape_errors(self):
        for payload in (
            None,
            [],
            "bukan objek",
            {},
            {"events": None},
            {"events": "satu"},
            {"events": []},
        ):
            with pytest.raises(AttendancePayloadError):
                parse_event_payload(payload)

    def test_events_must_be_list_of_dicts(self):
        with pytest.raises(AttendancePayloadError):
            parse_event_payload({"events": ["bukan-dict"]})
        with pytest.raises(AttendancePayloadError):
            parse_event_payload({"events": [1]})

    def test_requires_1_to_500_events(self):
        single = _payload()["events"][0]
        events_500 = []
        for index in range(500):
            events_500.append({**single, "device_log_id": f"log-{index}"})
        assert len(parse_event_payload({"events": events_500})) == 500

        events_501 = events_500 + [{**single, "device_log_id": "log-500"}]
        with pytest.raises(AttendancePayloadError) as exc:
            parse_event_payload({"events": events_501})
        assert "500" in str(exc.value)

    @pytest.mark.parametrize("field", ["device_log_id", "device_user_id"])
    def test_required_string_fields(self, field):
        for value in (None, "", "   ", 123, ["x"]):
            with pytest.raises(AttendancePayloadError):
                parse_event_payload(_payload(**{field: value}))

    def test_required_fields_missing(self):
        for field in ("device_log_id", "device_user_id", "occurred_at", "direction"):
            item = _payload()["events"][0]
            item.pop(field)
            with pytest.raises(AttendancePayloadError):
                parse_event_payload({"events": [item]})

    def test_direction_must_be_in_or_out(self):
        for direction in ("IN", "masuk", "", None, 1):
            with pytest.raises(AttendancePayloadError):
                parse_event_payload(_payload(direction=direction))

    @pytest.mark.parametrize(
        "occurred_at",
        [
            "2026-01-06T08:00:00",
            "2026-01-06",
            "bukan-waktu",
            "",
            None,
            123,
            "2026-01-06T08:00:00+07:00+07:00",
        ],
    )
    def test_occurred_at_requires_iso_with_offset(self, occurred_at):
        with pytest.raises(AttendancePayloadError):
            parse_event_payload(_payload(occurred_at=occurred_at))

    def test_verification_mode_must_be_string_when_present(self):
        for value in (123, ["fingerprint"], {"a": 1}, True):
            with pytest.raises(AttendancePayloadError):
                parse_event_payload(_payload(verification_mode=value))


class TestIngestAttendanceEvents:
    def test_event_without_identity_has_no_worker(self, device):
        events = parse_event_payload(_payload())
        result = ingest_attendance_events(device, events)
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}
        event = AttendanceEvent.objects.get()
        assert event.tenant_id == device.tenant_id
        assert event.device_id == device.pk
        assert event.worker is None
        assert event.is_late is False
        assert event.device_user_id == "12"
        assert event.direction == AttendanceEvent.Direction.IN
        assert event.verification_mode == "fingerprint"

    def test_ingest_updates_last_seen_and_received_at(self, device):
        received_at = datetime(2026, 1, 10, 12, 30, tzinfo=UTC)
        result = ingest_attendance_events(
            device, parse_event_payload(_payload()), received_at=received_at
        )
        assert result["accepted"] == 1
        device.refresh_from_db()
        assert device.last_seen_at == received_at
        event = AttendanceEvent.objects.get()
        assert event.received_at == received_at

    def test_ingest_idempotent_duplicates_do_not_change_data(self, device):
        events = parse_event_payload(_payload())
        first = ingest_attendance_events(device, events)
        assert first == {"accepted": 1, "duplicates": 0, "late": 0}

        changed = parse_event_payload(
            _payload(direction="out", occurred_at="2026-01-07T17:00:00+07:00")
        )
        second = ingest_attendance_events(device, changed)
        assert second == {"accepted": 0, "duplicates": 1, "late": 0}
        assert AttendanceEvent.objects.count() == 1
        event = AttendanceEvent.objects.get()
        assert event.direction == AttendanceEvent.Direction.IN
        assert (
            timezone.localtime(event.occurred_at).isoformat()
            == "2026-01-06T08:00:00+07:00"
        )

    def test_batch_counts_accepted_and_duplicates(self, device):
        events = parse_event_payload(
            {
                "events": [
                    _payload(device_log_id="log-1")["events"][0],
                    _payload(device_log_id="log-2")["events"][0],
                ]
            }
        )
        first = ingest_attendance_events(device, events)
        assert first == {"accepted": 2, "duplicates": 0, "late": 0}
        second = ingest_attendance_events(device, events)
        assert second == {"accepted": 0, "duplicates": 2, "late": 0}
        assert AttendanceEvent.objects.count() == 2

    def test_rejects_empty_or_malformed_batch_early(self, device):
        for events in ([], None, "bukan-list", {"events": []}, [{}]):
            with pytest.raises(AttendancePayloadError):
                ingest_attendance_events(device, events)
        assert AttendanceEvent.objects.count() == 0

    def test_invalid_item_rejects_whole_batch_without_saving(self, device):
        valid = _payload()["events"][0]
        invalid = _payload(device_log_id="")["events"][0]
        with pytest.raises(AttendancePayloadError):
            ingest_attendance_events(device, [valid, invalid])
        assert AttendanceEvent.objects.count() == 0

    def test_event_with_active_identity_gets_worker(self, tenant, worker, device):
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        result = ingest_attendance_events(device, parse_event_payload(_payload()))
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}
        event = AttendanceEvent.objects.get()
        assert event.worker_id == worker.pk
        assert event.is_late is False

    def test_inactive_identity_is_ignored(self, tenant, worker, device):
        identity = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        toggle_worker_identity(identity, False)
        identity.refresh_from_db()
        assert identity.is_active is False
        ingest_attendance_events(device, parse_event_payload(_payload()))
        assert AttendanceEvent.objects.get().worker is None

    def test_identity_toggle_returns_and_persists(self, tenant, worker, device):
        identity = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        toggled = toggle_worker_identity(identity, True)
        assert toggled.is_active is True
        toggled = toggle_worker_identity(identity, False)
        assert toggled.is_active is False
        identity.refresh_from_db()
        assert identity.is_active is False

    def test_locked_period_event_marked_late_and_counted(self, tenant, worker, schedule, device):
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        result = ingest_attendance_events(device, parse_event_payload(_payload()))
        assert result == {"accepted": 1, "duplicates": 0, "late": 1}
        event = AttendanceEvent.objects.get()
        assert event.worker_id == worker.pk
        assert event.is_late is True

    def test_event_outside_locked_period_not_late(self, tenant, worker, schedule, device):
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        result = ingest_attendance_events(
            device,
            parse_event_payload(_payload(occurred_at="2026-01-13T08:00:00+07:00")),
        )
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}
        assert AttendanceEvent.objects.get().is_late is False

    def test_open_period_event_not_late(self, tenant, worker, schedule, device):
        PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 11),
            status=PayPeriod.Status.OPEN,
        )
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        result = ingest_attendance_events(device, parse_event_payload(_payload()))
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}
        assert AttendanceEvent.objects.get().is_late is False

    def test_local_date_at_utc_boundary_determines_late(self, tenant, worker, schedule, device):
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        # 2026-01-04 18:30 UTC == 2026-01-05 01:30 Asia/Jakarta (inside locked period)
        in_period = parse_event_payload(
            _payload(
                device_log_id="log-boundary-in",
                occurred_at="2026-01-04T18:30:00+00:00",
            )
        )
        # 2026-01-11 17:30 UTC == 2026-01-12 00:30 Asia/Jakarta (outside)
        outside = parse_event_payload(
            _payload(
                device_log_id="log-boundary-out",
                occurred_at="2026-01-11T17:30:00+00:00",
            )
        )
        result = ingest_attendance_events(device, in_period + outside)
        assert result == {"accepted": 2, "duplicates": 0, "late": 1}
        assert AttendanceEvent.objects.get(device_log_id="log-boundary-in").is_late is True
        assert AttendanceEvent.objects.get(device_log_id="log-boundary-out").is_late is False

    def test_duplicate_does_not_count_late_again(self, tenant, worker, schedule, device):
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        events = parse_event_payload(_payload())
        assert ingest_attendance_events(device, events) == {
            "accepted": 1,
            "duplicates": 0,
            "late": 1,
        }
        assert ingest_attendance_events(device, events) == {
            "accepted": 0,
            "duplicates": 1,
            "late": 0,
        }

    def test_mixed_batch_late_counts_only_new_late(self, tenant, worker, schedule, device):
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        first = _payload(device_log_id="late-1")["events"][0]
        second = _payload(device_log_id="late-2")["events"][0]
        result = ingest_attendance_events(
            device, parse_event_payload({"events": [first, second]})
        )
        assert result == {"accepted": 2, "duplicates": 0, "late": 2}

    def test_locked_period_of_other_schedule_does_not_mark_late(
        self, tenant, worker, schedule, device
    ):
        other_schedule = PaySchedule.objects.create(
            tenant=tenant,
            name="Bulanan",
            frequency=PaySchedule.Frequency.MONTHLY,
            anchor_date=date(2026, 1, 1),
        )
        _locked_period(tenant, other_schedule, date(2026, 1, 1), date(2026, 1, 31))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        result = ingest_attendance_events(device, parse_event_payload(_payload()))
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}

    def test_authenticate_and_ingest_success_and_errors(
        self, device_with_token, features
    ):
        device, raw = device_with_token
        result = authenticate_and_ingest(device.code, raw, _payload())
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}
        device.refresh_from_db()
        assert device.last_seen_at is not None

        with pytest.raises(DeviceAuthError) as exc:
            authenticate_and_ingest(device.code, "token-salah", _payload())
        assert exc.value.status_code == 401
        assert AttendanceEvent.objects.count() == 1

        before = device.last_seen_at
        with pytest.raises(AttendancePayloadError):
            authenticate_and_ingest(device.code, raw, {"events": []})
        device.refresh_from_db()
        assert device.last_seen_at == before
        assert AttendanceEvent.objects.count() == 1

    def test_tenant_isolation_for_ingest(self, tenant, worker, schedule, device, other_tenant):
        other, _user = other_tenant
        other_schedule = PaySchedule.objects.create(
            tenant=other,
            name="Mingguan",
            frequency=PaySchedule.Frequency.WEEKLY,
            anchor_date=date(2026, 1, 5),
        )
        _locked_period(other, other_schedule, date(2026, 1, 5), date(2026, 1, 11))
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="12"
        )
        result = ingest_attendance_events(device, parse_event_payload(_payload()))
        assert result == {"accepted": 1, "duplicates": 0, "late": 0}
        event = AttendanceEvent.objects.get()
        assert event.tenant_id == tenant.pk
        assert event.worker_id == worker.pk


class TestWorkerDeviceIdentity:
    def test_backfills_unmapped_events_and_marks_locked_late(
        self, tenant, worker, schedule, device
    ):
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        ingest_attendance_events(
            device,
            parse_event_payload(
                {
                    "events": [
                        _payload(device_log_id="a", device_user_id="u1")["events"][0],
                        _payload(
                            device_log_id="b",
                            device_user_id="u1",
                            occurred_at="2026-01-20T08:00:00+07:00",
                        )["events"][0],
                        _payload(device_log_id="c", device_user_id="u2")["events"][0],
                    ]
                }
            ),
        )
        identity = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id=" u1 "
        )
        assert identity.device_user_id == "u1"
        assert identity.is_active is True

        event_a = AttendanceEvent.objects.get(device_log_id="a")
        assert event_a.worker_id == worker.pk
        assert event_a.is_late is True
        event_b = AttendanceEvent.objects.get(device_log_id="b")
        assert event_b.worker_id == worker.pk
        assert event_b.is_late is False
        event_c = AttendanceEvent.objects.get(device_log_id="c")
        assert event_c.worker is None

    def test_backfill_preserves_existing_is_late_true(self, tenant, worker, schedule, device):
        event = AttendanceEvent.objects.create(
            tenant=tenant,
            device=device,
            device_user_id="u1",
            occurred_at=datetime(2026, 1, 20, 8, 0, tzinfo=UTC),
            direction=AttendanceEvent.Direction.IN,
            device_log_id="already-late",
            is_late=True,
        )
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        event.refresh_from_db()
        assert event.worker_id == worker.pk
        assert event.is_late is True

    def test_backfill_does_not_touch_events_with_existing_worker(
        self, tenant, worker, schedule, device
    ):
        other_worker = Worker.objects.create(
            tenant=tenant,
            full_name="Pekerja Lain",
            pay_type=Worker.PayType.DAILY,
            daily_rate="100000",
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        )
        _locked_period(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))
        mapped_event = AttendanceEvent.objects.create(
            tenant=tenant,
            device=device,
            device_user_id="u1",
            occurred_at=datetime(2026, 1, 6, 8, 0, tzinfo=UTC),
            direction=AttendanceEvent.Direction.IN,
            device_log_id="mapped",
            worker=other_worker,
            is_late=False,
        )
        unmapped_event = AttendanceEvent.objects.create(
            tenant=tenant,
            device=device,
            device_user_id="u1",
            occurred_at=datetime(2026, 1, 6, 9, 0, tzinfo=UTC),
            direction=AttendanceEvent.Direction.IN,
            device_log_id="unmapped",
        )
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        mapped_event.refresh_from_db()
        unmapped_event.refresh_from_db()
        assert mapped_event.worker_id == other_worker.pk
        assert mapped_event.is_late is False
        assert unmapped_event.worker_id == worker.pk
        assert unmapped_event.is_late is True

    def test_backfill_does_not_touch_other_device_or_tenant(
        self, tenant, worker, schedule, device, other_tenant
    ):
        other, _user = other_tenant
        other_device, _raw = create_device(other, name="Perangkat Lain")
        other_event = AttendanceEvent.objects.create(
            tenant=other,
            device=other_device,
            device_user_id="u1",
            occurred_at=datetime(2026, 1, 6, 8, 0, tzinfo=UTC),
            direction=AttendanceEvent.Direction.IN,
            device_log_id="other-tenant",
        )
        second_device, _raw2 = create_device(tenant, name="Perangkat Kedua")
        second_event = AttendanceEvent.objects.create(
            tenant=tenant,
            device=second_device,
            device_user_id="u1",
            occurred_at=datetime(2026, 1, 6, 8, 0, tzinfo=UTC),
            direction=AttendanceEvent.Direction.IN,
            device_log_id="other-device",
        )
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        other_event.refresh_from_db()
        second_event.refresh_from_db()
        assert other_event.worker is None
        assert second_event.worker is None

    def test_existing_mapped_event_unchanged_after_identity_deactivated(
        self, tenant, worker, schedule, device
    ):
        identity = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        ingest_attendance_events(
            device, parse_event_payload(_payload(device_user_id="u1"))
        )
        first_event = AttendanceEvent.objects.get(device_log_id="log-1")
        toggle_worker_identity(identity, False)
        ingest_attendance_events(
            device,
            parse_event_payload(_payload(device_log_id="log-2", device_user_id="u1")),
        )
        first_event.refresh_from_db()
        assert first_event.worker_id == worker.pk
        assert AttendanceEvent.objects.get(device_log_id="log-2").worker is None

    def test_validation_rejects_cross_tenant_worker_and_device(
        self, tenant, worker, device, other_tenant
    ):
        other, _user = other_tenant
        other_schedule = PaySchedule.objects.create(
            tenant=other,
            name="Jadwal Lain",
            frequency=PaySchedule.Frequency.WEEKLY,
            anchor_date=date(2026, 1, 5),
        )
        other_worker = Worker.objects.create(
            tenant=other,
            full_name="Pekerja Tenant Lain",
            pay_type=Worker.PayType.DAILY,
            daily_rate="100000",
            pay_schedule=other_schedule,
            start_date=date(2026, 1, 1),
        )
        other_device, _raw = create_device(other, name="Perangkat Tenant Lain")

        with pytest.raises(ValidationError):
            create_worker_identity(
                tenant, worker=other_worker, device=device, device_user_id="u1"
            )
        with pytest.raises(ValidationError):
            create_worker_identity(
                tenant, worker=worker, device=other_device, device_user_id="u1"
            )
        with pytest.raises(ValidationError):
            create_worker_identity(
                other, worker=worker, device=other_device, device_user_id="u1"
            )
        assert WorkerDeviceIdentity.objects.count() == 0

    def test_validation_requires_device_user_id(self, tenant, worker, device):
        for value in ("", "   ", None):
            with pytest.raises(ValidationError):
                create_worker_identity(
                    tenant, worker=worker, device=device, device_user_id=value
                )
        assert WorkerDeviceIdentity.objects.count() == 0

    def test_device_user_id_unique_per_device(self, tenant, worker, device, schedule):
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        other_worker = Worker.objects.create(
            tenant=tenant,
            full_name="Pekerja Dua",
            pay_type=Worker.PayType.DAILY,
            daily_rate="100000",
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        )
        with pytest.raises(ValidationError):
            create_worker_identity(
                tenant, worker=other_worker, device=device, device_user_id="u1"
            )

    def test_worker_unique_per_device_but_allowed_multiple_devices(
        self, tenant, worker, device
    ):
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        with pytest.raises(ValidationError):
            create_worker_identity(
                tenant, worker=worker, device=device, device_user_id="u2"
            )
        second_device, _raw = create_device(tenant, name="Perangkat Kedua")
        identity = create_worker_identity(
            tenant, worker=worker, device=second_device, device_user_id="u2"
        )
        assert identity.pk is not None

    def test_same_device_user_id_allowed_on_other_device(self, tenant, worker, device):
        second_device, _raw = create_device(tenant, name="Perangkat Kedua")
        first = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        second = create_worker_identity(
            tenant, worker=worker, device=second_device, device_user_id="u1"
        )
        assert first.pk != second.pk
        assert WorkerDeviceIdentity.objects.count() == 2
