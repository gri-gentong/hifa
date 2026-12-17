from django.core.exceptions import ValidationError
from django.db import models


class TenantAuditLogQuerySet(models.QuerySet):
    """Audit bersifat append-only; operasi ubah/hapus massal ditolak."""

    def update(self, **kwargs):
        raise ValidationError("Audit trail tidak boleh diubah.")

    def delete(self):
        raise ValidationError("Audit trail tidak boleh dihapus.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Audit trail tidak boleh diubah.")

    def bulk_create(self, objs, batch_size=None, ignore_conflicts=False, update_conflicts=False,
                    update_fields=None, unique_fields=None):
        raise ValidationError("Audit trail harus ditulis satu per satu.")


class TenantAuditLog(models.Model):
    """Jejak perubahan data tenant; tetap ada walau tenant/akun dihapus."""

    class Action(models.TextChoices):
        CREATE = "create", "Buat"
        READ = "read", "Baca"
        UPDATE = "update", "Ubah"
        DELETE = "delete", "Hapus"

    class Source(models.TextChoices):
        WEB = "web", "Web"
        API = "api", "API"
        SYSTEM = "system", "Sistem"

    # Tanpa foreign key ke tenant/user agar jejak tidak ikut hilang saat data dihapus.
    tenant_key = models.PositiveBigIntegerField("kunci tenant", db_index=True)
    tenant_name = models.CharField("nama tenant", max_length=120)
    actor_key = models.PositiveBigIntegerField("kunci pelaku", null=True, blank=True, db_index=True)
    actor_label = models.CharField("pelaku", max_length=150, blank=True)
    action = models.CharField("aksi", max_length=8, choices=Action.choices)
    object_type = models.CharField("tipe objek", max_length=100)
    object_id = models.CharField("id objek", max_length=64)
    object_label = models.CharField("label objek", max_length=255, blank=True)
    before = models.JSONField("sebelum", null=True, blank=True)
    after = models.JSONField("sesudah", null=True, blank=True)
    source = models.CharField(
        "sumber", max_length=10, choices=Source.choices, default=Source.SYSTEM
    )
    request_path = models.CharField("jalur request", max_length=255, blank=True)
    created_at = models.DateTimeField("waktu", auto_now_add=True, db_index=True)

    objects = TenantAuditLogQuerySet.as_manager()

    class Meta:
        verbose_name = "Catatan audit"
        verbose_name_plural = "Riwayat perubahan"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["tenant_key", "created_at"], name="tenant_audit_key_time"),
            models.Index(
                fields=["tenant_key", "action", "created_at"], name="tenant_audit_action_time"
            ),
        ]

    def __str__(self):
        return f"{self.get_action_display()} {self.object_type}#{self.object_id}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Audit trail tidak boleh diubah.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit trail tidak boleh dihapus.")
