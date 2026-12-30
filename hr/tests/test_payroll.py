"""Test payroll engine: lock, unlock, draft, recalc, finalize."""

from datetime import date, datetime, time
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from hr.attendance import (
    create_correction,
    create_device,
    create_worker_identity,
    ingest_attendance_events,
)
from hr.errors import HRActionError
from hr.models import (
    AdvanceRepayment,
    AttendanceEvent,
    EmployeeAdvance,
    PayPeriod,
    PayrollItem,
    PayrollRun,
    PaySchedule,
    Worker,
)
from hr.payroll import (
    calculate_payroll_items,
    create_payroll_run,
    delete_payroll_run,
    finalize_payroll_run,
    lock_period,
    payroll_included_workers,
    payroll_items_queryset,
    payroll_run_for_period,
    payroll_summary,
    recalculate_payroll_run,
    unlock_period,
)
from hr.periods import ensure_period
from hr.preferences import get_hr_setting
from tenancy.models import Membership, Plan, Subscription, Tenant

User = get_user_model()


# ---------- helper ----------

def make_worker(tenant, schedule, name, code, *, pay_type="daily",
                daily_rate=Decimal("50000"), **kwargs):
    kwargs.setdefault("start_date", date(2026, 11, 1))
    return Worker.objects.create(
        tenant=tenant, full_name=name, employee_code=code,
        phone="081234567890", pay_type=pay_type, daily_rate=daily_rate,
        pay_schedule=schedule, **kwargs,
    )


def enable_flags(tenant, **flags):
    setting = get_hr_setting(tenant)
    for key, value in flags.items():
        setattr(setting, key, value)
    setting.save()
    return setting


def mark_present(tenant, worker, day, user):
    return create_correction(
        tenant, worker=worker, date=day, is_present=True,
        reason="hadir", user=user,
    )


def ensure_identity(tenant, worker, device_user_id):
    device, _raw = create_device(
        tenant, name=f"Perangkat {worker.employee_code} {device_user_id}"
    )
    create_worker_identity(
        tenant, worker=worker, device=device, device_user_id=device_user_id
    )
    return device


def ingest_event(device, device_user_id, day, *, log_id, hour=8, direction="in"):
    occurred = timezone.make_aware(datetime.combine(day, time(hour, 0)))
    events = [{
        "device_log_id": log_id,
        "device_user_id": device_user_id,
        "occurred_at": occurred,
        "direction": direction,
        "verification_mode": "face",
    }]
    return ingest_attendance_events(device, events)


# ---------- fixtures ----------

@pytest.fixture
def plan():
    return Plan.objects.create(
        code="basic", name="Basic", monthly_price=100000,
        yearly_price=1000000, max_users=5,
    )


@pytest.fixture
def owner(plan):
    u = User.objects.create_user(
        email="pemilik@hifa", password="rahasia-kuat-123"
    )
    t = Tenant.objects.create(
        name="Perusahaan A", slug="perusahaan-a",
        status=Tenant.Status.ACTIVE, email=u.email,
    )
    Membership.objects.create(user=u, tenant=t, role=Membership.Role.OWNER)
    Subscription.objects.create(
        tenant=t, plan=plan, status=Subscription.Status.ACTIVE
    )
    return u, t


@pytest.fixture
def manager(owner):
    u, t = owner
    m = User.objects.create_user(
        email="manajer@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(user=m, tenant=t, role=Membership.Role.MANAGER)
    return m


@pytest.fixture
def weekly_sched(owner):
    u, t = owner
    return PaySchedule.objects.create(
        tenant=t, name="Mingguan", frequency="weekly",
        anchor_date=date(2026, 12, 1),
    )


@pytest.fixture
def biweekly_sched(owner):
    u, t = owner
    return PaySchedule.objects.create(
        tenant=t, name="Dua Mingguan", frequency="biweekly",
        anchor_date=date(2026, 12, 1),
    )


@pytest.fixture
def monthly_sched(owner):
    u, t = owner
    return PaySchedule.objects.create(
        tenant=t, name="Bulanan", frequency="monthly",
        anchor_date=date(2026, 12, 1),
    )


# ---------- lock periode ----------

@pytest.mark.django_db
class TestLockPeriod:
    def test_lock_first_time(self, owner, weekly_sched):
        u, t = owner
        period = lock_period(
            t, weekly_sched, date(2026, 12, 3), user=u
        )
        assert period.status == PayPeriod.Status.LOCKED
        assert (period.start_date, period.end_date) == (
            date(2026, 12, 1), date(2026, 12, 7)
        )
        assert period.locked_at is not None
        assert period.locked_by_id == u.pk

    def test_lock_idempotent(self, owner, weekly_sched):
        u, t = owner
        first = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        second = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        assert first.pk == second.pk
        assert second.status == PayPeriod.Status.LOCKED

    def test_lock_rejected_with_pending_correction(
        self, owner, manager, weekly_sched
    ):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        correction = create_correction(
            t, worker=w, date=date(2026, 12, 2), is_present=True,
            reason="lupa absen", user=manager,
        )
        assert correction.status == "pending"
        with pytest.raises(HRActionError) as exc:
            lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        assert "koreksi pending" in str(exc.value).lower()
        period = PayPeriod.objects.get(tenant=t, schedule=weekly_sched)
        assert period.status == PayPeriod.Status.OPEN

    def test_lock_allows_pending_correction_outside_range(
        self, owner, manager, weekly_sched
    ):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        create_correction(
            t, worker=w, date=date(2026, 12, 20), is_present=True,
            reason="di luar rentang", user=manager,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        assert period.status == PayPeriod.Status.LOCKED

    def test_lock_ignores_pending_correction_other_schedule(
        self, owner, manager, weekly_sched, monthly_sched
    ):
        u, t = owner
        w_monthly = make_worker(t, monthly_sched, "Worker B", "B-001")
        create_correction(
            t, worker=w_monthly, date=date(2026, 12, 2), is_present=True,
            reason="jadwal lain", user=manager,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        assert period.status == PayPeriod.Status.LOCKED

    def test_lock_schedules_do_not_block_each_other(
        self, owner, weekly_sched, monthly_sched
    ):
        u, t = owner
        p_weekly = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        p_monthly = lock_period(t, monthly_sched, date(2026, 12, 3), user=u)
        assert p_weekly.status == PayPeriod.Status.LOCKED
        assert p_monthly.status == PayPeriod.Status.LOCKED

    def test_lock_rejects_foreign_schedule(self, owner, plan):
        u, t = owner
        other = Tenant.objects.create(
            name="Perusahaan B", slug="perusahaan-b",
            status=Tenant.Status.ACTIVE, email=u.email,
        )
        Subscription.objects.create(
            tenant=other, plan=plan, status=Subscription.Status.ACTIVE
        )
        foreign = PaySchedule.objects.create(
            tenant=other, name="Jadwal Asing", frequency="weekly",
            anchor_date=date(2026, 12, 1),
        )
        with pytest.raises(HRActionError) as exc:
            lock_period(t, foreign, date(2026, 12, 3), user=u)
        assert "tenant yang sama" in str(exc.value)


# ---------- unlock periode ----------

@pytest.mark.django_db
class TestUnlockPeriod:
    def test_unlock_success(self, owner, weekly_sched):
        u, t = owner
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        unlocked = unlock_period(period, user=u)
        assert unlocked.status == PayPeriod.Status.OPEN
        assert unlocked.locked_at is None
        assert unlocked.locked_by is None

    def test_unlock_rejected_with_draft_run(self, owner, weekly_sched):
        u, t = owner
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        create_payroll_run(t, period, user=u)
        with pytest.raises(HRActionError) as exc:
            unlock_period(period, user=u)
        assert str(exc.value) == (
            "Hapus draf payroll terlebih dahulu sebelum membuka kunci periode."
        )

    def test_unlock_rejected_with_final_run(self, owner, weekly_sched):
        u, t = owner
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)
        with pytest.raises(HRActionError) as exc:
            unlock_period(period, user=u)
        assert str(exc.value) == (
            "Hapus draf payroll terlebih dahulu sebelum membuka kunci periode."
        )

    def test_unlock_resets_late_only_same_schedule_and_range(
        self, owner, weekly_sched, monthly_sched
    ):
        u, t = owner
        w_a = make_worker(t, weekly_sched, "Worker A", "A-001")
        w_b = make_worker(t, monthly_sched, "Worker B", "B-001")

        p1 = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        lock_period(t, weekly_sched, date(2026, 12, 10), user=u)
        lock_period(t, monthly_sched, date(2026, 12, 3), user=u)

        dev_a = ensure_identity(t, w_a, "ua")
        dev_b = ensure_identity(t, w_b, "ub")
        ingest_event(dev_a, "ua", date(2026, 12, 2), log_id="a1")
        ingest_event(dev_a, "ua", date(2026, 12, 10), log_id="a2")
        ingest_event(dev_b, "ub", date(2026, 12, 2), log_id="b1")

        events = {
            e.device_log_id: e
            for e in AttendanceEvent.objects.filter(tenant=t)
        }
        assert all(e.is_late for e in events.values())

        unlock_period(p1, user=u)

        events["a1"].refresh_from_db()
        events["a2"].refresh_from_db()
        events["b1"].refresh_from_db()
        # event A dalam rentang P1 jadwal mingguan direset
        assert events["a1"].is_late is False
        # event A di luar rentang P1 (masih locked via P2) tetap terlambat
        assert events["a2"].is_late is True
        # event B jadwal berbeda (monthly locked) tidak disentuh
        assert events["b1"].is_late is True

    def test_relock_marks_new_events_late(self, owner, weekly_sched):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        p1 = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        dev = ensure_identity(t, w, "ua")
        ingest_event(dev, "ua", date(2026, 12, 2), log_id="a1")
        assert AttendanceEvent.objects.get(
            tenant=t, device_log_id="a1"
        ).is_late is True

        unlock_period(p1, user=u)
        ingest_event(dev, "ua", date(2026, 12, 3), log_id="a2")
        assert AttendanceEvent.objects.get(
            tenant=t, device_log_id="a2"
        ).is_late is False

        lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        ingest_event(dev, "ua", date(2026, 12, 4), log_id="a3")
        assert AttendanceEvent.objects.get(
            tenant=t, device_log_id="a3"
        ).is_late is True


# ---------- pekerja yang ikut payroll ----------

@pytest.mark.django_db
class TestPayrollIncludedWorkers:
    def test_active_without_attendance_included(
        self, owner, weekly_sched
    ):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        workers = payroll_included_workers(t, period, [])
        assert w in workers

    def test_inactive_without_presence_or_piece_excluded(
        self, owner, weekly_sched
    ):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001", is_active=False)
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        workers = payroll_included_workers(t, period, [])
        assert w not in workers

    def test_inactive_with_attendance_included(self, owner, weekly_sched):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001", is_active=False)
        mark_present(t, w, date(2026, 12, 2), u)
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        from hr.attendance import daily_recap
        rows = daily_recap(t, weekly_sched, period.start_date, period.end_date)
        workers = payroll_included_workers(t, period, rows)
        assert w in workers

    def test_inactive_with_piecework_included(self, owner, weekly_sched):
        from hr.records import create_piecework_record
        u, t = owner
        w = make_worker(
            t, weekly_sched, "Worker B", "B-001",
            pay_type="piece_rate", daily_rate=Decimal("0"), is_active=False,
        )
        create_piecework_record(
            t, worker=w, work_date=date(2026, 12, 2), description="Petik",
            quantity=Decimal("5"), unit_label="kg", unit_rate=Decimal("4000"),
            user=u,
        )
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        workers = payroll_included_workers(t, period, [])
        assert w in workers

    def test_window_overlap(self, owner, weekly_sched):
        u, t = owner
        # berakhir sebelum periode
        w_ended = make_worker(
            t, weekly_sched, "Worker Lama", "L-001", end_date=date(2026, 11, 15)
        )
        # mulai setelah periode
        w_future = make_worker(
            t, weekly_sched, "Worker Depan", "D-001",
            start_date=date(2027, 1, 1),
        )
        # mulai di tengah periode
        w_mid = make_worker(
            t, weekly_sched, "Worker Tengah", "T-001",
            start_date=date(2026, 12, 3),
        )
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        workers = payroll_included_workers(t, period, [])
        assert w_ended not in workers
        assert w_future not in workers
        assert w_mid in workers


# ---------- perhitungan item ----------

@pytest.mark.django_db
class TestCalculatePayrollItems:
    def test_daily_wage_calculation(self, owner, weekly_sched):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        for day in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)):
            mark_present(t, w, day, u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        items = calculate_payroll_items(period)
        assert len(items) == 1
        item = items[0]
        assert item.worker_id == w.pk
        assert item.worker_name == "Worker A"
        assert item.days_present == 3
        assert item.base_wage == Decimal("150000.00")
        assert item.gross_wage == Decimal("150000.00")
        assert item.net_wage == Decimal("150000.00")

    def test_piece_wage_calculation(self, owner, weekly_sched):
        from hr.records import create_piecework_record
        u, t = owner
        w = make_worker(
            t, weekly_sched, "Worker B", "B-001",
            pay_type="piece_rate", daily_rate=Decimal("0"),
        )
        create_piecework_record(
            t, worker=w, work_date=date(2026, 12, 2), description="Petik 1",
            quantity=Decimal("10"), unit_label="kg", unit_rate=Decimal("5000"),
            user=u,
        )
        create_piecework_record(
            t, worker=w, work_date=date(2026, 12, 3), description="Petik 2",
            quantity=Decimal("5"), unit_label="kg", unit_rate=Decimal("4000"),
            user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(period)[0]
        assert item.days_present == 0
        assert item.piece_amount == Decimal("70000.00")
        assert item.base_wage == Decimal("70000.00")
        assert item.gross_wage == Decimal("70000.00")

    def test_runs_separated_per_schedule(
        self, owner, weekly_sched, monthly_sched
    ):
        u, t = owner
        w_weekly = make_worker(t, weekly_sched, "Worker A", "A-001")
        w_monthly = make_worker(t, monthly_sched, "Worker B", "B-001")
        mark_present(t, w_weekly, date(2026, 12, 2), u)
        mark_present(t, w_monthly, date(2026, 12, 2), u)
        p_weekly = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        p_monthly = lock_period(t, monthly_sched, date(2026, 12, 3), user=u)
        items_weekly = calculate_payroll_items(p_weekly)
        items_monthly = calculate_payroll_items(p_monthly)
        assert [i.worker_id for i in items_weekly] == [w_weekly.pk]
        assert [i.worker_id for i in items_monthly] == [w_monthly.pk]

    def test_per_period_allowances_full(self, owner, weekly_sched):
        u, t = owner
        make_worker(
            t, weekly_sched, "Worker A", "A-001",
            meal_allowance_amount=Decimal("20000"),
            meal_allowance_basis="per_period",
            attendance_allowance_amount=Decimal("10000"),
            attendance_allowance_basis="per_period",
            position_allowance_amount=Decimal("50000"),
        )
        enable_flags(
            t,
            enable_meal_allowance=True,
            enable_attendance_allowance=True,
            enable_position_allowance=True,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(period)[0]
        # pekerja aktif tanpa kehadiran: komponen per periode tetap penuh
        assert item.days_present == 0
        assert item.meal_allowance_amount == Decimal("20000.00")
        assert item.attendance_allowance_amount == Decimal("10000.00")
        assert item.position_allowance_amount == Decimal("50000.00")
        assert item.gross_wage == Decimal("80000.00")

    def test_per_present_day_allowances(self, owner, weekly_sched):
        u, t = owner
        w = make_worker(
            t, weekly_sched, "Worker A", "A-001",
            meal_allowance_amount=Decimal("10000"),
            meal_allowance_basis="per_present_day",
            attendance_allowance_amount=Decimal("5000"),
            attendance_allowance_basis="per_present_day",
        )
        enable_flags(
            t, enable_meal_allowance=True, enable_attendance_allowance=True
        )
        mark_present(t, w, date(2026, 12, 2), u)
        mark_present(t, w, date(2026, 12, 3), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(period)[0]
        assert item.days_present == 2
        assert item.meal_allowance_amount == Decimal("20000.00")
        assert item.attendance_allowance_amount == Decimal("10000.00")
        # 2 x 50000 upah + 20000 uang makan + 10000 tunjangan hadir
        assert item.gross_wage == Decimal("130000.00")

    def test_flag_off_component_zero_even_with_entries(
        self, owner, weekly_sched
    ):
        from hr.records import create_component_entry
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        enable_flags(t, enable_overtime=True)
        create_component_entry(
            t, worker=w, period=period, component="overtime",
            entry_date=date(2026, 12, 2), quantity=Decimal("5"),
            rate=Decimal("20000"), description="Lembur", user=u,
        )
        # matikan flag; data lama tetap ada tapi tidak dihitung
        enable_flags(t, enable_overtime=False)
        locked = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(locked)[0]
        assert item.overtime_amount == Decimal("0.00")
        assert item.gross_wage == Decimal("0.00")

    def test_flag_on_component_summed(self, owner, weekly_sched):
        from hr.records import create_component_entry
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        enable_flags(t, enable_overtime=True, enable_bonus=True)
        create_component_entry(
            t, worker=w, period=period, component="overtime",
            entry_date=date(2026, 12, 2), quantity=Decimal("5"),
            rate=Decimal("20000"), description="Lembur 1", user=u,
        )
        create_component_entry(
            t, worker=w, period=period, component="overtime",
            entry_date=date(2026, 12, 3), quantity=Decimal("3"),
            rate=Decimal("15000"), description="Lembur 2", user=u,
        )
        create_component_entry(
            t, worker=w, period=period, component="bonus",
            entry_date=None, quantity=Decimal("1"),
            rate=Decimal("100000"), description="Bonus produksi", user=u,
        )
        locked = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(locked)[0]
        assert item.overtime_amount == Decimal("145000.00")
        assert item.bonus_amount == Decimal("100000.00")
        assert item.gross_wage == Decimal("245000.00")

    def test_manual_tax_deductions(self, owner, weekly_sched):
        from hr.records import create_component_entry
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        enable_flags(t, enable_pph21=True, enable_bpjs=True)
        create_component_entry(
            t, worker=w, period=period, component="pph21",
            entry_date=None, quantity=Decimal("2"), rate=Decimal("25000"),
            description="PPh 21", user=u,
        )
        create_component_entry(
            t, worker=w, period=period, component="bpjs",
            entry_date=None, quantity=Decimal("1"), rate=Decimal("30000"),
            description="BPJS", user=u,
        )
        mark_present(t, w, date(2026, 12, 2), u)
        mark_present(t, w, date(2026, 12, 3), u)
        locked = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(locked)[0]
        assert item.gross_wage == Decimal("100000.00")
        assert item.pph21_deduction == Decimal("50000.00")
        assert item.bpjs_deduction == Decimal("30000.00")
        assert item.total_deductions == Decimal("80000.00")
        assert item.net_wage == Decimal("20000.00")

    def test_adjustments_positive_and_negative(self, owner, weekly_sched):
        from hr.records import create_adjustment
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        create_adjustment(
            t, worker=w, period=period, amount=Decimal("100000"),
            description="Bonus khusus", user=u,
        )
        create_adjustment(
            t, worker=w, period=period, amount=Decimal("-20000"),
            description="Denda telat", user=u,
        )
        item = calculate_payroll_items(period)[0]
        assert item.adjustment_amount == Decimal("80000.00")
        assert item.gross_wage == Decimal("130000.00")

    def test_negative_gross_rejected_names_worker(
        self, owner, weekly_sched
    ):
        from hr.records import create_adjustment
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        create_adjustment(
            t, worker=w, period=period, amount=Decimal("-70000"),
            description="Koreksi besar", user=u,
        )
        with pytest.raises(HRActionError) as exc:
            calculate_payroll_items(period)
        assert "Worker A" in str(exc.value)
        assert "negatif" in str(exc.value)

    def test_fixed_deductions_exceed_gross_rejected(
        self, owner, weekly_sched
    ):
        from hr.records import create_component_entry
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker C", "C-001")
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        enable_flags(t, enable_pph21=True)
        create_component_entry(
            t, worker=w, period=period, component="pph21",
            entry_date=None, quantity=Decimal("1"), rate=Decimal("10000"),
            description="PPh 21", user=u,
        )
        locked = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        with pytest.raises(HRActionError) as exc:
            calculate_payroll_items(locked)
        assert "Worker C" in str(exc.value)
        assert "melebihi upah bruto" in str(exc.value)

    def test_advance_deduction_limited_by_available(
        self, owner, weekly_sched
    ):
        from hr.advances import create_advance
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        create_advance(
            t, worker=w, principal_amount=Decimal("150000"),
            installment_amount=Decimal("150000"),
            start_date=date(2026, 11, 1), reason="Kasbon besar", user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        item = calculate_payroll_items(period)[0]
        # gross 50000; kasbon dibatasi hingga available sehingga net >= 0
        assert item.advance_deduction == Decimal("50000.00")
        assert item.net_wage == Decimal("0.00")


# ---------- payroll run ----------

@pytest.mark.django_db
class TestPayrollRun:
    def test_create_requires_locked_period(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = ensure_period(t, weekly_sched, date(2026, 12, 3))
        with pytest.raises(HRActionError) as exc:
            create_payroll_run(t, period, user=u)
        assert str(exc.value) == (
            "Kunci rekap periode terlebih dahulu sebelum menjalankan payroll."
        )

    def test_create_draft_success(self, owner, weekly_sched):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        assert run.status == PayrollRun.Status.DRAFT
        assert run.period_id == period.pk
        assert run.created_by_id == u.pk
        items = payroll_items_queryset(run)
        assert items.count() == 1
        assert items[0].gross_wage == Decimal("50000.00")

    def test_create_duplicate_run_rejected(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        create_payroll_run(t, period, user=u)
        with pytest.raises(HRActionError) as exc:
            create_payroll_run(t, period, user=u)
        assert "sudah memiliki payroll" in str(exc.value)

    def test_create_rejects_foreign_tenant(self, owner, plan, weekly_sched):
        u, t = owner
        other = Tenant.objects.create(
            name="Perusahaan B", slug="perusahaan-b",
            status=Tenant.Status.ACTIVE, email=u.email,
        )
        Subscription.objects.create(
            tenant=other, plan=plan, status=Subscription.Status.ACTIVE
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        with pytest.raises(HRActionError):
            create_payroll_run(other, period, user=u)

    def test_recalc_picks_up_new_advance(self, owner, weekly_sched):
        from hr.advances import create_advance
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        assert run.items.get().advance_deduction == Decimal("0.00")

        adv = create_advance(
            t, worker=w, principal_amount=Decimal("40000"),
            installment_amount=Decimal("40000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=u,
        )
        recalculate_payroll_run(run, user=u)
        item = run.items.get()
        assert item.advance_deduction == Decimal("40000.00")
        assert item.net_wage == Decimal("10000.00")
        # saldo kasbon tidak berubah selama draft/recalc
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("40000.00")

    def test_recalc_rejects_final(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)
        with pytest.raises(HRActionError) as exc:
            recalculate_payroll_run(run, user=u)
        assert "draft" in str(exc.value).lower()

    def test_delete_draft_then_unlock(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        delete_payroll_run(run, user=u)
        assert not PayrollRun.objects.filter(pk=run.pk).exists()
        assert not PayrollItem.objects.exists()
        unlocked = unlock_period(period, user=u)
        assert unlocked.status == PayPeriod.Status.OPEN

    def test_delete_rejects_final(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)
        with pytest.raises(HRActionError) as exc:
            delete_payroll_run(run, user=u)
        assert str(exc.value) == "Payroll final tidak dapat dihapus."


# ---------- finalisasi ----------

@pytest.mark.django_db
class TestFinalizePayrollRun:
    def test_finalize_success(self, owner, weekly_sched):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalized = finalize_payroll_run(run, user=u)
        assert finalized.status == PayrollRun.Status.FINAL
        assert finalized.finalized_by_id == u.pk
        assert finalized.finalized_at is not None
        item = finalized.items.get()
        assert item.base_wage == Decimal("50000.00")
        assert payroll_run_for_period(t, period).pk == run.pk

    def test_finalize_twice_rejected(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)
        with pytest.raises(HRActionError) as exc:
            finalize_payroll_run(run, user=u)
        assert "sudah final" in str(exc.value)

    def test_finalize_creates_repayment_and_paid_status(
        self, owner, weekly_sched
    ):
        from hr.advances import create_advance
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        adv = create_advance(
            t, worker=w, principal_amount=Decimal("30000"),
            installment_amount=Decimal("30000"),
            start_date=date(2026, 11, 1), reason="Kasbon lunas", user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)

        repayment = AdvanceRepayment.objects.get(payroll_run=run)
        assert repayment.advance_id == adv.pk
        assert repayment.amount == Decimal("30000.00")
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("0.00")
        assert adv.status == EmployeeAdvance.Status.PAID
        assert run.items.get().advance_deduction == Decimal("30000.00")

    def test_finalize_partial_repayment_stays_active(
        self, owner, weekly_sched
    ):
        from hr.advances import create_advance
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        adv = create_advance(
            t, worker=w, principal_amount=Decimal("100000"),
            installment_amount=Decimal("30000"),
            start_date=date(2026, 11, 1), reason="Kasbon sebagian", user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("70000.00")
        assert adv.status == EmployeeAdvance.Status.ACTIVE

    def test_finalize_advance_deducted_in_order(self, owner, weekly_sched):
        from hr.advances import create_advance
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        # gross 50000; available 50000
        adv_first = create_advance(
            t, worker=w, principal_amount=Decimal("30000"),
            installment_amount=Decimal("30000"),
            start_date=date(2026, 11, 1), reason="Kasbon pertama", user=u,
        )
        adv_second = create_advance(
            t, worker=w, principal_amount=Decimal("100000"),
            installment_amount=Decimal("100000"),
            start_date=date(2026, 11, 1), reason="Kasbon kedua", user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)

        # kasbon terlama dipotong dulu 30000, sisanya 20000 ke kasbon kedua
        first = AdvanceRepayment.objects.get(payroll_run=run, advance=adv_first)
        second = AdvanceRepayment.objects.get(
            payroll_run=run, advance=adv_second
        )
        assert first.amount == Decimal("30000.00")
        assert second.amount == Decimal("20000.00")
        adv_first.refresh_from_db()
        adv_second.refresh_from_db()
        assert adv_first.status == EmployeeAdvance.Status.PAID
        assert adv_second.remaining_balance == Decimal("80000.00")

    def test_finalize_chronological_order_blocks(
        self, owner, weekly_sched
    ):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        p1 = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        p2 = lock_period(t, weekly_sched, date(2026, 12, 10), user=u)
        run1 = create_payroll_run(t, p1, user=u)
        run2 = create_payroll_run(t, p2, user=u)

        # periode lebih awal masih draft → memblokir
        with pytest.raises(HRActionError) as exc:
            finalize_payroll_run(run2, user=u)
        assert str(exc.value) == (
            "Finalisasi payroll harus berurutan. "
            "Selesaikan payroll periode sebelumnya terlebih dahulu."
        )

        finalize_payroll_run(run1, user=u)
        finalized2 = finalize_payroll_run(run2, user=u)
        assert finalized2.status == PayrollRun.Status.FINAL

    def test_finalize_earlier_locked_without_run_blocks(
        self, owner, weekly_sched
    ):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        lock_period(t, weekly_sched, date(2026, 12, 3), user=u)  # tanpa run
        p2 = lock_period(t, weekly_sched, date(2026, 12, 10), user=u)
        run2 = create_payroll_run(t, p2, user=u)
        with pytest.raises(HRActionError) as exc:
            finalize_payroll_run(run2, user=u)
        assert "berurutan" in str(exc.value)

    def test_finalize_other_schedule_not_blocking(
        self, owner, weekly_sched, monthly_sched
    ):
        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        make_worker(t, monthly_sched, "Worker B", "B-001")
        # periode bulanan terkunci tanpa run final
        lock_period(t, monthly_sched, date(2026, 12, 3), user=u)
        p_weekly = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, p_weekly, user=u)
        finalized = finalize_payroll_run(run, user=u)
        assert finalized.status == PayrollRun.Status.FINAL

    def test_finalize_validation_failure_no_side_effects(
        self, owner, weekly_sched
    ):
        from hr.advances import create_advance
        from hr.records import create_adjustment
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        adv = create_advance(
            t, worker=w, principal_amount=Decimal("20000"),
            installment_amount=Decimal("20000"),
            start_date=date(2026, 11, 1), reason="Kasbon", user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)

        # penyesuaian negatif membuat bruto negatif saat finalisasi
        create_adjustment(
            t, worker=w, period=period, amount=Decimal("-80000"),
            description="Koreksi besar", user=u,
        )
        with pytest.raises(HRActionError) as exc:
            finalize_payroll_run(run, user=u)
        assert "negatif" in str(exc.value)

        run.refresh_from_db()
        assert run.status == PayrollRun.Status.DRAFT
        assert run.finalized_at is None
        assert AdvanceRepayment.objects.filter(payroll_run=run).count() == 0
        adv.refresh_from_db()
        assert adv.remaining_balance == Decimal("20000.00")
        assert adv.status == EmployeeAdvance.Status.ACTIVE

    def test_finalize_snapshot_immutable(self, owner, weekly_sched, monthly_sched):
        u, t = owner
        w = make_worker(t, weekly_sched, "Worker A", "A-001")
        mark_present(t, w, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        finalize_payroll_run(run, user=u)

        # ubah data pekerja setelah final; snapshot tidak boleh berubah
        w.full_name = "Worker A Baru"
        w.daily_rate = Decimal("75000")
        w.pay_schedule = monthly_sched
        w.save()

        item = run.items.get()
        assert item.worker_name == "Worker A"
        assert item.daily_rate == Decimal("50000.00")
        assert item.base_wage == Decimal("50000.00")
        assert item.net_wage == Decimal("50000.00")


# ---------- helper tampilan ----------

@pytest.mark.django_db
class TestPayrollSummary:
    def test_summary_totals(self, owner, weekly_sched):
        u, t = owner
        w_a = make_worker(t, weekly_sched, "Worker A", "A-001")
        w_b = make_worker(t, weekly_sched, "Worker B", "B-001")
        mark_present(t, w_a, date(2026, 12, 2), u)
        mark_present(t, w_a, date(2026, 12, 3), u)
        mark_present(t, w_b, date(2026, 12, 2), u)
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        summary = payroll_summary(run)
        assert summary["item_count"] == 2
        assert summary["total_gross"] == Decimal("150000.00")
        assert summary["total_net"] == Decimal("150000.00")
        assert summary["total_deductions"] == Decimal("0.00")
        assert summary["total_advance"] == Decimal("0.00")

    def test_items_queryset_sorted_and_related(self, owner, weekly_sched):
        u, t = owner
        make_worker(t, weekly_sched, "Zed", "Z-001")
        make_worker(t, weekly_sched, "Adam", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        names = [
            item.worker_name
            for item in payroll_items_queryset(run).select_related("worker")
        ]
        assert names == ["Adam", "Zed"]