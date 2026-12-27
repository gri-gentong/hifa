"""Model akun mitra, tautan tenant, undangan, penawaran, dan notifikasi Portal Mitra."""

import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from tenancy.validators import validate_email_address


class PortalAccount(models.Model):
    """Akun portal satu-ke-satu dengan pengguna Hifa."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="portal_account",
        verbose_name="pengguna",
    )
    display_name = models.CharField("nama tampilan", max_length=150, blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Akun Portal Mitra"
        verbose_name_plural = "Akun Portal Mitra"
        ordering = ["display_name", "id"]

    def __str__(self):
        return self.display_name or self.user.email

    def save(self, *args, **kwargs):
        self.display_name = (self.display_name or "").strip()
        super().save(*args, **kwargs)


class PartnerLink(models.Model):
    """Tautan satu akun mitra ke pelanggan buyer atau pemasok satu tenant."""

    class Role(models.TextChoices):
        BUYER = "buyer", "Pembeli"
        SUPPLIER = "supplier", "Pemasok"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="partner_links",
        verbose_name="tenant",
    )
    account = models.ForeignKey(
        PortalAccount,
        on_delete=models.CASCADE,
        related_name="partner_links",
        verbose_name="akun mitra",
    )
    role = models.CharField("peran", max_length=16, choices=Role.choices)
    customer = models.ForeignKey(
        "sales.Customer",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="partner_links",
        verbose_name="pelanggan",
    )
    supplier = models.ForeignKey(
        "inventory.Supplier",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="partner_links",
        verbose_name="pemasok",
    )
    is_active = models.BooleanField("aktif", default=True)
    accepted_at = models.DateTimeField("diterima pada", null=True, blank=True)
    revoked_at = models.DateTimeField("dicabut pada", null=True, blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Tautan Mitra"
        verbose_name_plural = "Tautan Mitra"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        role="buyer",
                        customer__isnull=False,
                        supplier__isnull=True,
                    )
                    | models.Q(
                        role="supplier",
                        supplier__isnull=False,
                        customer__isnull=True,
                    )
                ),
                name="portal_link_role_record",
            ),
            models.UniqueConstraint(
                fields=["tenant", "account", "role", "customer"],
                condition=models.Q(customer__isnull=False),
                name="uniq_portal_link_customer",
            ),
            models.UniqueConstraint(
                fields=["tenant", "account", "role", "supplier"],
                condition=models.Q(supplier__isnull=False),
                name="uniq_portal_link_supplier",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "is_active"],
                name="portal_link_tenant_active",
            ),
        ]

    def __str__(self):
        record = self.customer if self.role == self.Role.BUYER else self.supplier
        return f"{self.account} · {self.tenant} · {record}"

    def _validation_errors(self):
        from inventory.models import Supplier
        from sales.models import Customer

        errors = {}
        if self.role not in self.Role.values:
            errors["role"] = "Peran tautan tidak valid."
        if self.role == self.Role.BUYER:
            if not self.customer_id:
                errors["customer"] = "Pelanggan wajib diisi untuk tautan buyer."
            if self.supplier_id:
                errors["supplier"] = "Tautan buyer tidak boleh memakai pemasok."
        elif self.role == self.Role.SUPPLIER:
            if not self.supplier_id:
                errors["supplier"] = "Pemasok wajib diisi untuk tautan supplier."
            if self.customer_id:
                errors["customer"] = "Tautan supplier tidak boleh memakai pelanggan."

        if self.tenant_id and self.customer_id:
            customer_tenant_id = (
                Customer.objects.filter(pk=self.customer_id)
                .values_list("tenant_id", flat=True)
                .first()
            )
            if customer_tenant_id != self.tenant_id:
                errors["customer"] = "Pelanggan harus berasal dari tenant yang sama."
        if self.tenant_id and self.supplier_id:
            supplier_tenant_id = (
                Supplier.objects.filter(pk=self.supplier_id)
                .values_list("tenant_id", flat=True)
                .first()
            )
            if supplier_tenant_id != self.tenant_id:
                errors["supplier"] = "Pemasok harus berasal dari tenant yang sama."
        return errors

    def clean(self):
        errors = self._validation_errors()
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        errors = self._validation_errors()
        if errors:
            raise ValueError(" ".join(dict.fromkeys(errors.values())))
        super().save(*args, **kwargs)


class PartnerInvitation(models.Model):
    """Undangan email bagi calon mitra untuk menautkan akun ke tenant."""

    class Role(models.TextChoices):
        BUYER = "buyer", "Pembeli"
        SUPPLIER = "supplier", "Pemasok"

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        ACCEPTED = "accepted", "Diterima"
        CANCELLED = "cancelled", "Dibatalkan"
        EXPIRED = "expired", "Kedaluwarsa"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="partner_invitations",
        verbose_name="tenant",
    )
    role = models.CharField("peran", max_length=16, choices=Role.choices)
    customer = models.ForeignKey(
        "sales.Customer",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="partner_invitations",
        verbose_name="pelanggan",
    )
    supplier = models.ForeignKey(
        "inventory.Supplier",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="partner_invitations",
        verbose_name="pemasok",
    )
    email = models.CharField(
        "email",
        max_length=254,
        validators=[validate_email_address],
    )
    token = models.UUIDField("token", default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(
        "status",
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    expires_at = models.DateTimeField("kedaluwarsa pada")
    accepted_at = models.DateTimeField("diterima pada", null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="accepted_partner_invitations",
        verbose_name="diterima oleh",
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sent_partner_invitations",
        verbose_name="diundang oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)

    class Meta:
        verbose_name = "Undangan Mitra"
        verbose_name_plural = "Undangan Mitra"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        role="buyer",
                        customer__isnull=False,
                        supplier__isnull=True,
                    )
                    | models.Q(
                        role="supplier",
                        supplier__isnull=False,
                        customer__isnull=True,
                    )
                ),
                name="portal_invitation_role_record",
            ),
            models.UniqueConstraint(
                fields=["tenant", "role", "email", "customer"],
                condition=models.Q(status="pending", customer__isnull=False),
                name="uniq_pending_portal_inv_cust",
            ),
            models.UniqueConstraint(
                fields=["tenant", "role", "email", "supplier"],
                condition=models.Q(status="pending", supplier__isnull=False),
                name="uniq_pending_portal_inv_supp",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "status"],
                name="portal_inv_tenant_status",
            ),
            models.Index(
                fields=["tenant", "email"],
                name="portal_inv_tenant_email",
            ),
        ]

    def __str__(self):
        return f"{self.email} · {self.tenant} · {self.get_role_display()}"

    def _validation_errors(self):
        from inventory.models import Supplier
        from sales.models import Customer

        errors = {}
        if self.role not in self.Role.values:
            errors["role"] = "Peran undangan tidak valid."
        if self.status not in self.Status.values:
            errors["status"] = "Status undangan tidak valid."
        if self.role == self.Role.BUYER:
            if not self.customer_id:
                errors["customer"] = "Pelanggan wajib diisi untuk undangan buyer."
            if self.supplier_id:
                errors["supplier"] = "Undangan buyer tidak boleh memakai pemasok."
        elif self.role == self.Role.SUPPLIER:
            if not self.supplier_id:
                errors["supplier"] = "Pemasok wajib diisi untuk undangan supplier."
            if self.customer_id:
                errors["customer"] = "Undangan supplier tidak boleh memakai pelanggan."

        if self.tenant_id and self.customer_id:
            customer_tenant_id = (
                Customer.objects.filter(pk=self.customer_id)
                .values_list("tenant_id", flat=True)
                .first()
            )
            if customer_tenant_id != self.tenant_id:
                errors["customer"] = "Pelanggan harus berasal dari tenant yang sama."
        if self.tenant_id and self.supplier_id:
            supplier_tenant_id = (
                Supplier.objects.filter(pk=self.supplier_id)
                .values_list("tenant_id", flat=True)
                .first()
            )
            if supplier_tenant_id != self.tenant_id:
                errors["supplier"] = "Pemasok harus berasal dari tenant yang sama."

        email = (self.email or "").strip().lower()
        if not email:
            errors["email"] = "Email wajib diisi."
        else:
            try:
                validate_email_address(email)
            except ValidationError as error:
                errors["email"] = error.messages[0]
        return errors

    def clean(self):
        errors = self._validation_errors()
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        errors = self._validation_errors()
        if errors:
            raise ValueError(" ".join(dict.fromkeys(errors.values())))
        super().save(*args, **kwargs)


class PortalNotification(models.Model):
    """Notifikasi in-app untuk satu akun mitra.

    Rujukan penawaran dan permintaan disimpan sebagai kolom integer agar task
    ini tidak bergantung pada model `PortalOffer` / `PortalRequest` yang masih
    akan dibuat pada task berikutnya.
    """

    class Kind(models.TextChoices):
        OFFER_PUBLISHED = "offer_published", "Penawaran diterbitkan"
        REQUEST_STATUS = "request_status", "Status permintaan"

    account = models.ForeignKey(
        PortalAccount,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="akun mitra",
    )
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="partner_notifications",
        verbose_name="tenant",
    )
    kind = models.CharField("jenis", max_length=32, choices=Kind.choices)
    title = models.CharField("judul", max_length=200)
    message = models.TextField("pesan", blank=True)
    offer_id = models.BigIntegerField("penawaran", null=True, blank=True)
    request_id = models.BigIntegerField("permintaan", null=True, blank=True)
    read_at = models.DateTimeField("dibaca pada", null=True, blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)

    class Meta:
        verbose_name = "Notifikasi Portal Mitra"
        verbose_name_plural = "Notifikasi Portal Mitra"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["account", "read_at"],
                name="portal_notif_account_read",
            ),
            models.Index(
                fields=["account", "created_at"],
                name="portal_notif_account_created",
            ),
        ]

    def __str__(self):
        return f"{self.account} · {self.title}"

    @property
    def offer(self):
        """Alias integer untuk rujukan penawaran sebelum ada FK sejati."""
        return self.offer_id

    @property
    def request(self):
        """Alias integer untuk rujukan permintaan sebelum ada FK sejati."""
        return self.request_id


class PortalOffer(models.Model):
    """Penawaran kuantitas panen tenant kepada buyer yang tertaut."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draf"
        OPEN = "open", "Terbuka"
        CLOSED = "closed", "Ditutup"

    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="portal_offers",
        verbose_name="tenant",
    )
    harvest = models.ForeignKey(
        "production.HarvestRecord",
        on_delete=models.PROTECT,
        related_name="portal_offers",
        verbose_name="catatan panen",
    )
    offered_quantity_kg = models.DecimalField(
        "kuantitas ditawarkan (kg)",
        max_digits=15,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    price_per_kg = models.DecimalField(
        "harga per kg",
        max_digits=19,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    available_from = models.DateField("tersedia dari", null=True, blank=True)
    available_until = models.DateField("tersedia sampai", null=True, blank=True)
    notes = models.TextField("catatan", blank=True)
    status = models.CharField(
        "status",
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="portal_offers_created",
        verbose_name="dibuat oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)
    published_at = models.DateTimeField("diterbitkan pada", null=True, blank=True)
    closed_at = models.DateTimeField("ditutup pada", null=True, blank=True)

    class Meta:
        verbose_name = "Penawaran Portal Mitra"
        verbose_name_plural = "Penawaran Portal Mitra"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(offered_quantity_kg__gt=0),
                name="portal_offer_qty_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(price_per_kg__gt=0),
                name="portal_offer_price_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(available_from__isnull=True)
                    | models.Q(available_until__isnull=True)
                    | models.Q(available_from__lte=models.F("available_until"))
                ),
                name="portal_offer_available_range",
            ),
            models.UniqueConstraint(
                fields=["harvest"],
                condition=models.Q(status="open"),
                name="uniq_portal_offer_open_harvest",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "status"],
                name="portal_offer_tenant_status",
            ),
        ]

    def __str__(self):
        return f"Penawaran #{self.pk} · {self.offered_quantity_kg} kg"

    def _validation_errors(self):
        from production.models import HarvestRecord

        errors = {}
        if self.status not in self.Status.values:
            errors["status"] = "Status penawaran tidak valid."
        if self.offered_quantity_kg is not None and self.offered_quantity_kg <= 0:
            errors["offered_quantity_kg"] = (
                "Kuantitas ditawarkan harus lebih besar dari nol."
            )
        if self.price_per_kg is not None and self.price_per_kg <= 0:
            errors["price_per_kg"] = "Harga per kg harus lebih besar dari nol."
        if (
            self.available_from
            and self.available_until
            and self.available_from > self.available_until
        ):
            errors["available_until"] = (
                "Tanggal tersedia sampai tidak boleh sebelum tanggal tersedia dari."
            )

        harvest = (
            HarvestRecord.objects.filter(pk=self.harvest_id)
            .values("tenant_id", "quantity_kg")
            .first()
            if self.harvest_id
            else None
        )
        if self.harvest_id and harvest is None:
            errors["harvest"] = "Catatan panen tidak ditemukan."
        elif harvest is not None:
            if self.tenant_id and harvest["tenant_id"] != self.tenant_id:
                errors["harvest"] = "Catatan panen harus berasal dari tenant yang sama."
            if (
                self.offered_quantity_kg is not None
                and self.offered_quantity_kg > harvest["quantity_kg"]
            ):
                errors["offered_quantity_kg"] = (
                    "Kuantitas ditawarkan tidak boleh melebihi kuantitas panen."
                )
        return errors

    def clean(self):
        errors = self._validation_errors()
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.notes = (self.notes or "").strip()
        self.clean()
        super().save(*args, **kwargs)


class PortalRequest(models.Model):
    """Permintaan buyer atas satu penawaran panen tenant."""

    class Status(models.TextChoices):
        NEW = "new", "Baru"
        ACCEPTED = "accepted", "Diterima"
        DECLINED = "declined", "Ditolak"
        COMPLETED = "completed", "Selesai"
        CANCELLED = "cancelled", "Dibatalkan"

    offer = models.ForeignKey(
        PortalOffer,
        on_delete=models.PROTECT,
        related_name="portal_requests",
        verbose_name="penawaran",
    )
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="portal_requests",
        verbose_name="tenant",
    )
    buyer_link = models.ForeignKey(
        PartnerLink,
        on_delete=models.PROTECT,
        related_name="portal_requests",
        verbose_name="tautan buyer",
    )
    quantity_kg = models.DecimalField(
        "kuantitas (kg)",
        max_digits=15,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    message = models.TextField("pesan", blank=True)
    status = models.CharField(
        "status",
        max_length=16,
        choices=Status.choices,
        default=Status.NEW,
    )
    responded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="portal_requests_responded",
        verbose_name="ditanggapi oleh",
    )
    responded_at = models.DateTimeField("ditanggapi pada", null=True, blank=True)
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Permintaan Portal Mitra"
        verbose_name_plural = "Permintaan Portal Mitra"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity_kg__gt=0),
                name="portal_request_qty_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "status"],
                name="portal_request_tenant_status",
            ),
            models.Index(
                fields=["offer"],
                name="portal_request_offer",
            ),
        ]

    def __str__(self):
        return (
            f"Permintaan #{self.pk} · {self.quantity_kg} kg · "
            f"{self.get_status_display()}"
        )

    def _validation_errors(self):
        errors = {}
        if self.status not in self.Status.values:
            errors["status"] = "Status permintaan tidak valid."

        if self.quantity_kg is not None:
            try:
                quantity = (
                    self.quantity_kg
                    if isinstance(self.quantity_kg, Decimal)
                    else Decimal(str(self.quantity_kg))
                )
            except (InvalidOperation, TypeError, ValueError):
                errors["quantity_kg"] = "Kuantitas permintaan tidak valid."
            else:
                if not quantity.is_finite() or quantity <= 0:
                    errors["quantity_kg"] = (
                        "Kuantitas permintaan harus lebih besar dari nol."
                    )

        if self.offer_id and self.tenant_id:
            offer_tenant_id = (
                PortalOffer.objects.filter(pk=self.offer_id)
                .values_list("tenant_id", flat=True)
                .first()
            )
            if offer_tenant_id is None:
                errors["offer"] = "Penawaran tidak ditemukan."
            elif offer_tenant_id != self.tenant_id:
                errors["offer"] = "Penawaran harus berasal dari tenant yang sama."

        if self.buyer_link_id:
            link = (
                PartnerLink.objects.filter(pk=self.buyer_link_id)
                .values("tenant_id", "role")
                .first()
            )
            if link is None:
                errors["buyer_link"] = "Tautan buyer tidak ditemukan."
            else:
                if self.tenant_id and link["tenant_id"] != self.tenant_id:
                    errors["buyer_link"] = (
                        "Tautan buyer harus berasal dari tenant yang sama."
                    )
                if link["role"] != PartnerLink.Role.BUYER:
                    errors["buyer_link"] = "Tautan harus berperan buyer."
        return errors

    def clean(self):
        errors = self._validation_errors()
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.message = (self.message or "").strip()
        self.clean()
        super().save(*args, **kwargs)
