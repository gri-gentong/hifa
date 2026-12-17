from django.conf import settings
from django.db import models
from django.utils import timezone


class Membership(models.Model):
    """Keanggotaan pengguna dalam satu tenant beserta perannya."""

    class Role(models.TextChoices):
        OWNER = "owner", "Pemilik"
        ADMIN = "admin", "Administrator"
        MANAGER = "manager", "Manajer"
        OPERATOR = "operator", "Operator"
        VIEWER = "viewer", "Pembaca"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tenant_memberships",
        verbose_name="pengguna",
    )
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.CASCADE,
        related_name="memberships",
        verbose_name="tenant",
    )
    role = models.CharField("peran", max_length=16, choices=Role.choices, default=Role.OPERATOR)
    is_active = models.BooleanField("aktif", default=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tenant_invitations",
        verbose_name="diundang oleh",
    )
    joined_at = models.DateTimeField("bergabung", default=timezone.now)

    class Meta:
        verbose_name = "Anggota tenant"
        verbose_name_plural = "Anggota tenant"
        constraints = [
            models.UniqueConstraint(fields=["user", "tenant"], name="uniq_tenant_membership"),
        ]
        indexes = [models.Index(fields=["tenant", "is_active"], name="membership_tenant_active_idx")]
        ordering = ["user__email"]

    def __str__(self):
        return f"{self.user} — {self.tenant} ({self.get_role_display()})"
