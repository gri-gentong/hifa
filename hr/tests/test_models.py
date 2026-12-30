from datetime import date, time
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.utils import timezone

from hr.models import (
    AdvanceRepayment,
    AttendanceCorrection,
    AttendanceDevice,
    AttendanceEvent,
    EmployeeAdvance,
    HrSetting,
    PayPeriod,
    PayrollAdjustment,
    PayrollComponentEntry,
    PayrollItem,
    PayrollRun,
    PaySchedule,
    PieceWorkRecord,
    Worker,
    WorkerDeviceIdentity,
    quantize_money,
    quantize_quantity,
)
from tenancy.audit_trail import (
    _eligible,
    audited_model_labels,
    reset_audit_request,
    set_audit_request,
)
from tenancy.models import TenantAuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def schedule(tenant):
    return PaySchedule.objects.create(
        tenant=tenant,
        name="Mingguan Pagi",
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
        daily_rate=Decimal("120000"),
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )


@pytest.fixture
def piece_worker(tenant, schedule):
    return Worker.objects.create(
        tenant=tenant,
        full_name="Siti Borongan",
        pay_type=Worker.PayType.PIECE_RATE,
        daily_rate=Decimal("0"),
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )


@pytest.fixture
def period(tenant, schedule):
    return PayPeriod.objects.create(
        tenant=tenant,
        schedule=schedule,
        start_date=date(2026, 1, 5),
        end_date=date(2026, 1, 11),
    )


@pytest.fixture
def device(tenant):
    return AttendanceDevice.objects.create(
        tenant=tenant,
        name="Mesin Absensi Pintu Dua",
        code="DEV-001",
        token_hash="a" * 64,
        token_last4="1234",
    )


def test_hr_setting_default_all_flags_false(tenant):
    setting = HrSetting.objects.create(tenant=tenant)
    for field in (
        "enable_overtime",
        "enable_bonus",
        "enable_meal_allowance",
        "enable_position_allowance",
        "enable_attendance_allowance",
        "enable_pph21",
        "enable_bpjs",
    ):
        assert getattr(setting, field) is False


def test_semua_model_hr_dapat_dibuat_dan_str_informatif(
    tenant, owner, schedule, worker, piece_worker, period, device
):
    identity = WorkerDeviceIdentity.objects.create(
        tenant=tenant,
        worker=worker,
        device=device,
        device_user_id="1001",
    )
    event = AttendanceEvent.objects.create(
        tenant=tenant,
        device=device,
        device_user_id="1001",
        occurred_at=timezone.now(),
        direction=AttendanceEvent.Direction.IN,
        device_log_id="log-1",
        worker=worker,
    )
    correction = AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        check_in=time(8, 0),
        check_out=time(17, 0),
        reason="Lupa absen",
        status=AttendanceCorrection.Status.PENDING,
        requested_by=owner,
        requested_at=timezone.now(),
    )
    piece = PieceWorkRecord.objects.create(
        tenant=tenant,
        worker=piece_worker,
        work_date=date(2026, 1, 6),
        description="Angkut baglog",
        quantity=Decimal("3.5"),
        unit_label="baglog",
        unit_rate=Decimal("1000"),
        amount=Decimal("3500"),
        created_by=owner,
    )
    component = PayrollComponentEntry.objects.create(
        tenant=tenant,
        worker=worker,
        period=period,
        component=PayrollComponentEntry.Component.OVERTIME,
        entry_date=date(2026, 1, 6),
        quantity=Decimal("2"),
        rate=Decimal("15000"),
        amount=Decimal("30000"),
        created_by=owner,
    )
    advance = EmployeeAdvance.objects.create(
        tenant=tenant,
        worker=worker,
        principal_amount=Decimal("500000"),
        remaining_balance=Decimal("500000"),
        installment_amount=Decimal("100000"),
        start_date=date(2026, 1, 1),
        reason="Biaya sekolah",
        status=EmployeeAdvance.Status.ACTIVE,
        requested_by=owner,
        requested_at=timezone.now(),
        approved_by=owner,
        approved_at=timezone.now(),
    )
    run = PayrollRun.objects.create(
        tenant=tenant,
        period=period,
        status=PayrollRun.Status.DRAFT,
        created_by=owner,
    )
    repayment = AdvanceRepayment.objects.create(
        tenant=tenant,
        advance=advance,
        payroll_run=run,
        amount=Decimal("100000"),
    )
    adjustment = PayrollAdjustment.objects.create(
        tenant=tenant,
        worker=worker,
        period=period,
        amount=Decimal("50000"),
        description="Bonus tambahan",
        created_by=owner,
    )
    item = PayrollItem.objects.create(
        tenant=tenant,
        payroll_run=run,
        worker=worker,
        worker_name=worker.full_name,
        employee_code=worker.employee_code,
        pay_type=worker.pay_type,
        days_present=5,
        daily_rate=worker.daily_rate,
        piece_amount=Decimal("0"),
        base_wage=Decimal("600000"),
        overtime_amount=Decimal("30000"),
        bonus_amount=Decimal("0"),
        meal_allowance_amount=Decimal("0"),
        position_allowance_amount=Decimal("0"),
        attendance_allowance_amount=Decimal("0"),
        adjustment_amount=Decimal("50000"),
        gross_wage=Decimal("680000"),
        pph21_deduction=Decimal("0"),
        bpjs_deduction=Decimal("0"),
        advance_deduction=Decimal("100000"),
        total_deductions=Decimal("100000"),
        net_wage=Decimal("580000"),
    )

    assert "Jamur Jaya" in str(HrSetting.objects.create(tenant=tenant))
    assert "Mingguan Pagi" in str(schedule)
    assert worker.full_name in str(worker)
    assert piece_worker.full_name in str(piece_worker)
    assert "Periode" in str(period)
    assert device.name in str(device)
    assert worker.full_name in str(identity)
    assert "Masuk" in str(event)
    assert "Menunggu" in str(correction)
    assert piece.unit_label in str(piece)
    assert "Lembur" in str(component)
    assert "Aktif" in str(advance)
    assert "Pembayaran kasbon" in str(repayment)
    assert "Penyesuaian" in str(adjustment)
    assert "Draf" in str(run)
    assert worker.full_name in str(item)

    assert PaySchedule.Frequency.WEEKLY == "weekly"
    assert PaySchedule.Frequency.BIWEEKLY == "biweekly"
    assert PaySchedule.Frequency.MONTHLY == "monthly"
    assert Worker.AllowanceBasis.PER_PERIOD == "per_period"
    assert Worker.AllowanceBasis.PER_PRESENT_DAY == "per_present_day"
    assert PayPeriod.Status.LOCKED == "locked"
    assert AttendanceEvent.Direction.OUT == "out"
    assert AttendanceCorrection.Status.APPROVED == "approved"
    assert PayrollComponentEntry.Component.PPH21 == "pph21"
    assert EmployeeAdvance.Status.PAID == "paid"
    assert PayrollRun.Status.FINAL == "final"


def test_hr_setting_tenant_satu_satu(tenant):
    HrSetting.objects.create(tenant=tenant)
    with pytest.raises(IntegrityError), transaction.atomic():
        HrSetting.objects.create(tenant=tenant)


def test_pay_schedule_nama_unik_per_tenant(tenant, other_tenant):
    schedule = PaySchedule.objects.create(
        tenant=tenant,
        name="Mingguan Sore",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        PaySchedule.objects.create(
            tenant=tenant,
            name=schedule.name,
            frequency=PaySchedule.Frequency.WEEKLY,
            anchor_date=date(2026, 1, 5),
        )
    other, _ = other_tenant
    PaySchedule.objects.create(
        tenant=other,
        name=schedule.name,
        frequency=PaySchedule.Frequency.MONTHLY,
        anchor_date=date(2026, 1, 1),
    )


def test_worker_employee_code_unik_bila_diisi(tenant, schedule):
    Worker.objects.create(
        tenant=tenant,
        full_name="Pekerja Pertama",
        employee_code="K-100",
        pay_type=Worker.PayType.DAILY,
        daily_rate=Decimal("100000"),
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Worker.objects.create(
            tenant=tenant,
            full_name="Pekerja Kedua",
            employee_code="K-100",
            pay_type=Worker.PayType.DAILY,
            daily_rate=Decimal("100000"),
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        )
    Worker.objects.create(
        tenant=tenant,
        full_name="Pekerja Tanpa Kode A",
        employee_code="",
        pay_type=Worker.PayType.DAILY,
        daily_rate=Decimal("100000"),
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )
    Worker.objects.create(
        tenant=tenant,
        full_name="Pekerja Tanpa Kode B",
        employee_code="",
        pay_type=Worker.PayType.DAILY,
        daily_rate=Decimal("100000"),
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )


def test_pay_period_unik_dan_rentang_valid(tenant, schedule):
    PayPeriod.objects.create(
        tenant=tenant,
        schedule=schedule,
        start_date=date(2026, 1, 5),
        end_date=date(2026, 1, 11),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 10),
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 1, 31),
        )


def test_attendance_device_code_unik_global(tenant, other_tenant):
    AttendanceDevice.objects.create(
        tenant=tenant,
        name="Perangkat A",
        code="DEV-GLOBAL",
        token_hash="b" * 64,
        token_last4="9999",
    )
    other, _ = other_tenant
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceDevice.objects.create(
            tenant=other,
            name="Perangkat B",
            code="DEV-GLOBAL",
            token_hash="c" * 64,
            token_last4="8888",
        )


def test_worker_device_identity_unik(tenant, worker, device):
    WorkerDeviceIdentity.objects.create(
        tenant=tenant,
        worker=worker,
        device=device,
        device_user_id="1001",
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkerDeviceIdentity.objects.create(
            tenant=tenant,
            worker=worker,
            device=device,
            device_user_id="1001",
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkerDeviceIdentity.objects.create(
            tenant=tenant,
            worker=worker,
            device=device,
            device_user_id="2002",
        )


def test_attendance_event_unik_per_device_log(tenant, worker, device):
    AttendanceEvent.objects.create(
        tenant=tenant,
        device=device,
        device_user_id="1001",
        occurred_at=timezone.now(),
        direction=AttendanceEvent.Direction.IN,
        device_log_id="log-1",
        worker=worker,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceEvent.objects.create(
            tenant=tenant,
            device=device,
            device_user_id="1001",
            occurred_at=timezone.now(),
            direction=AttendanceEvent.Direction.OUT,
            device_log_id="log-1",
            worker=worker,
        )
    other_device = AttendanceDevice.objects.create(
        tenant=tenant,
        name="Perangkat Lain",
        code="DEV-002",
        token_hash="d" * 64,
        token_last4="5678",
    )
    AttendanceEvent.objects.create(
        tenant=tenant,
        device=other_device,
        device_user_id="1001",
        occurred_at=timezone.now(),
        direction=AttendanceEvent.Direction.OUT,
        device_log_id="log-1",
        worker=worker,
    )


def test_attendance_correction_pending_unik_dan_check_absen(tenant, worker):
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        check_in=time(8, 0),
        reason="Lupa absen",
        status=AttendanceCorrection.Status.PENDING,
        requested_at=timezone.now(),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceCorrection.objects.create(
            tenant=tenant,
            worker=worker,
            date=date(2026, 1, 6),
            is_present=True,
            check_in=time(8, 5),
            reason="Duplikat",
            status=AttendanceCorrection.Status.PENDING,
            requested_at=timezone.now(),
        )
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        check_in=time(8, 0),
        reason="Sudah disetujui",
        status=AttendanceCorrection.Status.APPROVED,
        requested_at=timezone.now(),
        approved_at=timezone.now(),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceCorrection.objects.create(
            tenant=tenant,
            worker=worker,
            date=date(2026, 1, 7),
            is_present=False,
            check_in=time(8, 0),
            reason="Tidak hadir",
            status=AttendanceCorrection.Status.PENDING,
            requested_at=timezone.now(),
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceCorrection.objects.create(
            tenant=tenant,
            worker=worker,
            date=date(2026, 1, 8),
            is_present=True,
            check_in=time(17, 0),
            check_out=time(8, 0),
            reason="Jam terbalik",
            status=AttendanceCorrection.Status.PENDING,
            requested_at=timezone.now(),
        )


def test_repayment_payroll_dan_item_unik(tenant, owner, worker, period):
    advance = EmployeeAdvance.objects.create(
        tenant=tenant,
        worker=worker,
        principal_amount=Decimal("200000"),
        remaining_balance=Decimal("200000"),
        installment_amount=Decimal("100000"),
        start_date=date(2026, 1, 1),
        reason="Kasbon",
        status=EmployeeAdvance.Status.ACTIVE,
    )
    run = PayrollRun.objects.create(
        tenant=tenant,
        period=period,
        status=PayrollRun.Status.DRAFT,
        created_by=owner,
    )
    AdvanceRepayment.objects.create(
        tenant=tenant,
        advance=advance,
        payroll_run=run,
        amount=Decimal("100000"),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        AdvanceRepayment.objects.create(
            tenant=tenant,
            advance=advance,
            payroll_run=run,
            amount=Decimal("50000"),
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollRun.objects.create(
            tenant=tenant,
            period=period,
            status=PayrollRun.Status.DRAFT,
            created_by=owner,
        )
    PayrollItem.objects.create(
        tenant=tenant,
        payroll_run=run,
        worker=worker,
        worker_name=worker.full_name,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollItem.objects.create(
            tenant=tenant,
            payroll_run=run,
            worker=worker,
            worker_name=worker.full_name,
        )


def test_payroll_adjustment_amount_tidak_nol(tenant, worker, period):
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollAdjustment.objects.create(
            tenant=tenant,
            worker=worker,
            period=period,
            amount=Decimal("0"),
            description="Nol",
        )


def test_clean_dasar_validasi_pekerja_dan_relasi_tenant(
    tenant, other_tenant, schedule, period
):
    other, _ = other_tenant
    other_schedule = PaySchedule.objects.create(
        tenant=other,
        name="Jadwal Tenant Lain",
        frequency=PaySchedule.Frequency.MONTHLY,
        anchor_date=date(2026, 1, 1),
    )
    with pytest.raises(ValidationError) as exc:
        Worker(
            tenant=tenant,
            full_name="Tanpa Upah",
            pay_type=Worker.PayType.DAILY,
            daily_rate=Decimal("0"),
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        ).full_clean()
    assert "daily_rate" in exc.value.message_dict

    with pytest.raises(ValidationError) as exc:
        Worker(
            tenant=tenant,
            full_name="Borongan Ada Tarif",
            pay_type=Worker.PayType.PIECE_RATE,
            daily_rate=Decimal("100000"),
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        ).full_clean()
    assert "daily_rate" in exc.value.message_dict

    with pytest.raises(ValidationError) as exc:
        Worker(
            tenant=other,
            full_name="Lintas Tenant",
            pay_type=Worker.PayType.DAILY,
            daily_rate=Decimal("100000"),
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        ).full_clean()
    assert "pay_schedule" in exc.value.message_dict

    valid_worker = Worker(
        tenant=tenant,
        full_name="Pekerja Valid",
        employee_code="K-777",
        pay_type=Worker.PayType.DAILY,
        daily_rate=Decimal("120000"),
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )
    valid_worker.full_clean()
    schedule.full_clean()
    period.full_clean()
    PaySchedule(
        tenant=other,
        name="Jadwal Valid Lain",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 1),
    ).full_clean()
    other_schedule.full_clean()


def test_kuantisasi_uang_dan_kuantitas():
    assert quantize_money(Decimal("10.005")) == Decimal("10.01")
    assert quantize_money(Decimal("1.004")) == Decimal("1.00")
    assert quantize_quantity(Decimal("1.00005")) == Decimal("1.0001")
    assert quantize_quantity(Decimal("2")) == Decimal("2.0000")


def test_hr_model_changes_are_audited(tenant, owner, worker, device):
    assert _eligible(
        PaySchedule(
            tenant=tenant,
            name="Probe Audit",
            frequency=PaySchedule.Frequency.WEEKLY,
            anchor_date=date(2026, 1, 5),
        )
    ) is True
    labels = set(audited_model_labels())
    assert "hr.payschedule" in labels
    assert "hr.worker" in labels
    assert "hr.attendancedevice" in labels

    request = RequestFactory().post("/hr/jadwal-gaji/baru/")
    request.user = owner
    token = set_audit_request(request)
    try:
        schedule = PaySchedule.objects.create(
            tenant=tenant,
            name="Audit Mingguan",
            frequency=PaySchedule.Frequency.WEEKLY,
            anchor_date=date(2026, 1, 5),
        )
        created_worker = Worker.objects.create(
            tenant=tenant,
            full_name="Pekerja Audit",
            employee_code="AUD-01",
            pay_type=Worker.PayType.DAILY,
            daily_rate=Decimal("110000"),
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        )
        audited_device = AttendanceDevice.objects.create(
            tenant=tenant,
            name="Perangkat Audit",
            code="DEV-AUDIT",
            token_hash="hash-rahasia-tidak-boleh-tampil",
            token_last4="4321",
        )
    finally:
        reset_audit_request(token)

    schedule_log = TenantAuditLog.objects.get(
        tenant_key=tenant.pk,
        object_type="hr.payschedule",
        object_id=str(schedule.pk),
        action=TenantAuditLog.Action.CREATE,
    )
    assert schedule_log.actor_key == owner.pk
    assert schedule_log.source == TenantAuditLog.Source.WEB
    assert schedule_log.request_path == "/hr/jadwal-gaji/baru/"
    assert schedule_log.after["name"] == "Audit Mingguan"

    worker_log = TenantAuditLog.objects.get(
        tenant_key=tenant.pk,
        object_type="hr.worker",
        object_id=str(created_worker.pk),
        action=TenantAuditLog.Action.CREATE,
    )
    assert worker_log.after["full_name"] == "Pekerja Audit"

    device_log = TenantAuditLog.objects.get(
        tenant_key=tenant.pk,
        object_type="hr.attendancedevice",
        object_id=str(audited_device.pk),
        action=TenantAuditLog.Action.CREATE,
    )
    assert "token_hash" not in device_log.after
    assert "token_last4" not in device_log.after
    assert "hash-rahasia-tidak-boleh-tampil" not in str(device_log.after)
    assert all(
        "token" not in key.lower() and "secret" not in key.lower()
        for key in device_log.after
    )
