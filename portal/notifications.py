"""Layanan notifikasi in-app Portal Mitra."""

from django.db import transaction
from django.utils import timezone

from .models import PartnerLink, PortalNotification


def active_buyer_notifications(account):
    """Query notifikasi milik akun pada tenant dengan tautan buyer aktif."""
    if account is None or not getattr(account, "pk", None):
        return PortalNotification.objects.none()
    active_tenant_ids = PartnerLink.objects.filter(
        account=account,
        role=PartnerLink.Role.BUYER,
        is_active=True,
    ).values("tenant_id")
    return PortalNotification.objects.filter(
        account=account,
        tenant_id__in=active_tenant_ids,
    )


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
    if (
        account is None
        or notification.account_id != getattr(account, "pk", None)
    ):
        raise ValueError("Notifikasi bukan milik akun ini.")
    scoped = active_buyer_notifications(account)
    if not scoped.filter(pk=notification.pk).exists():
        raise ValueError("Tautan buyer tidak aktif.")
    if notification.read_at is None:
        with transaction.atomic():
            locked = (
                scoped.select_for_update()
                .filter(pk=notification.pk, read_at__isnull=True)
                .first()
            )
            if locked is not None:
                locked.read_at = timezone.now()
                locked.save(update_fields=["read_at"])
                notification.read_at = locked.read_at
    return notification


def unread_notification_count(account):
    """Jumlah notifikasi belum dibaca milik satu akun mitra."""
    return active_buyer_notifications(account).filter(
        read_at__isnull=True
    ).count()
