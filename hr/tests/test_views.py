"""Test view HTML modul HR."""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from hr.access import HR_FEATURE_MESSAGE, HR_FORBIDDEN_MESSAGE
from hr.attendance import (
    DeviceAuthError,
    create_device,
    create_worker_identity,
    ingest_attendance_events,
    verify_device_credentials,
)
from hr.models import (
    AttendanceDevice,
    AttendanceEvent,
    PaySchedule,
    Worker,
    WorkerDeviceIdentity,
)
from tenancy.models import Membership, Tenant, TenantAuditLog

pytestmark = pytest.mark.django_db

User = get_user_model()

OWNER_ADMIN_ROUTES = (
    "hr-schedule-list",
    "hr-schedule-create",
    "hr-worker-list",
    "hr-worker-create",
    "hr-device-list",
    "hr-device-create",
    "hr-component-settings",
)
ALL_ROUTES = ("hr-dashboard",) + OWNER_ADMIN_ROUTES


# ---------- helper ----------

def make_schedule(tenant, name="Mingguan", frequency="weekly",
                  anchor=None):
    return PaySchedule.objects.create(
        tenant=tenant, name=name, frequency=frequency,
        anchor_date=anchor or date(2026, 12, 1),
    )


def make_worker(tenant, schedule, name="Budi Santoso", code="K-001", **kwargs):
    kwargs.setdefault("start_date", date(2026, 11, 1))
    kwargs.setdefault("pay_type", "daily")
    kwargs.setdefault("daily_rate", Decimal("50000"))
    return Worker.objects.create(
        tenant=tenant, full_name=name, employee_code=code,
        pay_schedule=schedule, **kwargs,
    )


def _read_count(tenant, object_type="hr.worker"):
    return TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        action=TenantAuditLog.Action.READ,
        object_type=object_type,
    ).count()


# ---------- fixtures ----------

@pytest.fixture
def client():
    return Client()


@pytest.fixture
def manager(make_member):
    return make_member("manajer@hifa", Membership.Role.MANAGER)


@pytest.fixture
def operator(make_member):
    return make_member("operator@hifa", Membership.Role.OPERATOR)


@pytest.fixture
def viewer(make_member):
    return make_member("pembaca@hifa", Membership.Role.VIEWER)


@pytest.fixture
def no_feature_user(owner, plan):
    """Pengguna tenant tanpa subscription: fitur HR tidak aktif."""
    tenant = Tenant.objects.create(
        name="Tanpa HR", slug="tanpa-hr",
        status=Tenant.Status.ACTIVE, email=owner.email,
    )
    user = User.objects.create_user(
        email="pemilik-tanpa-hr@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    return user


# ---------- gating fitur & peran ----------

class TestAccessGating:
    def test_feature_disabled_403_every_route(self, client, no_feature_user):
        client.force_login(no_feature_user)
        for route in ALL_ROUTES:
            response = client.get(reverse(route))
            assert response.status_code == 403, route
            assert HR_FEATURE_MESSAGE in response.content.decode()

    def test_operator_forbidden(self, client, operator):
        client.force_login(operator)
        for route in ALL_ROUTES:
            response = client.get(reverse(route))
            assert response.status_code == 403, route
            assert HR_FORBIDDEN_MESSAGE in response.content.decode()

    def test_viewer_forbidden(self, client, viewer):
        client.force_login(viewer)
        for route in ALL_ROUTES:
            response = client.get(reverse(route))
            assert response.status_code == 403, route

    def test_manager_dashboard_without_wage_metrics(self, client, manager):
        client.force_login(manager)
        response = client.get(reverse("hr-dashboard"))
        assert response.status_code == 200
        assert response.context["is_wage_manager"] is False
        assert "advance_balance_total" not in response.context

    def test_manager_denied_owner_routes(self, client, manager):
        client.force_login(manager)
        for route in OWNER_ADMIN_ROUTES:
            response = client.get(reverse(route))
            assert response.status_code == 403, route

    def test_owner_all_routes_ok(self, client, tenant, owner):
        client.force_login(owner)
        for route in ALL_ROUTES:
            response = client.get(reverse(route))
            assert response.status_code == 200, route

    def test_owner_dashboard_wage_metrics(self, client, tenant, owner):
        from hr.advances import create_advance

        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        create_advance(
            tenant, worker=worker, principal_amount=Decimal("40000"),
            installment_amount=Decimal("10000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=owner,
        )
        response = client.get(reverse("hr-dashboard"))
        assert response.context["is_wage_manager"] is True
        assert response.context["advance_balance_total"] == Decimal("40000.00")


# ---------- isolasi tenant ----------

class TestTenantIsolation:
    def test_other_tenant_objects_404(
        self, client, tenant, owner, other_tenant
    ):
        other, _user = other_tenant
        client.force_login(owner)
        sched = make_schedule(other, name="Jadwal B")
        worker = make_worker(other, sched, name="Worker B", code="B-001")
        device, _raw = create_device(other, name="Perangkat B")
        identity = create_worker_identity(
            other, worker=worker, device=device, device_user_id="u1"
        )

        assert client.get(
            reverse("hr-schedule-update", args=[sched.pk])
        ).status_code == 404
        assert client.get(
            reverse("hr-worker-update", args=[worker.pk])
        ).status_code == 404
        assert client.get(
            reverse("hr-device-detail", args=[device.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-device-rotate-token", args=[device.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-device-toggle", args=[device.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-device-identity-create", args=[device.pk]),
            {"worker": worker.pk, "device_user_id": "u2"},
        ).status_code == 404
        assert client.post(
            reverse("hr-device-identity-toggle", args=[identity.pk])
        ).status_code == 404


# ---------- CRUD jadwal ----------

class TestScheduleViews:
    def test_create_duplicate_name_case_insensitive(self, client, tenant, owner):
        client.force_login(owner)
        make_schedule(tenant, name="Mingguan")
        response = client.post(
            reverse("hr-schedule-create"),
            {"name": "mingguan", "frequency": "weekly",
             "anchor_date": "2026-12-01"},
        )
        assert response.status_code == 200
        assert PaySchedule.objects.filter(tenant=tenant).count() == 1
        assert "sudah digunakan" in response.content.decode()

    def test_create_and_update(self, client, tenant, owner):
        client.force_login(owner)
        response = client.post(
            reverse("hr-schedule-create"),
            {"name": "Bulanan", "frequency": "monthly",
             "anchor_date": "2026-01-01"},
        )
        assert response.status_code == 302
        assert response["Location"] == reverse("hr-schedule-list")
        sched = PaySchedule.objects.get(tenant=tenant, name="Bulanan")

        response = client.post(
            reverse("hr-schedule-update", args=[sched.pk]),
            {"name": "Bulanan Finale", "frequency": "monthly",
             "anchor_date": "2026-01-01", "is_active": "on"},
        )
        assert response.status_code == 302
        sched.refresh_from_db()
        assert sched.name == "Bulanan Finale"


# ---------- CRUD pekerja ----------

class TestWorkerViews:
    def test_create_form_has_schedule_options(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        response = client.get(reverse("hr-worker-create"))
        form = response.context["form"]
        pks = set(
            form.fields["pay_schedule"].queryset.values_list("pk", flat=True)
        )
        assert sched.pk in pks
        assert "daily_rate" in form.fields

    def test_create_post(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        response = client.post(
            reverse("hr-worker-create"),
            {"full_name": "Budi", "employee_code": "K-009",
             "pay_type": "daily", "daily_rate": "50000",
             "pay_schedule": sched.pk, "start_date": "2026-11-01",
             "is_active": "on"},
        )
        assert response.status_code == 302
        worker = Worker.objects.get(tenant=tenant, employee_code="K-009")
        assert worker.full_name == "Budi"

    def test_schedule_change_blocked_with_draft(
        self, client, tenant, owner
    ):
        from hr.models import PayPeriod, PayrollItem, PayrollRun

        client.force_login(owner)
        old = make_schedule(tenant, name="Lama")
        new = make_schedule(tenant, name="Baru")
        worker = make_worker(tenant, old, code="K-003")
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=old,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        run = PayrollRun.objects.create(
            tenant=tenant, period=period, status="draft"
        )
        PayrollItem.objects.create(
            tenant=tenant, payroll_run=run, worker=worker,
            worker_name=worker.full_name,
            employee_code=worker.employee_code, pay_type=worker.pay_type,
        )
        response = client.post(
            reverse("hr-worker-update", args=[worker.pk]),
            {"full_name": worker.full_name,
             "employee_code": worker.employee_code, "pay_type": "daily",
             "daily_rate": "50000", "pay_schedule": new.pk,
             "start_date": "2026-11-01", "is_active": "on"},
        )
        assert response.status_code == 200
        worker.refresh_from_db()
        assert worker.pay_schedule_id == old.pk
        assert "tidak dapat diubah" in response.content.decode()

    def test_list_records_read(self, client, tenant, owner):
        client.force_login(owner)
        before = _read_count(tenant)
        response = client.get(reverse("hr-worker-list"))
        assert response.status_code == 200
        assert _read_count(tenant) == before + 1
        log = TenantAuditLog.objects.filter(
            tenant_key=tenant.pk, object_type="hr.worker"
        ).latest("id")
        assert log.action == TenantAuditLog.Action.READ
        assert log.source == TenantAuditLog.Source.WEB

    def test_form_gets_record_read(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        before = _read_count(tenant)
        client.get(reverse("hr-worker-create"))
        client.get(reverse("hr-worker-update", args=[worker.pk]))
        assert _read_count(tenant) == before + 2

    def test_denied_access_records_no_read(
        self, client, tenant, owner, manager
    ):
        client.force_login(manager)
        before = _read_count(tenant)
        response = client.get(reverse("hr-worker-list"))
        assert response.status_code == 403
        assert _read_count(tenant) == before


# ---------- perangkat ----------

class TestDeviceViews:
    def test_create_shows_token_once(self, client, tenant, owner):
        client.force_login(owner)
        response = client.post(
            reverse("hr-device-create"),
            {"name": "Pintu Utama", "notes": "catatan"},
        )
        assert response.status_code == 200
        device = AttendanceDevice.objects.get(
            tenant=tenant, name="Pintu Utama"
        )
        new_token = response.context["new_token"]
        assert new_token
        assert new_token in response.content.decode()

        follow_up = client.get(
            reverse("hr-device-detail", args=[device.pk])
        )
        assert follow_up.status_code == 200
        assert follow_up.context["new_token"] is None
        assert new_token not in follow_up.content.decode()

    def test_rotate_token(self, client, tenant, owner):
        client.force_login(owner)
        device, old_raw = create_device(tenant, name="Pintu")
        response = client.post(
            reverse("hr-device-rotate-token", args=[device.pk])
        )
        assert response.status_code == 200
        new_token = response.context["new_token"]
        assert new_token and new_token != old_raw
        assert new_token in response.content.decode()

        with pytest.raises(DeviceAuthError):
            verify_device_credentials(device.code, old_raw)
        verified = verify_device_credentials(device.code, new_token)
        assert verified.pk == device.pk

    def test_toggle(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu")
        response = client.post(
            reverse("hr-device-toggle", args=[device.pk])
        )
        assert response.status_code == 302
        device.refresh_from_db()
        assert device.is_active is False

    def test_identity_create_backfills_events(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu")
        ingest_attendance_events(device, [{
            "device_log_id": "log-x",
            "device_user_id": "u1",
            "occurred_at": "2026-12-02T08:00:00+07:00",
            "direction": "in",
            "verification_mode": "face",
        }])
        event = AttendanceEvent.objects.get(tenant=tenant)
        assert event.worker is None

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched, code="K-002")
        response = client.post(
            reverse("hr-device-identity-create", args=[device.pk]),
            {"worker": worker.pk, "device_user_id": "u1"},
        )
        assert response.status_code == 302
        identity = WorkerDeviceIdentity.objects.get(
            tenant=tenant, device=device
        )
        assert identity.worker == worker
        event.refresh_from_db()
        assert event.worker == worker

    def test_identity_create_cross_tenant_rejected(
        self, client, tenant, owner, other_tenant
    ):
        other, _user = other_tenant
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu")
        sched = make_schedule(other, name="Jadwal B")
        worker_b = make_worker(other, sched, name="Worker B", code="B-001")
        response = client.post(
            reverse("hr-device-identity-create", args=[device.pk]),
            {"worker": worker_b.pk, "device_user_id": "u1"},
        )
        assert response.status_code == 302
        assert not WorkerDeviceIdentity.objects.filter(
            tenant=tenant
        ).exists()

    def test_identity_toggle(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu")
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        identity = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        response = client.post(
            reverse("hr-device-identity-toggle", args=[identity.pk])
        )
        assert response.status_code == 302
        identity.refresh_from_db()
        assert identity.is_active is False

    def test_rotate_token_message_sebut_perangkat(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu Utama")
        response = client.post(
            reverse("hr-device-rotate-token", args=[device.pk])
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "Token perangkat Pintu Utama berhasil diperbarui" in html
        assert "Salin token baru" in html

    def test_toggle_message_sebut_perangkat(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu Utama")
        response = client.post(
            reverse("hr-device-toggle", args=[device.pk]), follow=True
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "Perangkat Pintu Utama berhasil dinonaktifkan" in html

    def test_identity_create_message_sebut_perangkat(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu Utama")
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched, code="K-010")
        response = client.post(
            reverse("hr-device-identity-create", args=[device.pk]),
            {"worker": worker.pk, "device_user_id": "u10"},
            follow=True,
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "Pemetaan identitas perangkat Pintu Utama berhasil disimpan" in html

    def test_identity_toggle_message_sebut_perangkat(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu Utama")
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        identity = create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u11"
        )
        response = client.post(
            reverse("hr-device-identity-toggle", args=[identity.pk]),
            follow=True,
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert (
            "Pemetaan identitas perangkat Pintu Utama berhasil dinonaktifkan"
            in html
        )

    def test_actions_require_post(self, client, tenant, owner):
        client.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu")
        for name, args in (
            ("hr-device-rotate-token", [device.pk]),
            ("hr-device-toggle", [device.pk]),
            ("hr-device-identity-create", [device.pk]),
        ):
            assert client.get(reverse(name, args=args)).status_code == 405

    def test_csrf_enforced_on_post(self, tenant, owner):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(owner)
        device, _raw = create_device(tenant, name="Pintu")
        response = strict.post(
            reverse("hr-device-toggle", args=[device.pk])
        )
        assert response.status_code == 403


# ---------- pengaturan komponen ----------

class TestComponentSettingsViews:
    def test_get_shows_seven_flags_and_note(self, client, tenant, owner):
        client.force_login(owner)
        response = client.get(reverse("hr-component-settings"))
        assert response.status_code == 200
        assert len(response.context["form"].fields) == 7
        assert "nominal manual" in response.content.decode()

    def test_post_saves_flags(self, client, tenant, owner):
        from hr.preferences import get_hr_setting

        client.force_login(owner)
        response = client.post(
            reverse("hr-component-settings"),
            {"enable_overtime": "on", "enable_bpjs": "on"},
        )
        assert response.status_code == 302
        setting = get_hr_setting(tenant)
        assert setting.enable_overtime is True
        assert setting.enable_bpjs is True
        assert setting.enable_bonus is False

    def test_post_message_sebut_jumlah_komponen(self, client, tenant, owner):
        client.force_login(owner)
        response = client.post(
            reverse("hr-component-settings"),
            {"enable_overtime": "on", "enable_bpjs": "on"},
            follow=True,
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "2 dari 7 komponen diaktifkan" in html

@pytest.mark.parametrize(
    ("route", "create_route", "empty_title"),
    [
        ("hr-worker-list", "hr-worker-create", "Belum ada pekerja"),
        ("hr-schedule-list", "hr-schedule-create", "Belum ada jadwal gaji"),
        ("hr-device-list", "hr-device-create", "Belum ada perangkat"),
    ],
)
def test_empty_state_daftar_utama_hr_punya_cta(
    client, tenant, owner, route, create_route, empty_title
):
    client.force_login(owner)
    html = client.get(reverse(route)).content.decode()
    assert empty_title in html
    block = html.split(empty_title, 1)[1].split("</tr>", 1)[0]
    assert reverse(create_route) in block
