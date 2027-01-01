"""Model domain modul IoT: perangkat, pembacaan, ambang, alert, jadwal, dan irigasi."""

from datetime import time

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

MIN_DURATION_SECONDS = 10
MAX_DURATION_SECONDS = 3600
SECONDS_PER_DAY = 24 * 60 * 60

ACTIVE_CONTROLLER_MESSAGE = (
    "Maksimal satu perangkat pengendali aktif per Kumbung."
)


class IoTDevice(models.Model):
    """Perangkat IoT sensor atau pengendali irigasi milik satu Kumbung."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="iot_devices",
        verbose_name="tenant",
    )
    name = models.CharField("nama perangkat", max_length=80)
    code = models.CharField("kode perangkat", max_length=40, unique=True)
    token_hash = models.CharField("hash token", max_length=64)
    token_last4 = models.CharField("4 karakter terakhir token", max_length=4)
    is_active = models.BooleanField("aktif", default=True)
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="iot_devices",
        verbose_name="Kumbung",
    )
    is_controller = models.BooleanField("pengendali", default=False)
    last_seen_at = models.DateTimeField("terakhir terlihat", null=True, blank=True)
    notes = models.TextField("catatan", blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.code})"

    def clean(self):
        errors = {}
        if not (self.name or "").strip():
            errors["name"] = "Nama perangkat wajib diisi."
        if not (self.code or "").strip():
            errors["code"] = "Kode perangkat wajib diisi."
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."
        if (
            self.is_active
            and self.is_controller
            and self.kumbung_id
            and self.tenant_id
            and "kumbung" not in errors
        ):
            others = IoTDevice.objects.filter(
                tenant_id=self.tenant_id,
                kumbung_id=self.kumbung_id,
                is_active=True,
                is_controller=True,
            )
            if self.pk:
                others = others.exclude(pk=self.pk)
            if others.exists():
                errors["is_controller"] = ACTIVE_CONTROLLER_MESSAGE
        if errors:
            raise ValidationError(errors)

    class Meta:
        verbose_name = "Perangkat IoT"
        verbose_name_plural = "Perangkat IoT"
        ordering = ["name", "id"]
        constraints = [
            # Backstop tingkat database untuk invariant satu controller aktif
            # per Kumbung, termasuk saat dua request create bersamaan (race).
            models.UniqueConstraint(
                fields=["kumbung"],
                condition=Q(is_active=True, is_controller=True),
                name="uniq_iot_active_controller",
            ),
        ]

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.code = (self.code or "").strip()
        super().save(*args, **kwargs)


class IoTReading(models.Model):
    """Pembacaan suhu/kelembapan dari perangkat sensor, idempoten per log perangkat."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="iot_readings",
        verbose_name="tenant",
    )
    device = models.ForeignKey(
        IoTDevice,
        on_delete=models.PROTECT,
        related_name="readings",
        verbose_name="perangkat",
    )
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="iot_readings",
        verbose_name="Kumbung",
    )
    device_log_id = models.CharField("ID log perangkat", max_length=100)
    occurred_at = models.DateTimeField("waktu kejadian")
    temperature_c = models.DecimalField(
        "suhu (°C)", max_digits=5, decimal_places=2, null=True, blank=True
    )
    humidity_pct = models.DecimalField(
        "kelembapan (%)", max_digits=5, decimal_places=2, null=True, blank=True
    )
    received_at = models.DateTimeField("diterima", auto_now_add=True)

    class Meta:
        verbose_name = "Pembacaan IoT"
        verbose_name_plural = "Pembacaan IoT"
        ordering = ["-occurred_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "device", "device_log_id"],
                name="uniq_iot_reading_device_log",
            ),
            models.CheckConstraint(
                condition=Q(temperature_c__isnull=False)
                | Q(humidity_pct__isnull=False),
                name="iot_reading_has_metric",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "occurred_at"], name="iot_read_tenant_time"
            ),
            models.Index(
                fields=["tenant", "kumbung", "occurred_at"],
                name="iot_read_kumbung_time",
            ),
        ]

    def __str__(self):
        return f"{self.device} · {self.occurred_at:%Y-%m-%d %H:%M}"

    def clean(self):
        errors = {}
        if self.device_id and self.tenant_id:
            if self.device.tenant_id != self.tenant_id:
                errors["device"] = "Perangkat harus berasal dari tenant yang sama."
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."
        if (
            self.device_id
            and self.kumbung_id
            and "kumbung" not in errors
            and self.device.kumbung_id != self.kumbung_id
        ):
            errors["kumbung"] = (
                "Kumbung pembacaan harus sama dengan Kumbung perangkat."
            )
        if self.temperature_c is None and self.humidity_pct is None:
            errors["temperature_c"] = (
                "Pembacaan wajib memiliki minimal satu metrik suhu atau kelembapan."
            )
        if self.occurred_at is not None and timezone.is_naive(self.occurred_at):
            errors["occurred_at"] = "Waktu kejadian wajib menyertakan zona waktu."
        if errors:
            raise ValidationError(errors)


class IoTThreshold(models.Model):
    """Ambang suhu dan kelembapan per Kumbung untuk evaluasi alert."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="iot_thresholds",
        verbose_name="tenant",
    )
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="iot_thresholds",
        verbose_name="Kumbung",
    )
    temp_min = models.DecimalField(
        "suhu minimum (°C)", max_digits=5, decimal_places=2, null=True, blank=True
    )
    temp_max = models.DecimalField(
        "suhu maksimum (°C)", max_digits=5, decimal_places=2, null=True, blank=True
    )
    humidity_min = models.DecimalField(
        "kelembapan minimum (%)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    humidity_max = models.DecimalField(
        "kelembapan maksimum (%)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    enabled = models.BooleanField("aktif", default=True)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Ambang IoT"
        verbose_name_plural = "Ambang IoT"
        ordering = ["kumbung__name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "kumbung"],
                name="uniq_iot_threshold_kumbung",
            ),
        ]

    def __str__(self):
        return f"Ambang {self.kumbung}"

    def clean(self):
        errors = {}
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."
        if (
            self.temp_min is not None
            and self.temp_max is not None
            and self.temp_min >= self.temp_max
        ):
            errors["temp_max"] = (
                "Suhu minimum harus lebih kecil dari suhu maksimum."
            )
        if (
            self.humidity_min is not None
            and self.humidity_max is not None
            and self.humidity_min >= self.humidity_max
        ):
            errors["humidity_max"] = (
                "Kelembapan minimum harus lebih kecil dari kelembapan maksimum."
            )
        if errors:
            raise ValidationError(errors)


class IoTAlertQuerySet(models.QuerySet):
    """Query alert IoT dengan helper dedup alert terbuka."""

    def open(self):
        return self.filter(acknowledged_at__isnull=True)

    def has_open(self, kumbung, kind) -> bool:
        return self.filter(
            tenant_id=kumbung.tenant_id,
            kumbung=kumbung,
            kind=kind,
            acknowledged_at__isnull=True,
        ).exists()


class IoTAlertManager(models.Manager.from_queryset(IoTAlertQuerySet)):
    """Manager alert IoT dengan helper dedup."""

    def has_open(self, kumbung, kind) -> bool:
        return self.get_queryset().has_open(kumbung, kind)


class IoTAlert(models.Model):
    """Alert in-app IoT dengan dedup dan auto-resolve."""

    class Kind(models.TextChoices):
        TEMP_LOW = "temp_low", "Suhu Rendah"
        TEMP_HIGH = "temp_high", "Suhu Tinggi"
        HUMIDITY_LOW = "humidity_low", "Kelembapan Rendah"
        HUMIDITY_HIGH = "humidity_high", "Kelembapan Tinggi"
        DEVICE_OFFLINE = "device_offline", "Perangkat Offline"
        COMMAND_FAILED = "command_failed", "Perintah Gagal"
        CONTROLLER_MISSING = "controller_missing", "Pengendali Tidak Ada"
        SENSOR_INVALID = "sensor_invalid", "Sensor Tidak Valid"
        SCHEDULE_MISSED = "schedule_missed", "Jadwal Terlewat"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="iot_alerts",
        verbose_name="tenant",
    )
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="iot_alerts",
        verbose_name="Kumbung",
    )
    device = models.ForeignKey(
        IoTDevice,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="alerts",
        verbose_name="perangkat",
    )
    kind = models.CharField("jenis", max_length=32, choices=Kind.choices)
    message = models.CharField("pesan", max_length=200)
    value = models.DecimalField(
        "nilai", max_digits=5, decimal_places=2, null=True, blank=True
    )
    threshold = models.DecimalField(
        "ambang", max_digits=5, decimal_places=2, null=True, blank=True
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    acknowledged_at = models.DateTimeField("diakui pada", null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="iot_alerts_acknowledged",
        verbose_name="diakui oleh",
    )
    resolved_note = models.CharField(
        "catatan penyelesaian", max_length=200, blank=True
    )

    objects = IoTAlertManager()

    class Meta:
        verbose_name = "Alert IoT"
        verbose_name_plural = "Alert IoT"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["tenant", "kumbung", "kind", "acknowledged_at"],
                name="iot_alert_open_dedup",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.kumbung}"

    def clean(self):
        errors = {}
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."
        if self.device_id and self.tenant_id:
            if self.device.tenant_id != self.tenant_id:
                errors["device"] = "Perangkat harus berasal dari tenant yang sama."
            elif (
                self.kumbung_id
                and self.device.kumbung_id != self.kumbung_id
            ):
                errors["device"] = "Perangkat harus berada di Kumbung yang sama."
        if not (self.message or "").strip():
            errors["message"] = "Pesan alert wajib diisi."
        if errors:
            raise ValidationError(errors)


class WateringSchedule(models.Model):
    """Jadwal penyiraman per Kumbung yang disinkronkan ke perangkat controller."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="watering_schedules",
        verbose_name="tenant",
    )
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="watering_schedules",
        verbose_name="Kumbung",
    )
    name = models.CharField("nama jadwal", max_length=80)
    start_time = models.TimeField("waktu mulai")
    duration_seconds = models.PositiveIntegerField(
        "durasi (detik)",
        validators=[
            MinValueValidator(MIN_DURATION_SECONDS),
            MaxValueValidator(MAX_DURATION_SECONDS),
        ],
    )
    daily = models.BooleanField("harian", default=True)
    weekdays = models.CharField("hari", max_length=32, blank=True)
    enabled = models.BooleanField("aktif", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="iot_schedules_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Jadwal Penyiraman"
        verbose_name_plural = "Jadwal Penyiraman"
        ordering = ["kumbung__name", "start_time", "id"]

    def __str__(self):
        return f"{self.name} · {self.kumbung} · {self.start_time:%H:%M}"

    @staticmethod
    def _time_seconds(value: time) -> int:
        return value.hour * 3600 + value.minute * 60 + value.second

    @classmethod
    def _windows(cls, start_time: time, duration_seconds: int):
        start = cls._time_seconds(start_time)
        end = start + duration_seconds
        if end <= SECONDS_PER_DAY:
            return [(start, end)]
        return [(start, SECONDS_PER_DAY), (0, end - SECONDS_PER_DAY)]

    @staticmethod
    def _windows_overlap(first, second) -> bool:
        return any(
            first_start < second_end and second_start < first_end
            for first_start, first_end in first
            for second_start, second_end in second
        )

    def clean(self):
        errors = {}
        if not (self.name or "").strip():
            errors["name"] = "Nama jadwal wajib diisi."
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."

        raw_days = (self.weekdays or "").strip()
        if self.daily:
            if raw_days:
                errors["weekdays"] = (
                    "Jadwal harian tidak boleh mengisi hari khusus."
                )
        elif not raw_days:
            errors["weekdays"] = (
                "Jadwal mingguan wajib memilih minimal satu hari."
            )
        else:
            tokens = [part.strip() for part in raw_days.split(",")]
            if not all(
                token.isdigit() and 0 <= int(token) <= 6 for token in tokens
            ):
                errors["weekdays"] = (
                    "Hari jadwal harus berupa angka 0 sampai 6 dipisahkan koma."
                )
            elif len(set(tokens)) != len(tokens):
                errors["weekdays"] = "Hari jadwal tidak boleh duplikat."

        if (
            self.enabled
            and self.kumbung_id
            and self.tenant_id
            and "kumbung" not in errors
            and self.start_time is not None
            and self.duration_seconds
        ):
            own_windows = self._windows(self.start_time, self.duration_seconds)
            others = WateringSchedule.objects.filter(
                tenant_id=self.tenant_id,
                kumbung_id=self.kumbung_id,
                enabled=True,
            )
            if self.pk:
                others = others.exclude(pk=self.pk)
            for other in others:
                other_windows = self._windows(
                    other.start_time, other.duration_seconds
                )
                if self._windows_overlap(own_windows, other_windows):
                    errors["start_time"] = (
                        "Jadwal penyiraman tidak boleh tumpang tindih dengan "
                        "jadwal aktif lain di Kumbung yang sama."
                    )
                    break
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.weekdays = (self.weekdays or "").strip()
        super().save(*args, **kwargs)


class IrrigationCommand(models.Model):
    """Perintah override manual irigasi dari cloud untuk perangkat controller."""

    class Kind(models.TextChoices):
        OPEN = "open", "Buka"
        CLOSE = "close", "Tutup"
        STOP = "stop", "Hentikan"

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        DISPATCHED = "dispatched", "Dikirim"
        COMPLETED = "completed", "Selesai"
        FAILED = "failed", "Gagal"
        CANCELLED = "cancelled", "Dibatalkan"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="irrigation_commands",
        verbose_name="tenant",
    )
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="irrigation_commands",
        verbose_name="Kumbung",
    )
    kind = models.CharField("jenis", max_length=16, choices=Kind.choices)
    duration_seconds = models.PositiveIntegerField(
        "durasi (detik)",
        null=True,
        blank=True,
        validators=[
            MinValueValidator(MIN_DURATION_SECONDS),
            MaxValueValidator(MAX_DURATION_SECONDS),
        ],
    )
    status = models.CharField(
        "status", max_length=16, choices=Status.choices, default=Status.PENDING
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="iot_commands_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    dispatched_at = models.DateTimeField("dikirim pada", null=True, blank=True)
    completed_at = models.DateTimeField("selesai pada", null=True, blank=True)
    result_note = models.CharField("catatan hasil", max_length=200, blank=True)

    class Meta:
        verbose_name = "Perintah Irigasi"
        verbose_name_plural = "Perintah Irigasi"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.kumbung} · {self.get_status_display()}"

    def clean(self):
        errors = {}
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."
        if self.kind == self.Kind.OPEN and self.duration_seconds is None:
            errors["duration_seconds"] = (
                "Durasi wajib diisi untuk perintah buka."
            )
        if errors:
            raise ValidationError(errors)


class IrrigationExecution(models.Model):
    """Laporan eksekusi jadwal penyiraman lokal dari perangkat."""

    class Status(models.TextChoices):
        COMPLETED = "completed", "Berhasil"
        FAILED = "failed", "Gagal"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="irrigation_executions",
        verbose_name="tenant",
    )
    schedule = models.ForeignKey(
        WateringSchedule,
        on_delete=models.PROTECT,
        related_name="executions",
        verbose_name="jadwal",
    )
    device = models.ForeignKey(
        IoTDevice,
        on_delete=models.PROTECT,
        related_name="irrigation_executions",
        verbose_name="perangkat",
    )
    kumbung = models.ForeignKey(
        "production.Kumbung",
        on_delete=models.PROTECT,
        related_name="irrigation_executions",
        verbose_name="Kumbung",
    )
    device_log_id = models.CharField("ID log perangkat", max_length=100)
    started_at = models.DateTimeField("waktu mulai")
    ended_at = models.DateTimeField("waktu selesai")
    status = models.CharField("status", max_length=16, choices=Status.choices)
    note = models.CharField("catatan", max_length=200, blank=True)
    received_at = models.DateTimeField("diterima", auto_now_add=True)

    class Meta:
        verbose_name = "Eksekusi Irigasi"
        verbose_name_plural = "Eksekusi Irigasi"
        ordering = ["-started_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "device", "device_log_id"],
                name="uniq_iot_execution_device_log",
            ),
        ]

    def __str__(self):
        return f"{self.schedule} · {self.get_status_display()} · {self.started_at:%Y-%m-%d %H:%M}"

    def clean(self):
        errors = {}
        if self.schedule_id and self.tenant_id:
            if self.schedule.tenant_id != self.tenant_id:
                errors["schedule"] = "Jadwal harus berasal dari tenant yang sama."
        if self.device_id and self.tenant_id:
            if self.device.tenant_id != self.tenant_id:
                errors["device"] = "Perangkat harus berasal dari tenant yang sama."
        if self.kumbung_id and self.tenant_id:
            if self.kumbung.tenant_id != self.tenant_id:
                errors["kumbung"] = "Kumbung harus berasal dari tenant yang sama."
        if (
            self.schedule_id
            and self.kumbung_id
            and "schedule" not in errors
            and "kumbung" not in errors
            and self.schedule.kumbung_id != self.kumbung_id
        ):
            errors["schedule"] = "Jadwal harus berada di Kumbung yang sama."
        if (
            self.device_id
            and self.kumbung_id
            and "device" not in errors
            and "kumbung" not in errors
            and self.device.kumbung_id != self.kumbung_id
        ):
            errors["device"] = "Perangkat harus berada di Kumbung yang sama."
        if self.started_at is not None and timezone.is_naive(self.started_at):
            errors["started_at"] = "Waktu mulai wajib menyertakan zona waktu."
        if self.ended_at is not None and timezone.is_naive(self.ended_at):
            errors["ended_at"] = "Waktu selesai wajib menyertakan zona waktu."
        if errors:
            raise ValidationError(errors)
