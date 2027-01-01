"""Test view kehadiran, koreksi, borongan, entri komponen, dan kasbon."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from hr.access import HR_FEATURE_MESSAGE, HR_FORBIDDEN_MESSAGE
from hr.attendance import create_device, create_worker_identity
from hr.models import (
    AttendanceCorrection,
    AttendanceEvent,
    EmployeeAdvance,
    PayPeriod,
    PayrollComponentEntry,
    PayrollRun,
    PaySchedule,
    PieceWorkRecord,
    Worker,
)
from tenancy.models import Membership, Tenant, TenantAuditLog

pytestmark = pytest.mark.django_db

User = get_user_model()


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


def _read_count(tenant, object_type="hr.advance"):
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
def no_feature_user(owner, plan):
    tenant = Tenant.objects.create(
        name="Tanpa HR", slug="tanpa-hr-2",
        status=Tenant.Status.ACTIVE, email=owner.email,
    )
    user = User.objects.create_user(
        email="pemilik-tanpa-hr2@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    return user


# ---------- gating ----------

class TestAccessGating:
    def test_feature_disabled_403(self, client, no_feature_user):
        client.force_login(no_feature_user)
        for route in ("hr-attendance", "hr-piecework-list", "hr-advance-list"):
            response = client.get(reverse(route))
            assert response.status_code == 403, route
            assert HR_FEATURE_MESSAGE in response.content.decode()

    def test_operator_forbidden(self, client, operator):
        client.force_login(operator)
        for route in ("hr-attendance", "hr-piecework-list", "hr-advance-list"):
            response = client.get(reverse(route))
            assert response.status_code == 403, route
            assert HR_FORBIDDEN_MESSAGE in response.content.decode()


# ---------- halaman kehadiran ----------

class TestAttendancePage:
    def test_owner_sees_lock_button_and_period_range(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        response = client.get(
            reverse("hr-attendance"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "Kunci periode" in html
        assert "01 Des 2026 – 07 Des 2026" in html

    def test_manager_sees_page_without_lock_button(
        self, client, tenant, owner, manager
    ):
        client.force_login(manager)
        sched = make_schedule(tenant)
        response = client.get(
            reverse("hr-attendance"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "Kunci periode" not in html
        assert "01 Des 2026 – 07 Des 2026" in html

    def test_default_date_falls_back_to_today(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        response = client.get(
            reverse("hr-attendance"),
            {"schedule": sched.pk, "date": "bukan-tanggal"},
        )
        assert response.status_code == 200

    def test_foreign_schedule_404(self, client, tenant, owner, other_tenant):
        other, _user = other_tenant
        client.force_login(owner)
        foreign = make_schedule(other, name="Jadwal Asing")
        response = client.get(
            reverse("hr-attendance"), {"schedule": foreign.pk}
        )
        assert response.status_code == 404

    def test_shows_recap_correction_and_unmapped_event(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        AttendanceCorrection.objects.create(
            tenant=tenant, worker=worker, date=date(2026, 12, 2),
            is_present=True, reason="lupa absen",
            status=AttendanceCorrection.Status.APPROVED,
        )
        # event belum terpetakan: identitas ada, event worker=None
        device, _raw = create_device(tenant, name="Pintu")
        create_worker_identity(
            tenant, worker=worker, device=device, device_user_id="u1"
        )
        AttendanceEvent.objects.create(
            tenant=tenant, device=device, device_log_id="log-u1",
            device_user_id="u1",
            occurred_at=timezone.make_aware(
                datetime(2026, 12, 3, 8, 0)
            ),
            direction="in", worker=None,
        )
        response = client.get(
            reverse("hr-attendance"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        html = response.content.decode()
        assert "Budi Santoso" in html
        # koreksi pending/riwayat tampil
        assert "lupa absen" in html
        # event belum terpetakan tampil
        assert "log-u1" in html


# ---------- kunci/buka periode ----------

class TestPeriodLockViews:
    def test_lock_success(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        response = client.post(
            reverse("hr-period-lock"),
            {"schedule": sched.pk, "date": "2026-12-03"},
            follow=True,
        )
        assert response.status_code == 200
        period = PayPeriod.objects.get(tenant=tenant, schedule=sched)
        assert period.status == PayPeriod.Status.LOCKED
        assert "berhasil dikunci" in response.content.decode()

    def test_lock_rejected_with_pending_correction(
        self, client, tenant, owner, manager
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        AttendanceCorrection.objects.create(
            tenant=tenant, worker=worker, date=date(2026, 12, 2),
            is_present=True, reason="pending",
            status=AttendanceCorrection.Status.PENDING,
        )
        response = client.post(
            reverse("hr-period-lock"),
            {"schedule": sched.pk, "date": "2026-12-03"},
            follow=True,
        )
        assert response.status_code == 200
        assert "koreksi pending" in response.content.decode()
        period = PayPeriod.objects.get(tenant=tenant, schedule=sched)
        assert period.status == PayPeriod.Status.OPEN

    def test_lock_manager_403(self, client, tenant, owner, manager):
        client.force_login(manager)
        sched = make_schedule(tenant)
        response = client.post(
            reverse("hr-period-lock"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        assert response.status_code == 403

    def test_unlock_success(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
            status=PayPeriod.Status.LOCKED,
        )
        response = client.post(
            reverse("hr-period-unlock"),
            {"period": period.pk},
            follow=True,
        )
        assert response.status_code == 200
        period.refresh_from_db()
        assert period.status == PayPeriod.Status.OPEN

    def test_unlock_rejected_with_draft_run(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
            status=PayPeriod.Status.LOCKED,
        )
        PayrollRun.objects.create(
            tenant=tenant, period=period, status="draft"
        )
        response = client.post(
            reverse("hr-period-unlock"),
            {"period": period.pk},
            follow=True,
        )
        assert response.status_code == 200
        assert "Hapus draf payroll" in response.content.decode()
        period.refresh_from_db()
        assert period.status == PayPeriod.Status.LOCKED

    def test_unlock_requires_post(self, client, tenant, owner):
        client.force_login(owner)
        assert client.get(reverse("hr-period-unlock")).status_code == 405


# ---------- koreksi ----------

class TestCorrectionViews:
    def _form_data(self, worker, **overrides):
        data = {
            "worker": worker.pk, "date": "2026-12-02",
            "is_present": "on", "check_in": "", "check_out": "",
            "reason": "lupa absen",
        }
        data.update(overrides)
        return data

    def test_owner_correction_immediately_approved(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        response = client.post(
            reverse("hr-correction-create"),
            self._form_data(worker),
            follow=True,
        )
        assert response.status_code == 200
        correction = AttendanceCorrection.objects.get(tenant=tenant)
        assert correction.status == AttendanceCorrection.Status.APPROVED
        assert "Kehadiran langsung dicatat." in response.content.decode()

    def test_manager_correction_pending(self, client, tenant, owner, manager):
        client.force_login(manager)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        response = client.post(
            reverse("hr-correction-create"),
            self._form_data(worker),
            follow=True,
        )
        assert response.status_code == 200
        correction = AttendanceCorrection.objects.get(tenant=tenant)
        assert correction.status == AttendanceCorrection.Status.PENDING
        assert (
            "Pengajuan koreksi dikirim untuk persetujuan."
            in response.content.decode()
        )

    def test_correction_locked_period_error(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
            status=PayPeriod.Status.LOCKED,
        )
        response = client.post(
            reverse("hr-correction-create"),
            self._form_data(worker),
        )
        assert response.status_code == 200
        assert "Periode sudah dikunci" in response.content.decode()
        assert not AttendanceCorrection.objects.filter(
            tenant=tenant
        ).exists()

    def test_approve_pending_correction(self, client, tenant, owner, manager):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        correction = AttendanceCorrection.objects.create(
            tenant=tenant, worker=worker, date=date(2026, 12, 2),
            is_present=True, reason="pending",
            status=AttendanceCorrection.Status.PENDING,
        )
        response = client.post(
            reverse("hr-correction-approve", args=[correction.pk]),
            follow=True,
        )
        assert response.status_code == 200
        correction.refresh_from_db()
        assert correction.status == AttendanceCorrection.Status.APPROVED

    def test_reject_requires_reason(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        correction = AttendanceCorrection.objects.create(
            tenant=tenant, worker=worker, date=date(2026, 12, 2),
            is_present=True, reason="pending",
            status=AttendanceCorrection.Status.PENDING,
        )
        response = client.post(
            reverse("hr-correction-reject", args=[correction.pk]),
            {"rejection_reason": ""},
            follow=True,
        )
        correction.refresh_from_db()
        assert correction.status == AttendanceCorrection.Status.PENDING
        assert "Alasan penolakan wajib diisi." in response.content.decode()

        response = client.post(
            reverse("hr-correction-reject", args=[correction.pk]),
            {"rejection_reason": "Tidak sesuai bukti"},
            follow=True,
        )
        correction.refresh_from_db()
        assert correction.status == AttendanceCorrection.Status.REJECTED
        assert correction.rejection_reason == "Tidak sesuai bukti"

    def test_approve_manager_403(self, client, tenant, owner, manager):
        client.force_login(manager)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        correction = AttendanceCorrection.objects.create(
            tenant=tenant, worker=worker, date=date(2026, 12, 2),
            is_present=True, reason="pending",
            status=AttendanceCorrection.Status.PENDING,
        )
        response = client.post(
            reverse("hr-correction-approve", args=[correction.pk])
        )
        assert response.status_code == 403

    def test_cross_tenant_correction_404(self, client, tenant, owner, other_tenant):
        other, _user = other_tenant
        client.force_login(owner)
        sched = make_schedule(other, name="Jadwal B")
        worker = make_worker(other, sched, name="Worker B", code="B-001")
        correction = AttendanceCorrection.objects.create(
            tenant=other, worker=worker, date=date(2026, 12, 2),
            is_present=True, reason="pending",
            status=AttendanceCorrection.Status.PENDING,
        )
        response = client.post(
            reverse("hr-correction-approve", args=[correction.pk])
        )
        assert response.status_code == 404


# ---------- borongan ----------

class TestPieceworkViews:
    def _form_data(self, worker, **overrides):
        data = {
            "worker": worker.pk, "work_date": "2026-12-02",
            "description": "Petik pagi", "quantity": "5",
            "unit_label": "kg", "unit_rate": "10000",
        }
        data.update(overrides)
        return data

    def test_list_filters_by_period_range(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        piece = make_worker(
            tenant, sched, name="Ceko", code="P-001",
            pay_type="piece_rate", daily_rate=Decimal("0"),
        )
        inside = PieceWorkRecord.objects.create(
            tenant=tenant, worker=piece, work_date=date(2026, 12, 2),
            description="Dalam rentang", quantity=Decimal("5"),
            unit_label="kg", unit_rate=Decimal("10000"),
            amount=Decimal("50000"),
        )
        outside = PieceWorkRecord.objects.create(
            tenant=tenant, worker=piece, work_date=date(2026, 12, 20),
            description="Luar rentang", quantity=Decimal("5"),
            unit_label="kg", unit_rate=Decimal("10000"),
            amount=Decimal("50000"),
        )
        response = client.get(
            reverse("hr-piecework-list"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        html = response.content.decode()
        assert "Dalam rentang" in html
        assert "Luar rentang" not in html
        assert inside.pk and outside.pk

    def test_create_success(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        piece = make_worker(
            tenant, sched, name="Ceko", code="P-001",
            pay_type="piece_rate", daily_rate=Decimal("0"),
        )
        response = client.post(
            reverse("hr-piecework-create"), self._form_data(piece)
        )
        assert response.status_code == 302
        record = PieceWorkRecord.objects.get(tenant=tenant)
        assert record.amount == Decimal("50000.00")

    def test_create_locked_period_error(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        piece = make_worker(
            tenant, sched, name="Ceko", code="P-001",
            pay_type="piece_rate", daily_rate=Decimal("0"),
        )
        PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
            status=PayPeriod.Status.LOCKED,
        )
        response = client.post(
            reverse("hr-piecework-create"), self._form_data(piece)
        )
        assert response.status_code == 200
        assert "Periode sudah dikunci" in response.content.decode()
        assert not PieceWorkRecord.objects.filter(tenant=tenant).exists()

    def test_update_recalculates(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        piece = make_worker(
            tenant, sched, name="Ceko", code="P-001",
            pay_type="piece_rate", daily_rate=Decimal("0"),
        )
        record = PieceWorkRecord.objects.create(
            tenant=tenant, worker=piece, work_date=date(2026, 12, 2),
            description="Petik", quantity=Decimal("5"),
            unit_label="kg", unit_rate=Decimal("10000"),
            amount=Decimal("50000"),
        )
        response = client.post(
            reverse("hr-piecework-update", args=[record.pk]),
            self._form_data(piece, quantity="10"),
        )
        assert response.status_code == 302
        record.refresh_from_db()
        assert record.amount == Decimal("100000.00")

    def test_manager_403(self, client, tenant, owner, manager):
        client.force_login(manager)
        for route in ("hr-piecework-list", "hr-piecework-create"):
            assert client.get(reverse(route)).status_code == 403


# ---------- entri komponen ----------

class TestComponentEntryViews:
    def test_list_shows_entries_only_for_selected_period(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        from hr.preferences import get_hr_setting
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        p1 = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        p2 = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 8), end_date=date(2026, 12, 14),
        )
        PayrollComponentEntry.objects.create(
            tenant=tenant, worker=worker, period=p1, component="overtime",
            entry_date=date(2026, 12, 2), quantity=Decimal("5"),
            rate=Decimal("20000"), amount=Decimal("100000"),
            description="Lembur P1",
        )
        PayrollComponentEntry.objects.create(
            tenant=tenant, worker=worker, period=p2, component="overtime",
            entry_date=date(2026, 12, 9), quantity=Decimal("5"),
            rate=Decimal("20000"), amount=Decimal("100000"),
            description="Lembur P2",
        )
        response = client.get(
            reverse("hr-component-entry-list"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        html = response.content.decode()
        assert "Lembur P1" in html
        assert "Lembur P2" not in html

    def test_create_ensures_period_on_save(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        from hr.preferences import get_hr_setting
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        response = client.post(
            reverse("hr-component-entry-create"),
            {
                "worker": worker.pk, "component": "overtime",
                "entry_date": "2026-12-02", "quantity": "5",
                "rate": "20000", "description": "Lembur",
                "schedule": sched.pk, "date": "2026-12-03",
            },
        )
        assert response.status_code == 302
        entry = PayrollComponentEntry.objects.get(tenant=tenant)
        assert entry.amount == Decimal("100000.00")
        period = entry.period
        assert (period.start_date, period.end_date) == (
            date(2026, 12, 1), date(2026, 12, 7)
        )

    def test_create_disabled_flag_invalid(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        # flag overtime mati (default)
        response = client.post(
            reverse("hr-component-entry-create"),
            {
                "worker": worker.pk, "component": "overtime",
                "entry_date": "2026-12-02", "quantity": "5",
                "rate": "20000", "description": "Lembur",
                "schedule": sched.pk, "date": "2026-12-03",
            },
        )
        assert response.status_code == 200
        assert not PayrollComponentEntry.objects.filter(
            tenant=tenant
        ).exists()

    def test_update_locked_period_error(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        from hr.preferences import get_hr_setting
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
            status=PayPeriod.Status.LOCKED,
        )
        entry = PayrollComponentEntry.objects.create(
            tenant=tenant, worker=worker, period=period,
            component="overtime", entry_date=date(2026, 12, 2),
            quantity=Decimal("5"), rate=Decimal("20000"),
            amount=Decimal("100000"), description="Lembur",
        )
        response = client.post(
            reverse("hr-component-entry-update", args=[entry.pk]),
            {
                "worker": worker.pk, "component": "overtime",
                "entry_date": "2026-12-02", "quantity": "10",
                "rate": "20000", "description": "Lembur",
            },
        )
        assert response.status_code == 200
        assert "Periode sudah dikunci" in response.content.decode()

    def test_manager_403(self, client, tenant, owner, manager):
        client.force_login(manager)
        assert (
            client.get(reverse("hr-component-entry-list")).status_code == 403
        )


# ---------- kasbon ----------

class TestAdvanceViews:
    def _form_data(self, worker, **overrides):
        data = {
            "worker": worker.pk,
            "principal_amount": "100000",
            "installment_amount": "25000",
            "start_date": "2026-11-01",
            "reason": "Kebutuhan darurat",
        }
        data.update(overrides)
        return data

    def test_list_owner_with_audit(self, client, tenant, owner):
        from hr.advances import create_advance
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        create_advance(
            tenant, worker=worker, principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=owner,
        )
        before = _read_count(tenant)
        response = client.get(reverse("hr-advance-list"))
        assert response.status_code == 200
        assert "Kasbon" in response.content.decode()
        assert _read_count(tenant) == before + 1

    def test_create_active_with_audit_on_get(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        before = _read_count(tenant)
        client.get(reverse("hr-advance-create"))
        assert _read_count(tenant) == before + 1
        response = client.post(
            reverse("hr-advance-create"), self._form_data(worker)
        )
        assert response.status_code == 302
        advance = EmployeeAdvance.objects.get(tenant=tenant)
        assert advance.status == EmployeeAdvance.Status.ACTIVE

    def test_detail_with_audit(self, client, tenant, owner):
        from hr.advances import create_advance
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        advance = create_advance(
            tenant, worker=worker, principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=owner,
        )
        before = _read_count(tenant)
        response = client.get(
            reverse("hr-advance-detail", args=[advance.pk])
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "100.000" in html or "100000" in html
        assert _read_count(tenant) == before + 1

    def test_approve_pending(self, client, tenant, owner):
        from hr.advances import submit_advance_request
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        advance = submit_advance_request(
            tenant, worker=worker, principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=date(2026, 11, 1), reason="Pengajuan", user=owner,
        )
        assert advance.status == EmployeeAdvance.Status.PENDING
        response = client.post(
            reverse("hr-advance-approve", args=[advance.pk]),
            follow=True,
        )
        assert response.status_code == 200
        advance.refresh_from_db()
        assert advance.status == EmployeeAdvance.Status.ACTIVE

    def test_reject_requires_reason(self, client, tenant, owner):
        from hr.advances import submit_advance_request
        client.force_login(owner)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        advance = submit_advance_request(
            tenant, worker=worker, principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=date(2026, 11, 1), reason="Pengajuan", user=owner,
        )
        response = client.post(
            reverse("hr-advance-reject", args=[advance.pk]),
            {"rejection_reason": ""},
            follow=True,
        )
        advance.refresh_from_db()
        assert advance.status == EmployeeAdvance.Status.PENDING
        assert "Alasan penolakan wajib diisi." in response.content.decode()

        response = client.post(
            reverse("hr-advance-reject", args=[advance.pk]),
            {"rejection_reason": "Tidak memenuhi"},
            follow=True,
        )
        advance.refresh_from_db()
        assert advance.status == EmployeeAdvance.Status.REJECTED

    def test_manager_only_request_route(self, client, tenant, owner, manager):
        client.force_login(manager)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        # 403 di route owner/admin
        for route in ("hr-advance-list", "hr-advance-create"):
            assert client.get(reverse(route)).status_code == 403
        from hr.advances import create_advance
        advance = create_advance(
            tenant, worker=worker, principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=owner,
        )
        assert (
            client.get(
                reverse("hr-advance-detail", args=[advance.pk])
            ).status_code
            == 403
        )
        assert (
            client.post(
                reverse("hr-advance-approve", args=[advance.pk])
            ).status_code
            == 403
        )
        assert (
            client.post(
                reverse("hr-advance-reject", args=[advance.pk])
            ).status_code
            == 403
        )

    def test_manager_request_form(self, client, tenant, owner, manager):
        client.force_login(manager)
        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        before = _read_count(tenant)
        response = client.get(reverse("hr-advance-request"))
        assert response.status_code == 200
        html = response.content.decode()
        # tanpa info saldo/daftar kasbon
        assert "Sisa saldo" not in html
        assert "Daftar kasbon" not in html
        # tidak mencatat READ
        assert _read_count(tenant) == before

        response = client.post(
            reverse("hr-advance-request"),
            self._form_data(worker, principal_amount="50000",
                            installment_amount="10000"),
            follow=True,
        )
        assert response.status_code == 200
        assert "Pengajuan kasbon dikirim untuk persetujuan." in (
            response.content.decode()
        )
        advance = EmployeeAdvance.objects.get(tenant=tenant)
        assert advance.status == EmployeeAdvance.Status.PENDING

def test_daftar_kasbon_mendahulukan_pending(client, tenant, owner):
    from hr.advances import create_advance

    client.force_login(owner)
    sched = make_schedule(tenant)
    worker = make_worker(tenant, sched)
    active = create_advance(
        tenant, worker=worker, principal_amount=Decimal("100000"),
        installment_amount=Decimal("25000"),
        start_date=date(2026, 11, 1), reason="Kasbon", user=owner,
    )
    pending = create_advance(
        tenant, worker=worker, principal_amount=Decimal("50000"),
        installment_amount=Decimal("10000"),
        start_date=date(2026, 11, 2), reason="Pengajuan", user=owner,
    )
    EmployeeAdvance.objects.filter(pk=pending.pk).update(
        status=EmployeeAdvance.Status.PENDING, approved_at=None
    )
    response = client.get(reverse("hr-advance-list"))
    assert response.status_code == 200
    advances = response.context["advances"]
    assert [item.pk for item in advances] == [pending.pk, active.pk]

    # Filter status tetap menghormati hasil dan tidak merusak urutan.
    response = client.get(reverse("hr-advance-list") + "?status=pending")
    assert response.status_code == 200
