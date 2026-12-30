"""Form modul HR: jadwal, pekerja, perangkat, koreksi, borongan, komponen, dan kasbon."""

from decimal import Decimal

from django import forms

from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields

from .advances import create_advance, submit_advance_request
from .attendance import create_correction, create_device, create_worker_identity
from .errors import HRActionError
from .models import (
    AttendanceDevice,
    PaySchedule,
    PieceWorkRecord,
    Worker,
    WorkerDeviceIdentity,
)
from .preferences import COMPONENT_META, get_hr_setting, is_component_enabled, save_hr_setting
from .records import (
    create_adjustment,
    create_component_entry,
    create_piecework_record,
    update_component_entry,
    update_piecework_record,
    validate_worker_schedule_change,
)

ZERO = Decimal("0")

HR_SETTING_FLAGS = (
    "enable_overtime",
    "enable_bonus",
    "enable_meal_allowance",
    "enable_position_allowance",
    "enable_attendance_allowance",
    "enable_pph21",
    "enable_bpjs",
)

HR_SETTING_LABELS = {
    "enable_overtime": "Aktifkan lembur",
    "enable_bonus": "Aktifkan bonus",
    "enable_meal_allowance": "Aktifkan uang makan",
    "enable_position_allowance": "Aktifkan tunjangan jabatan",
    "enable_attendance_allowance": "Aktifkan tunjangan hadir",
    "enable_pph21": "Aktifkan potongan PPh 21",
    "enable_bpjs": "Aktifkan potongan BPJS",
}

# Field komponen pekerja yang hanya tampil bila flag HrSetting aktif.
WORKER_COMPONENT_FLAGS = {
    "overtime_rate": "enable_overtime",
    "meal_allowance_amount": "enable_meal_allowance",
    "meal_allowance_basis": "enable_meal_allowance",
    "position_allowance_amount": "enable_position_allowance",
    "attendance_allowance_amount": "enable_attendance_allowance",
    "attendance_allowance_basis": "enable_attendance_allowance",
}


def _uang_field(label, **kwargs):
    return AngkaDecimalField(
        label=label,
        max_digits=15,
        decimal_places=2,
        widget=AngkaInput(preset="uang", attrs={"placeholder": "0"}),
        **kwargs,
    )


def _qty_field(label, **kwargs):
    return AngkaDecimalField(
        label=label,
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        **kwargs,
    )


class PayScheduleForm(forms.ModelForm):
    """Form jadwal gaji; nama unik case-insensitive per tenant."""

    field_spans = {
        "name": "full",
        "frequency": "half",
        "anchor_date": "half",
        "is_active": "half",
    }

    name = forms.CharField(label="Nama jadwal", required=False)

    class Meta:
        model = PaySchedule
        fields = ["name", "frequency", "anchor_date", "is_active"]
        labels = {
            "name": "Nama jadwal",
            "frequency": "Frekuensi",
            "anchor_date": "Tanggal acuan",
            "is_active": "Jadwal aktif",
        }
        widgets = {
            "anchor_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Nama jadwal gaji wajib diisi.")
        if self.tenant is not None:
            duplicate = PaySchedule.objects.filter(
                tenant=self.tenant, name__iexact=name
            )
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    "Nama jadwal gaji sudah digunakan di tenant ini."
                )
        return name

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.tenant is not None and instance.tenant_id is None:
            instance.tenant = self.tenant
        if commit:
            instance.save()
        return instance


class WorkerForm(forms.ModelForm):
    """Form pekerja; field komponen mengikuti flag HrSetting tenant."""

    field_spans = {
        "full_name": "half",
        "employee_code": "half",
        "phone": "half",
        "pay_type": "half",
        "daily_rate": "half",
        "pay_schedule": "half",
        "overtime_rate": "half",
        "meal_allowance_amount": "half",
        "meal_allowance_basis": "half",
        "position_allowance_amount": "half",
        "attendance_allowance_amount": "half",
        "attendance_allowance_basis": "half",
        "start_date": "half",
        "end_date": "half",
        "is_active": "half",
        "notes": "full",
    }

    full_name = forms.CharField(label="Nama lengkap", required=False)
    daily_rate = _uang_field("Upah harian")
    overtime_rate = _uang_field("Tarif lembur per jam")
    meal_allowance_amount = _uang_field("Nominal uang makan")
    position_allowance_amount = _uang_field("Nominal tunjangan jabatan")
    attendance_allowance_amount = _uang_field("Nominal tunjangan hadir")

    class Meta:
        model = Worker
        fields = [
            "full_name", "employee_code", "phone", "notes", "pay_type",
            "daily_rate", "pay_schedule", "overtime_rate",
            "meal_allowance_amount", "meal_allowance_basis",
            "position_allowance_amount", "attendance_allowance_amount",
            "attendance_allowance_basis", "start_date", "end_date",
            "is_active",
        ]
        labels = {
            "full_name": "Nama lengkap",
            "employee_code": "Kode pekerja",
            "phone": "Telepon",
            "notes": "Catatan",
            "pay_type": "Jenis upah",
            "daily_rate": "Upah harian",
            "pay_schedule": "Jadwal gaji",
            "overtime_rate": "Tarif lembur per jam",
            "meal_allowance_amount": "Nominal uang makan",
            "meal_allowance_basis": "Basis uang makan",
            "position_allowance_amount": "Nominal tunjangan jabatan",
            "attendance_allowance_amount": "Nominal tunjangan hadir",
            "attendance_allowance_basis": "Basis tunjangan hadir",
            "start_date": "Tanggal mulai",
            "end_date": "Tanggal selesai",
            "is_active": "Pekerja aktif",
        }
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        setting = get_hr_setting(tenant) if tenant is not None else None
        for field_name, flag in WORKER_COMPONENT_FLAGS.items():
            if setting is not None and not getattr(setting, flag):
                self.fields.pop(field_name, None)
        if tenant is not None:
            schedules = PaySchedule.objects.filter(
                tenant=tenant, is_active=True
            )
            if self.instance.pk and self.instance.pay_schedule_id:
                schedules |= PaySchedule.objects.filter(
                    tenant=tenant, pk=self.instance.pay_schedule_id
                )
            self.fields["pay_schedule"].queryset = schedules.order_by(
                "name", "id"
            )
            self.fields["pay_schedule"].error_messages = {
                "invalid_choice": "Jadwal gaji tidak tersedia untuk tenant ini.",
            }
        style_fields(self)

    def clean_full_name(self):
        name = (self.cleaned_data.get("full_name") or "").strip()
        if not name:
            raise forms.ValidationError("Nama lengkap pekerja wajib diisi.")
        return name

    def clean_employee_code(self):
        code = (self.cleaned_data.get("employee_code") or "").strip()
        if code and self.tenant is not None:
            duplicate = Worker.objects.filter(
                tenant=self.tenant, employee_code__iexact=code
            )
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    "Kode pekerja sudah digunakan di tenant ini."
                )
        return code

    def clean_pay_schedule(self):
        schedule = self.cleaned_data.get("pay_schedule")
        if schedule is None:
            return schedule
        if (
            self.tenant is not None
            and schedule.tenant_id != self.tenant.pk
        ):
            raise forms.ValidationError(
                "Jadwal gaji harus berasal dari tenant yang sama."
            )
        if self.instance.pk and schedule.pk != self.instance.pay_schedule_id:
            validate_worker_schedule_change(self.instance, schedule.pk)
        return schedule

    def clean(self):
        cleaned = super().clean()
        pay_type = cleaned.get("pay_type")
        daily_rate = cleaned.get("daily_rate")
        if pay_type == Worker.PayType.DAILY:
            if daily_rate is None or daily_rate <= ZERO:
                raise forms.ValidationError(
                    {
                        "daily_rate": (
                            "Upah harian harus lebih dari 0 untuk pekerja harian."
                        )
                    }
                )
        elif pay_type == Worker.PayType.PIECE_RATE:
            if daily_rate not in (None, ZERO):
                raise forms.ValidationError(
                    {"daily_rate": "Upah harian harus 0 untuk pekerja borongan."}
                )
        start_date = cleaned.get("start_date")
        end_date = cleaned.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise forms.ValidationError(
                {
                    "end_date": (
                        "Tanggal selesai tidak boleh mendahului tanggal mulai."
                    )
                }
            )
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.tenant is not None and instance.tenant_id is None:
            instance.tenant = self.tenant
        if commit:
            instance.save()
        return instance


class DeviceForm(forms.Form):
    """Form perangkat absensi; token dibuat service, bukan field form."""

    field_spans = {"name": "half", "notes": "full"}

    name = forms.CharField(label="Nama perangkat", required=False)
    notes = forms.CharField(
        label="Catatan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, tenant=None, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.instance = instance
        self.new_token = None
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Nama perangkat wajib diisi.")
        if self.tenant is not None:
            duplicate = AttendanceDevice.objects.filter(
                tenant=self.tenant, name__iexact=name
            )
            if self.instance is not None and self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    "Nama perangkat sudah digunakan di tenant ini."
                )
        return name

    def save(self, *, user=None):
        name = self.cleaned_data["name"]
        notes = self.cleaned_data.get("notes") or ""
        if self.instance is not None and self.instance.pk:
            self.instance.name = name
            self.instance.notes = notes
            self.instance.save(
                update_fields=["name", "notes", "updated_at"]
            )
            self.new_token = None
            return self.instance
        device, raw_token = create_device(
            self.tenant, name=name, notes=notes, user=user
        )
        # Token mentah hanya tersedia sekali; view menampilkannya langsung.
        self.new_token = raw_token
        return device


class WorkerDeviceIdentityForm(forms.Form):
    """Form pemetaan ID pengguna perangkat ke pekerja."""

    field_spans = {"worker": "half", "device_user_id": "half"}

    worker = forms.ModelChoiceField(
        label="Pekerja",
        queryset=Worker.objects.none(),
        error_messages={
            "invalid_choice": "Pekerja tidak tersedia untuk tenant ini."
        },
    )
    device_user_id = forms.CharField(
        label="ID pengguna perangkat", max_length=100
    )

    def __init__(self, *args, tenant=None, device=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.device = device
        if tenant is not None:
            self.fields["worker"].queryset = Worker.objects.filter(
                tenant=tenant
            ).order_by("full_name", "id")
        style_fields(self)

    def clean_device_user_id(self):
        value = (self.cleaned_data.get("device_user_id") or "").strip()
        if not value:
            raise forms.ValidationError("ID pengguna perangkat wajib diisi.")
        if len(value) > 100:
            raise forms.ValidationError(
                "ID pengguna perangkat maksimal 100 karakter."
            )
        return value

    def clean(self):
        cleaned = super().clean()
        worker = cleaned.get("worker")
        device_user_id = cleaned.get("device_user_id")
        if (
            self.tenant is not None
            and worker is not None
            and worker.tenant_id != self.tenant.pk
        ):
            raise forms.ValidationError(
                {"worker": "Pekerja harus berasal dari tenant yang sama."}
            )
        if (
            self.tenant is not None
            and self.device is not None
            and self.device.tenant_id != self.tenant.pk
        ):
            raise forms.ValidationError(
                "Perangkat harus berasal dari tenant yang sama."
            )
        if self.tenant is not None and self.device is not None:
            if worker is not None and device_user_id:
                if WorkerDeviceIdentity.objects.filter(
                    tenant=self.tenant,
                    device=self.device,
                    device_user_id=device_user_id,
                ).exists():
                    raise forms.ValidationError(
                        {
                            "device_user_id": (
                                "ID pengguna perangkat sudah dipetakan "
                                "pada perangkat ini."
                            )
                        }
                    )
                if WorkerDeviceIdentity.objects.filter(
                    tenant=self.tenant, worker=worker, device=self.device
                ).exists():
                    raise forms.ValidationError(
                        {"worker": "Pekerja sudah dipetakan ke perangkat ini."}
                    )
        return cleaned

    def save(self, *, user=None):
        return create_worker_identity(
            self.tenant,
            worker=self.cleaned_data["worker"],
            device=self.device,
            device_user_id=self.cleaned_data["device_user_id"],
            user=user,
        )


class AttendanceCorrectionForm(forms.Form):
    """Form koreksi kehadiran; validasi jam mengikuti service."""

    field_spans = {
        "worker": "half",
        "date": "half",
        "is_present": "half",
        "check_in": "half",
        "check_out": "half",
        "reason": "full",
    }

    worker = forms.ModelChoiceField(
        label="Pekerja",
        queryset=Worker.objects.none(),
        error_messages={
            "invalid_choice": "Pekerja tidak tersedia untuk tenant ini."
        },
    )
    date = forms.DateField(
        label="Tanggal", widget=forms.DateInput(attrs={"type": "date"})
    )
    is_present = forms.BooleanField(
        label="Hadir", required=False, initial=True
    )
    check_in = forms.TimeField(
        label="Jam masuk", required=False, widget=forms.TimeInput()
    )
    check_out = forms.TimeField(
        label="Jam keluar", required=False, widget=forms.TimeInput()
    )
    reason = forms.CharField(
        label="Alasan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["worker"].queryset = Worker.objects.filter(
                tenant=tenant
            ).order_by("full_name", "id")
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        is_present = cleaned.get("is_present")
        check_in = cleaned.get("check_in")
        check_out = cleaned.get("check_out")
        if not is_present and (check_in is not None or check_out is not None):
            raise forms.ValidationError(
                "Jam masuk dan jam keluar harus kosong bila pekerja tidak hadir."
            )
        if (
            check_in is not None
            and check_out is not None
            and check_out < check_in
        ):
            raise forms.ValidationError(
                "Jam keluar tidak boleh mendahului jam masuk."
            )
        return cleaned

    def save(self, *, user=None):
        return create_correction(
            self.tenant,
            worker=self.cleaned_data["worker"],
            date=self.cleaned_data["date"],
            is_present=self.cleaned_data.get("is_present", False),
            check_in=self.cleaned_data.get("check_in"),
            check_out=self.cleaned_data.get("check_out"),
            reason=self.cleaned_data.get("reason") or "",
            user=user,
        )


class CorrectionRejectForm(forms.Form):
    """Form penolakan koreksi; alasan penolakan wajib."""

    field_spans = {"rejection_reason": "full"}

    rejection_reason = forms.CharField(
        label="Alasan penolakan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_rejection_reason(self):
        value = (self.cleaned_data.get("rejection_reason") or "").strip()
        if not value:
            raise forms.ValidationError("Alasan penolakan wajib diisi.")
        return value


class PieceWorkRecordForm(forms.ModelForm):
    """Form catatan borongan; hanya pekerja tipe borongan."""

    field_spans = {
        "worker": "half",
        "work_date": "half",
        "description": "full",
        "quantity": "half",
        "unit_label": "half",
        "unit_rate": "half",
    }

    description = forms.CharField(
        label="Deskripsi",
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    unit_label = forms.CharField(label="Satuan", required=False, max_length=40)
    quantity = _qty_field("Kuantitas")
    unit_rate = _uang_field("Tarif per satuan")

    class Meta:
        model = PieceWorkRecord
        fields = [
            "worker", "work_date", "description",
            "quantity", "unit_label", "unit_rate",
        ]
        labels = {
            "worker": "Pekerja",
            "work_date": "Tanggal kerja",
            "description": "Deskripsi",
            "quantity": "Kuantitas",
            "unit_label": "Satuan",
            "unit_rate": "Tarif per satuan",
        }
        widgets = {
            "work_date": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["worker"].queryset = Worker.objects.filter(
                tenant=tenant, pay_type=Worker.PayType.PIECE_RATE
            ).order_by("full_name", "id")
            self.fields["worker"].error_messages = {
                "invalid_choice": (
                    "Hanya pekerja tipe borongan yang dapat memiliki "
                    "catatan borongan."
                )
            }
        style_fields(self)

    def clean_description(self):
        value = (self.cleaned_data.get("description") or "").strip()
        if not value:
            raise forms.ValidationError("Deskripsi borongan wajib diisi.")
        return value

    def clean_unit_label(self):
        value = (self.cleaned_data.get("unit_label") or "").strip()
        if not value:
            raise forms.ValidationError("Satuan wajib diisi.")
        return value

    def clean_quantity(self):
        value = self.cleaned_data.get("quantity")
        if value is None or value <= ZERO:
            raise forms.ValidationError(
                "Kuantitas borongan harus lebih dari 0."
            )
        return value

    def clean_unit_rate(self):
        value = self.cleaned_data.get("unit_rate")
        if value is None or value <= ZERO:
            raise forms.ValidationError(
                "Tarif per satuan harus lebih dari 0."
            )
        return value

    def save(self, *, user=None):
        try:
            if self.instance.pk:
                return update_piecework_record(
                    self.instance,
                    work_date=self.cleaned_data["work_date"],
                    description=self.cleaned_data["description"],
                    quantity=self.cleaned_data["quantity"],
                    unit_label=self.cleaned_data["unit_label"],
                    unit_rate=self.cleaned_data["unit_rate"],
                    user=user,
                )
            return create_piecework_record(
                self.tenant,
                worker=self.cleaned_data["worker"],
                work_date=self.cleaned_data["work_date"],
                description=self.cleaned_data["description"],
                quantity=self.cleaned_data["quantity"],
                unit_label=self.cleaned_data["unit_label"],
                unit_rate=self.cleaned_data["unit_rate"],
                user=user,
            )
        except HRActionError as error:
            raise forms.ValidationError(error.messages) from error


class HrSettingForm(forms.Form):
    """Form pengaturan komponen gaji tenant; tujuh flag boolean."""

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        setting = get_hr_setting(tenant) if tenant is not None else None
        for flag in HR_SETTING_FLAGS:
            self.fields[flag] = forms.BooleanField(
                label=HR_SETTING_LABELS[flag],
                required=False,
                initial=bool(getattr(setting, flag)) if setting else False,
            )
        self.field_spans = {flag: "half" for flag in HR_SETTING_FLAGS}
        style_fields(self)

    def save(self, *, user=None):
        data = {
            flag: bool(self.cleaned_data.get(flag, False))
            for flag in HR_SETTING_FLAGS
        }
        return save_hr_setting(self.tenant, data, user=user)


class PayrollComponentEntryForm(forms.Form):
    """Form entri komponen gaji; worker dibatasi jadwal periode aktif."""

    field_spans = {
        "worker": "half",
        "component": "half",
        "entry_date": "half",
        "quantity": "half",
        "rate": "half",
        "description": "full",
    }

    worker = forms.ModelChoiceField(
        label="Pekerja",
        queryset=Worker.objects.none(),
        error_messages={
            "invalid_choice": "Pekerja tidak tersedia untuk tenant ini."
        },
    )
    component = forms.ChoiceField(
        label="Komponen",
        choices=[],
        error_messages={
            "invalid_choice": "Komponen gaji ini belum diaktifkan untuk tenant."
        },
    )
    entry_date = forms.DateField(
        label="Tanggal entri",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    quantity = _qty_field("Kuantitas")
    rate = _uang_field("Tarif")
    description = forms.CharField(
        label="Deskripsi",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, tenant=None, period=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.period = period
        setting = get_hr_setting(tenant) if tenant is not None else None
        active = [
            component
            for component in COMPONENT_META
            if setting is not None and is_component_enabled(setting, component)
        ]
        self.fields["component"].choices = [
            (component, COMPONENT_META[component]["label"])
            for component in active
        ]
        if tenant is not None:
            workers = Worker.objects.filter(tenant=tenant)
            if period is not None:
                workers = workers.filter(pay_schedule=period.schedule)
            self.fields["worker"].queryset = workers.order_by(
                "full_name", "id"
            )
        style_fields(self)

    def clean_quantity(self):
        value = self.cleaned_data.get("quantity")
        if value is None or value <= ZERO:
            raise forms.ValidationError("Kuantitas harus lebih dari 0.")
        return value

    def clean_rate(self):
        value = self.cleaned_data.get("rate")
        if value is None or value <= ZERO:
            raise forms.ValidationError("Tarif harus lebih dari 0.")
        return value

    def clean_description(self):
        value = (self.cleaned_data.get("description") or "").strip()
        if not value:
            raise forms.ValidationError("Deskripsi wajib diisi.")
        return value

    def clean(self):
        cleaned = super().clean()
        component = cleaned.get("component")
        entry_date = cleaned.get("entry_date")
        if component == "overtime" and entry_date is None:
            raise forms.ValidationError(
                {
                    "entry_date": (
                        "Entry date wajib diisi untuk komponen lembur."
                    )
                }
            )
        if entry_date is not None and self.period is not None:
            if (
                entry_date < self.period.start_date
                or entry_date > self.period.end_date
            ):
                raise forms.ValidationError(
                    {
                        "entry_date": (
                            "Entry date harus berada dalam rentang periode gaji."
                        )
                    }
                )
        worker = cleaned.get("worker")
        if (
            worker is not None
            and self.period is not None
            and worker.pay_schedule_id != self.period.schedule_id
        ):
            raise forms.ValidationError(
                {"worker": "Pekerja harus berasal dari jadwal yang sama."}
            )
        if (
            self.tenant is not None
            and self.period is not None
            and self.period.tenant_id != self.tenant.pk
        ):
            raise forms.ValidationError(
                "Periode harus berasal dari tenant yang sama."
            )
        return cleaned

    def save(self, *, user=None, entry=None):
        try:
            if entry is not None:
                return update_component_entry(
                    entry,
                    entry_date=self.cleaned_data.get("entry_date"),
                    quantity=self.cleaned_data["quantity"],
                    rate=self.cleaned_data["rate"],
                    description=self.cleaned_data["description"],
                    user=user,
                )
            return create_component_entry(
                self.tenant,
                worker=self.cleaned_data["worker"],
                period=self.period,
                component=self.cleaned_data["component"],
                entry_date=self.cleaned_data.get("entry_date"),
                quantity=self.cleaned_data["quantity"],
                rate=self.cleaned_data["rate"],
                description=self.cleaned_data["description"],
                user=user,
            )
        except HRActionError as error:
            raise forms.ValidationError(error.messages) from error


class PayrollAdjustmentForm(forms.Form):
    """Form penyesuaian payroll; jumlah boleh negatif, tidak boleh nol."""

    field_spans = {"worker": "half", "amount": "half", "description": "full"}

    worker = forms.ModelChoiceField(
        label="Pekerja",
        queryset=Worker.objects.none(),
        error_messages={
            "invalid_choice": "Pekerja tidak tersedia untuk tenant ini."
        },
    )
    amount = _uang_field("Jumlah penyesuaian")
    description = forms.CharField(
        label="Deskripsi",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, tenant=None, period=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.period = period
        if tenant is not None:
            workers = Worker.objects.filter(tenant=tenant)
            if period is not None:
                workers = workers.filter(pay_schedule=period.schedule)
            self.fields["worker"].queryset = workers.order_by(
                "full_name", "id"
            )
        style_fields(self)

    def clean_amount(self):
        value = self.cleaned_data.get("amount")
        if value is None or value == 0:
            raise forms.ValidationError(
                "Jumlah penyesuaian tidak boleh 0."
            )
        return value

    def clean_description(self):
        value = (self.cleaned_data.get("description") or "").strip()
        if not value:
            raise forms.ValidationError("Deskripsi wajib diisi.")
        return value

    def save(self, user, period=None):
        target_period = period or self.period
        try:
            return create_adjustment(
                self.tenant,
                worker=self.cleaned_data["worker"],
                period=target_period,
                amount=self.cleaned_data["amount"],
                description=self.cleaned_data["description"],
                user=user,
            )
        except HRActionError as error:
            raise forms.ValidationError(error.messages) from error


class _AdvanceFormBase(forms.Form):
    """Field bersama form kasbon: pekerja, nominal, cicilan, tanggal, alasan."""

    field_spans = {
        "worker": "half",
        "principal_amount": "half",
        "installment_amount": "half",
        "start_date": "half",
        "reason": "full",
    }

    worker = forms.ModelChoiceField(
        label="Pekerja",
        queryset=Worker.objects.none(),
        error_messages={
            "invalid_choice": "Pekerja tidak tersedia untuk tenant ini."
        },
    )
    principal_amount = _uang_field("Nominal pokok")
    installment_amount = _uang_field("Cicilan per periode")
    start_date = forms.DateField(
        label="Tanggal mulai potong",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    reason = forms.CharField(
        label="Alasan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["worker"].queryset = Worker.objects.filter(
                tenant=tenant
            ).order_by("full_name", "id")
        style_fields(self)

    def clean_principal_amount(self):
        value = self.cleaned_data.get("principal_amount")
        if value is None or value <= ZERO:
            raise forms.ValidationError("Pokok kasbon harus > 0.")
        return value

    def clean_installment_amount(self):
        value = self.cleaned_data.get("installment_amount")
        principal = self.cleaned_data.get("principal_amount")
        if value is None or value <= ZERO:
            raise forms.ValidationError(
                "Cicilan harus > 0 dan <= pokok kasbon."
            )
        if principal is not None and value > principal:
            raise forms.ValidationError(
                "Cicilan harus > 0 dan <= pokok kasbon."
            )
        return value

    def clean_reason(self):
        value = (self.cleaned_data.get("reason") or "").strip()
        if not value:
            raise forms.ValidationError("Alasan wajib diisi.")
        return value

    def _service_kwargs(self):
        return {
            "worker": self.cleaned_data["worker"],
            "principal_amount": self.cleaned_data["principal_amount"],
            "installment_amount": self.cleaned_data["installment_amount"],
            "start_date": self.cleaned_data["start_date"],
            "reason": self.cleaned_data["reason"],
        }


class EmployeeAdvanceForm(_AdvanceFormBase):
    """Form owner/admin: kasbon langsung berstatus aktif."""

    def save(self, *, user=None):
        return create_advance(self.tenant, user=user, **self._service_kwargs())


class AdvanceRequestForm(_AdvanceFormBase):
    """Form manager terbatas: pengajuan kasbon berstatus pending."""

    def save(self, *, user=None):
        return submit_advance_request(
            self.tenant, user=user, **self._service_kwargs()
        )