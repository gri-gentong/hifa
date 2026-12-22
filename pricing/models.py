"""Model snapshot harga global yang dapat dipakai lintas subjek harga."""

from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class PriceSnapshot(models.Model):
    """Catatan peristiwa harga append-only untuk subjek harga generik."""

    class Category(models.TextChoices):
        MATERIAL = "material", "Bahan baku"
        SEED = "seed", "Bibit"
        MUSHROOM = "mushroom", "Jamur"
        OTHER = "other", "Lainnya"

    class PriceRole(models.TextChoices):
        ACTUAL_COST = "actual_cost", "Biaya aktual"
        AVERAGE_COST = "average_cost", "Biaya rata-rata"
        MARKET_PRICE = "market_price", "Harga pasar/acuan"
        SALE_PRICE = "sale_price", "Harga jual"

    class EventType(models.TextChoices):
        OPENING = "opening", "Saldo awal"
        PURCHASE = "purchase", "Pembelian"
        ADJUSTMENT_IN = "adjustment_in", "Penyesuaian masuk"
        CONSUMPTION = "consumption", "Pemakaian"
        ADJUSTMENT_OUT = "adjustment_out", "Penyesuaian keluar"
        PRODUCTION_IN = "production_in", "Hasil produksi"
        SALE = "sale", "Penjualan"
        MARKET_CHANGE = "market_change", "Perubahan harga pasar"
        INPUT_CORRECTION = "input_correction", "Koreksi input"
        REVALUATION = "revaluation", "Revaluasi persediaan"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="price_snapshots",
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        related_name="price_snapshots",
    )
    object_id = models.PositiveBigIntegerField("ID subjek")
    subject = GenericForeignKey("content_type", "object_id")
    subject_name = models.CharField("nama subjek", max_length=160)
    category = models.CharField(
        "kategori harga", max_length=20, choices=Category.choices
    )
    price_role = models.CharField(
        "peran harga", max_length=20, choices=PriceRole.choices
    )
    event_type = models.CharField(
        "jenis peristiwa", max_length=24, choices=EventType.choices
    )
    amount = models.DecimalField("harga baru", max_digits=27, decimal_places=8)
    previous_amount = models.DecimalField(
        "harga sebelumnya", max_digits=27, decimal_places=8, default=Decimal("0")
    )
    unit_label = models.CharField("satuan", max_length=40, blank=True)
    quantity_affected = models.DecimalField(
        "jumlah terdampak", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    value_delta = models.DecimalField(
        "selisih nilai", max_digits=42, decimal_places=8, default=Decimal("0")
    )
    average_unit_cost = models.DecimalField(
        "biaya rata-rata setelah peristiwa",
        max_digits=27,
        decimal_places=8,
        null=True,
        blank=True,
    )
    inventory_value = models.DecimalField(
        "nilai persediaan setelah peristiwa",
        max_digits=42,
        decimal_places=8,
        null=True,
        blank=True,
    )
    effective_at = models.DateTimeField("waktu efektif", default=timezone.now)
    recorded_at = models.DateTimeField("waktu dicatat", default=timezone.now)
    source_module = models.CharField("modul sumber", max_length=40, blank=True)
    source_type = models.CharField("jenis sumber", max_length=40, blank=True)
    source_id = models.CharField("ID sumber", max_length=64, blank=True)
    source_key = models.CharField("kunci idempotensi", max_length=120, blank=True)
    reason = models.CharField("alasan/catatan", max_length=240, blank=True)
    correction_of = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="corrections",
    )
    finance_journal = models.ForeignKey(
        "finance.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="price_snapshots",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="price_snapshots_created",
    )

    class Meta:
        verbose_name = "Snapshot harga"
        verbose_name_plural = "Snapshot harga"
        ordering = ["-effective_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "source_key"],
                condition=~models.Q(source_key=""),
                name="uniq_pricing_snapshot_source",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gte=0),
                name="pricing_snapshot_amount_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(previous_amount__gte=0),
                name="pricing_snapshot_previous_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity_affected__gte=0),
                name="pricing_snapshot_quantity_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "content_type", "object_id", "-effective_at"],
                name="pricing_subject_time",
            ),
            models.Index(
                fields=["tenant", "-recorded_at"], name="pricing_tenant_recorded"
            ),
            models.Index(
                fields=["tenant", "event_type"], name="pricing_tenant_event"
            ),
        ]

    def __str__(self):
        return (
            f"{self.subject_name} · {self.get_event_type_display()} · {self.amount}"
        )

    def save(self, *args, **kwargs):
        if self.pk is not None and PriceSnapshot.objects.filter(pk=self.pk).exists():
            raise ValidationError(
                "Snapshot harga bersifat append-only dan tidak boleh diubah."
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Snapshot harga bersifat append-only dan tidak boleh dihapus.")
