"""Model inventori bahan baku, saldo stok, mutasi, dan pembelian Hifa."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Supplier(models.Model):
    """Pemasok bahan yang dikelola per tenant (opsional pada pembelian)."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="inventory_suppliers"
    )
    name = models.CharField("nama pemasok", max_length=120)
    phone = models.CharField("nomor telepon", max_length=30, blank=True)
    email = models.CharField("email", max_length=254, blank=True)
    address = models.TextField("alamat", blank=True)
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pemasok"
        verbose_name_plural = "Pemasok"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_inventory_supplier_name")
        ]
        indexes = [models.Index(fields=["tenant", "is_active"], name="inv_supplier_tenant_active")]

    def __str__(self):
        return self.name


class UnitOfMeasure(models.Model):
    """Satuan stok bahan, mis. kg, liter, atau pcs."""

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="inventory_units"
    )
    code = models.CharField("kode satuan", max_length=16)
    name = models.CharField("nama satuan", max_length=60)
    is_active = models.BooleanField("aktif", default=True)

    class Meta:
        verbose_name = "Satuan"
        verbose_name_plural = "Satuan"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="uniq_inventory_unit_code")
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().lower()
        self.name = (self.name or "").strip()
        if not self.code or not self.name:
            raise ValueError("Kode dan nama satuan wajib diisi.")
        super().save(*args, **kwargs)


class Material(models.Model):
    class Kind(models.TextChoices):
        RAW = "raw", "Bahan baku"
        PACKAGING = "packaging", "Kemasan"
        SUPPORT = "support", "Bahan pendukung"
        ENERGY = "energy", "Energi/bahan bakar"
        OTHER = "other", "Lainnya"

    class Usage(models.TextChoices):
        BAGLOG = "baglog", "Baglog"
        BIBIT = "bibit", "Bibit"
        BOTH = "both", "Keduanya"

    class ProductionPhase(models.TextChoices):
        MIXING = "mixing", "Mixing"
        LOGGING = "logging", "Logging"
        STERILIZATION = "sterilization", "Sterilisasi"
        INOCULATION = "inoculation", "Inokulasi"
        ALL = "all", "Semua Fase"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="materials"
    )
    name = models.CharField("nama material", max_length=120)
    kind = models.CharField(
        "kategori", max_length=16, choices=Kind.choices, default=Kind.RAW
    )
    usage = models.CharField(
        "penggunaan", max_length=16, choices=Usage.choices, default=Usage.BAGLOG
    )
    production_phase = models.CharField(
        "fase produksi",
        max_length=20,
        choices=ProductionPhase.choices,
        default=ProductionPhase.ALL,
    )
    unit = models.ForeignKey(
        UnitOfMeasure, on_delete=models.PROTECT, related_name="materials", verbose_name="satuan"
    )
    minimum_stock = models.DecimalField(
        "stok minimum", max_digits=15, decimal_places=4, default=Decimal("0")
    )
    unit_price = models.DecimalField(
        "harga per unit", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Material"
        verbose_name_plural = "Material"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_inventory_material_name"),
            models.CheckConstraint(
                condition=models.Q(minimum_stock__gte=0), name="inv_material_min_stock_nonnegative"
            ),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=0), name="inv_material_unit_price_nonnegative"
            ),
        ]
        indexes = [models.Index(fields=["tenant", "is_active"], name="inv_material_tenant_active")]

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        if self.unit_id and self.tenant_id and self.unit.tenant_id != self.tenant_id:
            errors["unit"] = "Satuan harus berasal dari tenant yang sama."
        if self.minimum_stock is not None and self.minimum_stock < 0:
            errors["minimum_stock"] = "Stok minimum tidak boleh negatif."
        if self.unit_price is not None and self.unit_price < 0:
            errors["unit_price"] = "Harga per unit tidak boleh negatif."
        if errors:
            raise ValidationError(errors)

    @property
    def current_stock(self):
        try:
            return self.balance.on_hand
        except MaterialBalance.DoesNotExist:
            return Decimal("0")


class MaterialBalance(models.Model):
    """Cache saldo stok dan nilai persediaan rata-rata tertimbang per material."""

    material = models.OneToOneField(
        Material, on_delete=models.CASCADE, related_name="balance"
    )
    on_hand = models.DecimalField(max_digits=19, decimal_places=4, default=Decimal("0"))
    average_unit_cost = models.DecimalField(
        max_digits=27, decimal_places=8, default=Decimal("0")
    )
    inventory_value = models.DecimalField(
        max_digits=42, decimal_places=8, default=Decimal("0")
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Saldo material"
        verbose_name_plural = "Saldo material"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(on_hand__gte=0), name="inv_balance_on_hand_nonnegative"
            ),
            models.CheckConstraint(
                condition=models.Q(inventory_value__gte=0),
                name="inv_balance_value_nonnegative",
            ),
        ]

    def __str__(self):
        return f"{self.material} · {self.on_hand}"


class MaterialMovement(models.Model):
    class Kind(models.TextChoices):
        OPENING = "opening", "Saldo awal"
        PURCHASE = "purchase", "Pembelian"
        ADJUSTMENT_IN = "adjustment_in", "Penyesuaian masuk"
        CONSUMPTION = "consumption", "Pemakaian"
        ADJUSTMENT_OUT = "adjustment_out", "Penyesuaian keluar"
        PRODUCTION_IN = "production_in", "Hasil produksi"
        SALE = "sale", "Penjualan"

    INBOUND_KINDS = {
        Kind.OPENING,
        Kind.PURCHASE,
        Kind.ADJUSTMENT_IN,
        Kind.PRODUCTION_IN,
    }
    OUTBOUND_KINDS = {Kind.CONSUMPTION, Kind.ADJUSTMENT_OUT, Kind.SALE}

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="material_movements"
    )
    material = models.ForeignKey(
        Material, on_delete=models.PROTECT, related_name="movements"
    )
    kind = models.CharField("jenis mutasi", max_length=20, choices=Kind.choices)
    quantity_delta = models.DecimalField("perubahan jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField(
        "biaya per unit", max_digits=27, decimal_places=8, default=Decimal("0")
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    recorded_at = models.DateTimeField("waktu", default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="material_movements_created",
    )
    purchase_line = models.OneToOneField(
        "MaterialPurchaseLine",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="movement",
    )
    finance_journal = models.ForeignKey(
        "finance.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="inventory_movements",
    )

    class Meta:
        verbose_name = "Mutasi material"
        verbose_name_plural = "Mutasi material"
        ordering = ["-recorded_at", "-id"]
        indexes = [
            models.Index(fields=["tenant", "recorded_at"], name="inv_movement_tenant_time")
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(quantity_delta=0), name="inv_movement_quantity_nonzero"
            )
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.material} ({self.quantity_delta})"

    @property
    def total_value(self):
        return abs(self.quantity_delta) * self.unit_cost

    def delete(self, *args, **kwargs):
        raise ValidationError("Mutasi stok bersifat append-only dan tidak boleh dihapus.")


class MaterialPurchase(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RECEIVED = "received", "Diterima"

    class PaymentType(models.TextChoices):
        CASH = "cash", "Tunai"
        CREDIT = "credit", "Kredit"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="material_purchases"
    )
    supplier = models.ForeignKey(
        Supplier,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="material_purchases",
    )
    payment_type = models.CharField(
        "pembayaran", max_length=10, choices=PaymentType.choices, default=PaymentType.CASH
    )
    reference = models.CharField("referensi", max_length=80, blank=True)
    purchase_date = models.DateField("tanggal pembelian", default=timezone.localdate)
    received_date = models.DateField("tanggal diterima", null=True, blank=True)
    extra_cost = models.DecimalField(
        "biaya tambahan", max_digits=19, decimal_places=4, default=Decimal("0")
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    status = models.CharField(
        "status", max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    finance_journal = models.ForeignKey(
        "finance.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="inventory_purchases",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="material_purchases_created",
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="material_purchases_received",
    )
    created_at = models.DateTimeField(default=timezone.now)
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Pembelian material"
        verbose_name_plural = "Pembelian material"
        ordering = ["-purchase_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "reference"],
                condition=~models.Q(reference=""),
                name="uniq_inventory_purchase_reference",
            ),
            models.CheckConstraint(
                condition=models.Q(extra_cost__gte=0),
                name="inv_purchase_extra_cost_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "status", "purchase_date"], name="inv_purchase_tenant_status"
            )
        ]

    def __str__(self):
        return self.reference or f"Pembelian #{self.pk}"

    def clean(self):
        errors = {}
        if self.supplier_id and self.tenant_id and self.supplier.tenant_id != self.tenant_id:
            errors["supplier"] = "Pemasok harus berasal dari tenant yang sama."
        if self.supplier_id and not self.supplier.is_active:
            errors["supplier"] = "Pemasok tidak aktif."
        if self.extra_cost is not None and self.extra_cost < 0:
            errors["extra_cost"] = "Biaya tambahan tidak boleh negatif."
        if errors:
            raise ValidationError(errors)

    def delete(self, *args, **kwargs):
        if self.status == self.Status.RECEIVED:
            raise ValidationError("Pembelian yang sudah diterima tidak boleh dihapus.")
        return super().delete(*args, **kwargs)


class MaterialPurchaseLine(models.Model):
    purchase = models.ForeignKey(
        MaterialPurchase, on_delete=models.CASCADE, related_name="lines"
    )
    material = models.ForeignKey(
        Material, on_delete=models.PROTECT, related_name="purchase_lines"
    )
    quantity = models.DecimalField("jumlah", max_digits=15, decimal_places=4)
    unit_cost = models.DecimalField("harga satuan", max_digits=19, decimal_places=4)
    line_subtotal = models.DecimalField(
        "subtotal", max_digits=34, decimal_places=8, default=Decimal("0")
    )
    allocated_extra_cost = models.DecimalField(
        "alokasi biaya tambahan", max_digits=19, decimal_places=8, default=Decimal("0")
    )
    effective_unit_cost = models.DecimalField(
        "harga efektif per unit", max_digits=27, decimal_places=8, default=Decimal("0")
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Baris pembelian"
        verbose_name_plural = "Baris pembelian"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="inv_purchase_line_qty_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(unit_cost__gte=0),
                name="inv_purchase_line_cost_nonnegative",
            ),
        ]

    def __str__(self):
        return f"{self.material} × {self.quantity}"

    def clean(self):
        errors = {}
        if (
            self.purchase_id
            and self.material_id
            and self.material.tenant_id != self.purchase.tenant_id
        ):
            errors["material"] = "Material harus berasal dari tenant yang sama."
        if self.purchase_id and self.purchase.status == MaterialPurchase.Status.RECEIVED:
            errors["purchase"] = "Baris pembelian yang sudah diterima tidak dapat diubah."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous = MaterialPurchaseLine.objects.select_related("purchase").get(pk=self.pk)
            if previous.purchase.status == MaterialPurchase.Status.RECEIVED:
                raise ValidationError("Baris pembelian yang sudah diterima tidak dapat diubah.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.purchase.status == MaterialPurchase.Status.RECEIVED:
            raise ValidationError("Baris pembelian yang sudah diterima tidak dapat dihapus.")
        return super().delete(*args, **kwargs)


class MaterialPurchasePayment(models.Model):
    """Pelunasan utang pembelian kredit; append-only agar jejak utang utuh."""

    purchase = models.ForeignKey(
        MaterialPurchase, on_delete=models.PROTECT, related_name="payments"
    )
    payment_date = models.DateField("tanggal bayar", default=timezone.localdate)
    amount = models.DecimalField("jumlah bayar", max_digits=19, decimal_places=2)
    reference = models.CharField("referensi", max_length=80, blank=True)
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="material_purchase_payments_created",
    )
    finance_journal = models.ForeignKey(
        "finance.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="inventory_purchase_payments",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Pembayaran pembelian"
        verbose_name_plural = "Pembayaran pembelian"
        ordering = ["payment_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="inv_purchase_payment_amount_positive"
            )
        ]

    def __str__(self):
        return f"Pembayaran {self.purchase_id} · {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk:
            previous = (
                MaterialPurchasePayment.objects.filter(pk=self.pk)
                .only("finance_journal_id")
                .first()
            )
            # Satu-satunya perubahan yang diizinkan adalah menautkan jurnal
            # keuangan sekali saat posting otomatis selesai dibuat.
            if (
                previous is not None
                and (
                    previous.finance_journal_id is not None
                    or set(kwargs.get("update_fields") or ()) != {"finance_journal"}
                )
            ):
                raise ValidationError(
                    "Pembayaran pembelian yang sudah dicatat tidak dapat diubah."
                )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Pembayaran pembelian tidak dapat dihapus.")


class MaterialImportBatch(models.Model):
    """Ringkasan satu kali impor bahan dari Excel yang berhasil dikonfirmasi."""

    class Mode(models.TextChoices):
        CREATE = "create", "Tambah bahan baru"
        UPSERT = "upsert", "Perbarui yang sudah ada & tambah baru"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="material_import_batches",
    )
    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="material_import_batches",
    )
    file_name = models.CharField("nama file", max_length=255)
    mode = models.CharField(
        "mode impor", max_length=10, choices=Mode.choices, default=Mode.CREATE
    )
    total_rows = models.PositiveIntegerField("total baris", default=0)
    created_count = models.PositiveIntegerField("bahan baru", default=0)
    updated_count = models.PositiveIntegerField("bahan diperbarui", default=0)
    created_at = models.DateTimeField("waktu impor", default=timezone.now)

    class Meta:
        verbose_name = "Riwayat impor bahan"
        verbose_name_plural = "Riwayat impor bahan"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["tenant", "created_at"], name="inv_import_tenant_time"
            )
        ]

    def __str__(self):
        return f"{self.file_name} · {self.created_at:%d-%m-%Y %H:%M}"
