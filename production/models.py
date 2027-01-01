"""Model produksi baglog: jenis jamur, Mixing, Logging, Sterilisasi, dan Inokulasi."""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from inventory.models import Material


class Variety(models.Model):
    """Jenis jamur yang dibudidayakan tenant, mis. Tiram Putih atau Jamur Kuping."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="production_varieties",
    )
    name = models.CharField("nama jenis jamur", max_length=120)
    code = models.CharField("kode", max_length=40)
    incubation_days = models.PositiveSmallIntegerField(
        "masa inkubasi (hari)", null=True, blank=True
    )
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Jenis Jamur"
        verbose_name_plural = "Jenis Jamur"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "name"], name="uniq_prod_variety_name"
            ),
            models.UniqueConstraint(
                fields=["tenant", "code"], name="uniq_prod_variety_code"
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "is_active"], name="prod_variety_tenant_active")
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.code = (self.code or "").strip().lower()
        if not self.name or not self.code:
            raise ValueError("Nama dan kode jenis jamur wajib diisi.")
        super().save(*args, **kwargs)


class MixingRecipe(models.Model):
    """Resep standar campuran bahan baku Mixing untuk tenant."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="mixing_recipes"
    )
    name = models.CharField("nama resep", max_length=120)
    is_active = models.BooleanField("aktif", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mixing_recipes_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Resep Mixing"
        verbose_name_plural = "Resep Mixing"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "name"], name="uniq_prod_mixing_recipe_name"
            )
        ]
        indexes = [
            models.Index(
                fields=["tenant", "is_active"], name="prod_recipe_tenant_active"
            )
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValueError("Nama resep wajib diisi.")
        super().save(*args, **kwargs)


class MixingRecipeVersion(models.Model):
    """Versi takaran resep Mixing beserta bahan acuan penghitung baglog."""

    recipe = models.ForeignKey(
        MixingRecipe, on_delete=models.CASCADE, related_name="versions"
    )
    version = models.PositiveIntegerField("versi")
    standard_baglog_count = models.PositiveIntegerField(
        "jumlah baglog standar", validators=[MinValueValidator(1)]
    )
    reference_material = models.ForeignKey(
        "inventory.Material",
        on_delete=models.PROTECT,
        related_name="mixing_recipe_reference_versions",
        verbose_name="bahan acuan",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mixing_recipe_versions_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Versi Resep Mixing"
        verbose_name_plural = "Versi Resep Mixing"
        ordering = ["-version", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "version"], name="uniq_prod_mixing_recipe_version"
            ),
            models.CheckConstraint(
                condition=models.Q(standard_baglog_count__gt=0),
                name="prod_mixing_recipe_yield_positive",
            ),
        ]

    def __str__(self):
        return f"{self.recipe} v{self.version}"

    def save(self, *args, **kwargs):
        if self.recipe_id and self.reference_material_id:
            if self.reference_material.tenant_id != self.recipe.tenant_id:
                raise ValueError("Bahan acuan resep harus berasal dari tenant yang sama.")
            if not self.reference_material.is_active:
                raise ValueError("Bahan acuan resep harus aktif.")
        super().save(*args, **kwargs)


class MixingRecipeLine(models.Model):
    """Satu baris takaran bahan pada versi resep Mixing."""

    version = models.ForeignKey(
        MixingRecipeVersion, on_delete=models.CASCADE, related_name="lines"
    )
    material = models.ForeignKey(
        "inventory.Material",
        on_delete=models.PROTECT,
        related_name="mixing_recipe_lines",
    )
    quantity = models.DecimalField(
        "jumlah", max_digits=15, decimal_places=4, validators=[MinValueValidator(0)]
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["version", "material"], name="uniq_prod_mixing_recipe_line_material"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="prod_mixing_recipe_line_qty_positive",
            ),
        ]

    def __str__(self):
        return f"{self.version} · {self.material}"

    def save(self, *args, **kwargs):
        if self.version_id and self.material_id:
            if self.material.tenant_id != self.version.recipe.tenant_id:
                raise ValueError("Bahan resep harus berasal dari tenant yang sama.")
            if not self.material.is_active:
                raise ValueError("Bahan resep harus aktif.")
        super().save(*args, **kwargs)


class StageMaterialRecipe(models.Model):
    """Resep standar pemakaian bahan per tahapan produksi baglog."""

    class Stage(models.TextChoices):
        LOGGING = "logging", "Logging"
        INOCULATION = "inoculation", "Inokulasi"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="stage_material_recipes"
    )
    stage = models.CharField("tahapan", max_length=20, choices=Stage.choices)
    name = models.CharField("nama resep", max_length=120)
    is_active = models.BooleanField("aktif", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stage_material_recipes_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Resep Bahan Tahapan"
        verbose_name_plural = "Resep Bahan Tahapan"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "stage", "name"], name="uniq_prod_stage_recipe_name"
            ),
            models.CheckConstraint(
                condition=models.Q(stage__in=["logging", "inoculation"]),
                name="prod_stage_recipe_stage_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "stage", "is_active"], name="prod_stage_recipe_lookup"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.get_stage_display()})"

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValueError("Nama resep wajib diisi.")
        super().save(*args, **kwargs)


class StageMaterialRecipeVersion(models.Model):
    """Versi takaran resep tahapan beserta jumlah baglog acuan penskalaan."""

    recipe = models.ForeignKey(
        StageMaterialRecipe, on_delete=models.CASCADE, related_name="versions"
    )
    version = models.PositiveIntegerField("versi")
    standard_baglog_count = models.PositiveIntegerField(
        "jumlah baglog standar", validators=[MinValueValidator(1)]
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stage_recipe_versions_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Versi Resep Bahan Tahapan"
        verbose_name_plural = "Versi Resep Bahan Tahapan"
        ordering = ["-version", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "version"], name="uniq_prod_stage_recipe_version"
            ),
            models.CheckConstraint(
                condition=models.Q(standard_baglog_count__gt=0),
                name="prod_stage_recipe_yield_positive",
            ),
        ]

    def __str__(self):
        return f"{self.recipe} v{self.version}"


class StageMaterialRecipeLine(models.Model):
    """Satu baris takaran bahan pada versi resep tahapan."""

    version = models.ForeignKey(
        StageMaterialRecipeVersion, on_delete=models.CASCADE, related_name="lines"
    )
    material = models.ForeignKey(
        "inventory.Material",
        on_delete=models.PROTECT,
        related_name="stage_recipe_lines",
    )
    quantity = models.DecimalField(
        "jumlah", max_digits=15, decimal_places=4, validators=[MinValueValidator(0)]
    )

    class Meta:
        verbose_name = "Baris Resep Bahan Tahapan"
        verbose_name_plural = "Baris Resep Bahan Tahapan"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["version", "material"], name="uniq_prod_stage_recipe_line_material"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="prod_stage_recipe_line_qty_positive",
            ),
        ]

    def __str__(self):
        return f"{self.version} · {self.material}"

    def save(self, *args, **kwargs):
        if self.version_id and self.material_id:
            if self.material.tenant_id != self.version.recipe.tenant_id:
                raise ValueError("Bahan resep harus berasal dari tenant yang sama.")
            if not self.material.is_active:
                raise ValueError("Bahan resep harus aktif.")
        super().save(*args, **kwargs)


class MixingBatch(models.Model):
    """Batch Mixing yang mengonsumsi bahan baku dan menyimpan snapshot biaya."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="mixing_batches"
    )
    batch_number = models.CharField("nomor batch", max_length=32, blank=True, editable=False)
    process_date = models.DateField("tanggal proses", default=timezone.localdate)
    recipe_version = models.ForeignKey(
        MixingRecipeVersion,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="mixing_batches",
        verbose_name="resep",
    )
    estimated_baglog_count = models.PositiveIntegerField(
        "estimasi jumlah baglog", validators=[MinValueValidator(1)]
    )
    material_cost = models.DecimalField(
        "biaya bahan", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    total_cost = models.DecimalField(
        "total biaya", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    estimated_cost_per_baglog = models.DecimalField(
        "estimasi biaya per baglog",
        max_digits=19,
        decimal_places=4,
        default=Decimal("0"),
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mixing_batches_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Batch Mixing"
        verbose_name_plural = "Batch Mixing"
        ordering = ["-process_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "batch_number"], name="uniq_prod_mixing_batch_number"
            ),
            models.CheckConstraint(
                condition=models.Q(estimated_baglog_count__gt=0),
                name="prod_mixing_baglog_positive",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "process_date"], name="prod_mixing_tenant_date")
        ]

    def __str__(self):
        return self.batch_number or f"Batch Mixing #{self.pk}"

    @property
    def logging_record(self):
        """Compatibilidad de lectura: primer Logging asociado al Mixing."""
        return next(iter(self.logging_records.all()), None)


class MixingBatchMaterial(models.Model):
    batch = models.ForeignKey(
        MixingBatch, on_delete=models.CASCADE, related_name="materials"
    )
    material = models.ForeignKey(
        "inventory.Material", on_delete=models.PROTECT, related_name="mixing_batch_lines"
    )
    quantity = models.DecimalField("jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField("biaya per unit", max_digits=27, decimal_places=8)
    line_cost = models.DecimalField("biaya baris", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "material"], name="uniq_prod_mixing_batch_material"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="prod_mixing_line_qty_positive"
            ),
        ]

    def __str__(self):
        return f"{self.batch} · {self.material}"


class BaglogLogging(models.Model):
    """Pencatatan Logging satu batch Mixing menjadi sejumlah baglog."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="baglog_loggings"
    )
    log_number = models.CharField("nomor Logging", max_length=32, blank=True, editable=False)
    process_date = models.DateField("tanggal proses", default=timezone.localdate)
    mixing_batch = models.ForeignKey(
        MixingBatch, on_delete=models.PROTECT, related_name="logging_records"
    )
    recipe_version = models.ForeignKey(
        "StageMaterialRecipeVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stage_loggings",
    )
    baglog_count = models.PositiveIntegerField(
        "jumlah baglog", validators=[MinValueValidator(1)]
    )
    mixing_cost = models.DecimalField(
        "biaya Mixing", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    material_cost = models.DecimalField(
        "biaya bahan Logging", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    total_cost = models.DecimalField(
        "total biaya", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    cost_per_baglog = models.DecimalField(
        "biaya per baglog", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="baglog_loggings_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Logging"
        verbose_name_plural = "Logging"
        ordering = ["-process_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "log_number"], name="uniq_prod_logging_number"
            ),
            models.CheckConstraint(
                condition=models.Q(baglog_count__gt=0), name="prod_logging_baglog_positive"
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "process_date"], name="prod_logging_tenant_date")
        ]

    def __str__(self):
        return self.log_number or f"Logging #{self.pk}"


class BaglogLoggingMaterial(models.Model):
    logging = models.ForeignKey(
        BaglogLogging, on_delete=models.CASCADE, related_name="materials"
    )
    material = models.ForeignKey(
        "inventory.Material", on_delete=models.PROTECT, related_name="logging_lines"
    )
    quantity = models.DecimalField("jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField("biaya per unit", max_digits=27, decimal_places=8)
    line_cost = models.DecimalField("biaya baris", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["logging", "material"], name="uniq_prod_logging_material"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="prod_logging_line_qty_positive"
            ),
        ]

    def __str__(self):
        return f"{self.logging} · {self.material}"


class SterilizationRun(models.Model):
    """Run Sterilisasi dari sejumlah lot Logging dengan snapshot reject dan biaya."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="sterilization_runs"
    )
    run_number = models.CharField("nomor Sterilisasi", max_length=32, blank=True, editable=False)
    process_date = models.DateField("tanggal proses", default=timezone.localdate)
    loaded_count = models.PositiveIntegerField("jumlah dimuat", validators=[MinValueValidator(1)])
    reject_count = models.PositiveIntegerField("jumlah reject", default=0)
    good_count = models.PositiveIntegerField("jumlah baglog baik")
    input_cost = models.DecimalField(
        "biaya input Logging", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    material_cost = models.DecimalField(
        "biaya bahan Sterilisasi", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    total_cost = models.DecimalField(
        "total biaya", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    reject_memo = models.DecimalField(
        "memo reject", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    cost_per_baglog = models.DecimalField(
        "biaya per baglog baik", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sterilization_runs_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Run Sterilisasi"
        verbose_name_plural = "Run Sterilisasi"
        ordering = ["-process_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "run_number"], name="uniq_prod_sterilization_number"
            ),
            models.CheckConstraint(
                condition=models.Q(loaded_count__gt=0), name="prod_steril_loaded_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(reject_count__lte=models.F("loaded_count")),
                name="prod_steril_reject_lte_loaded",
            ),
            models.CheckConstraint(
                condition=models.Q(good_count=models.F("loaded_count") - models.F("reject_count")),
                name="prod_steril_good_matches",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "process_date"], name="prod_steril_tenant_date")
        ]

    def __str__(self):
        return self.run_number or f"Sterilisasi #{self.pk}"


class SterilizationRunMaterial(models.Model):
    run = models.ForeignKey(
        SterilizationRun, on_delete=models.CASCADE, related_name="materials"
    )
    material = models.ForeignKey(
        "inventory.Material", on_delete=models.PROTECT, related_name="sterilization_lines"
    )
    quantity = models.DecimalField("jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField("biaya per unit", max_digits=27, decimal_places=8)
    line_cost = models.DecimalField("biaya baris", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "material"], name="uniq_prod_steril_material"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="prod_steril_line_qty_positive"
            ),
        ]

    def __str__(self):
        return f"{self.run} · {self.material}"


class SterilizationInput(models.Model):
    """Snapshot lot Logging yang dimuat ke run Sterilisasi."""

    run = models.ForeignKey(SterilizationRun, on_delete=models.CASCADE, related_name="inputs")
    logging = models.ForeignKey(
        BaglogLogging, on_delete=models.PROTECT, related_name="sterilization_inputs"
    )
    loaded_count = models.PositiveIntegerField("jumlah dimuat")
    reject_count = models.PositiveIntegerField("reject", default=0)
    good_count = models.PositiveIntegerField("baglog baik")
    source_cost_per_baglog = models.DecimalField(
        "biaya per baglog Logging", max_digits=19, decimal_places=4
    )
    input_cost = models.DecimalField("biaya input", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "logging"], name="uniq_prod_steril_input_logging"
            ),
            models.CheckConstraint(
                condition=models.Q(loaded_count__gt=0),
                name="prod_steril_input_loaded_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(reject_count__lte=models.F("loaded_count")),
                name="prod_steril_input_reject_lte_loaded",
            ),
            models.CheckConstraint(
                condition=models.Q(good_count=models.F("loaded_count") - models.F("reject_count")),
                name="prod_steril_input_good_matches",
            ),
        ]

    def __str__(self):
        return f"{self.run} ← {self.logging} ({self.loaded_count})"


class InoculationRun(models.Model):
    """Run Inokulasi yang mengonsumsi lot Sterilisasi dan bahan bibit/penunjang."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="inoculation_runs"
    )
    run_number = models.CharField("nomor Inokulasi", max_length=32, blank=True, editable=False)
    process_date = models.DateField("tanggal proses", default=timezone.localdate)
    baglog_count = models.PositiveIntegerField("jumlah diproses", validators=[MinValueValidator(1)])
    reject_count = models.PositiveIntegerField("jumlah reject", default=0)
    good_count = models.PositiveIntegerField("baglog baik")
    source_cost = models.DecimalField(
        "biaya lot sumber", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    seed_cost = models.DecimalField(
        "biaya bibit", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    material_cost = models.DecimalField(
        "biaya bahan penunjang", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    total_cost = models.DecimalField(
        "total biaya", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    reject_memo = models.DecimalField(
        "memo reject", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="inoculation_runs_created",
    )
    recipe_version = models.ForeignKey(
        "StageMaterialRecipeVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stage_runs",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Run Inokulasi"
        verbose_name_plural = "Run Inokulasi"
        ordering = ["-process_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "run_number"], name="uniq_prod_inoculation_number"
            ),
            models.CheckConstraint(
                condition=models.Q(baglog_count__gt=0), name="prod_inoc_baglog_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(reject_count__lt=models.F("baglog_count")),
                name="prod_inoc_reject_lt_baglog",
            ),
            models.CheckConstraint(
                condition=models.Q(good_count=models.F("baglog_count") - models.F("reject_count")),
                name="prod_inoc_good_matches",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "process_date"], name="prod_inoc_tenant_date")
        ]

    def __str__(self):
        return self.run_number or f"Inokulasi #{self.pk}"


class InoculationRunSource(models.Model):
    """Snapshot lot Sterilisasi yang dipakai pada run Inokulasi."""

    run = models.ForeignKey(InoculationRun, on_delete=models.CASCADE, related_name="sources")
    sterilization_run = models.ForeignKey(
        SterilizationRun, on_delete=models.PROTECT, related_name="inoculation_sources"
    )
    baglog_count = models.PositiveIntegerField("jumlah baglog")
    cost_per_baglog = models.DecimalField("biaya per baglog", max_digits=19, decimal_places=4)
    source_cost = models.DecimalField("biaya sumber", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "sterilization_run"], name="uniq_prod_inoc_source"
            ),
            models.CheckConstraint(
                condition=models.Q(baglog_count__gt=0),
                name="prod_inoc_source_baglog_positive",
            ),
        ]

    def __str__(self):
        return f"{self.run} ← {self.sterilization_run} ({self.baglog_count})"


class InoculationRunMaterial(models.Model):
    run = models.ForeignKey(
        InoculationRun, on_delete=models.CASCADE, related_name="materials"
    )
    material = models.ForeignKey(
        "inventory.Material", on_delete=models.PROTECT, related_name="inoculation_lines"
    )
    quantity = models.DecimalField("jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField("biaya per unit", max_digits=27, decimal_places=8)
    line_cost = models.DecimalField("biaya baris", max_digits=19, decimal_places=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "material"], name="uniq_prod_inoc_material"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="prod_inoc_line_qty_positive"
            ),
        ]

    def __str__(self):
        return f"{self.run} · {self.material}"


class InoculationAllocation(models.Model):
    """Alokasi hasil Inokulasi per jenis jamur beserta nomor lot dan HPP."""

    run = models.ForeignKey(
        InoculationRun, on_delete=models.CASCADE, related_name="allocations"
    )
    variety = models.ForeignKey(
        Variety, on_delete=models.PROTECT, related_name="inoculation_allocations"
    )
    lot_number = models.CharField("nomor lot", max_length=48, blank=True, editable=False)
    baglog_count = models.PositiveIntegerField("jumlah diproses")
    reject_count = models.PositiveIntegerField("jumlah reject", default=0)
    good_count = models.PositiveIntegerField("baglog baik")
    seed_material = models.ForeignKey(
        "inventory.Material",
        on_delete=models.PROTECT,
        related_name="inoculation_seed_allocations",
    )
    seed_quantity = models.DecimalField("jumlah bibit", max_digits=15, decimal_places=4)
    seed_unit_cost = models.DecimalField("biaya per unit bibit", max_digits=27, decimal_places=8)
    seed_cost = models.DecimalField("biaya bibit", max_digits=19, decimal_places=4)
    source_cost = models.DecimalField("biaya lot sumber", max_digits=19, decimal_places=4)
    material_cost = models.DecimalField("biaya bahan penunjang", max_digits=19, decimal_places=4)
    total_cost = models.DecimalField("total biaya", max_digits=19, decimal_places=4)
    reject_memo = models.DecimalField("memo reject", max_digits=19, decimal_places=4)
    cost_per_baglog = models.DecimalField(
        "HPP per baglog baik", max_digits=19, decimal_places=4
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "variety"], name="uniq_prod_inoc_allocation_variety"
            ),
            models.UniqueConstraint(
                fields=["lot_number"], name="uniq_prod_inoc_allocation_lot"
            ),
            models.CheckConstraint(
                condition=models.Q(baglog_count__gt=0),
                name="prod_inoc_alloc_baglog_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(reject_count__lt=models.F("baglog_count")),
                name="prod_inoc_alloc_reject_lt_baglog",
            ),
            models.CheckConstraint(
                condition=models.Q(good_count=models.F("baglog_count") - models.F("reject_count")),
                name="prod_inoc_alloc_good_matches",
            ),
            models.CheckConstraint(
                condition=models.Q(seed_quantity__gt=0),
                name="prod_inoc_alloc_seed_qty_positive",
            ),
        ]

    def __str__(self):
        return self.lot_number or f"Alokasi Inokulasi #{self.pk}"


class ProductionOverheadPeriod(models.Model):
    """Wadah biaya overhead bulanan tenant untuk pool baglog.

    Periode dibuat otomatis saat item pertama disimpan. Status ``final``
    dikunci saat tutup bulan dan tidak dapat dibuka kembali atau dihapus.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draf"
        FINAL = "final", "Final"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="production_overhead_periods",
    )
    period = models.DateField(help_text="Selalu tanggal 1 bulan terkait.")
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    baglog_count = models.PositiveIntegerField(default=0)
    total_cost = models.DecimalField(max_digits=19, decimal_places=4, default=0)
    rate_per_baglog = models.DecimalField(max_digits=27, decimal_places=8, default=0)
    provisional_rate_per_baglog = models.DecimalField(
        max_digits=27, decimal_places=8, default=0
    )
    provisional_total = models.DecimalField(
        max_digits=19, decimal_places=4, default=0
    )
    true_up_total = models.DecimalField(max_digits=19, decimal_places=4, default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="production_overhead_periods_created",
    )
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="production_overhead_periods_finalized",
    )
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-period"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "period"],
                name="uniq_tenant_overhead_period",
            )
        ]
        indexes = [
            models.Index(
                fields=["tenant", "status", "period"],
                name="prod_oh_period_tenant_status",
            )
        ]

    def __str__(self):
        return f"Overhead {self.period:%m/%Y} — {self.get_status_display()}"

    def save(self, *args, **kwargs):
        if self.period and self.period.day != 1:
            self.period = self.period.replace(day=1)
        if self.pk:
            previous = (
                ProductionOverheadPeriod.objects.filter(pk=self.pk)
                .values_list("status", flat=True)
                .first()
            )
            if previous == self.Status.FINAL and self.status != self.Status.FINAL:
                raise ValueError(
                    "Periode overhead yang sudah final tidak dapat dibuka kembali."
                )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        status = self.status
        if self.pk:
            status = (
                ProductionOverheadPeriod.objects.filter(pk=self.pk)
                .values_list("status", flat=True)
                .first()
                or status
            )
        if status == self.Status.FINAL:
            raise ValueError("Periode overhead yang sudah final tidak dapat dihapus.")
        return super().delete(*args, **kwargs)


class ProductionOverheadItem(models.Model):
    """Satu baris biaya overhead produksi pada bulan tertentu."""

    class Category(models.TextChoices):
        RENT = "rent", "Sewa"
        UTILITIES = "utilities", "Listrik, air & internet"
        DEPRECIATION = "depreciation", "Penyusutan"
        LABOR = "labor", "Tenaga kerja produksi"
        ADMIN = "admin", "Administrasi"
        OTHER = "other", "Lain-lain"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="production_overhead_items",
    )
    period = models.ForeignKey(
        ProductionOverheadPeriod, on_delete=models.CASCADE, related_name="items"
    )
    category = models.CharField(max_length=20, choices=Category.choices)
    description = models.CharField(max_length=180)
    amount = models.DecimalField(
        max_digits=19,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="production_overhead_items_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "id"]
        indexes = [
            models.Index(
                fields=["tenant", "period"], name="prod_oh_item_tenant_period"
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="overhead_item_amount_positive",
            )
        ]

    def __str__(self):
        return f"{self.get_category_display()} — {self.amount}"

    def save(self, *args, **kwargs):
        if self.period.tenant_id != self.tenant_id:
            raise ValueError("Periode overhead harus berasal dari tenant yang sama.")
        if self.period.status == ProductionOverheadPeriod.Status.FINAL:
            raise ValueError("Overhead pada periode final tidak dapat diubah.")
        if self.pk:
            previous = ProductionOverheadItem.objects.select_related("period").get(
                pk=self.pk
            )
            if previous.period.status == ProductionOverheadPeriod.Status.FINAL:
                raise ValueError("Overhead pada periode final tidak dapat diubah.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.period.status == ProductionOverheadPeriod.Status.FINAL:
            raise ValueError("Overhead pada periode final tidak dapat dihapus.")
        return super().delete(*args, **kwargs)


class ProductionOverheadAllocation(models.Model):
    """Snapshot alokasi pool overhead ke satu catatan Logging."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="production_overhead_allocations",
    )
    period = models.ForeignKey(
        ProductionOverheadPeriod, on_delete=models.PROTECT, related_name="allocations"
    )
    logging = models.OneToOneField(
        BaglogLogging,
        on_delete=models.PROTECT,
        related_name="overhead_allocation",
    )
    baglog_count = models.PositiveIntegerField()
    rate_per_baglog = models.DecimalField(max_digits=27, decimal_places=8)
    amount = models.DecimalField(max_digits=19, decimal_places=4)
    provisional_rate_per_baglog = models.DecimalField(
        max_digits=27, decimal_places=8, default=0
    )
    provisional_amount = models.DecimalField(
        max_digits=19, decimal_places=4, default=0
    )
    true_up_amount = models.DecimalField(max_digits=19, decimal_places=4, default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="production_overhead_allocations_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["logging__process_date", "logging_id"]
        indexes = [
            models.Index(
                fields=["tenant", "period"], name="prod_oh_alloc_tenant_period"
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(baglog_count__gt=0),
                name="overhead_allocation_baglogs_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(rate_per_baglog__gte=0),
                name="overhead_allocation_rate_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gte=0),
                name="overhead_allocation_amount_nonnegative",
            ),
        ]

    def __str__(self):
        return f"Alokasi {self.logging} — {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Alokasi overhead yang sudah disimpan tidak dapat diedit.")
        if (
            self.tenant_id != self.period.tenant_id
            or self.tenant_id != self.logging.tenant_id
        ):
            raise ValueError("Periode dan Logging harus berasal dari tenant yang sama.")
        if self.period.status != ProductionOverheadPeriod.Status.FINAL:
            raise ValueError("Alokasi hanya boleh dibuat untuk periode final.")
        if self.logging.process_date.replace(day=1) != self.period.period:
            raise ValueError("Logging harus berada pada bulan periode overhead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Alokasi overhead tidak dapat dihapus.")


class BibitProduct(models.Model):
    """Katalog bibit per varietas dan filial; stok tetap tersimpan di Material."""

    class Filial(models.TextChoices):
        F0 = "F0", "F0"
        F1 = "F1", "F1"
        F2 = "F2", "F2"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="bibit_products"
    )
    variety = models.ForeignKey(
        Variety, on_delete=models.PROTECT, related_name="bibit_products"
    )
    filial = models.CharField("filial", max_length=2, choices=Filial.choices)
    material = models.OneToOneField(
        "inventory.Material",
        on_delete=models.PROTECT,
        related_name="bibit_product",
        verbose_name="material bibit",
    )
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Produk Bibit"
        verbose_name_plural = "Produk Bibit"
        ordering = ["variety__name", "filial", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "variety", "filial"],
                name="uniq_prod_bibit_product_variety_filial",
            ),
            models.UniqueConstraint(
                fields=["tenant", "material"], name="uniq_prod_bibit_product_material"
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "is_active"], name="prod_bibit_prod_tenant_active"
            )
        ]

    def __str__(self):
        return f"Bibit {self.variety.name} {self.filial}"

    def clean(self):
        errors = {}
        if self.variety_id and self.tenant_id and self.variety.tenant_id != self.tenant_id:
            errors["variety"] = "Varietas harus berasal dari tenant yang sama."
        if self.material_id and self.tenant_id and self.material.tenant_id != self.tenant_id:
            errors["material"] = "Material harus berasal dari tenant yang sama."
        if errors:
            raise ValidationError(errors)


class BibitRecipe(models.Model):
    """Resep Persiapan Bahan Produksi Bibit untuk satu batch."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="bibit_recipes"
    )
    name = models.CharField("nama resep", max_length=120)
    is_active = models.BooleanField("aktif", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="bibit_recipes_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_prod_bibit_recipe_name")
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValueError("Nama resep bibit wajib diisi.")
        super().save(*args, **kwargs)


class BibitRecipeLine(models.Model):
    """Takaran bahan pada resep bibit, termasuk fase penggunaan."""

    recipe = models.ForeignKey(BibitRecipe, on_delete=models.CASCADE, related_name="lines")
    phase = models.CharField(
        "fase", max_length=20, choices=Material.ProductionPhase.choices
    )
    material = models.ForeignKey(
        "inventory.Material", on_delete=models.PROTECT, related_name="bibit_recipe_lines"
    )
    quantity = models.DecimalField(
        "jumlah",
        max_digits=15,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )

    class Meta:
        ordering = ["phase", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "material", "phase"],
                name="uniq_prod_bibit_recipe_material_phase",
            ),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="prod_bibit_recipe_line_qty_pos"),
        ]

    def clean(self):
        if self.recipe_id and self.material_id:
            if self.material.tenant_id != self.recipe.tenant_id:
                raise ValidationError({"material": "Bahan resep harus berasal dari tenant yang sama."})
            if not self.material.is_active:
                raise ValidationError({"material": "Bahan resep harus aktif."})


class BibitBatch(models.Model):
    """Satu batch Produksi Bibit yang menyelesaikan seluruh fase sekaligus."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RUNNING = "running", "Berjalan"
        COMPLETED = "completed", "Selesai"
        CANCELLED = "cancelled", "Dibatalkan"

    class TargetFilial(models.TextChoices):
        F1 = "F1", "F1"
        F2 = "F2", "F2"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="bibit_batches"
    )
    batch_number = models.CharField(
        "nomor batch", max_length=32, blank=True, editable=False
    )
    process_date = models.DateField("tanggal proses", default=timezone.localdate)
    variety = models.ForeignKey(
        Variety, on_delete=models.PROTECT, related_name="bibit_batches"
    )
    recipe = models.ForeignKey(
        BibitRecipe, null=True, blank=True, on_delete=models.PROTECT,
        related_name="batches", verbose_name="resep Persiapan Bahan",
    )
    target_filial = models.CharField(
        "target filial", max_length=2, choices=TargetFilial.choices
    )
    source_product = models.ForeignKey(
        BibitProduct,
        on_delete=models.PROTECT,
        related_name="source_batches",
        verbose_name="produk sumber",
    )
    output_product = models.ForeignKey(
        BibitProduct,
        on_delete=models.PROTECT,
        related_name="output_batches",
        verbose_name="produk hasil",
    )
    status = models.CharField(
        "status", max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    bottle_count = models.PositiveIntegerField(
        "jumlah botol", validators=[MinValueValidator(1)]
    )
    source_quantity = models.DecimalField(
        "jumlah bibit induk", max_digits=15, decimal_places=4
    )
    reject_sterilization = models.PositiveIntegerField(
        "reject Sterilisasi", default=0
    )
    reject_inoculation = models.PositiveIntegerField("reject Inokulasi", default=0)
    reject_incubation = models.PositiveIntegerField("reject Inkubasi", default=0)
    source_cost = models.DecimalField(
        "biaya bibit induk", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    material_cost = models.DecimalField(
        "biaya bahan", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    total_cost = models.DecimalField(
        "total biaya", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    cost_per_bottle = models.DecimalField(
        "HPP per botol baik", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    reject_memo = models.DecimalField(
        "memo reject", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    write_off_value = models.DecimalField(
        "nilai write-off", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    incubation_start = models.DateField("mulai inkubasi", null=True, blank=True)
    incubation_end = models.DateField("selesai inkubasi", null=True, blank=True)
    started_at = models.DateTimeField("mulai berjalan", null=True, blank=True)
    completed_at = models.DateTimeField("selesai", null=True, blank=True)
    cancelled_at = models.DateTimeField("dibatalkan", null=True, blank=True)
    cancel_reason = models.CharField("alasan pembatalan", max_length=240, blank=True)
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_batches_started",
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_batches_completed",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_batches_cancelled",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_batches_created",
    )
    output_movement = models.OneToOneField(
        "inventory.MaterialMovement",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_output_batch",
        verbose_name="mutasi hasil",
    )
    write_off_journal = models.ForeignKey(
        "finance.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_write_off_batches",
        verbose_name="jurnal write-off",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Batch Produksi Bibit"
        verbose_name_plural = "Batch Produksi Bibit"
        ordering = ["-process_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "batch_number"],
                name="uniq_prod_bibit_batch_number",
            ),
            models.CheckConstraint(
                condition=models.Q(bottle_count__gt=0),
                name="prod_bibit_batch_bottles_pos",
            ),
            models.CheckConstraint(
                condition=models.Q(source_quantity__gt=0),
                name="prod_bibit_batch_src_qty_pos",
            ),
            models.CheckConstraint(
                condition=models.Q(target_filial__in=["F1", "F2"]),
                name="prod_bibit_batch_target_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "process_date"], name="prod_bibit_batch_tenant_date"
            ),
            models.Index(
                fields=["tenant", "status"], name="prod_bibit_batch_tenant_status"
            ),
        ]

    def __str__(self):
        return self.batch_number or f"Batch Bibit #{self.pk}"

    @property
    def total_reject(self):
        return (
            (self.reject_sterilization or 0)
            + (self.reject_inoculation or 0)
            + (self.reject_incubation or 0)
        )

    @property
    def good_count(self):
        return max(self.bottle_count - self.total_reject, 0)


class BibitBatchMaterial(models.Model):
    """Rincian bahan yang dikonsumsi satu batch Produksi Bibit."""

    batch = models.ForeignKey(
        BibitBatch, on_delete=models.CASCADE, related_name="materials"
    )
    phase = models.CharField(
        "fase",
        max_length=20,
        choices=Material.ProductionPhase.choices,
        default=Material.ProductionPhase.MIXING,
    )
    material = models.ForeignKey(
        "inventory.Material",
        on_delete=models.PROTECT,
        related_name="bibit_batch_lines",
    )
    quantity = models.DecimalField("jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField(
        "biaya per unit", max_digits=27, decimal_places=8, default=Decimal("0")
    )
    line_cost = models.DecimalField(
        "biaya baris", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    movement = models.OneToOneField(
        "inventory.MaterialMovement",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bibit_batch_line",
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "material", "phase"],
                name="uniq_prod_bibit_batch_material_phase",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="prod_bibit_line_qty_pos",
            ),
        ]

    def __str__(self):
        return f"{self.batch} · {self.material}"


class BibitRejectEntry(models.Model):
    """Ledger reject Produksi Bibit yang tidak dapat dihapus atau dipakai ulang."""

    class Stage(models.TextChoices):
        STERILIZATION = "sterilization", "Sterilisasi"
        INOCULATION = "inoculation", "Inokulasi"
        INCUBATION = "incubation", "Inkubasi"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="bibit_reject_entries"
    )
    batch = models.ForeignKey(BibitBatch, on_delete=models.PROTECT, related_name="reject_entries")
    stage = models.CharField("tahap", max_length=16, choices=Stage.choices)
    quantity = models.PositiveIntegerField("jumlah reject")
    rejected_at = models.DateTimeField(default=timezone.now)
    reason = models.CharField("alasan", max_length=240, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["rejected_at", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="prod_bibit_reject_qty_positive"),
        ]

    def clean(self):
        if self.batch_id and self.tenant_id and self.batch.tenant_id != self.tenant_id:
            raise ValidationError({"batch": "Batch bibit harus berasal dari tenant yang sama."})


class HarvestRecord(models.Model):
    """Catatan panen agregat per rak dan varietas; tidak mengubah stok bahan, HPP, atau jurnal."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="harvest_records",
    )
    harvest_date = models.DateField("tanggal panen", default=timezone.localdate)
    harvested_at = models.DateTimeField("waktu pencatatan", null=True, blank=True)
    kumbung_rack = models.ForeignKey(
        "KumbungRack", null=True, blank=True, on_delete=models.PROTECT,
        related_name="harvest_records", verbose_name="rak Kumbung"
    )
    variety = models.ForeignKey(
        Variety,
        on_delete=models.PROTECT,
        related_name="harvest_records",
        verbose_name="jenis jamur",
    )
    quantity_kg = models.DecimalField(
        "kuantitas (kg)",
        max_digits=15,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    grade = models.CharField("grade", max_length=40, blank=True)
    notes = models.TextField("catatan", blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="harvest_records_recorded",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Catatan Panen"
        verbose_name_plural = "Catatan Panen"
        ordering = ["-harvest_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity_kg__gt=0),
                name="prod_harvest_qty_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=["tenant", "harvest_date"], name="prod_harvest_tenant_date"
            )
        ]

    def __str__(self):
        return f"{self.harvest_date:%d %b %Y} · {self.variety} · {self.quantity_kg} kg"

    def clean(self):
        errors = {}
        if (
            self.variety_id
            and self.tenant_id
            and self.variety.tenant_id != self.tenant_id
        ):
            errors["variety"] = "Varietas harus berasal dari tenant yang sama."
        if self.quantity_kg is not None and self.quantity_kg <= 0:
            errors["quantity_kg"] = "Kuantitas harus lebih besar dari nol."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.grade = (self.grade or "").strip()
        self.notes = (self.notes or "").strip()
        if self.variety_id and self.tenant_id:
            if self.variety.tenant_id != self.tenant_id:
                raise ValueError("Varietas harus berasal dari tenant yang sama.")
        if self.kumbung_rack_id and self.tenant_id and self.kumbung_rack.tenant_id != self.tenant_id:
            raise ValueError("Rak Kumbung harus berasal dari tenant yang sama.")
        super().save(*args, **kwargs)


class IncubationRack(models.Model):
    """Rak inkubasi tenant dengan QR unik dan kapasitas opsional."""

    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.CASCADE, related_name="incubation_racks")
    name = models.CharField("nama/kode rak", max_length=80)
    qr_code = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    capacity = models.PositiveIntegerField("kapasitas baglog", null=True, blank=True)
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="uniq_prod_inc_rack_name")]

    def __str__(self):
        return self.name


class IncubationRackLot(models.Model):
    """Penempatan sebagian hasil satu alokasi Inokulasi ke satu rak inkubasi."""

    class Status(models.TextChoices):
        INCUBATING = "incubating", "Inkubasi"
        COMPLETED = "completed", "Selesai"
        CLOSED = "closed", "Kosong/ditutup"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="incubation_rack_lots"
    )
    rack = models.ForeignKey(IncubationRack, on_delete=models.PROTECT, related_name="lots")
    inoculation_allocation = models.ForeignKey(
        InoculationAllocation, on_delete=models.PROTECT, related_name="incubation_placements"
    )
    quantity = models.PositiveIntegerField("jumlah awal")
    reject_count = models.PositiveIntegerField("total reject", default=0)
    transferred_count = models.PositiveIntegerField("jumlah dipindahkan", default=0)
    incubation_start = models.DateField("mulai inkubasi")
    incubation_end = models.DateField("selesai inkubasi", null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.INCUBATING)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["incubation_start", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="prod_inc_lot_qty_positive"),
            models.CheckConstraint(
                condition=models.Q(reject_count__lte=models.F("quantity")),
                name="prod_inc_lot_reject_lte_qty",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    transferred_count__lte=models.F("quantity") - models.F("reject_count")
                ),
                name="prod_inc_lot_transfer_lte_balance",
            ),
            models.UniqueConstraint(
                fields=["rack", "inoculation_allocation"], name="uniq_prod_inc_rack_allocation"
            ),
        ]
        indexes = [models.Index(fields=["tenant", "rack", "status"], name="prod_inc_lot_rack_status")]

    @property
    def available_count(self):
        return max(self.quantity - self.reject_count - self.transferred_count, 0)

    def clean(self):
        if self.rack_id and self.tenant_id and self.rack.tenant_id != self.tenant_id:
            raise ValidationError({"rack": "Rak inkubasi harus berasal dari tenant yang sama."})
        if (
            self.inoculation_allocation_id
            and self.tenant_id
            and self.inoculation_allocation.run.tenant_id != self.tenant_id
        ):
            raise ValidationError(
                {"inoculation_allocation": "Lot inokulasi harus berasal dari tenant yang sama."}
            )
        if self.incubation_end and self.incubation_end < self.incubation_start:
            raise ValidationError({"incubation_end": "Tanggal selesai tidak boleh sebelum tanggal mulai."})


class IncubationRejectEntry(models.Model):
    """Ledger reject inkubasi; setiap kejadian dicatat permanen dan terpisah."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="incubation_reject_entries"
    )
    rack_lot = models.ForeignKey(IncubationRackLot, on_delete=models.PROTECT, related_name="reject_entries")
    quantity = models.PositiveIntegerField("jumlah reject")
    rejected_at = models.DateTimeField(default=timezone.now)
    reason = models.CharField("alasan", max_length=240, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["rejected_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="prod_inc_reject_qty_positive"
            )
        ]


class Kumbung(models.Model):
    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.CASCADE, related_name="production_kumbungs")
    name = models.CharField("nama Kumbung", max_length=80)
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="uniq_prod_kumbung_name")]

    def __str__(self):
        return self.name


class KumbungRack(models.Model):
    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.CASCADE, related_name="kumbung_racks")
    kumbung = models.ForeignKey(Kumbung, on_delete=models.PROTECT, related_name="racks")
    name = models.CharField("nama/kode rak", max_length=80)
    qr_code = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    capacity = models.PositiveIntegerField("kapasitas baglog", validators=[MinValueValidator(1)])
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["kumbung__name", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["kumbung", "name"], name="uniq_prod_kumbung_rack_name")
        ]

    def clean(self):
        if self.kumbung_id and self.tenant_id and self.kumbung.tenant_id != self.tenant_id:
            raise ValidationError({"kumbung": "Kumbung harus berasal dari tenant yang sama."})

    def __str__(self):
        return f"{self.kumbung} · {self.name}"


class KumbungRackLot(models.Model):
    """Saldo baglog per batch/varietas yang ditransfer ke rak Kumbung."""

    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.CASCADE, related_name="kumbung_rack_lots")
    rack = models.ForeignKey(KumbungRack, on_delete=models.PROTECT, related_name="stock_lots")
    incubation_lot = models.ForeignKey(
        IncubationRackLot, on_delete=models.PROTECT, related_name="kumbung_placements"
    )
    quantity = models.PositiveIntegerField("jumlah masuk")
    remaining_count = models.PositiveIntegerField("saldo aktif")
    transferred_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["transferred_at", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="prod_kumbung_lot_qty_positive"),
            models.CheckConstraint(
                condition=models.Q(remaining_count__lte=models.F("quantity")),
                name="prod_kumbung_lot_balance_lte_qty",
            ),
        ]


class AfkirRecord(models.Model):
    """Pengeluaran permanen baglog tidak produktif dari rak Kumbung."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="baglog_afkir_records"
    )
    rack_lot = models.ForeignKey(KumbungRackLot, on_delete=models.PROTECT, related_name="afkir_records")
    quantity = models.PositiveIntegerField("jumlah afkir")
    afkir_date = models.DateField("tanggal afkir", default=timezone.localdate)
    reason = models.CharField("alasan", max_length=240, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-afkir_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="prod_afkir_qty_positive")
        ]


class RackTransferReadyNotification(models.Model):
    """Notifikasi in-app ketika seluruh lot pada rak memenuhi syarat transfer."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="rack_transfer_notifications"
    )
    rack = models.ForeignKey(IncubationRack, on_delete=models.CASCADE, related_name="ready_notifications")
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rack"], condition=models.Q(read_at__isnull=True),
                name="uniq_prod_unread_rack_ready",
            )
        ]
