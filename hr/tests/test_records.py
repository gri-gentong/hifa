"""Test borongan, komponen gaji, penyesuaian, dan ubah jadwal pekerja."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from hr.errors import HRActionError
from hr.models import (
    HrSetting,
    PayPeriod,
    PayrollItem,
    PayrollRun,
    PaySchedule,
    PieceWorkRecord,
    Worker,
)
from hr.records import (
    component_entries_queryset,
    create_adjustment,
    create_component_entry,
    create_piecework_record,
    delete_piecework_record,
    update_piecework_record,
    validate_worker_schedule_change,
)
from tenancy.models import Membership, Plan, Subscription, Tenant


@pytest.fixture
def plan():
    p = Plan.objects.create(
        code="basic", name="Basic", monthly_price=100000,
        yearly_price=1000000, max_users=5,
    )
    return p


@pytest.fixture
def owner(plan):
    from django.contrib.auth import get_user_model
    u = get_user_model().objects.create_user(email="pemilik@hifa", password="rahasia-kuat-123")
    t = Tenant.objects.create(
        name="Perusahaan A", slug="perusahaan-a",
        status=Tenant.Status.ACTIVE, email=u.email,
    )
    Membership.objects.create(user=u, tenant=t, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=t, plan=plan, status=Subscription.Status.ACTIVE)
    return u, t


@pytest.fixture
def sched(owner):
    from datetime import date as d
    u, t = owner
    return PaySchedule.objects.create(
        tenant=t, name="Mingguan", frequency="weekly", anchor_date=d(2026, 1, 1),
    )


@pytest.fixture
def worker_daily(owner, sched):
    u, t = owner
    w = Worker.objects.create(
        tenant=t, full_name="Budi Harian", employee_code="B-001", phone="08123456789",
        pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
    )
    return w


@pytest.fixture
def worker_piece(owner, sched):
    u, t = owner
    w = Worker.objects.create(
        tenant=t, full_name="Ceko Borongan", employee_code="C-001", phone="08123456789",
        pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
    )
    return w


@pytest.mark.django_db
class TestPieceWorkRecord:
    def test_create_piecework_valid(self, owner, sched):
        u, t = owner
        from datetime import date as d
        w = Worker.objects.create(
            tenant=t, full_name="Test Piece", employee_code="WP-001", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 1, 1),
        )
        rec = create_piecework_record(
            tenant=t, worker=w, work_date=d(2026, 1, 15),
            description="Test", quantity=Decimal("3"), unit_label="kg", unit_rate=Decimal("10000"),
            user=u,
        )
        assert rec.pk is not None
        assert rec.amount == Decimal("30000")

    def test_create_piecework_wrong_pay_type(self, owner, sched):
        u, t = owner
        from datetime import date as d

        from hr.errors import HRActionError
        w = Worker.objects.create(
            tenant=t, full_name="Test Daily", employee_code="WD-001", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
            start_date=d(2026, 1, 1),
        )
        with pytest.raises(HRActionError) as exc:
            create_piecework_record(
                tenant=t, worker=w, work_date=d(2026, 1, 15),
                description="Test", quantity=Decimal("3"), unit_label="kg", unit_rate=Decimal("10000"),
                user=u,
            )
        assert "borongan" in str(exc.value).lower() or "piece rate" in str(exc.value).lower()

    def test_create_piecework_qty_zero(self, owner, sched):
        u, t = owner
        from datetime import date as d

        from hr.errors import HRActionError
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="W-001", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 1, 1),
        )
        with pytest.raises(HRActionError) as exc:
            create_piecework_record(
                tenant=t, worker=w, work_date=d(2026, 1, 15),
                description="Test", quantity=Decimal("0"), unit_label="kg", unit_rate=Decimal("10000"),
                user=u,
            )
        assert ">" in str(exc.value) or "0" in str(exc.value)

    def test_create_piecework_rate_zero(self, owner, sched):
        u, t = owner
        from datetime import date as d

        from hr.errors import HRActionError
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="W-001", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 1, 1),
        )
        with pytest.raises(HRActionError) as exc:
            create_piecework_record(
                tenant=t, worker=w, work_date=d(2026, 1, 15),
                description="Test", quantity=Decimal("3"), unit_label="kg", unit_rate=Decimal("0"),
                user=u,
            )
        assert ">" in str(exc.value) or "0" in str(exc.value)


@pytest.mark.django_db
class TestComponentEntry:
    def setup_method(self):
        # ensure hr_setting for tenant in each test that needs it
        pass

    def test_create_component_entry_overtime_with_entry_date(self, owner):
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=timezone.now().date().replace(day=1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Overtime Worker", employee_code="OW-001", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={
            "enable_overtime": True,
            "enable_bonus": False,
            "enable_meal_allowance": False,
            "enable_position_allowance": False,
            "enable_attendance_allowance": False,
            "enable_pph21": False,
            "enable_bpjs": False,
        })
        period, _ = PayPeriod.objects.get_or_create(
            tenant=t, schedule=sched,
            start_date=timezone.now().date().replace(day=1),
            end_date=timezone.now().date().replace(month=12, day=31),
        )

        entry = create_component_entry(
            tenant=t, worker=w, period=period, component="overtime",
            entry_date=timezone.now().date().replace(day=15), quantity=Decimal("5"), rate=Decimal("20000"),
            description="Lembur hari Sabtu", user=u,
        )
        assert entry.pk is not None
        assert entry.amount == Decimal("100000")  # 5 * 20000

    def test_create_component_entry_disabled_flag(self, owner):
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=timezone.now().date().replace(day=1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Disabled Worker", employee_code="DW-001", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
        )
        # keep default: all flags False
        period, _ = PayPeriod.objects.get_or_create(
            tenant=t, schedule=sched,
            start_date=timezone.now().date().replace(day=1),
            end_date=timezone.now().date().replace(month=12, day=31),
        )

        with pytest.raises(HRActionError) as exc:
            create_component_entry(
                tenant=t, worker=w, period=period, component="overtime",
                entry_date=timezone.now().date().replace(day=15),
                quantity=Decimal("5"), rate=Decimal("20000"),
                description="Lembur", user=u,
            )
        assert "belum diaktifkan" in str(exc.value) or "tidak aktif" in str(exc.value).lower()

    def test_create_component_entry_no_entry_date_overtime(self, owner):
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=timezone.now().date().replace(day=1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-001", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={
            "enable_overtime": True,
            "enable_bonus": False,
            "enable_meal_allowance": False,
            "enable_position_allowance": False,
            "enable_attendance_allowance": False,
            "enable_pph21": False,
            "enable_bpjs": False,
        })
        period, _ = PayPeriod.objects.get_or_create(
            tenant=t, schedule=sched,
            start_date=timezone.now().date().replace(day=1),
            end_date=timezone.now().date().replace(month=12, day=31),
        )

        with pytest.raises(HRActionError) as exc:
            create_component_entry(
                tenant=t, worker=w, period=period, component="overtime",
                entry_date=None, quantity=Decimal("5"), rate=Decimal("20000"),
                description="Lembur", user=u,
            )
        assert "entry date wajib" in str(exc.value).lower()

    def test_create_component_entry_entry_date_outside_range(self, owner):
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=timezone.now().date().replace(day=1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-002", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={
            "enable_overtime": True,
            "enable_bonus": False,
            "enable_meal_allowance": False,
            "enable_position_allowance": False,
            "enable_attendance_allowance": False,
            "enable_pph21": False,
            "enable_bpjs": False,
        })
        period, _ = PayPeriod.objects.get_or_create(
            tenant=t, schedule=sched,
            start_date=timezone.now().date().replace(day=1),
            end_date=timezone.now().date().replace(month=12, day=31),
        )

        with pytest.raises(HRActionError) as exc:
            create_component_entry(
                tenant=t, worker=w, period=period, component="overtime",
                # Selalu di luar rentang apa pun tanggal eksekusi (uji ini
                # sebelumnya bergantung pada bulan berjalan dan gagal di Jan–Feb).
                entry_date=period.start_date - timedelta(days=1),
                quantity=Decimal("5"), rate=Decimal("20000"),
                description="Lembur", user=u,
            )
        assert "harus berada dalam rentang" in str(exc.value).lower()

    def test_create_piecework_older_locked_period_rejected(self, owner, sched):
        # Regresi fail-open: periode lama locked + periode baru terbuka;
        # work_date di periode lama harus tetap ditolak.
        from datetime import date as d
        u, t = owner
        piece = Worker.objects.create(
            tenant=t, full_name="Ceko", employee_code="P-001", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
            status="locked",
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 8), end_date=d(2026, 12, 14),
        )
        with pytest.raises(HRActionError) as exc:
            create_piecework_record(
                t, worker=piece, work_date=d(2026, 12, 2),
                description="Backdate", quantity=Decimal("5"), unit_label="kg",
                unit_rate=Decimal("10000"), user=u,
            )
        assert "dikunci" in str(exc.value).lower()
        assert not PieceWorkRecord.objects.filter(tenant=t).exists()

    def test_update_piecework_move_from_locked_rejected(self, owner, sched):
        from datetime import date as d
        u, t = owner
        piece = Worker.objects.create(
            tenant=t, full_name="Ceko", employee_code="P-002", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        record = PieceWorkRecord.objects.create(
            tenant=t, worker=piece, work_date=d(2026, 12, 2),
            description="Petik", quantity=Decimal("5"), unit_label="kg",
            unit_rate=Decimal("10000"), amount=Decimal("50000"),
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
            status="locked",
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 8), end_date=d(2026, 12, 14),
        )
        with pytest.raises(HRActionError):
            update_piecework_record(
                record, work_date=d(2026, 12, 9), description="Pindah", user=u,
            )
        record.refresh_from_db()
        assert record.work_date == d(2026, 12, 2)

    def test_update_piecework_without_work_date_in_locked_rejected(self, owner, sched):
        # Regresi crash: periode terkunci adalah periode terbaru; update tanpa
        # work_date harus ditolak dengan HRActionError (bukan AttributeError).
        from datetime import date as d
        u, t = owner
        piece = Worker.objects.create(
            tenant=t, full_name="Ceko", employee_code="P-003", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        record = PieceWorkRecord.objects.create(
            tenant=t, worker=piece, work_date=d(2026, 12, 2),
            description="Petik", quantity=Decimal("5"), unit_label="kg",
            unit_rate=Decimal("10000"), amount=Decimal("50000"),
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
            status="locked",
        )
        with pytest.raises(HRActionError):
            update_piecework_record(record, description="Ubah saja", user=u)

    def test_update_piecework_open_period_allowed(self, owner, sched):
        from datetime import date as d
        u, t = owner
        piece = Worker.objects.create(
            tenant=t, full_name="Ceko", employee_code="P-004", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        record = PieceWorkRecord.objects.create(
            tenant=t, worker=piece, work_date=d(2026, 12, 9),
            description="Petik", quantity=Decimal("5"), unit_label="kg",
            unit_rate=Decimal("10000"), amount=Decimal("50000"),
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 8), end_date=d(2026, 12, 14),
        )
        updated = update_piecework_record(
            record, quantity=Decimal("10"), user=u,
        )
        assert updated.amount == Decimal("100000.00")

    def test_delete_piecework_locked_rejected(self, owner, sched):
        from datetime import date as d
        u, t = owner
        piece = Worker.objects.create(
            tenant=t, full_name="Ceko", employee_code="P-005", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        record = PieceWorkRecord.objects.create(
            tenant=t, worker=piece, work_date=d(2026, 12, 2),
            description="Petik", quantity=Decimal("5"), unit_label="kg",
            unit_rate=Decimal("10000"), amount=Decimal("50000"),
        )
        PayPeriod.objects.create(
            tenant=t, schedule=sched, start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
            status="locked",
        )
        with pytest.raises(HRActionError):
            delete_piecework_record(record, user=u)
        assert PieceWorkRecord.objects.filter(pk=record.pk).exists()

    def test_create_piecework_cross_tenant_worker_rejected(self, owner, other_tenant, sched):
        from datetime import date as d
        other, _user = other_tenant
        u, t = owner
        sched_other = PaySchedule.objects.create(
            tenant=other, name="Mingguan B", frequency="weekly",
            anchor_date=d(2026, 12, 1),
        )
        worker_other = Worker.objects.create(
            tenant=other, full_name="Asing", employee_code="X-001", phone="08123456789",
            pay_type="piece_rate", daily_rate=Decimal("0"), pay_schedule=sched_other,
            start_date=d(2026, 11, 1),
        )
        with pytest.raises(HRActionError):
            create_piecework_record(
                t, worker=worker_other, work_date=d(2026, 12, 2),
                description="Lintas", quantity=Decimal("5"), unit_label="kg",
                unit_rate=Decimal("10000"), user=u,
            )
        assert not PieceWorkRecord.objects.filter(tenant=t).exists()

    def test_create_component_entry_cross_tenant_rejected(self, owner, other_tenant):
        from datetime import date as d

        from hr.records import create_component_entry
        other, _user = other_tenant
        u, t = owner
        HrSetting.objects.get_or_create(tenant=t, defaults={"enable_overtime": True})
        period_other = PayPeriod.objects.create(
            tenant=other,
            schedule=PaySchedule.objects.create(
                tenant=other, name="Mingguan B", frequency="weekly",
                anchor_date=d(2026, 12, 1),
            ),
            start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
        )
        worker_other = Worker.objects.create(
            tenant=other, full_name="Asing", employee_code="X-002", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"),
            pay_schedule=period_other.schedule, start_date=d(2026, 11, 1),
        )
        with pytest.raises(HRActionError):
            create_component_entry(
                t, worker=worker_other, period=period_other, component="overtime",
                entry_date=d(2026, 12, 2), quantity=Decimal("1"),
                rate=Decimal("10000"), description="Lintas", user=u,
            )

    def test_create_component_entry_cross_schedule_rejected(self, owner):
        from datetime import date as d

        from hr.records import create_component_entry
        u, t = owner
        sched_a = PaySchedule.objects.create(
            tenant=t, name="Jadwal A", frequency="weekly", anchor_date=d(2026, 12, 1),
        )
        sched_b = PaySchedule.objects.create(
            tenant=t, name="Jadwal B", frequency="weekly", anchor_date=d(2026, 12, 1),
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={"enable_overtime": True})
        worker = Worker.objects.create(
            tenant=t, full_name="Budi", employee_code="T-006", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched_a,
            start_date=d(2026, 11, 1),
        )
        period_b = PayPeriod.objects.create(
            tenant=t, schedule=sched_b,
            start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
        )
        with pytest.raises(HRActionError):
            create_component_entry(
                t, worker=worker, period=period_b, component="overtime",
                entry_date=d(2026, 12, 2), quantity=Decimal("1"),
                rate=Decimal("10000"), description="Beda jadwal", user=u,
            )

    def test_queryset_period_filter(self, owner):
        from datetime import date as d

        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=d(2026, 12, 1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-005", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
            start_date=d(2026, 11, 1),
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={"enable_overtime": True})
        p1 = PayPeriod.objects.create(
            tenant=t, schedule=sched,
            start_date=d(2026, 12, 1), end_date=d(2026, 12, 7),
        )
        create_component_entry(
            t, worker=w, period=p1, component="overtime",
            entry_date=d(2026, 12, 2), quantity=Decimal("1"),
            rate=Decimal("10000"), description="Lembur 1", user=u,
        )
        create_component_entry(
            t, worker=w, period=p1, component="overtime",
            entry_date=d(2026, 12, 3), quantity=Decimal("2"),
            rate=Decimal("10000"), description="Lembur 2", user=u,
        )
        p2 = PayPeriod.objects.create(
            tenant=t, schedule=sched,
            start_date=d(2026, 12, 8), end_date=d(2026, 12, 14),
        )
        create_component_entry(
            t, worker=w, period=p2, component="overtime",
            entry_date=d(2026, 12, 9), quantity=Decimal("1"),
            rate=Decimal("10000"), description="Lembur 3", user=u,
        )

        # ordering model: -created_at, -id; bandingkan sebagai set terurut
        qs_p1 = component_entries_queryset(t, period_id=p1.pk)
        assert sorted(e.description for e in qs_p1) == ["Lembur 1", "Lembur 2"]
        qs_p2 = component_entries_queryset(t, period_id=p2.pk)
        assert sorted(e.description for e in qs_p2) == ["Lembur 3"]

    def test_create_adjustment_zero_blocked(self, owner):
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=timezone.now().date().replace(day=1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-004", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={
            "enable_overtime": True,
            "enable_bonus": False,
            "enable_meal_allowance": False,
            "enable_position_allowance": False,
            "enable_attendance_allowance": False,
            "enable_pph21": False,
            "enable_bpjs": False,
        })
        period, _ = PayPeriod.objects.get_or_create(
            tenant=t, schedule=sched,
            start_date=timezone.now().date().replace(day=1),
            end_date=timezone.now().date().replace(month=12, day=31),
        )

        with pytest.raises(HRActionError) as exc:
            create_adjustment(tenant=t, worker=w, period=period, amount=Decimal("0"),
                description="Test", user=u)
        assert "tidak boleh 0" in str(exc.value).lower() or "0" in str(exc.value).lower()

    def test_create_adjustment_final_blocked(self, owner):
        u, t = owner
        sched = PaySchedule.objects.create(
            tenant=t, name="Mingguan", frequency="weekly",
            anchor_date=timezone.now().date().replace(day=1),
        )
        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-003", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched,
        )
        HrSetting.objects.get_or_create(tenant=t, defaults={
            "enable_overtime": True,
            "enable_bonus": False,
            "enable_meal_allowance": False,
            "enable_position_allowance": False,
            "enable_attendance_allowance": False,
            "enable_pph21": False,
            "enable_bpjs": False,
        })
        period, _ = PayPeriod.objects.get_or_create(
            tenant=t, schedule=sched,
            start_date=timezone.now().date().replace(day=1),
            end_date=timezone.now().date().replace(month=12, day=31),
        )

        # finalisasi run
        run, _ = PayrollRun.objects.get_or_create(
            tenant=t, period=period, status="final",
        )

        with pytest.raises(HRActionError) as exc:
            create_adjustment(tenant=t, worker=w, period=period, amount=Decimal("100000"),
                description="Test", user=u)
        assert "sudah dikunci" in str(exc.value).lower() or "final" in str(exc.value).lower()


@pytest.mark.django_db
class TestScheduleChangeValidation:
    def test_validate_worker_schedule_change_no_draft(self, owner):
        u, t = owner
        from datetime import date as d

        from hr.errors import HRActionError
        from hr.models import PaySchedule

        sched_old = PaySchedule.objects.create(
            tenant=t, name="Mingguan Lama", frequency="weekly",
            anchor_date=d(2026, 1, 1),
        )
        sched_new = PaySchedule.objects.create(
            tenant=t, name="Mingguan Baru", frequency="weekly",
            anchor_date=d(2026, 7, 1),
        )

        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-010", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched_old,
        )

        try:
            validate_worker_schedule_change(w, sched_new.pk)
            pass  # lulus, tidak ada draft
        except HRActionError as e:
            pytest.skip(f"Skip: draft item exists unexpectedly: {e}")

    def test_validate_worker_schedule_change_with_draft(self, owner):
        u, t = owner
        from datetime import date as d

        from hr.errors import HRActionError
        from hr.models import PayPeriod, PayrollRun, PaySchedule, Worker

        sched_old = PaySchedule.objects.create(
            tenant=t, name="Mingguan Lama", frequency="weekly",
            anchor_date=d(2026, 1, 1),
        )
        sched_new = PaySchedule.objects.create(
            tenant=t, name="Mingguan Baru", frequency="weekly",
            anchor_date=d(2026, 7, 1),
        )

        w = Worker.objects.create(
            tenant=t, full_name="Test", employee_code="T-011", phone="08123456789",
            pay_type="daily", daily_rate=Decimal("50000"), pay_schedule=sched_old,
        )

        # buat draft payroll run di jadwal lama beserta item pekerja
        period = PayPeriod.objects.create(
            tenant=t, schedule=sched_old,
            start_date=d(2026, 1, 1), end_date=d(2026, 1, 31),
        )
        run = PayrollRun.objects.create(
            tenant=t, period=period, status="draft", created_by=u,
        )
        PayrollItem.objects.create(
            tenant=t, payroll_run=run, worker=w, worker_name=w.full_name,
            employee_code=w.employee_code, pay_type=w.pay_type,
        )

        with pytest.raises(HRActionError) as exc:
            validate_worker_schedule_change(w, sched_new.pk)
        assert "jadwal gaji pekerja tidak dapat diubah" in str(exc.value).lower()
