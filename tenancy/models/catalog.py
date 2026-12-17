from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class Feature(models.Model):
    """Satu modul atau subfitur yang dapat diatur hak aksesnya."""

    code = models.SlugField("kode", max_length=80, unique=True)
    name = models.CharField("nama fitur", max_length=120)
    description = models.CharField("deskripsi", max_length=300, blank=True)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="children",
        verbose_name="fitur induk",
    )
    is_core = models.BooleanField(
        "fitur inti", default=False, help_text="Selalu tersedia untuk setiap tenant aktif."
    )
    is_addon = models.BooleanField(
        "add-on", default=False, help_text="Dapat dijual terpisah dari paket."
    )
    is_active = models.BooleanField("aktif", default=True)
    sort_order = models.PositiveSmallIntegerField("urutan", default=0)

    class Meta:
        verbose_name = "Fitur"
        verbose_name_plural = "Katalog fitur"
        ordering = ["sort_order", "name"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(is_core=True, is_addon=True),
                name="feature_core_not_addon",
            )
        ]

    def __str__(self):
        return self.name


class Plan(models.Model):
    """Paket langganan yang menentukan fitur dan batas pengguna tenant."""

    class Code(models.TextChoices):
        BASIC = "basic", "Basic"
        PRO = "pro", "Pro"
        PREMIUM = "premium", "Premium"

    code = models.SlugField("kode", max_length=30, unique=True)
    name = models.CharField("nama paket", max_length=80)
    description = models.CharField("deskripsi", max_length=300, blank=True)
    monthly_price = models.DecimalField(
        "harga bulanan", max_digits=15, decimal_places=2, default=0,
        validators=[MinValueValidator(0)],
    )
    yearly_price = models.DecimalField(
        "harga tahunan", max_digits=15, decimal_places=2, default=0,
        validators=[MinValueValidator(0)],
    )
    max_users = models.PositiveIntegerField(
        "batas pengguna", default=5, help_text="Isi 0 untuk tanpa batas."
    )
    is_active = models.BooleanField("aktif", default=True)
    sort_order = models.PositiveSmallIntegerField("urutan", default=0)
    features = models.ManyToManyField(
        Feature, through="PlanFeature", related_name="plans", blank=True, verbose_name="fitur"
    )

    class Meta:
        verbose_name = "Paket"
        verbose_name_plural = "Paket langganan"
        ordering = ["sort_order", "monthly_price"]

    def __str__(self):
        return self.name


class PlanFeature(models.Model):
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE)
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "feature"], name="uniq_plan_feature"),
        ]


class Subscription(models.Model):
    class Status(models.TextChoices):
        TRIALING = "trialing", "Uji coba"
        ACTIVE = "active", "Aktif"
        PAST_DUE = "past_due", "Terlambat"
        CANCELLED = "cancelled", "Dibatalkan"
        EXPIRED = "expired", "Kedaluwarsa"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="subscriptions", verbose_name="tenant"
    )
    plan = models.ForeignKey(
        Plan, on_delete=models.PROTECT, related_name="subscriptions", verbose_name="paket"
    )
    status = models.CharField(
        "status", max_length=16, choices=Status.choices, default=Status.TRIALING, db_index=True
    )
    started_at = models.DateTimeField("mulai", default=timezone.now)
    expires_at = models.DateTimeField("kedaluwarsa", null=True, blank=True)
    auto_renew = models.BooleanField("perpanjangan otomatis", default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Langganan"
        verbose_name_plural = "Langganan"
        ordering = ["-started_at", "-id"]
        indexes = [models.Index(fields=["tenant", "status"], name="subscription_tenant_status_idx")]

    def __str__(self):
        return f"{self.tenant} — {self.plan}"


class TenantFeatureAddon(models.Model):
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="feature_addons",
        verbose_name="tenant",
    )
    feature = models.ForeignKey(
        Feature, on_delete=models.PROTECT, related_name="tenant_addons", verbose_name="fitur"
    )
    is_enabled = models.BooleanField("aktif", default=True)
    starts_at = models.DateTimeField("mulai aktif", default=timezone.now)
    ends_at = models.DateTimeField("berakhir", null=True, blank=True)
    price = models.DecimalField(
        "harga", max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )

    class Meta:
        verbose_name = "Add-on tenant"
        verbose_name_plural = "Add-on tenant"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "feature"], name="uniq_tenant_feature_addon"),
        ]

    def __str__(self):
        return f"{self.tenant}: {self.feature}"
