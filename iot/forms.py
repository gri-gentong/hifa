"""Form modul IoT: perangkat, jadwal penyiraman, dan ambang."""

import secrets

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import IntegrityError, transaction
from django.forms.models import construct_instance

from iot.device_auth import generate_device_token
from iot.models import (
    ACTIVE_CONTROLLER_MESSAGE,
    IoTDevice,
    IoTThreshold,
    WateringSchedule,
)
from production.models import Kumbung
from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields
from tenancy.models import Tenant

KUMBUNG_TENANT_MESSAGE = "Kumbung harus berasal dari tenant yang sama."
KUMBUNG_UNAVAILABLE_MESSAGE = "Kumbung tidak tersedia untuk tenant ini."


def _generate_device_code() -> str:
    """Buat kode perangkat unik global berawalan IOT- (maksimal 40 karakter)."""
    while True:
        code = f"IOT-{secrets.token_hex(10).upper()}"
        if not IoTDevice.objects.filter(code=code).exists():
            return code


def _threshold_field(label: str) -> AngkaDecimalField:
    return AngkaDecimalField(
        label=label,
        max_digits=5,
        decimal_places=2,
        required=False,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
    )


class _TenantKumbungForm(forms.ModelForm):
    """Dasar ModelForm IoT dengan Kumbung tenant-scoped atau Kumbung tetap."""

    def __init__(self, *args, tenant=None, instance=None, kumbung=None, **kwargs):
        if args and tenant is None and isinstance(args[0], Tenant):
            tenant = args[0]
            args = args[1:]
        super().__init__(*args, instance=instance, **kwargs)
        self.tenant = tenant
        self.fixed_kumbung = kumbung
        self._fixed_kumbung_invalid = False

        if (
            self.instance.pk is None
            and self.tenant is not None
            and self.instance.tenant_id is None
        ):
            self.instance.tenant = self.tenant

        kumbung_field = self.fields["kumbung"]
        if self.tenant is not None:
            queryset = Kumbung.objects.filter(tenant=self.tenant)
        else:
            queryset = Kumbung.objects.none()
        kumbung_field.queryset = queryset.order_by("name", "id")
        kumbung_field.error_messages = {
            **kumbung_field.error_messages,
            "invalid_choice": KUMBUNG_UNAVAILABLE_MESSAGE,
        }

        if kumbung is not None:
            kumbung_field.required = False
            kumbung_field.widget = forms.HiddenInput()
            if not self.is_bound and self.instance.pk is None:
                self.initial["kumbung"] = kumbung.pk
            if self.tenant is None or kumbung.tenant_id != self.tenant.pk:
                self._fixed_kumbung_invalid = True

        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        if self._fixed_kumbung_invalid:
            raise ValidationError({"kumbung": KUMBUNG_TENANT_MESSAGE})
        if self.fixed_kumbung is not None:
            cleaned["kumbung"] = self.fixed_kumbung
            self.instance.kumbung = self.fixed_kumbung
        return cleaned

    def _add_model_errors(self, error: ValidationError):
        for field, messages in error.message_dict.items():
            if field == NON_FIELD_ERRORS:
                self.add_error(None, messages)
            elif field in self.fields:
                if field in self._errors:
                    continue
                self.add_error(field, messages)

    def _post_clean(self):
        opts = self._meta
        exclude = self._get_validation_exclusions()
        try:
            self.instance = construct_instance(
                self, self.instance, opts.fields, opts.exclude
            )
        except ValidationError as error:
            self._add_model_errors(error)
            return

        if self.tenant is not None and self.instance.tenant_id is None:
            self.instance.tenant = self.tenant
        if self.fixed_kumbung is not None and not self._fixed_kumbung_invalid:
            self.instance.kumbung = self.fixed_kumbung

        try:
            self.instance.full_clean(
                exclude=exclude,
                validate_unique=False,
                validate_constraints=False,
            )
        except ValidationError as error:
            self._add_model_errors(error)


class DeviceForm(_TenantKumbungForm):
    """Form perangkat IoT; token mentah hanya dikembalikan sekali saat create."""

    field_spans = {
        "name": "half",
        "kumbung": "half",
        "is_controller": "half",
        "notes": "full",
    }

    is_controller = forms.BooleanField(
        label="Perangkat pengendali",
        required=False,
    )

    class Meta:
        model = IoTDevice
        fields = ["name", "kumbung", "is_controller", "notes"]
        labels = {
            "name": "Nama perangkat",
            "kumbung": "Kumbung",
            "is_controller": "Perangkat pengendali",
            "notes": "Catatan",
        }
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.new_token = None

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Nama perangkat wajib diisi.")
        if self.tenant is not None:
            duplicate = IoTDevice.objects.filter(
                tenant=self.tenant, name__iexact=name
            )
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    "Nama perangkat sudah digunakan di tenant ini."
                )
        return name

    def save(self, commit=True, *, user=None):
        device = self.instance
        if self.tenant is not None:
            device.tenant = self.tenant

        device.name = (self.cleaned_data.get("name") or "").strip()
        device.kumbung = self.cleaned_data.get("kumbung")
        device.is_controller = bool(self.cleaned_data.get("is_controller"))
        device.notes = self.cleaned_data.get("notes") or ""

        if device.pk:
            if commit:
                self._persist_device(device)
            self.new_token = None
            return device, None

        raw_token, token_hash, token_last4 = generate_device_token()
        device.code = _generate_device_code()
        device.token_hash = token_hash
        device.token_last4 = token_last4
        if commit:
            self._persist_device(device)
        self.instance = device
        self.new_token = raw_token
        return device, raw_token

    @staticmethod
    def _persist_device(device) -> None:
        """Simpan device; terjemahkan race constraint controller jadi error form."""
        try:
            with transaction.atomic():
                device.save()
        except IntegrityError as error:
            if device.is_active and device.is_controller and device.kumbung_id:
                conflict = IoTDevice.objects.filter(
                    kumbung_id=device.kumbung_id,
                    is_active=True,
                    is_controller=True,
                )
                if device.pk:
                    conflict = conflict.exclude(pk=device.pk)
                if conflict.exists():
                    raise ValidationError(
                        {"is_controller": [ACTIVE_CONTROLLER_MESSAGE]}
                    ) from error
            raise


class WateringScheduleForm(_TenantKumbungForm):
    """Form jadwal penyiraman; validasi hari dan tumpang tindih lewat model."""

    field_spans = {
        "name": "half",
        "kumbung": "half",
        "start_time": "half",
        "duration_seconds": "half",
        "daily": "half",
        "weekdays": "half",
        "enabled": "half",
    }

    class Meta:
        model = WateringSchedule
        fields = [
            "name",
            "kumbung",
            "start_time",
            "duration_seconds",
            "daily",
            "weekdays",
            "enabled",
        ]
        labels = {
            "name": "Nama jadwal",
            "kumbung": "Kumbung",
            "start_time": "Waktu mulai",
            "duration_seconds": "Durasi (detik)",
            "daily": "Harian",
            "weekdays": "Hari khusus (0–6, pisahkan koma)",
            "enabled": "Jadwal aktif",
        }
        widgets = {
            "start_time": forms.TimeInput(attrs={"type": "time"}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Nama jadwal wajib diisi.")
        return name

    def clean_weekdays(self):
        return (self.cleaned_data.get("weekdays") or "").strip()

    def save(self, commit=True, *, user=None):
        schedule = self.instance
        if self.tenant is not None:
            schedule.tenant = self.tenant

        schedule.name = (self.cleaned_data.get("name") or "").strip()
        schedule.kumbung = self.cleaned_data.get("kumbung")
        schedule.start_time = self.cleaned_data.get("start_time")
        schedule.duration_seconds = self.cleaned_data.get("duration_seconds")
        schedule.daily = bool(self.cleaned_data.get("daily"))
        schedule.weekdays = (self.cleaned_data.get("weekdays") or "").strip()
        schedule.enabled = bool(self.cleaned_data.get("enabled"))
        if not schedule.pk and user is not None and schedule.created_by_id is None:
            schedule.created_by = user

        if commit:
            schedule.save()
        return schedule


class IoTThresholdForm(_TenantKumbungForm):
    """Form ambang suhu/kelembapan Kumbung (satu baris per tenant+Kumbung)."""

    field_spans = {
        "kumbung": "half",
        "temp_min": "half",
        "temp_max": "half",
        "humidity_min": "half",
        "humidity_max": "half",
        "enabled": "half",
    }

    temp_min = _threshold_field("Suhu minimum (°C)")
    temp_max = _threshold_field("Suhu maksimum (°C)")
    humidity_min = _threshold_field("Kelembapan minimum (%)")
    humidity_max = _threshold_field("Kelembapan maksimum (%)")

    class Meta:
        model = IoTThreshold
        fields = [
            "kumbung",
            "temp_min",
            "temp_max",
            "humidity_min",
            "humidity_max",
            "enabled",
        ]
        labels = {
            "kumbung": "Kumbung",
            "temp_min": "Suhu minimum (°C)",
            "temp_max": "Suhu maksimum (°C)",
            "humidity_min": "Kelembapan minimum (%)",
            "humidity_max": "Kelembapan maksimum (%)",
            "enabled": "Aktif",
        }

    def save(self, commit=True, *, user=None):
        threshold = self.instance
        kumbung = self.cleaned_data.get("kumbung")

        if not threshold.pk and self.tenant is not None and kumbung is not None:
            existing = IoTThreshold.objects.filter(
                tenant=self.tenant, kumbung=kumbung
            ).first()
            if existing is not None:
                threshold = existing

        if self.tenant is not None:
            threshold.tenant = self.tenant
        if kumbung is not None:
            threshold.kumbung = kumbung
        threshold.temp_min = self.cleaned_data.get("temp_min")
        threshold.temp_max = self.cleaned_data.get("temp_max")
        threshold.humidity_min = self.cleaned_data.get("humidity_min")
        threshold.humidity_max = self.cleaned_data.get("humidity_max")
        threshold.enabled = bool(self.cleaned_data.get("enabled"))

        self.instance = threshold
        if commit:
            threshold.save()
        return threshold
