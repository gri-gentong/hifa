from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from ..validators import validate_email_address
from .catalog import Subscription


class Tenant(models.Model):
    """Ruang kerja (usaha) milik pelanggan Hifa."""

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu tinjauan"
        ACTIVE = "active", "Aktif"
        SUSPENDED = "suspended", "Ditangguhkan"
        REJECTED = "rejected", "Ditolak"
        ARCHIVED = "archived", "Arsip"

    name = models.CharField("nama usaha", max_length=120)
    slug = models.SlugField("alamat tenant", max_length=50, unique=True)
    status = models.CharField(
        "status", max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    email = models.CharField(
        "email usaha", max_length=254, blank=True, validators=[validate_email_address]
    )
    phone = models.CharField("nomor telepon", max_length=30, blank=True)
    address = models.TextField("alamat usaha", blank=True)
    email_verified_at = models.DateTimeField("email terverifikasi", null=True, blank=True)
    review_note = models.TextField("catatan tinjauan", blank=True)
    reviewed_at = models.DateTimeField("ditinjau pada", null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tenant_reviews",
        verbose_name="ditinjau oleh",
    )
    created_at = models.DateTimeField("dibuat", default=timezone.now)
    updated_at = models.DateTimeField("diperbarui", auto_now=True)

    class Meta:
        verbose_name = "Tenant"
        verbose_name_plural = "Tenant"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("dashboard")

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    @property
    def current_subscription(self):
        return (
            self.subscriptions.filter(
                status__in=[Subscription.Status.ACTIVE, Subscription.Status.TRIALING]
            )
            .select_related("plan")
            .order_by("-started_at", "-id")
            .first()
        )

    @property
    def latest_subscription(self):
        return next(iter(self.subscriptions.all()), None)
