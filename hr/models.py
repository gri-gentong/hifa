"""Model inti modul HR: jadwal gaji, pekerja, absensi, kasbon, dan payroll."""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

MONEY_QUANTUM = Decimal("0.01")
QUANTITY_QUANTUM = Decimal("0.0001")
ZERO = Decimal("0")
MIN_MONEY = Decimal("0.01")
MIN_QUANTITY = Decimal("0.0001")


def _as_decimal(value):
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def quantize_money(value):
    if value is None:
        return None
    return _as_decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def quantize_quantity(value):
    if value is None:
        return None
    return _as_decimal(value).quantize(QUANTITY_QUANTUM, rounding=ROUND_HALF_UP)


def _quantize_model_fields(instance, money_fields=(), quantity_fields=()):
    for field_name in money_fields:
        value = getattr(instance, field_name)
        if value is not None:
            setattr(instance, field_name, quantize_money(value))
    for field_name in quantity_fields:
        value = getattr(instance, field_name)
        if value is not None:
            setattr(instance, field_name, quantize_quantity(value))


class HrSetting(models.Model):
    """Flag komponen gaji opsional per tenant."""

    tenant = models.OneToOneField(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="hr_setting",
        verbose_name="tenant",
    )
    enable_overtime = models.BooleanField("aktifkan lembur", default=False)
    enable_bonus = models.BooleanField("aktifkan bonus", default=False)
    enable_meal_allowance = models.BooleanField("aktifkan uang makan", default=False)
    enable_position_allowance = models.BooleanField(
        "aktifkan tunjangan jabatan", default=False
    )
    enable_attendance_allowance = models.BooleanField(
        "aktifkan tunjangan hadir", default=False
    )
    enable_pph21 = models.BooleanField("aktifkan potongan PPh 21", default=False)
    enable_bpjs = models.BooleanField("aktifkan potongan BPJS", default=False)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Pengaturan SDM"
        verbose_name_plural = "Pengaturan SDM"
        ordering = ["tenant_id"]

    def __str__(self):
        return f"Pengaturan HR {self.tenant}"


class PaySchedule(models.Model):
    """Jadwal gaji pekerja beserta tanggal anchor periode."""

    class Frequency(models.TextChoices):
        WEEKLY = "weekly", "Mingguan"
        BIWEEKLY = "biweekly", "Dua Mingguan"
        MONTHLY = "monthly", "Bulanan"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="pay_schedules",
        verbose_name="tenant",
    )
    name = models.CharField("nama jadwal", max_length=120)
    frequency = models.CharField(
        "frekuensi", max_length=16, choices=Frequency.choices
    )
    anchor_date = models.DateField("tanggal acuan")
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Jadwal Gaji"
        verbose_name_plural = "Jadwal Gaji"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "name"], name="uniq_hr_schedule_name"
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_frequency_display()})"

    def clean(self):
        errors = {}
        if not (self.name or "").strip():
            errors["name"] = "Nama jadwal gaji wajib diisi."
        elif self.tenant_id:
            duplicate = PaySchedule.objects.filter(
                tenant_id=self.tenant_id, name__iexact=self.name.strip()
            )
            if self.pk:
                duplicate = duplicate.exclude(pk=self.pk)
            if duplicate.exists():
                errors["name"] = "Nama jadwal gaji sudah digunakan di tenant ini."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        super().save(*args, **kwargs)


class Worker(models.Model):
    """Data pekerja harian atau borongan dengan jadwal gaji dan komponen opsional."""

    class PayType(models.TextChoices):
        DAILY = "daily", "Harian"
        PIECE_RATE = "piece_rate", "Borongan"

    class AllowanceBasis(models.TextChoices):
        PER_PERIOD = "per_period", "Per Periode"
        PER_PRESENT_DAY = "per_present_day", "Per Hari Hadir"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="workers",
        verbose_name="tenant",
    )
    full_name = models.CharField("nama lengkap", max_length=180)
    employee_code = models.CharField("kode pekerja", max_length=50, blank=True)
    phone = models.CharField("telepon", max_length=40, blank=True)
    notes = models.TextField("catatan", blank=True)
    pay_type = models.CharField(
        "jenis upah", max_length=16, choices=PayType.choices, default=PayType.DAILY
    )
    daily_rate = models.DecimalField(
        "upah harian",
        max_digits=15,
        decimal_places=2,
        default=ZERO,
        validators=[MinValueValidator(ZERO)],
    )
    pay_schedule = models.ForeignKey(
        PaySchedule,
        on_delete=models.PROTECT,
        related_name="workers",
        verbose_name="jadwal gaji",
    )
    overtime_rate = models.DecimalField(
        "tarif lembur per jam",
        max_digits=15,
        decimal_places=2,
        default=ZERO,
        validators=[MinValueValidator(ZERO)],
    )
    meal_allowance_amount = models.DecimalField(
        "nominal uang makan",
        max_digits=15,
        decimal_places=2,
        default=ZERO,
        validators=[MinValueValidator(ZERO)],
    )
    meal_allowance_basis = models.CharField(
        "basis uang makan",
        max_length=16,
        choices=AllowanceBasis.choices,
        default=AllowanceBasis.PER_PRESENT_DAY,
    )
    position_allowance_amount = models.DecimalField(
        "nominal tunjangan jabatan",
        max_digits=15,
        decimal_places=2,
        default=ZERO,
        validators=[MinValueValidator(ZERO)],
    )
    attendance_allowance_amount = models.DecimalField(
        "nominal tunjangan hadir",
        max_digits=15,
        decimal_places=2,
        default=ZERO,
        validators=[MinValueValidator(ZERO)],
    )
    attendance_allowance_basis = models.CharField(
        "basis tunjangan hadir",
        max_length=16,
        choices=AllowanceBasis.choices,
        default=AllowanceBasis.PER_PRESENT_DAY,
    )
    start_date = models.DateField("tanggal mulai", default=timezone.localdate)
    end_date = models.DateField("tanggal selesai", null=True, blank=True)
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Pekerja"
        verbose_name_plural = "Pekerja"
        ordering = ["full_name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "employee_code"],
                condition=~Q(employee_code=""),
                name="uniq_hr_worker_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "pay_schedule", "is_active"],
                name="hr_worker_tenant_schedule",
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.get_pay_type_display()})"

    def clean(self):
        errors = {}
        if not (self.full_name or "").strip():
            errors["full_name"] = "Nama lengkap pekerja wajib diisi."
        if self.pay_schedule_id and self.tenant_id:
            if self.pay_schedule.tenant_id != self.tenant_id:
                errors["pay_schedule"] = (
                    "Jadwal gaji harus berasal dari tenant yang sama."
                )
        rate = self.daily_rate if self.daily_rate is not None else ZERO
        if self.pay_type == self.PayType.DAILY and _as_decimal(rate) <= ZERO:
            errors["daily_rate"] = "Upah harian harus lebih dari 0 untuk pekerja harian."
        if self.pay_type == self.PayType.PIECE_RATE and _as_decimal(rate) != ZERO:
            errors["daily_rate"] = "Upah harian harus 0 untuk pekerja borongan."
        if self.end_date and self.start_date and self.end_date < self.start_date:
            errors["end_date"] = "Tanggal selesai tidak boleh mendahului tanggal mulai."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_name = (self.full_name or "").strip()
        self.employee_code = (self.employee_code or "").strip()
        self.phone = (self.phone or "").strip()
        _quantize_model_fields(
            self,
            money_fields=(
                "daily_rate",
                "overtime_rate",
                "meal_allowance_amount",
                "position_allowance_amount",
                "attendance_allowance_amount",
            ),
        )
        super().save(*args, **kwargs)


class PayPeriod(models.Model):
    """Periode gaji satu jadwal yang dapat dikunci sebelum payroll."""

    class Status(models.TextChoices):
        OPEN = "open", "Terbuka"
        LOCKED = "locked", "Terkunci"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="pay_periods",
        verbose_name="tenant",
    )
    schedule = models.ForeignKey(
        PaySchedule,
        on_delete=models.PROTECT,
        related_name="pay_periods",
        verbose_name="jadwal gaji",
    )
    start_date = models.DateField("tanggal mulai")
    end_date = models.DateField("tanggal selesai")
    status = models.CharField(
        "status", max_length=10, choices=Status.choices, default=Status.OPEN
    )
    locked_at = models.DateTimeField("dikunci pada", null=True, blank=True)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_periods_locked",
        verbose_name="dikunci oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Periode Gaji"
        verbose_name_plural = "Periode Gaji"
        ordering = ["-start_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "schedule", "start_date"],
                name="uniq_hr_period_start",
            ),
            models.CheckConstraint(
                condition=Q(start_date__lte=F("end_date")),
                name="hr_period_date_order",
            ),
        ]

    def __str__(self):
        return f"Periode {self.schedule} {self.start_date} – {self.end_date}"

    def clean(self):
        errors = {}
        if self.schedule_id and self.tenant_id:
            if self.schedule.tenant_id != self.tenant_id:
                errors["schedule"] = "Jadwal gaji harus berasal dari tenant yang sama."
        if self.start_date and self.end_date and self.start_date > self.end_date:
            errors["end_date"] = (
                "Tanggal selesai periode tidak boleh mendahului tanggal mulai."
            )
        if errors:
            raise ValidationError(errors)


class AttendanceDevice(models.Model):
    """Registry perangkat absensi BYOD dengan kredensial token ter-hash."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="attendance_devices",
        verbose_name="tenant",
    )
    name = models.CharField("nama perangkat", max_length=120)
    code = models.CharField("kode perangkat", max_length=40, unique=True)
    is_active = models.BooleanField("aktif", default=True)
    token_hash = models.CharField("hash token", max_length=64, blank=True)
    token_last4 = models.CharField("4 karakter terakhir token", max_length=4, blank=True)
    last_seen_at = models.DateTimeField("terakhir terlihat", null=True, blank=True)
    notes = models.TextField("catatan", blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Perangkat Absensi"
        verbose_name_plural = "Perangkat Absensi"
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.name} ({self.code})"

    def clean(self):
        errors = {}
        if not (self.name or "").strip():
            errors["name"] = "Nama perangkat wajib diisi."
        if not (self.code or "").strip():
            errors["code"] = "Kode perangkat wajib diisi."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.code = (self.code or "").strip()
        super().save(*args, **kwargs)


class WorkerDeviceIdentity(models.Model):
    """Pemetaan ID pengguna perangkat absensi ke pekerja tenant."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="worker_device_identities",
        verbose_name="tenant",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.CASCADE,
        related_name="device_identities",
        verbose_name="pekerja",
    )
    device = models.ForeignKey(
        AttendanceDevice,
        on_delete=models.CASCADE,
        related_name="worker_identities",
        verbose_name="perangkat",
    )
    device_user_id = models.CharField("ID pengguna perangkat", max_length=100)
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Pemetaan Pekerja Perangkat"
        verbose_name_plural = "Pemetaan Pekerja Perangkat"
        ordering = ["device_id", "device_user_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "device", "device_user_id"],
                name="uniq_hr_identity_dev_user",
            ),
            models.UniqueConstraint(
                fields=["tenant", "worker", "device"],
                name="uniq_hr_identity_worker_dev",
            ),
        ]

    def __str__(self):
        return f"{self.worker} · {self.device} · {self.device_user_id}"

    def clean(self):
        errors = {}
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if self.device_id and self.tenant_id:
            if self.device.tenant_id != self.tenant_id:
                errors["device"] = "Perangkat harus berasal dari tenant yang sama."
        if not (self.device_user_id or "").strip():
            errors["device_user_id"] = "ID pengguna perangkat wajib diisi."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.device_user_id = (self.device_user_id or "").strip()
        super().save(*args, **kwargs)


class AttendanceEvent(models.Model):
    """Event absensi mentah per perangkat yang disimpan apa adanya."""

    class Direction(models.TextChoices):
        IN = "in", "Masuk"
        OUT = "out", "Keluar"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="attendance_events",
        verbose_name="tenant",
    )
    device = models.ForeignKey(
        AttendanceDevice,
        on_delete=models.PROTECT,
        related_name="attendance_events",
        verbose_name="perangkat",
    )
    device_user_id = models.CharField("ID pengguna perangkat", max_length=100)
    occurred_at = models.DateTimeField("waktu kejadian")
    direction = models.CharField(
        "arah", max_length=4, choices=Direction.choices
    )
    verification_mode = models.CharField(
        "mode verifikasi", max_length=40, blank=True
    )
    device_log_id = models.CharField("ID log perangkat", max_length=100)
    worker = models.ForeignKey(
        Worker,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="attendance_events",
        verbose_name="pekerja",
    )
    is_late = models.BooleanField("terlambat", default=False)
    received_at = models.DateTimeField("diterima", auto_now_add=True)

    class Meta:
        verbose_name = "Event Absensi"
        verbose_name_plural = "Event Absensi"
        ordering = ["-occurred_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "device", "device_log_id"],
                name="uniq_hr_event_device_log",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "occurred_at"],
                name="hr_event_tenant_time",
            ),
            models.Index(
                fields=["tenant", "device", "device_user_id", "occurred_at"],
                name="hr_event_dev_user_time",
            ),
        ]

    def __str__(self):
        return (
            f"{self.device} · {self.device_user_id} · "
            f"{self.get_direction_display()}"
        )

    def clean(self):
        errors = {}
        if self.device_id and self.tenant_id:
            if self.device.tenant_id != self.tenant_id:
                errors["device"] = "Perangkat harus berasal dari tenant yang sama."
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if errors:
            raise ValidationError(errors)


class AttendanceCorrection(models.Model):
    """Kehadiran manual atau koreksi absen yang menjadi lapisan override rekap."""

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        APPROVED = "approved", "Disetujui"
        REJECTED = "rejected", "Ditolak"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="attendance_corrections",
        verbose_name="tenant",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.CASCADE,
        related_name="attendance_corrections",
        verbose_name="pekerja",
    )
    date = models.DateField("tanggal")
    is_present = models.BooleanField("hadir", default=True)
    check_in = models.TimeField("jam masuk", null=True, blank=True)
    check_out = models.TimeField("jam keluar", null=True, blank=True)
    reason = models.TextField("alasan", blank=True)
    status = models.CharField(
        "status", max_length=10, choices=Status.choices, default=Status.PENDING
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_corrections_requested",
        verbose_name="diajukan oleh",
    )
    requested_at = models.DateTimeField("diajukan pada", null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_corrections_approved",
        verbose_name="disetujui oleh",
    )
    approved_at = models.DateTimeField("disetujui pada", null=True, blank=True)
    rejection_reason = models.TextField("alasan penolakan", blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Koreksi Kehadiran"
        verbose_name_plural = "Koreksi Kehadiran"
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "worker", "date"],
                condition=Q(status="pending"),
                name="uniq_hr_correction_pending",
            ),
            models.CheckConstraint(
                condition=Q(is_present=True)
                | (Q(check_in__isnull=True) & Q(check_out__isnull=True)),
                name="hr_correction_absent_no_time",
            ),
            models.CheckConstraint(
                condition=Q(check_in__isnull=True)
                | Q(check_out__isnull=True)
                | Q(check_out__gte=F("check_in")),
                name="hr_correction_time_order",
            ),
        ]

    def __str__(self):
        return f"{self.worker} · {self.date} · {self.get_status_display()}"

    def clean(self):
        errors = {}
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if not self.is_present and (self.check_in or self.check_out):
            errors["check_in"] = (
                "Jam masuk dan jam keluar harus kosong bila pekerja tidak hadir."
            )
        if self.check_in and self.check_out and self.check_out < self.check_in:
            errors["check_out"] = (
                "Jam keluar tidak boleh mendahului jam masuk."
            )
        if errors:
            raise ValidationError(errors)


class PieceWorkRecord(models.Model):
    """Catatan kerja borongan pekerja dengan jumlah, tarif, dan nominal."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="piecework_records",
        verbose_name="tenant",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.CASCADE,
        related_name="piecework_records",
        verbose_name="pekerja",
    )
    work_date = models.DateField("tanggal kerja", default=timezone.localdate)
    description = models.CharField("keterangan", max_length=500, blank=True)
    quantity = models.DecimalField(
        "kuantitas",
        max_digits=15,
        decimal_places=4,
        validators=[MinValueValidator(MIN_QUANTITY)],
    )
    unit_label = models.CharField("satuan", max_length=40)
    unit_rate = models.DecimalField(
        "tarif satuan",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    amount = models.DecimalField(
        "nominal",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_piecework_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Catatan Borongan"
        verbose_name_plural = "Catatan Borongan"
        ordering = ["-work_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="hr_piecework_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(unit_rate__gt=0),
                name="hr_piecework_rate_positive",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="hr_piecework_amount_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "worker", "work_date"],
                name="hr_piecework_worker_date",
            ),
        ]

    def __str__(self):
        return (
            f"{self.worker} · {self.work_date} · "
            f"{self.quantity} {self.unit_label} · {self.amount}"
        )

    def clean(self):
        errors = {}
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
            elif self.worker.pay_type != Worker.PayType.PIECE_RATE:
                errors["worker"] = (
                    "Catatan borongan hanya untuk pekerja dengan jenis upah borongan."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        _quantize_model_fields(
            self, money_fields=("unit_rate", "amount"), quantity_fields=("quantity",)
        )
        super().save(*args, **kwargs)


class PayrollComponentEntry(models.Model):
    """Entri komponen gaji opsional per pekerja dan periode."""

    class Component(models.TextChoices):
        OVERTIME = "overtime", "Lembur"
        BONUS = "bonus", "Bonus"
        PPH21 = "pph21", "PPh 21"
        BPJS = "bpjs", "BPJS"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="component_entries",
        verbose_name="tenant",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.CASCADE,
        related_name="component_entries",
        verbose_name="pekerja",
    )
    period = models.ForeignKey(
        PayPeriod,
        on_delete=models.PROTECT,
        related_name="component_entries",
        verbose_name="periode",
    )
    component = models.CharField(
        "komponen", max_length=16, choices=Component.choices
    )
    entry_date = models.DateField("tanggal entri", null=True, blank=True)
    quantity = models.DecimalField(
        "kuantitas",
        max_digits=15,
        decimal_places=4,
        default=Decimal("1"),
        validators=[MinValueValidator(MIN_QUANTITY)],
    )
    rate = models.DecimalField(
        "tarif",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    amount = models.DecimalField(
        "nominal",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    description = models.CharField("keterangan", max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_component_entries_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Entri Komponen Gaji"
        verbose_name_plural = "Entri Komponen Gaji"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="hr_component_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(rate__gt=0),
                name="hr_component_rate_positive",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="hr_component_amount_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "period", "worker"],
                name="hr_component_period_worker",
            ),
        ]

    def __str__(self):
        return f"{self.worker} · {self.get_component_display()} · {self.amount}"

    def clean(self):
        errors = {}
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if self.period_id and self.tenant_id:
            if self.period.tenant_id != self.tenant_id:
                errors["period"] = "Periode harus berasal dari tenant yang sama."
        if (
            self.worker_id
            and self.period_id
            and self.worker.tenant_id == self.tenant_id
            and self.period.tenant_id == self.tenant_id
            and self.worker.pay_schedule_id != self.period.schedule_id
        ):
            errors["period"] = (
                "Jadwal gaji pekerja harus sama dengan jadwal periode."
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        _quantize_model_fields(
            self, money_fields=("rate", "amount"), quantity_fields=("quantity",)
        )
        super().save(*args, **kwargs)


class EmployeeAdvance(models.Model):
    """Kasbon pekerja dengan saldo, cicilan per payroll, dan status persetujuan."""

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        ACTIVE = "active", "Aktif"
        REJECTED = "rejected", "Ditolak"
        PAID = "paid", "Lunas"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="advances",
        verbose_name="tenant",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.CASCADE,
        related_name="advances",
        verbose_name="pekerja",
    )
    principal_amount = models.DecimalField(
        "nominal pokok",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    remaining_balance = models.DecimalField(
        "sisa saldo",
        max_digits=15,
        decimal_places=2,
        default=ZERO,
        validators=[MinValueValidator(ZERO)],
    )
    installment_amount = models.DecimalField(
        "cicilan per periode",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    start_date = models.DateField("tanggal mulai potong")
    reason = models.TextField("alasan", blank=True)
    status = models.CharField(
        "status", max_length=10, choices=Status.choices, default=Status.PENDING
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_advances_requested",
        verbose_name="diajukan oleh",
    )
    requested_at = models.DateTimeField("diajukan pada", null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_advances_approved",
        verbose_name="disetujui oleh",
    )
    approved_at = models.DateTimeField("disetujui pada", null=True, blank=True)
    rejection_reason = models.TextField("alasan penolakan", blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Kasbon Pekerja"
        verbose_name_plural = "Kasbon Pekerja"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(principal_amount__gt=0),
                name="hr_advance_principal_positive",
            ),
            models.CheckConstraint(
                condition=Q(remaining_balance__gte=0),
                name="hr_advance_balance_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(installment_amount__gt=0),
                name="hr_advance_installment_positive",
            ),
            models.CheckConstraint(
                condition=Q(installment_amount__lte=F("principal_amount")),
                name="hr_advance_installment_max",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "worker", "status"],
                name="hr_advance_tenant_worker",
            ),
        ]

    def __str__(self):
        return f"Kasbon {self.worker} · {self.get_status_display()} · {self.remaining_balance}"

    def clean(self):
        errors = {}
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if (
            self.principal_amount is not None
            and self.installment_amount is not None
            and _as_decimal(self.installment_amount) > _as_decimal(self.principal_amount)
        ):
            errors["installment_amount"] = (
                "Cicilan tidak boleh melebihi nominal pokok kasbon."
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        _quantize_model_fields(
            self, money_fields=("principal_amount", "remaining_balance", "installment_amount")
        )
        super().save(*args, **kwargs)


class PayrollRun(models.Model):
    """Draf atau final payroll untuk satu periode gaji."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draf"
        FINAL = "final", "Final"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="payroll_runs",
        verbose_name="tenant",
    )
    period = models.OneToOneField(
        PayPeriod,
        on_delete=models.PROTECT,
        related_name="payroll_run",
        verbose_name="periode",
    )
    status = models.CharField(
        "status", max_length=10, choices=Status.choices, default=Status.DRAFT
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_payroll_runs_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_payroll_runs_finalized",
        verbose_name="difinalisasi oleh",
    )
    finalized_at = models.DateTimeField("difinalisasi pada", null=True, blank=True)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Payroll"
        verbose_name_plural = "Payroll"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Payroll {self.period} · {self.get_status_display()}"

    def clean(self):
        errors = {}
        if self.period_id and self.tenant_id:
            if self.period.tenant_id != self.tenant_id:
                errors["period"] = "Periode harus berasal dari tenant yang sama."
        if errors:
            raise ValidationError(errors)


class AdvanceRepayment(models.Model):
    """Potongan kasbon yang dicatat sekali saat payroll difinalisasi."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="advance_repayments",
        verbose_name="tenant",
    )
    advance = models.ForeignKey(
        EmployeeAdvance,
        on_delete=models.PROTECT,
        related_name="repayments",
        verbose_name="kasbon",
    )
    payroll_run = models.ForeignKey(
        PayrollRun,
        on_delete=models.PROTECT,
        related_name="advance_repayments",
        verbose_name="payroll",
    )
    amount = models.DecimalField(
        "nominal potongan",
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(MIN_MONEY)],
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)

    class Meta:
        verbose_name = "Pembayaran Kasbon"
        verbose_name_plural = "Pembayaran Kasbon"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["advance", "payroll_run"],
                name="uniq_hr_repayment_advance",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="hr_repayment_amount_positive",
            ),
        ]

    def __str__(self):
        return f"Pembayaran kasbon {self.advance} · {self.amount}"

    def clean(self):
        errors = {}
        if self.advance_id and self.tenant_id:
            if self.advance.tenant_id != self.tenant_id:
                errors["advance"] = "Kasbon harus berasal dari tenant yang sama."
        if self.payroll_run_id and self.tenant_id:
            if self.payroll_run.tenant_id != self.tenant_id:
                errors["payroll_run"] = "Payroll harus berasal dari tenant yang sama."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        _quantize_model_fields(self, money_fields=("amount",))
        super().save(*args, **kwargs)


class PayrollAdjustment(models.Model):
    """Penyesuaian nominal bertanda untuk pekerja pada satu periode gaji."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="payroll_adjustments",
        verbose_name="tenant",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.CASCADE,
        related_name="payroll_adjustments",
        verbose_name="pekerja",
    )
    period = models.ForeignKey(
        PayPeriod,
        on_delete=models.PROTECT,
        related_name="payroll_adjustments",
        verbose_name="periode",
    )
    amount = models.DecimalField(
        "nominal penyesuaian", max_digits=15, decimal_places=2
    )
    description = models.CharField("keterangan", max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hr_payroll_adjustments_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)

    class Meta:
        verbose_name = "Penyesuaian Payroll"
        verbose_name_plural = "Penyesuaian Payroll"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(amount=0),
                name="hr_adjustment_amount_nonzero",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "period", "worker"],
                name="hr_adjustment_period_worker",
            ),
        ]

    def __str__(self):
        return f"Penyesuaian {self.worker} · {self.amount}"

    def clean(self):
        errors = {}
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if self.period_id and self.tenant_id:
            if self.period.tenant_id != self.tenant_id:
                errors["period"] = "Periode harus berasal dari tenant yang sama."
        if (
            self.worker_id
            and self.period_id
            and self.worker.tenant_id == self.tenant_id
            and self.period.tenant_id == self.tenant_id
            and self.worker.pay_schedule_id != self.period.schedule_id
        ):
            errors["period"] = (
                "Jadwal gaji pekerja harus sama dengan jadwal periode."
            )
        if self.amount is not None and _as_decimal(self.amount) == ZERO:
            errors["amount"] = "Nominal penyesuaian tidak boleh 0."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        _quantize_model_fields(self, money_fields=("amount",))
        super().save(*args, **kwargs)


class PayrollItem(models.Model):
    """Snapshot satu pekerja pada payroll run."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="payroll_items",
        verbose_name="tenant",
    )
    payroll_run = models.ForeignKey(
        PayrollRun,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="payroll",
    )
    worker = models.ForeignKey(
        Worker,
        on_delete=models.PROTECT,
        related_name="payroll_items",
        verbose_name="pekerja",
    )
    worker_name = models.CharField("nama pekerja", max_length=180)
    employee_code = models.CharField("kode pekerja", max_length=50, blank=True)
    pay_type = models.CharField(
        "jenis upah", max_length=16, choices=Worker.PayType.choices
    )
    days_present = models.PositiveIntegerField("jumlah hari hadir", default=0)
    daily_rate = models.DecimalField(
        "upah harian", max_digits=15, decimal_places=2, default=ZERO
    )
    piece_amount = models.DecimalField(
        "nominal borongan", max_digits=15, decimal_places=2, default=ZERO
    )
    base_wage = models.DecimalField(
        "upah dasar", max_digits=15, decimal_places=2, default=ZERO
    )
    overtime_amount = models.DecimalField(
        "uang lembur", max_digits=15, decimal_places=2, default=ZERO
    )
    bonus_amount = models.DecimalField(
        "bonus", max_digits=15, decimal_places=2, default=ZERO
    )
    meal_allowance_amount = models.DecimalField(
        "uang makan", max_digits=15, decimal_places=2, default=ZERO
    )
    position_allowance_amount = models.DecimalField(
        "tunjangan jabatan", max_digits=15, decimal_places=2, default=ZERO
    )
    attendance_allowance_amount = models.DecimalField(
        "tunjangan hadir", max_digits=15, decimal_places=2, default=ZERO
    )
    adjustment_amount = models.DecimalField(
        "penyesuaian lain", max_digits=15, decimal_places=2, default=ZERO
    )
    gross_wage = models.DecimalField(
        "upah bruto", max_digits=15, decimal_places=2, default=ZERO
    )
    pph21_deduction = models.DecimalField(
        "potongan PPh 21", max_digits=15, decimal_places=2, default=ZERO
    )
    bpjs_deduction = models.DecimalField(
        "potongan BPJS", max_digits=15, decimal_places=2, default=ZERO
    )
    advance_deduction = models.DecimalField(
        "potongan kasbon", max_digits=15, decimal_places=2, default=ZERO
    )
    total_deductions = models.DecimalField(
        "total potongan", max_digits=15, decimal_places=2, default=ZERO
    )
    net_wage = models.DecimalField(
        "upah bersih", max_digits=15, decimal_places=2, default=ZERO
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)

    class Meta:
        verbose_name = "Item Payroll"
        verbose_name_plural = "Item Payroll"
        ordering = ["worker_name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["payroll_run", "worker"],
                name="uniq_hr_payroll_item",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "worker"],
                name="hr_payroll_item_tenant_worker",
            ),
        ]

    def __str__(self):
        return f"{self.worker_name} · {self.net_wage}"

    def clean(self):
        errors = {}
        if self.payroll_run_id and self.tenant_id:
            if self.payroll_run.tenant_id != self.tenant_id:
                errors["payroll_run"] = "Payroll harus berasal dari tenant yang sama."
        if self.worker_id and self.tenant_id:
            if self.worker.tenant_id != self.tenant_id:
                errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.worker_name = (self.worker_name or "").strip()
        self.employee_code = (self.employee_code or "").strip()
        _quantize_model_fields(
            self,
            money_fields=(
                "daily_rate",
                "piece_amount",
                "base_wage",
                "overtime_amount",
                "bonus_amount",
                "meal_allowance_amount",
                "position_allowance_amount",
                "attendance_allowance_amount",
                "adjustment_amount",
                "gross_wage",
                "pph21_deduction",
                "bpjs_deduction",
                "advance_deduction",
                "total_deductions",
                "net_wage",
            ),
        )
        super().save(*args, **kwargs)
