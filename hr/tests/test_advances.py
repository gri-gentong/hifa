"""Test kasbon dan alokasi potongan."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from hr.models import PaySchedule, Worker
from tenancy.models import Membership, Plan, Subscription, Tenant

User = get_user_model()


@pytest.fixture
def plan():
    p = Plan.objects.create(
        code="basic", name="Basic", monthly_price=100000,
        yearly_price=1000000, max_users=5,
    )
    return p


@pytest.fixture
def owner(plan):
    u = User.objects.create_user(email="pemilik@hifa", password="rahasia-kuat-123")
    t = Tenant.objects.create(
        name="Perusahaan A", slug="perusahaan-a",
        status=Tenant.Status.ACTIVE, email=u.email,
    )
    Membership.objects.create(user=u, tenant=t, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=t, plan=plan, status=Subscription.Status.ACTIVE)
    return u, t


@pytest.fixture
def worker(owner):
    u, t = owner
    # create a weekly schedule for the worker
    from hr.models import PaySchedule
    sched = PaySchedule.objects.create(
        tenant=t, name="Mingguan", frequency="weekly",
        anchor_date=timezone.now().date().replace(day=1),
    )
    w = Worker.objects.create(
        tenant=t, full_name="Test Worker", employee_code="W-001", phone="08123456789",
        pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
    )
    return w


@pytest.mark.django_db
class TestSubmitAdvanceRequest:
    def test_submit_request_manager_creates_pending(self, owner, worker):
        u, t = owner
        from hr.advances import submit_advance_request
        advance = submit_advance_request(
            tenant=t, worker=worker,
            principal_amount=Decimal("500000"),
            installment_amount=Decimal("50000"),
            start_date=timezone.now().date().replace(day=1),
            reason="Butuh uang tunai",
            user=u,
        )
        assert advance.status == "pending"
        assert advance.remaining_balance == Decimal("500000")
        assert advance.requested_by_id == u.pk
        assert advance.requested_at is not None
        assert advance.reason == "Butuh uang tunai"

    def test_submit_cross_tenant_worker_rejected(self, owner, other_tenant):
        from datetime import date as d

        from hr.advances import submit_advance_request
        from hr.errors import HRActionError

        other, _user = other_tenant
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=other, name="Mingguan B", frequency="weekly",
            anchor_date=d(2026, 12, 1),
        )
        worker_other = Worker.objects.create(
            tenant=other, full_name="Asing", employee_code="X-003",
            phone="08123456789", pay_type="daily",
            daily_rate=Decimal("50000"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        with pytest.raises(HRActionError):
            submit_advance_request(
                tenant=t, worker=worker_other,
                principal_amount=Decimal("100000"),
                installment_amount=Decimal("25000"),
                start_date=d(2026, 1, 1),
                reason="Lintas tenant", user=u,
            )

    def test_submit_zero_principal(self, owner, worker):
        from datetime import date as d

        from hr.errors import HRActionError
        with pytest.raises(HRActionError) as exc:
            from hr.advances import submit_advance_request
            submit_advance_request(
                tenant=owner[1], worker=worker,
                principal_amount=Decimal("0"),
                installment_amount=Decimal("50000"),
                start_date=d(2026, 1, 1),
                reason="Test", user=owner[0],
            )
        assert "pokok kasbon" in str(exc.value).lower()

    def test_submit_installment_gt_principal(self, owner, worker):
        from datetime import date as d

        from hr.errors import HRActionError
        with pytest.raises(HRActionError) as exc:
            from hr.advances import submit_advance_request
            submit_advance_request(
                tenant=owner[1], worker=worker,
                principal_amount=Decimal("100000"),
                installment_amount=Decimal("200000"),
                start_date=d(2026, 1, 1),
                reason="Test", user=owner[0],
            )
        assert "cicilan harus" in str(exc.value).lower()

    def test_submit_zero_installment(self, owner, worker):
        from datetime import date as d

        from hr.errors import HRActionError
        with pytest.raises(HRActionError) as exc:
            from hr.advances import submit_advance_request
            submit_advance_request(
                tenant=owner[1], worker=worker,
                principal_amount=Decimal("100000"),
                installment_amount=Decimal("0"),
                start_date=d(2026, 1, 1),
                reason="Test", user=owner[0],
            )
        assert "cicilan harus" in str(exc.value).lower()

    def test_submit_no_reason(self, owner, worker):
        from datetime import date as d

        from hr.errors import HRActionError
        with pytest.raises(HRActionError) as exc:
            from hr.advances import submit_advance_request
            submit_advance_request(
                tenant=owner[1], worker=worker,
                principal_amount=Decimal("100000"),
                installment_amount=Decimal("50000"),
                start_date=d(2026, 1, 1),
                reason="", user=owner[0],
            )
        assert "alasan wajib" in str(exc.value).lower()


@pytest.mark.django_db
class TestCreateAdvance:
    def test_create_cross_tenant_worker_rejected(self, owner, other_tenant):
        from datetime import date as d

        from hr.advances import create_advance
        from hr.errors import HRActionError

        other, _user = other_tenant
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=other, name="Mingguan B", frequency="weekly",
            anchor_date=d(2026, 12, 1),
        )
        worker_other = Worker.objects.create(
            tenant=other, full_name="Asing", employee_code="X-004",
            phone="08123456789", pay_type="daily",
            daily_rate=Decimal("50000"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        with pytest.raises(HRActionError):
            create_advance(
                tenant=t, worker=worker_other,
                principal_amount=Decimal("100000"),
                installment_amount=Decimal("25000"),
                start_date=d(2026, 1, 1),
                reason="Lintas tenant", user=u,
            )

    def test_create_owner_active(self, owner, worker):
        u, t = owner
        from hr.advances import create_advance
        advance = create_advance(
            tenant=t, worker=worker,
            principal_amount=Decimal("300000"),
            installment_amount=Decimal("30000"),
            start_date=timezone.now().date().replace(day=1),
            reason="Alasan owner",
            user=u,
        )
        assert advance.status == "active"
        assert advance.approved_by_id == u.pk
        assert advance.approved_at is not None
        assert advance.remaining_balance == Decimal("300000")
        assert advance.reason == "Alasan owner"


@pytest.mark.django_db
class TestApproveRejectAdvance:
    def test_approve_advance_pending(self, owner, worker):
        from hr.advances import approve_advance, submit_advance_request
        u, t = owner
        advance = submit_advance_request(
            tenant=t, worker=worker,
            principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=timezone.now().date().replace(day=1),
            reason="Test approve", user=u,
        )
        assert advance.status == "pending"
        approved = approve_advance(advance, user=u)
        assert approved.status == "active"
        assert approved.approved_by_id == u.pk
        assert approved.approved_at is not None

    def test_reject_advance_pending(self, owner, worker):
        from hr.advances import reject_advance, submit_advance_request
        u, t = owner
        advance = submit_advance_request(
            tenant=t, worker=worker,
            principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=timezone.now().date().replace(day=1),
            reason="Test reject", user=u,
        )
        assert advance.status == "pending"
        rejected = reject_advance(advance, user=u, rejection_reason="Alasan penolakan")
        assert rejected.status == "rejected"
        assert rejected.rejection_reason == "Alasan penolakan"
        assert rejected.approved_by_id == u.pk


@pytest.mark.django_db
class TestDeductibleAdvances:
    def test_deductible_active_only(self, owner, worker):
        from hr.advances import create_advance, deductible_advances, submit_advance_request
        u, t = owner
        # submit one pending
        sub = submit_advance_request(
            tenant=t, worker=worker,
            principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=timezone.now().date().replace(day=1),
            reason="test", user=u,
        )
        # submit one active from owner
        create_advance(
            tenant=t, worker=worker,
            principal_amount=Decimal("200000"),
            installment_amount=Decimal("50000"),
            start_date=timezone.now().date().replace(day=1),
            reason="active", user=u,
        )
        # now set pending one to active via owner
        from hr.advances import approve_advance
        approve_advance(sub, user=u)
        
        advances = deductible_advances(worker, timezone.now().date(), for_update=False)
        # should have 2 active advances
        assert len(advances) == 2  # both active

    def test_deductible_start_date_filter(self, owner, worker):
        from hr.advances import deductible_advances, submit_advance_request
        u, t = owner
        # advance with start_date in the future
        f = submit_advance_request(
            tenant=t, worker=worker,
            principal_amount=Decimal("100000"),
            installment_amount=Decimal("25000"),
            start_date=timezone.now().date().replace(month=12, day=31),
            reason="future start", user=u,
        )
        advances = deductible_advances(worker, timezone.now().date(), for_update=False)
        # should not include future start_date
        included_ids = [a.pk for a in advances]
        assert f.pk not in included_ids


@pytest.mark.django_db
class TestAllocateAdvanceDeductions:
    def test_allocate_basic(self):
        from hr.advances import allocate_advance_deductions
        # Create mock advances with needed attributes
        class MockAdv:
            def __init__(self, installment, remaining):
                self.installment_amount = Decimal(installment)
                self.remaining_balance = Decimal(remaining)
        adv1 = MockAdv("50000", "50000")
        adv2 = MockAdv("30000", "30000")
        advances = [adv1, adv2]
        result = allocate_advance_deductions(advances, Decimal("60000"))
        # first takes 50000, second takes 10000 (only 10k left)
        assert len(result) == 2
        assert result[0][1] == Decimal("50000")
        assert result[1][1] == Decimal("10000")


@pytest.mark.django_db
class TestApplyAdvanceRepayments:
    def test_apply_repayments_partial(self, owner, worker):
        from datetime import date as d

        from hr.advances import apply_advance_repayments, create_advance
        from hr.models import PayPeriod, PayrollRun
        
        # create active advance
        adv = create_advance(
            tenant=owner[1], worker=worker,
            principal_amount=Decimal("100000"),
            installment_amount=Decimal("50000"),
            start_date=d(2026, 1, 1),
            reason="test", user=owner[0],
        )
        
        # create payroll run
        period, _ = PayPeriod.objects.get_or_create(
            tenant=owner[1], schedule=worker.pay_schedule, start_date=d(2026, 1, 1), end_date=d(2026, 1, 31)
        )
        run, _ = PayrollRun.objects.get_or_create(
            tenant=owner[1], period=period, status="draft", created_by=owner[0],
        )

        # apply repayments - 50k out of 100k
        repayments = apply_advance_repayments(
            [(adv, Decimal("50000"))], run, user=owner[0]
        )
        
        # check repayment created
        assert len(repayments) >= 1
        # check remaining balance reduced
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("50000")  # 100k - 50k = 50k
        # status should not be paid since remaining > 0
        assert adv.status != "paid"  # still has remaining balance

    def test_apply_repayments_duplicate_fails_without_double_subtract(self, owner, worker):
        # Plan Task 8: gagal bila unique repayment sudah ada (tidak menggandakan)
        # dan saldo tidak berubah.
        from datetime import date as d

        from hr.advances import apply_advance_repayments, create_advance
        from hr.errors import HRActionError
        from hr.models import AdvanceRepayment, PayPeriod, PayrollRun

        u, t = owner
        adv = create_advance(
            tenant=t, worker=worker,
            principal_amount=Decimal("100000"),
            installment_amount=Decimal("50000"),
            start_date=d(2026, 1, 1),
            reason="test duplikat", user=u,
        )
        period = PayPeriod.objects.get_or_create(
            tenant=t, schedule=worker.pay_schedule,
            start_date=d(2026, 1, 1), end_date=d(2026, 1, 31),
        )[0]
        run = PayrollRun.objects.get_or_create(
            tenant=t, period=period, status="draft", created_by=u,
        )[0]

        apply_advance_repayments([(adv, Decimal("30000"))], run, user=u)
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("70000")

        with pytest.raises(HRActionError):
            apply_advance_repayments([(adv, Decimal("30000"))], run, user=u)

        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("70000")
        assert AdvanceRepayment.objects.filter(payroll_run=run).count() == 1

    def test_apply_repayments_full(self, owner, worker):
        from datetime import date as d

        from hr.advances import apply_advance_repayments, create_advance
        from hr.models import PayPeriod, PayrollRun
        
        # create active advance with small principal
        adv = create_advance(
            tenant=owner[1], worker=worker,
            principal_amount=Decimal("50000"),
            installment_amount=Decimal("50000"),
            start_date=d(2026, 1, 1),
            reason="full", user=owner[0],
        )
        
        # create payroll run
        period, _ = PayPeriod.objects.get_or_create(
            tenant=owner[1], schedule=worker.pay_schedule, start_date=d(2026, 1, 1), end_date=d(2026, 1, 31)
        )
        run, _ = PayrollRun.objects.get_or_create(
            tenant=owner[1], period=period, status="draft", created_by=owner[0],
        )

        # apply full repayment
        apply_advance_repayments(
            [(adv, Decimal("50000"))], run, user=owner[0]
        )
        
        # check remaining balance is 0
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("0")
        # status should be paid
        assert adv.status == "paid"
