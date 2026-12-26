"""Layanan notifikasi in-app Portal Mitra."""

from django.db import transaction
from django.utils import timezone

from .models import PortalNotification


def create_notification(
    *, account, tenant, kind, title, message, offer_id=None, request_id=None
):
    """Buat satu notifikasi untuk akun mitra pada tenant tertentu."""
    if kind not in PortalNotification.Kind.values:
        raise ValueError("Jenis notifikasi tidak valid.")
    return PortalNotification.objects.create(
        account=account,
        tenant=tenant,
        kind=kind,
        title=title,
        message=message,
        offer_id=offer_id,
        request_id=request_id,
    )


def mark_notification_read(notification, *, account):
    """Tandai notifikasi milik akun ini sudah dibaca secara idempoten."""
    if notification.account_id != account.pk:
        raise ValueError("Notifikasi bukan milik akun ini.")
    if notification.read_at is None:
        with transaction.atomic():
            locked = (
                PortalNotification.objects.select_for_update()
                .filter(pk=notification.pk, account=account, read_at__isnull=True)
                .first()
            )
            if locked is not None:
                locked.read_at = timezone.now()
                locked.save(update_fields=["read_at"])
                notification.read_at = locked.read_at
    return notification


def unread_notification_count(account):
    """Jumlah notifikasi belum dibaca milik satu akun mitra."""
    return PortalNotification.objects.filter(
        account=account, read_at__isnull=True
    ).count()
