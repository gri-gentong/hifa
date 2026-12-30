"""Test form modul HR."""

from datetime import date, time
from decimal import Decimal

import pytest
from django import forms

from hr.errors import HRActionError
from hr.models import (
    EmployeeAdvance,
    PayPeriod,
    PayrollItem,
    PayrollRun,
    PaySchedule,
    Worker,
)
from hr.payroll import lock_period

pytestmark = pytest.mark.django_db


# ---------- helper ----------

def make_schedule(tenant, name="Mingguan", frequency="weekly",
                  anchor=None, is_active=True):
    return PaySchedule.objects.create(
        tenant=tenant, name=name, frequency=frequency,
        anchor_date=anchor or date(2026, 12, 1), is_active=is_active,
    )


def make_worker(tenant, schedule, name="Budi Santoso", code="K-001", **kwargs):
    kwargs.setdefault("start_date", date(2026, 11, 1))
    kwargs.setdefault("pay_type", "daily")
    kwargs.setdefault("daily_rate", Decimal("50000"))
    return Worker.objects.create(
        tenant=tenant, full_name=name, employee_code=code,
        pay_schedule=schedule, **kwargs,
    )


# ---------- PayScheduleForm ----------

class TestPayScheduleForm:
    def test_requires_name(self, tenant):
        from hr.forms import PayScheduleForm

        form = PayScheduleForm(data={"name": "  ", "frequency": "weekly",
                                     "anchor_date": date(2026, 12, 1)},
                               tenant=tenant)
        assert not form.is_valid()
        assert "wajib" in str(form.errors["name"]).lower()

    def test_name_unique_case_insensitive(self, tenant):
        from hr.forms import PayScheduleForm

        make_schedule(tenant, name="Mingguan")
        form = PayScheduleForm(
            data={"name": "mingguan", "frequency": "weekly",
                  "anchor_date": date(2026, 12, 1)},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert "sudah digunakan" in str(form.errors["name"])

    def test_name_unique_excludes_self(self, tenant):
        from hr.forms import PayScheduleForm

        sched = make_schedule(tenant, name="Mingguan")
        form = PayScheduleForm(
            data={"name": "Mingguan", "frequency": "weekly",
                  "anchor_date": date(2026, 12, 1)},
            tenant=tenant, instance=sched,
        )
        assert form.is_valid(), form.errors

    def test_save(self, tenant):
        from hr.forms import PayScheduleForm

        form = PayScheduleForm(
            data={"name": "Bulanan", "frequency": "monthly",
                  "anchor_date": date(2026, 1, 1)},
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        sched = form.save()
        assert sched.pk is not None
        assert sched.frequency == "monthly"


# ---------- WorkerForm ----------

class TestWorkerForm:
    def test_daily_requires_positive_rate(self, tenant):
        from hr.forms import WorkerForm

        sched = make_schedule(tenant)
        form = WorkerForm(
            data={"full_name": "Budi", "pay_type": "daily",
                  "daily_rate": Decimal("0"), "pay_schedule": sched.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["daily_rate"]

    def test_piece_rate_requires_zero_rate(self, tenant):
        from hr.forms import WorkerForm

        sched = make_schedule(tenant)
        form = WorkerForm(
            data={"full_name": "Budi", "pay_type": "piece_rate",
                  "daily_rate": Decimal("50000"), "pay_schedule": sched.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["daily_rate"]

    def test_piece_rate_zero_ok(self, tenant):
        from hr.forms import WorkerForm

        sched = make_schedule(tenant)
        form = WorkerForm(
            data={"full_name": "Budi", "pay_type": "piece_rate",
                  "daily_rate": Decimal("0"), "pay_schedule": sched.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant,
        )
        assert form.is_valid(), form.errors

    def test_end_date_not_before_start(self, tenant):
        from hr.forms import WorkerForm

        sched = make_schedule(tenant)
        form = WorkerForm(
            data={"full_name": "Budi", "pay_type": "daily",
                  "daily_rate": Decimal("50000"), "pay_schedule": sched.pk,
                  "start_date": date(2026, 12, 10),
                  "end_date": date(2026, 12, 1)},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["end_date"]

    def test_employee_code_unique_per_tenant(self, tenant, other_tenant):
        from hr.forms import WorkerForm

        sched = make_schedule(tenant)
        make_worker(tenant, sched, name="Satu", code="K-001")
        form = WorkerForm(
            data={"full_name": "Dua", "employee_code": "k-001",
                  "pay_type": "daily", "daily_rate": Decimal("50000"),
                  "pay_schedule": sched.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["employee_code"]

        # tenant lain boleh memakai kode sama
        other, _user = other_tenant
        sched_other = make_schedule(other, name="Mingguan B")
        form_other = WorkerForm(
            data={"full_name": "Tiga", "employee_code": "K-001",
                  "pay_type": "daily", "daily_rate": Decimal("50000"),
                  "pay_schedule": sched_other.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=other,
        )
        assert form_other.is_valid(), form_other.errors

    def test_schedule_queryset_tenant_scoped(self, tenant, other_tenant):
        from hr.forms import WorkerForm

        other, _user = other_tenant
        make_schedule(tenant, name="Sendiri")
        foreign = make_schedule(other, name="Asing")
        form = WorkerForm(tenant=tenant)
        pks = set(form.fields["pay_schedule"].queryset.values_list("pk", flat=True))
        assert foreign.pk not in pks

    def test_new_form_excludes_inactive_schedule(self, tenant):
        from hr.forms import WorkerForm

        inactive = make_schedule(tenant, name="Nonaktif", is_active=False)
        form = WorkerForm(tenant=tenant)
        pks = set(form.fields["pay_schedule"].queryset.values_list("pk", flat=True))
        assert inactive.pk not in pks

    def test_edit_form_includes_used_inactive_schedule(self, tenant):
        from hr.forms import WorkerForm

        inactive = make_schedule(tenant, name="Nonaktif", is_active=False)
        worker = make_worker(tenant, inactive, code="K-002")
        form = WorkerForm(tenant=tenant, instance=worker)
        pks = set(form.fields["pay_schedule"].queryset.values_list("pk", flat=True))
        assert inactive.pk in pks

    def test_foreign_schedule_rejected(self, tenant, other_tenant):
        from hr.forms import WorkerForm

        other, _user = other_tenant
        foreign = make_schedule(other, name="Asing")
        form = WorkerForm(
            data={"full_name": "Budi", "pay_type": "daily",
                  "daily_rate": Decimal("50000"), "pay_schedule": foreign.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["pay_schedule"]

    def test_inactive_component_fields_removed(self, tenant):
        from hr.forms import WorkerForm
        from hr.preferences import get_hr_setting

        make_schedule(tenant)
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()

        form = WorkerForm(tenant=tenant)
        # overtime aktif → field ada
        assert "overtime_rate" in form.fields
        # flag lain mati → field komponen tidak ada
        for name in (
            "meal_allowance_amount", "meal_allowance_basis",
            "position_allowance_amount",
            "attendance_allowance_amount", "attendance_allowance_basis",
        ):
            assert name not in form.fields
        # PPh21/BPJS bukan field pekerja
        assert "enable_pph21" not in form.fields
        assert "pph21" not in form.fields

    def test_active_component_fields_present(self, tenant):
        from hr.forms import WorkerForm
        from hr.preferences import get_hr_setting

        make_schedule(tenant)
        setting = get_hr_setting(tenant)
        setting.enable_meal_allowance = True
        setting.save()

        form = WorkerForm(tenant=tenant)
        assert "meal_allowance_amount" in form.fields
        assert "meal_allowance_basis" in form.fields
        assert "overtime_rate" not in form.fields

    def test_save_creates_worker(self, tenant):
        from hr.forms import WorkerForm

        sched = make_schedule(tenant)
        form = WorkerForm(
            data={"full_name": "Budi", "employee_code": "K-009",
                  "pay_type": "daily", "daily_rate": Decimal("50000"),
                  "pay_schedule": sched.pk, "is_active": True,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        worker = form.save()
        assert worker.pk is not None
        assert worker.tenant_id == tenant.pk
        assert worker.full_name == "Budi"

    def test_schedule_change_blocked_with_draft(self, tenant):
        from hr.forms import WorkerForm

        old_sched = make_schedule(tenant, name="Lama")
        new_sched = make_schedule(tenant, name="Baru")
        worker = make_worker(tenant, old_sched, code="K-003")
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=old_sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        run = PayrollRun.objects.create(tenant=tenant, period=period,
                                        status="draft")
        PayrollItem.objects.create(
            tenant=tenant, payroll_run=run, worker=worker,
            worker_name=worker.full_name,
            employee_code=worker.employee_code, pay_type=worker.pay_type,
        )
        form = WorkerForm(
            data={"full_name": worker.full_name,
                  "employee_code": worker.employee_code,
                  "pay_type": "daily", "daily_rate": Decimal("50000"),
                  "pay_schedule": new_sched.pk,
                  "start_date": date(2026, 11, 1)},
            tenant=tenant, instance=worker,
        )
        assert not form.is_valid()
        assert "tidak dapat diubah" in str(form.errors["pay_schedule"])


# ---------- DeviceForm ----------

class TestDeviceForm:
    def test_unique_name_case_insensitive(self, tenant):
        from hr.attendance import create_device
        from hr.forms import DeviceForm

        create_device(tenant, name="Pintu Utama")
        form = DeviceForm(data={"name": "pintu utama", "notes": ""},
                          tenant=tenant)
        assert not form.is_valid()
        assert "sudah digunakan" in str(form.errors["name"])

    def test_save_creates_device_with_credentials(self, tenant, owner):
        from hr.forms import DeviceForm

        form = DeviceForm(data={"name": "Pintu Gudang", "notes": "catatan"},
                          tenant=tenant)
        assert form.is_valid(), form.errors
        assert "token" not in form.fields
        device = form.save(user=owner)
        assert device.pk is not None
        assert device.code
        assert device.token_hash

    def test_save_updates_existing(self, tenant, owner):
        from hr.attendance import create_device
        from hr.forms import DeviceForm

        device, _raw = create_device(tenant, name="Lama")
        form = DeviceForm(data={"name": "Baru", "notes": ""},
                          tenant=tenant, instance=device)
        assert form.is_valid(), form.errors
        updated = form.save(user=owner)
        updated.refresh_from_db()
        assert updated.name == "Baru"
        assert updated.code == device.code


# ---------- WorkerDeviceIdentityForm ----------

class TestWorkerDeviceIdentityForm:
    def test_device_user_id_required(self, tenant):
        from hr.attendance import create_device
        from hr.forms import WorkerDeviceIdentityForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        device, _raw = create_device(tenant, name="Pintu")
        form = WorkerDeviceIdentityForm(
            data={"worker": worker.pk, "device_user_id": "  "},
            tenant=tenant, device=device,
        )
        assert not form.is_valid()
        assert form.errors["device_user_id"]

    def test_duplicate_mapping_rejected(self, tenant):
        from hr.attendance import create_device, create_worker_identity
        from hr.forms import WorkerDeviceIdentityForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        device, _raw = create_device(tenant, name="Pintu")
        create_worker_identity(tenant, worker=worker, device=device,
                               device_user_id="u1")
        form = WorkerDeviceIdentityForm(
            data={"worker": worker.pk, "device_user_id": "u1"},
            tenant=tenant, device=device,
        )
        assert not form.is_valid()
        assert "sudah dipetakan" in str(form.errors)

    def test_save_creates_identity(self, tenant, owner):
        from hr.attendance import create_device
        from hr.forms import WorkerDeviceIdentityForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        device, _raw = create_device(tenant, name="Pintu")
        form = WorkerDeviceIdentityForm(
            data={"worker": worker.pk, "device_user_id": "u9"},
            tenant=tenant, device=device,
        )
        assert form.is_valid(), form.errors
        identity = form.save(user=owner)
        assert identity.worker == worker
        assert identity.device_user_id == "u9"

    def test_worker_queryset_tenant_scoped(self, tenant, other_tenant):
        from hr.forms import WorkerDeviceIdentityForm

        other, _user = other_tenant
        sched_other = make_schedule(other, name="Mingguan B")
        foreign = make_worker(other, sched_other, name="Asing", code="X-1")
        form = WorkerDeviceIdentityForm(tenant=tenant)
        pks = set(form.fields["worker"].queryset.values_list("pk", flat=True))
        assert foreign.pk not in pks


# ---------- AttendanceCorrectionForm ----------

class TestAttendanceCorrectionForm:
    def _data(self, worker, **overrides):
        data = {
            "worker": worker.pk, "date": date(2026, 12, 2),
            "is_present": True, "check_in": "", "check_out": "",
            "reason": "lupa absen",
        }
        data.update(overrides)
        return data

    def test_absent_must_have_no_times(self, tenant):
        from hr.forms import AttendanceCorrectionForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = AttendanceCorrectionForm(
            data=self._data(worker, is_present=False, check_in="08:00"),
            tenant=tenant,
        )
        assert not form.is_valid()

    def test_check_out_before_check_in(self, tenant):
        from hr.forms import AttendanceCorrectionForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = AttendanceCorrectionForm(
            data=self._data(worker, check_in="17:00", check_out="08:00"),
            tenant=tenant,
        )
        assert not form.is_valid()

    def test_save_calls_service(self, tenant, owner):
        from hr.forms import AttendanceCorrectionForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = AttendanceCorrectionForm(
            data=self._data(worker, check_in="08:00", check_out="17:00"),
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        correction = form.save(user=owner)
        assert correction.status == "approved"
        assert correction.check_in == time(8, 0)

    def test_save_locked_period_raises(self, tenant, owner):
        from hr.forms import AttendanceCorrectionForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        lock_period(tenant, sched, date(2026, 12, 2), user=owner)
        form = AttendanceCorrectionForm(
            data=self._data(worker, date=date(2026, 12, 2)),
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        with pytest.raises(HRActionError):
            form.save(user=owner)


# ---------- CorrectionRejectForm ----------

class TestCorrectionRejectForm:
    def test_reason_required(self):
        from hr.forms import CorrectionRejectForm

        form = CorrectionRejectForm(data={"rejection_reason": "  "})
        assert not form.is_valid()
        assert "wajib" in str(form.errors["rejection_reason"]).lower()

    def test_valid(self):
        from hr.forms import CorrectionRejectForm

        form = CorrectionRejectForm(data={"rejection_reason": "Tidak valid"})
        assert form.is_valid()
        assert form.cleaned_data["rejection_reason"] == "Tidak valid"


# ---------- PieceWorkRecordForm ----------

class TestPieceWorkRecordForm:
    def test_worker_only_piece_rate(self, tenant):
        from hr.forms import PieceWorkRecordForm

        sched = make_schedule(tenant)
        daily = make_worker(tenant, sched, code="H-1")
        piece = make_worker(tenant, sched, name="Ceko", code="P-1",
                            pay_type="piece_rate", daily_rate=Decimal("0"))
        form = PieceWorkRecordForm(tenant=tenant)
        qs = form.fields["worker"].queryset
        assert daily.pk not in set(qs.values_list("pk", flat=True))
        assert piece.pk in set(qs.values_list("pk", flat=True))

    def test_quantity_and_rate_positive(self, tenant):
        from hr.forms import PieceWorkRecordForm

        sched = make_schedule(tenant)
        piece = make_worker(tenant, sched, name="Ceko", code="P-1",
                            pay_type="piece_rate", daily_rate=Decimal("0"))
        base = {
            "worker": piece.pk, "work_date": date(2026, 12, 2),
            "description": "Petik", "unit_label": "kg",
        }
        form = PieceWorkRecordForm(
            data={**base, "quantity": Decimal("0"), "unit_rate": Decimal("5000")},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["quantity"]

        form = PieceWorkRecordForm(
            data={**base, "quantity": Decimal("5"), "unit_rate": Decimal("0")},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["unit_rate"]

    def test_description_required(self, tenant):
        from hr.forms import PieceWorkRecordForm

        sched = make_schedule(tenant)
        piece = make_worker(tenant, sched, name="Ceko", code="P-1",
                            pay_type="piece_rate", daily_rate=Decimal("0"))
        form = PieceWorkRecordForm(
            data={"worker": piece.pk, "work_date": date(2026, 12, 2),
                  "description": "  ", "unit_label": "kg",
                  "quantity": Decimal("5"), "unit_rate": Decimal("5000")},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["description"]

    def test_save_creates_record(self, tenant, owner):
        from hr.forms import PieceWorkRecordForm

        sched = make_schedule(tenant)
        piece = make_worker(tenant, sched, name="Ceko", code="P-1",
                            pay_type="piece_rate", daily_rate=Decimal("0"))
        form = PieceWorkRecordForm(
            data={"worker": piece.pk, "work_date": date(2026, 12, 2),
                  "description": "Petik pagi", "unit_label": "kg",
                  "quantity": Decimal("10.5"), "unit_rate": Decimal("5000")},
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        record = form.save(user=owner)
        assert record.amount == Decimal("52500.00")

    def test_save_locked_period_maps_error(self, tenant, owner):
        from hr.forms import PieceWorkRecordForm
        from hr.periods import ensure_period

        sched = make_schedule(tenant)
        piece = make_worker(tenant, sched, name="Ceko", code="P-1",
                            pay_type="piece_rate", daily_rate=Decimal("0"))
        period = ensure_period(tenant, sched, date(2026, 12, 2))
        lock_period(tenant, sched, date(2026, 12, 2), user=owner)
        form = PieceWorkRecordForm(
            data={"worker": piece.pk, "work_date": period.start_date,
                  "description": "Petik", "unit_label": "kg",
                  "quantity": Decimal("5"), "unit_rate": Decimal("5000")},
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        with pytest.raises(forms.ValidationError):
            form.save(user=owner)


# ---------- HrSettingForm ----------

class TestHrSettingForm:
    def test_seven_flag_fields(self, tenant):
        from hr.forms import HrSettingForm

        form = HrSettingForm(tenant=tenant)
        assert set(form.fields) == {
            "enable_overtime", "enable_bonus", "enable_meal_allowance",
            "enable_position_allowance", "enable_attendance_allowance",
            "enable_pph21", "enable_bpjs",
        }

    def test_initial_from_current_setting(self, tenant):
        from hr.forms import HrSettingForm
        from hr.preferences import get_hr_setting

        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        form = HrSettingForm(tenant=tenant)
        assert form.fields["enable_overtime"].initial is True
        assert form.fields["enable_bonus"].initial is False

    def test_save_updates_flags(self, tenant, owner):
        from hr.forms import HrSettingForm
        from hr.preferences import get_hr_setting

        data = {flag: True for flag in (
            "enable_overtime", "enable_bonus", "enable_meal_allowance",
            "enable_position_allowance", "enable_attendance_allowance",
            "enable_pph21", "enable_bpjs",
        )}
        form = HrSettingForm(data=data, tenant=tenant)
        assert form.is_valid(), form.errors
        form.save(user=owner)
        setting = get_hr_setting(tenant)
        assert setting.enable_overtime is True
        assert setting.enable_bpjs is True


# ---------- PayrollComponentEntryForm ----------

class TestPayrollComponentEntryForm:
    def _period(self, tenant, sched):
        from hr.periods import ensure_period

        return ensure_period(tenant, sched, date(2026, 12, 2))

    def test_worker_limited_to_schedule(self, tenant):
        from hr.forms import PayrollComponentEntryForm

        sched_a = make_schedule(tenant, name="A")
        sched_b = make_schedule(tenant, name="B")
        worker_a = make_worker(tenant, sched_a, name="A", code="A-1")
        worker_b = make_worker(tenant, sched_b, name="B", code="B-1")
        period = self._period(tenant, sched_a)
        form = PayrollComponentEntryForm(tenant=tenant, period=period)
        pks = set(form.fields["worker"].queryset.values_list("pk", flat=True))
        assert worker_a.pk in pks
        assert worker_b.pk not in pks

    def test_component_choices_active_only(self, tenant):
        from hr.forms import PayrollComponentEntryForm
        from hr.preferences import get_hr_setting

        sched = make_schedule(tenant)
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        period = self._period(tenant, sched)
        form = PayrollComponentEntryForm(tenant=tenant, period=period)
        assert form.fields["component"].choices == [("overtime", "Lembur")]

    def test_overtime_requires_entry_date_in_range(self, tenant):
        from hr.forms import PayrollComponentEntryForm
        from hr.preferences import get_hr_setting

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        period = self._period(tenant, sched)
        base = {"worker": worker.pk, "component": "overtime",
                "quantity": Decimal("5"), "rate": Decimal("20000"),
                "description": "Lembur"}

        form = PayrollComponentEntryForm(
            data={**base, "entry_date": ""}, tenant=tenant, period=period
        )
        assert not form.is_valid()
        assert "entry_date" in form.errors

        form = PayrollComponentEntryForm(
            data={**base, "entry_date": date(2026, 12, 20)},
            tenant=tenant, period=period,
        )
        assert not form.is_valid()
        assert "rentang" in str(form.errors["entry_date"]).lower()

    def test_save_creates_entry(self, tenant, owner):
        from hr.forms import PayrollComponentEntryForm
        from hr.preferences import get_hr_setting

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        period = self._period(tenant, sched)
        form = PayrollComponentEntryForm(
            data={"worker": worker.pk, "component": "overtime",
                  "entry_date": date(2026, 12, 2),
                  "quantity": Decimal("5"), "rate": Decimal("20000"),
                  "description": "Lembur Sabtu"},
            tenant=tenant, period=period,
        )
        assert form.is_valid(), form.errors
        entry = form.save(user=owner)
        assert entry.amount == Decimal("100000.00")

    def test_save_locked_maps_error(self, tenant, owner):
        from hr.forms import PayrollComponentEntryForm
        from hr.preferences import get_hr_setting

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        setting = get_hr_setting(tenant)
        setting.enable_overtime = True
        setting.save()
        # pakai instance periode yang baru dari lock_period (status locked)
        period = lock_period(tenant, sched, date(2026, 12, 2), user=owner)
        form = PayrollComponentEntryForm(
            data={"worker": worker.pk, "component": "overtime",
                  "entry_date": date(2026, 12, 2),
                  "quantity": Decimal("5"), "rate": Decimal("20000"),
                  "description": "Lembur"},
            tenant=tenant, period=period,
        )
        assert form.is_valid(), form.errors
        with pytest.raises(forms.ValidationError):
            form.save(user=owner)


# ---------- PayrollAdjustmentForm ----------

class TestPayrollAdjustmentForm:
    def test_zero_amount_rejected(self, tenant):
        from hr.forms import PayrollAdjustmentForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        form = PayrollAdjustmentForm(
            data={"worker": worker.pk, "amount": Decimal("0"),
                  "description": "Test"},
            tenant=tenant, period=period,
        )
        assert not form.is_valid()
        assert form.errors["amount"]

    def test_negative_amount_allowed(self, tenant):
        from hr.forms import PayrollAdjustmentForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        form = PayrollAdjustmentForm(
            data={"worker": worker.pk, "amount": Decimal("-20000"),
                  "description": "Denda"},
            tenant=tenant, period=period,
        )
        assert form.is_valid(), form.errors

    def test_worker_scoped_to_period_schedule(self, tenant):
        from hr.forms import PayrollAdjustmentForm

        sched_a = make_schedule(tenant, name="A")
        sched_b = make_schedule(tenant, name="B")
        worker_a = make_worker(tenant, sched_a, name="A", code="A-1")
        worker_b = make_worker(tenant, sched_b, name="B", code="B-1")
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched_a,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        form = PayrollAdjustmentForm(tenant=tenant, period=period)
        pks = set(form.fields["worker"].queryset.values_list("pk", flat=True))
        assert worker_a.pk in pks
        assert worker_b.pk not in pks

    def test_save_creates_adjustment(self, tenant, owner):
        from hr.forms import PayrollAdjustmentForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        period = PayPeriod.objects.create(
            tenant=tenant, schedule=sched,
            start_date=date(2026, 12, 1), end_date=date(2026, 12, 7),
        )
        form = PayrollAdjustmentForm(
            data={"worker": worker.pk, "amount": Decimal("100000"),
                  "description": "Bonus khusus"},
            tenant=tenant, period=period,
        )
        assert form.is_valid(), form.errors
        adjustment = form.save(owner, period)
        assert adjustment.amount == Decimal("100000.00")


# ---------- Advance forms ----------

class TestAdvanceForms:
    def _base(self, worker, **overrides):
        data = {
            "worker": worker.pk,
            "principal_amount": Decimal("100000"),
            "installment_amount": Decimal("25000"),
            "start_date": date(2026, 11, 1),
            "reason": "Kebutuhan darurat",
        }
        data.update(overrides)
        return data

    def test_installment_gt_principal_rejected(self, tenant):
        from hr.forms import EmployeeAdvanceForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = EmployeeAdvanceForm(
            data=self._base(worker, installment_amount=Decimal("200000")),
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["installment_amount"]

    def test_principal_zero_rejected(self, tenant):
        from hr.forms import EmployeeAdvanceForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = EmployeeAdvanceForm(
            data=self._base(worker, principal_amount=Decimal("0")),
            tenant=tenant,
        )
        assert not form.is_valid()
        assert form.errors["principal_amount"]

    def test_reason_required(self, tenant):
        from hr.forms import AdvanceRequestForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = AdvanceRequestForm(
            data=self._base(worker, reason="  "), tenant=tenant
        )
        assert not form.is_valid()
        assert form.errors["reason"]

    def test_request_form_saves_pending(self, tenant, owner):
        from hr.forms import AdvanceRequestForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = AdvanceRequestForm(data=self._base(worker), tenant=tenant)
        assert form.is_valid(), form.errors
        advance = form.save(user=owner)
        assert advance.status == EmployeeAdvance.Status.PENDING

    def test_employee_form_saves_active(self, tenant, owner):
        from hr.forms import EmployeeAdvanceForm

        sched = make_schedule(tenant)
        worker = make_worker(tenant, sched)
        form = EmployeeAdvanceForm(data=self._base(worker), tenant=tenant)
        assert form.is_valid(), form.errors
        advance = form.save(user=owner)
        assert advance.status == EmployeeAdvance.Status.ACTIVE