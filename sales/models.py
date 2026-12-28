"""Model inti penjualan multi-produk: pelanggan, harga, pesanan, tagihan, pembayaran."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

MONEY_QUANTUM = Decimal("0.01")
COST_QUANTUM = Decimal("0.0001")
ZERO = Decimal("0")


def _as_decimal(value):
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _quantize_money(value):
    return _as_decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _quantize_cost(value):
    return _as_decimal(value).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def _normalize_date(value):
    if isinstance(value, datetime):
        return value.date()
    return value


def _lock_tenant(tenant_id):
    from tenancy.models import Tenant

    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    Tenant.objects.select_for_update(of=("self",)).get(pk=tenant_id)


def _next_number(model, field, prefix, tenant_id, target_date, width):
    """Nomor urut berikutnya per tenant dan tanggal di bawah lock tenant."""
    base = f"{prefix}-{target_date:%Y%m%d}-"
    numbers = (
        model.objects.filter(
            tenant_id=tenant_id, **{f"{field}__startswith": base}
        )
        .order_by("id", field)
        .values_list(field, flat=True)
    )
    highest = 0
    for number in numbers:
        suffix = number.removeprefix(base)
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"{base}{highest + 1:0{width}d}"


def _aggregate_total(queryset, field):
    total = queryset.aggregate(total=Sum(field))["total"]
    return total or ZERO


class Customer(models.Model):
    """Pelanggan milik satu tenant."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="sales_customers",
    )
    name = models.CharField("nama pelanggan", max_length=180)
    phone = models.CharField("telepon", max_length=40, blank=True)
    email = models.EmailField("email", blank=True)
    address = models.TextField("alamat", blank=True)
    note = models.CharField("catatan", max_length=240, blank=True)
    is_active = models.BooleanField("aktif", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_customers_created",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pelanggan"
        verbose_name_plural = "Pelanggan"
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "name"], name="uniq_sales_customer_name"
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "is_active", "name"],
                name="sales_customer_tenant_active",
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if not (self.name or "").strip():
            raise ValidationError({"name": "Nama pelanggan wajib diisi."})

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValueError("Nama pelanggan wajib diisi.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.pk and (self.sales_orders.exists() or self.sales_prices.exists()):
            raise ValueError(
                "Pelanggan yang sudah dipakai pesanan atau harga tidak dapat dihapus."
            )
        return super().delete(*args, **kwargs)


def _product_reference_errors(product):
    errors = {}
    product_type = product.product_type
    if product_type not in SalesProduct.ProductType.values:
        return {"product_type": "Jenis produk tidak valid."}

    variety_id = product.variety_id
    bibit_product_id = product.bibit_product_id
    material_id = product.material_id

    if product_type == SalesProduct.ProductType.BAGLOG:
        if not variety_id:
            errors["variety"] = "Varietas wajib diisi untuk produk baglog."
        elif product.tenant_id and product.variety.tenant_id != product.tenant_id:
            errors["variety"] = "Varietas harus berasal dari tenant yang sama."
        if bibit_product_id:
            errors["bibit_product"] = (
                "Produk baglog tidak boleh memakai referensi BibitProduct."
            )
        if material_id:
            errors["material"] = "Produk baglog tidak boleh memakai referensi Material."
    elif product_type == SalesProduct.ProductType.BIBIT:
        if not bibit_product_id:
            errors["bibit_product"] = "BibitProduct wajib diisi untuk produk bibit."
        elif (
            product.tenant_id
            and product.bibit_product.tenant_id != product.tenant_id
        ):
            errors["bibit_product"] = (
                "BibitProduct harus berasal dari tenant yang sama."
            )
        if variety_id:
            errors["variety"] = "Produk bibit tidak boleh memakai referensi Varietas."
        if material_id:
            errors["material"] = "Produk bibit tidak boleh memakai referensi Material."
    elif product_type == SalesProduct.ProductType.MATERIAL:
        if not material_id:
            errors["material"] = "Material wajib diisi untuk produk bahan baku."
        elif product.tenant_id and product.material.tenant_id != product.tenant_id:
            errors["material"] = "Material harus berasal dari tenant yang sama."
        if variety_id:
            errors["variety"] = (
                "Produk bahan baku tidak boleh memakai referensi Varietas."
            )
        if bibit_product_id:
            errors["bibit_product"] = (
                "Produk bahan baku tidak boleh memakai referensi BibitProduct."
            )
    else:  # MUSHROOM
        if variety_id or bibit_product_id or material_id:
            errors["product_type"] = (
                "Produk jamur segar belum memiliki sumber stok; referensi harus kosong."
            )
    return errors


class SalesProduct(models.Model):
    """Identitas produk yang dapat dijual lintas dokumen penjualan generik."""

    class ProductType(models.TextChoices):
        BAGLOG = "baglog", "Baglog"
        BIBIT = "bibit", "Bibit"
        MUSHROOM = "mushroom", "Jamur segar"
        MATERIAL = "material", "Bahan baku"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="sales_products",
    )
    product_type = models.CharField(
        "jenis produk", max_length=16, choices=ProductType.choices
    )
    name = models.CharField("nama produk", max_length=180)
    unit_label = models.CharField("satuan", max_length=40)
    variety = models.ForeignKey(
        "production.Variety",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_products",
    )
    bibit_product = models.ForeignKey(
        "production.BibitProduct",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_products",
    )
    material = models.ForeignKey(
        "inventory.Material",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_products",
    )
    is_active = models.BooleanField("aktif", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Produk Penjualan"
        verbose_name_plural = "Produk Penjualan"
        ordering = ["product_type", "name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "product_type", "variety"],
                condition=Q(variety__isnull=False),
                name="uniq_sales_product_variety",
            ),
            models.UniqueConstraint(
                fields=["tenant", "bibit_product"],
                condition=Q(bibit_product__isnull=False),
                name="uniq_sales_product_bibit",
            ),
            models.UniqueConstraint(
                fields=["tenant", "material"],
                condition=Q(material__isnull=False),
                name="uniq_sales_product_material",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "product_type", "is_active", "name"],
                name="sales_product_tenant_type",
            ),
        ]

    def __str__(self):
        return self.name

    def _validation_errors(self):
        errors = _product_reference_errors(self)
        if not (self.name or "").strip():
            errors["name"] = "Nama produk wajib diisi."
        if not (self.unit_label or "").strip():
            errors["unit_label"] = "Satuan produk wajib diisi."
        return errors

    def clean(self):
        errors = self._validation_errors()
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.unit_label = (self.unit_label or "").strip()
        errors = self._validation_errors()
        if errors:
            raise ValueError(" ".join(dict.fromkeys(errors.values())))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.pk and (
            self.sales_prices.exists()
            or self.sales_order_lines.exists()
            or self.sales_reservations.exists()
            or self.sales_invoice_lines.exists()
        ):
            raise ValueError(
                "Produk yang sudah dirujuk harga atau dokumen penjualan tidak dapat dihapus."
            )
        return super().delete(*args, **kwargs)


class SalesPrice(models.Model):
    """Riwayat harga jual append-only per tenant, produk, dan pelanggan opsional."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="sales_prices",
    )
    product = models.ForeignKey(
        SalesProduct,
        on_delete=models.PROTECT,
        related_name="sales_prices",
    )
    customer = models.ForeignKey(
        Customer,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_prices",
    )
    price_per_unit = models.DecimalField(
        "harga per satuan", max_digits=19, decimal_places=2
    )
    effective_from = models.DateField("berlaku mulai", default=timezone.localdate)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_prices_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Harga Jual"
        verbose_name_plural = "Harga Jual"
        ordering = ["-effective_from", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "product", "customer", "effective_from"],
                condition=Q(customer__isnull=False),
                name="uniq_sales_price_customer",
            ),
            models.UniqueConstraint(
                fields=["tenant", "product", "effective_from"],
                condition=Q(customer__isnull=True),
                name="uniq_sales_price_base",
            ),
            models.CheckConstraint(
                condition=Q(price_per_unit__gt=0),
                name="sales_price_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "product", "customer", "effective_from"],
                name="sales_price_tenant_lookup",
            ),
        ]

    def __str__(self):
        return f"{self.product} · {self.price_per_unit}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Harga jual bersifat append-only dan tidak dapat diubah.")
        if not self.tenant_id or not self.product_id:
            raise ValueError("Tenant dan produk harga jual wajib diisi.")
        if self.product.tenant_id != self.tenant_id:
            raise ValueError("Produk harus berasal dari tenant yang sama.")
        if self.customer_id and self.customer.tenant_id != self.tenant_id:
            raise ValueError("Pelanggan harus berasal dari tenant yang sama.")
        if self.price_per_unit is None or _as_decimal(self.price_per_unit) <= 0:
            raise ValueError("Harga jual harus lebih dari 0.")
        self.effective_from = _normalize_date(self.effective_from)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Harga jual bersifat append-only dan tidak dapat dihapus.")


class SalesOrder(models.Model):
    """Pesanan pelanggan dengan nomor tenant-scoped dan snapshot pelanggan."""

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Diajukan"
        APPROVED = "approved", "Disetujui"
        PARTIAL = "partial", "Dipenuhi sebagian"
        FULFILLED = "fulfilled", "Dipenuhi"
        REJECTED = "rejected", "Ditolak"
        CANCELLED = "cancelled", "Dibatalkan"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="sales_orders",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="sales_orders",
    )
    customer_name = models.CharField("nama pelanggan", max_length=180)
    customer_phone = models.CharField("telepon pelanggan", max_length=40, blank=True)
    customer_email = models.EmailField("email pelanggan", blank=True)
    customer_address = models.TextField("alamat pelanggan", blank=True)
    order_number = models.CharField("nomor pesanan", max_length=32, editable=False)
    order_date = models.DateField("tanggal pesanan", default=timezone.localdate)
    status = models.CharField(
        "status", max_length=16, choices=Status.choices, default=Status.SUBMITTED
    )
    note = models.CharField("catatan", max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_orders_created",
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_orders_confirmed",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pesanan Penjualan"
        verbose_name_plural = "Pesanan Penjualan"
        ordering = ["-order_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "order_number"], name="uniq_sales_order_number"
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "status", "order_date"],
                name="sales_order_tenant_status",
            ),
        ]

    def __str__(self):
        return self.order_number or f"Pesanan #{self.pk}"

    def _validate_update(self, kwargs):
        previous = SalesOrder.objects.get(pk=self.pk)
        allowed = {"status", "confirmed_by", "confirmed_at", "updated_at"}
        for field in self._meta.concrete_fields:
            if field.name in allowed:
                continue
            if getattr(previous, field.attname) != getattr(self, field.attname):
                raise ValueError(
                    "Hanya status, konfirmasi, dan waktu pembaruan pesanan yang dapat diubah."
                )
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            allowed_update_names = allowed | {"confirmed_by_id"}
            if set(update_fields) - allowed_update_names:
                raise ValueError(
                    "Field yang diperbarui pada pesanan tidak diizinkan."
                )

    def save(self, *args, **kwargs):
        if not self._state.adding:
            self._validate_update(kwargs)
            super().save(*args, **kwargs)
            return
        if not self.tenant_id or not self.customer_id:
            raise ValueError("Tenant dan pelanggan pesanan wajib diisi.")
        customer = self.customer
        if customer.tenant_id != self.tenant_id:
            raise ValueError("Pelanggan harus berasal dari tenant yang sama.")
        if not customer.is_active:
            raise ValueError("Pelanggan tidak aktif.")
        if not self.order_date:
            self.order_date = timezone.localdate()
        self.order_date = _normalize_date(self.order_date)
        if self.order_date > timezone.localdate():
            raise ValueError("Tanggal pesanan tidak boleh melebihi hari ini.")
        with transaction.atomic():
            _lock_tenant(self.tenant_id)
            self.order_number = _next_number(
                SalesOrder,
                "order_number",
                "SO",
                self.tenant_id,
                self.order_date,
                3,
            )
            self.customer_name = customer.name
            self.customer_phone = customer.phone
            self.customer_email = customer.email
            self.customer_address = customer.address
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Pesanan bersifat append-only dan tidak dapat dihapus.")


class SalesOrderLine(models.Model):
    """Satu baris produk pada pesanan dengan snapshot produk dan harga."""

    order = models.ForeignKey(
        SalesOrder,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        SalesProduct,
        on_delete=models.PROTECT,
        related_name="sales_order_lines",
    )
    product_type = models.CharField("jenis produk", max_length=16)
    product_name = models.CharField("nama produk", max_length=180)
    unit_label = models.CharField("satuan", max_length=40)
    quantity = models.DecimalField("kuantitas", max_digits=15, decimal_places=4)
    unit_price = models.DecimalField("harga satuan", max_digits=19, decimal_places=2)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Baris Pesanan"
        verbose_name_plural = "Baris Pesanan"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "product"],
                name="uniq_sales_order_line_product",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="sales_order_line_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gt=0),
                name="sales_order_line_price_positive",
            ),
        ]

    def __str__(self):
        return f"{self.order} · {self.product_name}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError(
                "Baris pesanan bersifat append-only dan tidak dapat diubah."
            )
        if not self.order_id or not self.product_id:
            raise ValueError("Pesanan dan produk baris wajib diisi.")
        order = self.order
        product = self.product
        if product.tenant_id != order.tenant_id:
            raise ValueError("Produk harus berasal dari tenant yang sama dengan pesanan.")
        if (
            self.product_type != product.product_type
            or self.product_name != product.name
            or self.unit_label != product.unit_label
        ):
            raise ValueError("Snapshot produk tidak sesuai dengan produk.")
        if self.quantity is None:
            raise ValueError("Kuantitas baris pesanan wajib diisi.")
        if product.product_type == SalesProduct.ProductType.BAGLOG:
            quantity = _as_decimal(self.quantity)
            if quantity != quantity.to_integral_value():
                raise ValueError("Kuantitas baglog harus berupa bilangan bulat.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            "Baris pesanan bersifat append-only dan tidak dapat dihapus."
        )


def _allocation_available(allocation):
    sold = _aggregate_total(
        SalesInvoiceLine.objects.filter(allocation_id=allocation.pk), "quantity"
    )
    reserved = _aggregate_total(
        SalesReservationMovement.objects.filter(
            reservation__allocation_id=allocation.pk
        ),
        "quantity_delta",
    )
    return Decimal(allocation.good_count) - sold - reserved


def material_available(material):
    """Stok material yang belum direservasi.

    Mutasi keluar penjualan (`sale`) sudah mengurangi `on_hand`, sehingga baris
    tagihan tidak dikurangkan lagi di sini.
    """
    from inventory.models import MaterialBalance

    on_hand = (
        MaterialBalance.objects.filter(material_id=material.pk)
        .values_list("on_hand", flat=True)
        .first()
    )
    on_hand = on_hand or ZERO
    reserved = _aggregate_total(
        SalesReservationMovement.objects.filter(reservation__material_id=material.pk),
        "quantity_delta",
    )
    return on_hand - reserved


class SalesReservation(models.Model):
    """Cadangan kuantitas satu sumber stok untuk satu baris pesanan."""

    order_line = models.ForeignKey(
        SalesOrderLine,
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    product = models.ForeignKey(
        SalesProduct,
        on_delete=models.PROTECT,
        related_name="sales_reservations",
    )
    allocation = models.ForeignKey(
        "production.InoculationAllocation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_reservations",
    )
    material = models.ForeignKey(
        "inventory.Material",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_reservations",
    )
    quantity = models.DecimalField("kuantitas", max_digits=15, decimal_places=4)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_reservations_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Reservasi Penjualan"
        verbose_name_plural = "Reservasi Penjualan"
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="sales_reservation_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(allocation__isnull=False) | Q(material__isnull=False),
                name="sales_reservation_source_required",
            ),
        ]
        indexes = [
            models.Index(
                fields=["allocation", "created_at"],
                name="sales_resv_allocation_time",
            ),
            models.Index(
                fields=["material", "created_at"],
                name="sales_resv_material_created",
            ),
        ]

    def __str__(self):
        return f"Reservasi {self.order_line_id} · {self.quantity}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError(
                "Reservasi bersifat append-only dan tidak dapat diubah."
            )
        if not self.order_line_id:
            raise ValueError("Baris pesanan reservasi wajib diisi.")
        tenant_id = (
            SalesOrderLine.objects.filter(pk=self.order_line_id)
            .values_list("order__tenant_id", flat=True)
            .first()
        )
        if tenant_id is None:
            raise ValueError("Baris pesanan reservasi tidak ditemukan.")
        if self.quantity is None:
            raise ValueError("Kuantitas reservasi wajib diisi.")
        with transaction.atomic():
            _lock_tenant(tenant_id)
            order_line = (
                SalesOrderLine.objects.select_for_update(of=("self",))
                .select_related("order", "product__bibit_product")
                .get(pk=self.order_line_id)
            )
            product = order_line.product
            if self.product_id != order_line.product_id:
                raise ValueError(
                    "Produk reservasi harus sama dengan produk baris pesanan."
                )
            if product.tenant_id != tenant_id:
                raise ValueError(
                    "Produk reservasi harus berasal dari tenant yang sama."
                )
            if product.product_type == SalesProduct.ProductType.BAGLOG:
                if not self.allocation_id or self.material_id:
                    raise ValueError(
                        "Sumber stok baglog harus berupa alokasi Inokulasi."
                    )
                from production.models import InoculationAllocation

                allocation = (
                    InoculationAllocation.objects.select_for_update(of=("self",))
                    .select_related("run", "variety")
                    .get(pk=self.allocation_id)
                )
                if allocation.run.tenant_id != tenant_id:
                    raise ValueError(
                        "Sumber stok harus berasal dari tenant yang sama."
                    )
                if product.variety_id is None or allocation.variety_id != product.variety_id:
                    raise ValueError(
                        "Varietas alokasi harus sama dengan varietas produk."
                    )
                available = _allocation_available(allocation)
            elif product.product_type in (
                SalesProduct.ProductType.BIBIT,
                SalesProduct.ProductType.MATERIAL,
            ):
                if self.allocation_id or not self.material_id:
                    raise ValueError(
                        "Sumber stok produk ini harus berupa material."
                    )
                from inventory.models import Material

                material = (
                    Material.objects.select_for_update(of=("self",))
                    .select_related("balance")
                    .get(pk=self.material_id)
                )
                if material.tenant_id != tenant_id:
                    raise ValueError(
                        "Sumber stok harus berasal dari tenant yang sama."
                    )
                if product.product_type == SalesProduct.ProductType.MATERIAL:
                    if product.material_id != material.pk:
                        raise ValueError(
                            "Material harus sesuai dengan produk bahan baku."
                        )
                elif (
                    not product.bibit_product_id
                    or product.bibit_product.material_id != material.pk
                ):
                    raise ValueError(
                        "Material harus sesuai dengan produk bibit."
                    )
                available = material_available(material)
            else:
                raise ValueError("Penjualan jamur segar belum didukung.")
            if _as_decimal(self.quantity) > available:
                raise ValueError("Kuantitas reservasi melebihi stok tersedia.")
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Reservasi tidak dapat dihapus.")


class SalesReservationMovement(models.Model):
    """Ledger append-only perubahan saldo reservasi."""

    reservation = models.ForeignKey(
        SalesReservation,
        on_delete=models.PROTECT,
        related_name="movements",
    )
    quantity_delta = models.DecimalField(
        "perubahan kuantitas", max_digits=15, decimal_places=4
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_reservation_movements_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Mutasi Reservasi"
        verbose_name_plural = "Mutasi Reservasi"
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(quantity_delta=0),
                name="sales_movement_delta_nonzero",
            ),
        ]
        indexes = [
            models.Index(
                fields=["reservation", "created_at"],
                name="sales_resmove_res_created",
            ),
        ]

    def __str__(self):
        return f"Mutasi {self.reservation_id} · {self.quantity_delta}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError(
                "Mutasi reservasi bersifat append-only dan tidak dapat diubah."
            )
        if not self.reservation_id:
            raise ValueError("Reservasi mutasi wajib diisi.")
        if self.quantity_delta is None:
            raise ValueError("Perubahan kuantitas wajib diisi.")
        tenant_id = (
            SalesReservation.objects.filter(pk=self.reservation_id)
            .values_list("order_line__order__tenant_id", flat=True)
            .first()
        )
        if tenant_id is None:
            raise ValueError("Reservasi mutasi tidak ditemukan.")
        with transaction.atomic():
            _lock_tenant(tenant_id)
            reservation = (
                SalesReservation.objects.select_for_update(of=("self",))
                .select_related("order_line__order")
                .get(pk=self.reservation_id)
            )
            delta = _as_decimal(self.quantity_delta)
            balance = _aggregate_total(reservation.movements.all(), "quantity_delta")
            new_balance = balance + delta
            reservation_quantity = _as_decimal(reservation.quantity)
            if new_balance < ZERO or new_balance > reservation_quantity:
                raise ValueError(
                    "Saldo reservasi harus berada di antara 0 dan kuantitas reservasi."
                )
            line_active = _aggregate_total(
                SalesReservationMovement.objects.filter(
                    reservation__order_line_id=reservation.order_line_id
                ),
                "quantity_delta",
            )
            fulfilled = _aggregate_total(
                SalesInvoiceLine.objects.filter(
                    order_line_id=reservation.order_line_id
                ),
                "quantity",
            )
            order_line_quantity = _as_decimal(reservation.order_line.quantity)
            if line_active + delta + fulfilled > order_line_quantity:
                raise ValueError(
                    "Total reservasi aktif dan pemenuhan melebihi kuantitas baris pesanan."
                )
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Mutasi reservasi tidak dapat dihapus.")


class SalesInvoice(models.Model):
    """Tagihan yang lahir dari pemenuhan pesanan."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="sales_invoices",
    )
    order = models.ForeignKey(
        SalesOrder,
        on_delete=models.PROTECT,
        related_name="invoices",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="sales_invoices",
    )
    customer_name = models.CharField("nama pelanggan", max_length=180)
    customer_phone = models.CharField("telepon pelanggan", max_length=40, blank=True)
    customer_email = models.EmailField("email pelanggan", blank=True)
    customer_address = models.TextField("alamat pelanggan", blank=True)
    invoice_number = models.CharField("nomor tagihan", max_length=36, editable=False)
    invoice_date = models.DateField("tanggal tagihan", default=timezone.localdate)
    total = models.DecimalField(
        "total tagihan", max_digits=19, decimal_places=2, default=0
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_invoices_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Tagihan Penjualan"
        verbose_name_plural = "Tagihan Penjualan"
        ordering = ["-invoice_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "invoice_number"],
                name="uniq_sales_invoice_number",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "invoice_date"],
                name="sales_invoice_tenant_date",
            ),
            models.Index(
                fields=["tenant", "order"],
                name="sales_invoice_tenant_order",
            ),
        ]

    def __str__(self):
        return self.invoice_number or f"Tagihan #{self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError(
                "Tagihan bersifat append-only dan tidak dapat diubah."
            )
        if not self.tenant_id or not self.order_id or not self.customer_id:
            raise ValueError("Tenant, pesanan, dan pelanggan tagihan wajib diisi.")
        if not self.invoice_date:
            self.invoice_date = timezone.localdate()
        self.invoice_date = _normalize_date(self.invoice_date)
        order = self.order
        if order.tenant_id != self.tenant_id:
            raise ValueError("Pesanan harus berasal dari tenant yang sama.")
        if self.customer_id != order.customer_id:
            raise ValueError(
                "Pelanggan tagihan harus sama dengan pelanggan pesanan."
            )
        if self.invoice_date < order.order_date:
            raise ValueError(
                "Tanggal tagihan tidak boleh mendahului tanggal pesanan."
            )
        if self.invoice_date > timezone.localdate():
            raise ValueError("Tanggal tagihan tidak boleh melebihi hari ini.")
        with transaction.atomic():
            _lock_tenant(self.tenant_id)
            self.invoice_number = _next_number(
                SalesInvoice,
                "invoice_number",
                "INV",
                self.tenant_id,
                self.invoice_date,
                4,
            )
            self.customer_name = order.customer_name
            self.customer_phone = order.customer_phone
            self.customer_email = order.customer_email
            self.customer_address = order.customer_address
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Tagihan bersifat append-only dan tidak dapat dihapus.")


class SalesInvoiceLine(models.Model):
    """Baris tagihan dengan snapshot produk, harga, dan HPP."""

    class CostStatus(models.TextChoices):
        PROVISIONAL = "provisional", "Provisional"
        FINAL = "final", "Final"

    invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.PROTECT,
        related_name="lines",
    )
    order_line = models.ForeignKey(
        SalesOrderLine,
        on_delete=models.PROTECT,
        related_name="invoice_lines",
    )
    product = models.ForeignKey(
        SalesProduct,
        on_delete=models.PROTECT,
        related_name="sales_invoice_lines",
    )
    product_type = models.CharField("jenis produk", max_length=16)
    product_name = models.CharField("nama produk", max_length=180)
    unit_label = models.CharField("satuan", max_length=40)
    allocation = models.ForeignKey(
        "production.InoculationAllocation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_invoice_lines",
    )
    material = models.ForeignKey(
        "inventory.Material",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_invoice_lines",
    )
    quantity = models.DecimalField("kuantitas", max_digits=15, decimal_places=4)
    unit_price = models.DecimalField("harga satuan", max_digits=19, decimal_places=2)
    line_total = models.DecimalField("total baris", max_digits=19, decimal_places=2)
    unit_cost = models.DecimalField(
        "biaya per satuan", max_digits=27, decimal_places=8, default=0
    )
    cost_total = models.DecimalField(
        "total HPP", max_digits=19, decimal_places=4, default=0
    )
    cost_status = models.CharField(
        "status biaya",
        max_length=12,
        choices=CostStatus.choices,
        default=CostStatus.PROVISIONAL,
    )
    cost_finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Baris Tagihan"
        verbose_name_plural = "Baris Tagihan"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="sales_invline_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gt=0),
                name="sales_invline_price_positive",
            ),
            models.CheckConstraint(
                condition=Q(cost_total__gte=0),
                name="sales_invline_cost_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["allocation", "invoice"],
                name="sales_invline_alloc_inv",
            ),
            models.Index(
                fields=["material", "invoice"],
                name="sales_invline_mat_inv",
            ),
            models.Index(
                fields=["invoice", "order_line"],
                name="sales_invline_inv_order",
            ),
            models.Index(
                fields=["invoice", "product"],
                name="sales_invline_inv_product",
            ),
        ]

    def __str__(self):
        return f"{self.invoice_id} · {self.product_name}"

    def _validate_insert(self):
        if not (
            self.invoice_id
            and self.order_line_id
            and self.product_id
        ):
            raise ValueError(
                "Tagihan, baris pesanan, dan produk baris wajib diisi."
            )
        invoice = self.invoice
        order_line = self.order_line
        product = self.product
        if order_line.order_id != invoice.order_id:
            raise ValueError("Baris pesanan harus milik tagihan yang sama.")
        if self.product_id != order_line.product_id:
            raise ValueError(
                "Produk baris tagihan harus sama dengan produk baris pesanan."
            )
        if (
            self.product_type != order_line.product_type
            or self.product_name != order_line.product_name
            or self.unit_label != order_line.unit_label
        ):
            raise ValueError(
                "Snapshot produk baris tagihan harus sama dengan baris pesanan."
            )
        if self.unit_price != order_line.unit_price:
            raise ValueError(
                "Harga satuan baris tagihan harus sama dengan harga pesanan."
            )
        if self.quantity is None or self.unit_price is None:
            raise ValueError("Kuantitas dan harga baris tagihan wajib diisi.")
        expected_total = _quantize_money(
            _as_decimal(self.unit_price) * _as_decimal(self.quantity)
        )
        if _as_decimal(self.line_total) != expected_total:
            raise ValueError(
                "Nilai total baris tagihan tidak sesuai harga x kuantitas."
            )
        expected_cost = _quantize_cost(
            _as_decimal(self.unit_cost) * _as_decimal(self.quantity)
        )
        if _as_decimal(self.cost_total) != expected_cost:
            raise ValueError(
                "Nilai HPP baris tagihan tidak sesuai biaya x kuantitas."
            )
        if self.cost_status not in self.CostStatus.values:
            raise ValueError("Status biaya baris tagihan tidak valid.")

        product_type = order_line.product_type
        if product_type == SalesProduct.ProductType.BAGLOG:
            if not self.allocation_id or self.material_id:
                raise ValueError(
                    "Sumber stok baglog harus berupa alokasi Inokulasi."
                )
            allocation = self.allocation
            if allocation.run.tenant_id != invoice.tenant_id:
                raise ValueError(
                    "Sumber stok harus berasal dari tenant yang sama."
                )
            if (
                product.variety_id is None
                or allocation.variety_id != product.variety_id
            ):
                raise ValueError(
                    "Varietas alokasi harus sama dengan varietas produk."
                )
            if invoice.invoice_date < allocation.run.process_date:
                raise ValueError(
                    "Tanggal tagihan tidak boleh mendahului tanggal proses inokulasi."
                )
        elif product_type in (
            SalesProduct.ProductType.BIBIT,
            SalesProduct.ProductType.MATERIAL,
        ):
            if self.allocation_id or not self.material_id:
                raise ValueError(
                    "Sumber stok produk ini harus berupa material."
                )
            material = self.material
            if material.tenant_id != invoice.tenant_id:
                raise ValueError(
                    "Sumber stok harus berasal dari tenant yang sama."
                )
            if product_type == SalesProduct.ProductType.MATERIAL:
                if product.material_id != material.pk:
                    raise ValueError(
                        "Material harus sesuai dengan produk bahan baku."
                    )
            elif (
                not product.bibit_product_id
                or product.bibit_product.material_id != material.pk
            ):
                raise ValueError("Material harus sesuai dengan produk bibit.")
        elif product_type == SalesProduct.ProductType.MUSHROOM:
            raise ValueError("Penjualan jamur segar belum didukung.")
        else:
            raise ValueError("Jenis produk tidak valid.")

    def _validate_update(self, previous, kwargs):
        update_fields = set(kwargs.get("update_fields") or ())
        if update_fields != {"cost_status", "cost_finalized_at"}:
            raise ValueError(
                "Baris tagihan hanya dapat finalized dengan update_fields cost_status dan cost_finalized_at."
            )
        if (
            previous.cost_status != self.CostStatus.PROVISIONAL
            or self.cost_status != self.CostStatus.FINAL
        ):
            raise ValueError(
                "Hanya transisi status biaya provisional ke final yang diizinkan."
            )
        movable = {"cost_status", "cost_finalized_at"}
        for field in self._meta.concrete_fields:
            if field.name in movable:
                continue
            if getattr(previous, field.attname) != getattr(self, field.attname):
                raise ValueError(
                    "Snapshot dan isi baris tagihan tidak dapat diubah."
                )

    def save(self, *args, **kwargs):
        if not self._state.adding:
            tenant_id = (
                SalesInvoiceLine.objects.filter(pk=self.pk)
                .values_list("invoice__tenant_id", flat=True)
                .first()
            )
            if tenant_id is None:
                raise ValueError("Baris tagihan tidak ditemukan.")
            with transaction.atomic():
                _lock_tenant(tenant_id)
                previous = SalesInvoiceLine.objects.select_for_update(
                    of=("self",)
                ).get(pk=self.pk)
                self._validate_update(previous, kwargs)
                super().save(*args, **kwargs)
            return
        self._validate_insert()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Baris tagihan bersifat append-only dan tidak dapat dihapus.")


class SalesLateCost(models.Model):
    """Baris selisih HPP setelah tagihan terbit."""

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="sales_late_costs",
    )
    invoice_line = models.ForeignKey(
        SalesInvoiceLine,
        on_delete=models.PROTECT,
        related_name="late_costs",
    )
    overhead_period = models.ForeignKey(
        "production.ProductionOverheadPeriod",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales_late_costs",
    )
    amount = models.DecimalField("selisih HPP", max_digits=19, decimal_places=4)
    unit_cost_before = models.DecimalField(
        "biaya per satuan sebelum", max_digits=27, decimal_places=8
    )
    unit_cost_after = models.DecimalField(
        "biaya per satuan sesudah", max_digits=27, decimal_places=8
    )
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_late_costs_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Late Cost Penjualan"
        verbose_name_plural = "Late Cost Penjualan"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(amount=0),
                name="sales_latecost_amount_nonzero",
            ),
            models.UniqueConstraint(
                fields=["invoice_line", "overhead_period"],
                condition=Q(overhead_period__isnull=False),
                name="uniq_sales_late_cost_line_period",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "overhead_period"],
                name="sales_latecost_tenant_period",
            ),
        ]

    def __str__(self):
        return f"Late cost {self.invoice_line_id} · {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError(
                "Late cost bersifat append-only dan tidak dapat diubah."
            )
        if not self.tenant_id or not self.invoice_line_id:
            raise ValueError("Tenant dan baris tagihan late cost wajib diisi.")
        line = self.invoice_line
        if line.invoice.tenant_id != self.tenant_id:
            raise ValueError(
                "Late cost dan baris tagihan harus berasal dari tenant yang sama."
            )
        if self.overhead_period_id:
            period = self.overhead_period
            if period.tenant_id != self.tenant_id:
                raise ValueError(
                    "Periode overhead harus berasal dari tenant yang sama."
                )
            if (
                line.product_type != SalesProduct.ProductType.BAGLOG
                or line.allocation_id is None
            ):
                raise ValueError(
                    "Late cost overhead hanya untuk baris baglog dengan sumber alokasi."
                )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Late cost tidak dapat dihapus.")


class SalesPayment(models.Model):
    """Pembayaran atas tagihan; append-only agar jejak piutang utuh."""

    invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    payment_date = models.DateField("tanggal bayar", default=timezone.localdate)
    amount = models.DecimalField("jumlah bayar", max_digits=19, decimal_places=2)
    reference = models.CharField("referensi", max_length=100, blank=True)
    note = models.CharField("catatan", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sales_payments_created",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Pembayaran Penjualan"
        verbose_name_plural = "Pembayaran Penjualan"
        ordering = ["payment_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="sales_payment_amount_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=["invoice", "payment_date"],
                name="sales_payment_invoice_date",
            ),
        ]

    def __str__(self):
        return f"Pembayaran {self.invoice_id} · {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError(
                "Pembayaran bersifat append-only dan tidak dapat diubah."
            )
        if not self.invoice_id:
            raise ValueError("Tagihan pembayaran wajib diisi.")
        if not self.payment_date:
            self.payment_date = timezone.localdate()
        self.payment_date = _normalize_date(self.payment_date)
        if self.amount is None:
            raise ValueError("Jumlah pembayaran wajib diisi.")
        tenant_id = (
            SalesInvoice.objects.filter(pk=self.invoice_id)
            .values_list("tenant_id", flat=True)
            .first()
        )
        if tenant_id is None:
            raise ValueError("Tagihan pembayaran tidak ditemukan.")
        with transaction.atomic():
            _lock_tenant(tenant_id)
            invoice = SalesInvoice.objects.select_for_update(of=("self",)).get(
                pk=self.invoice_id
            )
            if self.payment_date < invoice.invoice_date:
                raise ValueError(
                    "Tanggal pembayaran tidak boleh mendahului tanggal tagihan."
                )
            if self.payment_date > timezone.localdate():
                raise ValueError(
                    "Tanggal pembayaran tidak boleh melebihi hari ini."
                )
            amount = _as_decimal(self.amount)
            if amount <= ZERO:
                raise ValueError("Jumlah pembayaran harus lebih dari 0.")
            paid = _aggregate_total(invoice.payments.all(), "amount")
            remaining = _as_decimal(invoice.total) - paid
            if amount > remaining:
                raise ValueError("Nominal pembayaran melebihi sisa tagihan.")
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Pembayaran tidak dapat dihapus.")
