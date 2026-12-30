"""Test view payroll, penyesuaian, slip PDF, dan ekspor Excel."""

from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from openpyxl import load_workbook

from hr.access import HR_FEATURE_MESSAGE, HR_FORBIDDEN_MESSAGE
from hr.attendance import create_correction
from hr.models import (
    PayPeriod,
    PayrollItem,
    PayrollRun,
    PaySchedule,
    Worker,
)
from hr.payroll import create_payroll_run, finalize_payroll_run, lock_period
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


def locked_run(tenant, owner, sched, *, present_day=date(2026, 12, 2)):
    """Periode terkunci + worker hadir 1 hari + run draft."""
    worker = make_worker(tenant, sched)
    create_correction(
        tenant, worker=worker, date=present_day, is_present=True,
        reason="hadir", user=owner,
    )
    period = lock_period(tenant, sched, date(2026, 12, 3), user=owner)
    run = create_payroll_run(tenant, period, user=owner)
    return period, run, worker


def _read_count(tenant, object_type):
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
        name="Tanpa HR", slug="tanpa-hr-3",
        status=Tenant.Status.ACTIVE, email=owner.email,
    )
    user = User.objects.create_user(
        email="pemilik-tanpa-hr3@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    return user


# ---------- gating ----------

class TestAccessGating:
    def test_feature_disabled_403(self, client, no_feature_user):
        client.force_login(no_feature_user)
        response = client.get(reverse("hr-payroll-list"))
        assert response.status_code == 403
        assert HR_FEATURE_MESSAGE in response.content.decode()

    def test_manager_403_everywhere(self, client, tenant, owner, manager):
        client.force_login(manager)
        period, run, _worker = locked_run(tenant, owner, make_schedule(tenant))
        item = run.items.first()
        assert client.get(reverse("hr-payroll-list")).status_code == 403
        assert client.get(
            reverse("hr-payroll-detail", args=[run.pk])
        ).status_code == 403
        assert client.get(
            reverse("hr-payroll-slip-pdf", args=[run.pk, item.pk])
        ).status_code == 403
        assert client.get(
            reverse("hr-payroll-excel", args=[run.pk])
        ).status_code == 403
        assert client.post(
            reverse("hr-payroll-recalculate", args=[run.pk])
        ).status_code == 403
        assert client.post(
            reverse("hr-payroll-delete", args=[run.pk])
        ).status_code == 403
        assert client.post(
            reverse("hr-payroll-finalize", args=[run.pk])
        ).status_code == 403

    def test_operator_403(self, client, operator):
        client.force_login(operator)
        assert client.get(reverse("hr-payroll-list")).status_code == 403
        assert (
            client.get(reverse("hr-payroll-list")).content.decode().count(
                HR_FORBIDDEN_MESSAGE
            )
            >= 1
        )


# ---------- daftar payroll ----------

class TestPayrollListViews:
    def test_list_shows_range_history_and_audit(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, _run, _worker = locked_run(tenant, owner, sched)
        before = _read_count(tenant, "hr.payroll")
        response = client.get(
            reverse("hr-payroll-list"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert "01 Des 2026 – 07 Des 2026" in html
        assert "terkunci" in html
        assert _read_count(tenant, "hr.payroll") == before + 1

    def test_create_before_lock_flashes_error(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        make_worker(tenant, sched)
        response = client.post(
            reverse("hr-payroll-create"),
            {"schedule": sched.pk, "date": "2026-12-03"},
            follow=True,
        )
        assert response.status_code == 200
        assert "Kunci rekap periode" in response.content.decode()
        assert not PayrollRun.objects.filter(tenant=tenant).exists()

    def test_create_after_lock_success(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        make_worker(tenant, sched)
        create_correction(
            tenant, worker=Worker.objects.get(tenant=tenant),
            date=date(2026, 12, 2), is_present=True,
            reason="hadir", user=owner,
        )
        lock_period(tenant, sched, date(2026, 12, 3), user=owner)
        response = client.post(
            reverse("hr-payroll-create"),
            {"schedule": sched.pk, "date": "2026-12-03"},
        )
        assert response.status_code == 302
        run = PayrollRun.objects.get(tenant=tenant)
        assert run.status == "draft"
        assert run.items.count() == 1
        assert response["Location"] == reverse(
            "hr-payroll-detail", args=[run.pk]
        )


# ---------- detail & aksi ----------

class TestPayrollDetailViews:
    def test_detail_shows_snapshot_and_audit(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, worker = locked_run(tenant, owner, sched)
        before = _read_count(tenant, "hr.payroll_run")
        response = client.get(
            reverse("hr-payroll-detail", args=[run.pk])
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert worker.full_name in html
        assert "50.000" in html
        assert "Draf" in html
        assert _read_count(tenant, "hr.payroll_run") == before + 1

    def test_recalculate_updates_items(self, client, tenant, owner):
        from hr.advances import create_advance

        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, worker = locked_run(tenant, owner, sched)
        assert run.items.get().advance_deduction == Decimal("0.00")
        create_advance(
            tenant, worker=worker, principal_amount=Decimal("20000"),
            installment_amount=Decimal("20000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=owner,
        )
        response = client.post(
            reverse("hr-payroll-recalculate", args=[run.pk])
        )
        assert response.status_code == 302
        run.refresh_from_db()
        assert run.items.get().advance_deduction == Decimal("20000.00")

    def test_finalize_success_then_actions_rejected(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, _worker = locked_run(tenant, owner, sched)
        response = client.post(
            reverse("hr-payroll-finalize", args=[run.pk]), follow=True
        )
        assert response.status_code == 200
        run.refresh_from_db()
        assert run.status == "final"
        html = response.content.decode()
        assert "Final" in html
        # tombol aksi draf tidak lagi ditampilkan
        assert "Finalisasi" not in html
        assert "Hitung ulang" not in html

        # finalisasi kedua ditolak
        response = client.post(
            reverse("hr-payroll-finalize", args=[run.pk]), follow=True
        )
        assert "sudah final" in response.content.decode()

        # hapus final ditolak dengan pesan verbatim
        response = client.post(
            reverse("hr-payroll-delete", args=[run.pk]), follow=True
        )
        assert "Payroll final tidak dapat dihapus." in (
            response.content.decode()
        )
        assert PayrollRun.objects.filter(pk=run.pk).exists()

    def test_finalize_chronological_order_blocks(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        sched = make_schedule(tenant)
        make_worker(tenant, sched)
        p1 = lock_period(tenant, sched, date(2026, 12, 3), user=owner)
        p2 = lock_period(tenant, sched, date(2026, 12, 10), user=owner)
        run1 = create_payroll_run(tenant, p1, user=owner)
        run2 = create_payroll_run(tenant, p2, user=owner)
        response = client.post(
            reverse("hr-payroll-finalize", args=[run2.pk]), follow=True
        )
        assert "berurutan" in response.content.decode()
        run2.refresh_from_db()
        assert run2.status == "draft"
        response = client.post(
            reverse("hr-payroll-finalize", args=[run1.pk])
        )
        assert response.status_code == 302

    def test_finalize_unlocked_period_error(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, _worker = locked_run(tenant, owner, sched)
        period.status = PayPeriod.Status.OPEN
        period.save(update_fields=["status", "updated_at"])
        response = client.post(
            reverse("hr-payroll-finalize", args=[run.pk]), follow=True
        )
        assert "Kunci rekap periode" in response.content.decode()

    def test_delete_draft_success(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, _worker = locked_run(tenant, owner, sched)
        response = client.post(
            reverse("hr-payroll-delete", args=[run.pk])
        )
        assert response.status_code == 302
        assert not PayrollRun.objects.filter(pk=run.pk).exists()
        assert not PayrollItem.objects.exists()


# ---------- penyesuaian ----------

class TestAdjustmentViews:
    def test_create_on_draft_success(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, worker = locked_run(tenant, owner, sched)
        response = client.post(
            reverse("hr-payroll-adjustment-create", args=[run.pk]),
            {
                "worker": worker.pk,
                "amount": "100000",
                "description": "Bonus khusus",
            },
        )
        assert response.status_code == 302
        from hr.models import PayrollAdjustment
        adjustment = PayrollAdjustment.objects.get(tenant=tenant)
        assert adjustment.amount == Decimal("100000.00")
        assert adjustment.period_id == period.pk

    def test_create_on_final_verbatim_error(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, worker = locked_run(tenant, owner, sched)
        finalize_payroll_run(run, user=owner)
        response = client.post(
            reverse("hr-payroll-adjustment-create", args=[run.pk]),
            {
                "worker": worker.pk,
                "amount": "100000",
                "description": "Bonus khusus",
            },
        )
        assert response.status_code == 200
        assert "Payroll periode ini sudah dikunci." in (
            response.content.decode()
        )


# ---------- slip & ekspor ----------

class TestSlipAndExcelViews:
    def test_slip_pdf(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, worker = locked_run(tenant, owner, sched)
        item = run.items.get()
        before = _read_count(tenant, "hr.payroll_slip")
        response = client.get(
            reverse("hr-payroll-slip-pdf", args=[run.pk, item.pk])
        )
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")
        assert response["Content-Disposition"] == (
            f'inline; filename="slip-2026-12-01-2026-12-07-{item.pk}.pdf"'
        )
        assert _read_count(tenant, "hr.payroll_slip") == before + 1

    def test_slip_other_run_404(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        _period, run_a, _w = locked_run(tenant, owner, sched)
        run_b = PayrollRun.objects.create(
            tenant=tenant,
            period=PayPeriod.objects.create(
                tenant=tenant, schedule=sched,
                start_date=date(2026, 12, 8), end_date=date(2026, 12, 14),
                status=PayPeriod.Status.LOCKED,
            ),
            status="draft",
        )
        item_a = run_a.items.get()
        response = client.get(
            reverse("hr-payroll-slip-pdf", args=[run_b.pk, item_a.pk])
        )
        assert response.status_code == 404

    def test_excel(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, _worker = locked_run(tenant, owner, sched)
        before = _read_count(tenant, "hr.payroll_export")
        response = client.get(
            reverse("hr-payroll-excel", args=[run.pk])
        )
        assert response.status_code == 200
        assert response["Content-Disposition"] == (
            "attachment; "
            f"filename=\"payroll-{sched.pk}-2026-12-01-2026-12-07.xlsx\""
        )
        workbook = load_workbook(BytesIO(response.content))
        assert workbook.sheetnames == [
            "Rekap Payroll",
            "Kehadiran",
            "Borongan",
            "Kasbon",
        ]
        assert _read_count(tenant, "hr.payroll_export") == before + 1


# ---------- isolasi tenant & audit ----------

class TestTenantIsolationAndAudit:
    def test_cross_tenant_404(self, client, tenant, owner, other_tenant):
        other, other_user = other_tenant
        client.force_login(owner)
        sched = make_schedule(other, name="Jadwal B")
        _period, run, worker = locked_run(other, other_user, sched)
        item = run.items.get()
        assert client.get(
            reverse("hr-payroll-detail", args=[run.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-payroll-finalize", args=[run.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-payroll-recalculate", args=[run.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-payroll-delete", args=[run.pk])
        ).status_code == 404
        assert client.get(
            reverse("hr-payroll-slip-pdf", args=[run.pk, item.pk])
        ).status_code == 404
        assert client.get(
            reverse("hr-payroll-excel", args=[run.pk])
        ).status_code == 404
        assert client.post(
            reverse("hr-payroll-adjustment-create", args=[run.pk]),
            {"worker": worker.pk, "amount": "1000", "description": "x"},
        ).status_code == 404

    def test_no_read_audit_on_post_finalize(self, client, tenant, owner):
        client.force_login(owner)
        sched = make_schedule(tenant)
        period, run, _worker = locked_run(tenant, owner, sched)
        # hitung READ object_type hr.payroll_run secara terpisah
        before_detail = _read_count(tenant, "hr.payroll_run")
        client.post(reverse("hr-payroll-finalize", args=[run.pk]))
        after_detail = _read_count(tenant, "hr.payroll_run")
        assert after_detail == before_detail