"""Layanan penawaran Portal Mitra."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from production.models import HarvestRecord
from tenancy.models import Tenant

from .models import PartnerLink, PortalAccount, PortalNotification, PortalOffer
from .notifications import create_notification


def _lock_tenant(tenant_id):
    return Tenant.objects.select_for_update(of=("self",)).get(pk=tenant_id)


def _lock_harvest(harvest_id):
    return HarvestRecord.objects.select_for_update(of=("self",)).get(pk=harvest_id)


def _lock_offer(offer_id):
    return PortalOffer.objects.select_for_update(of=("self",)).get(pk=offer_id)


def _notify_buyers(offer, *, updated=False):
    """Buat satu notifikasi per akun buyer aktif dengan tautan ke tenant penawaran."""
    message = (
        f"{offer.offered_quantity_kg} kg @ Rp {offer.price_per_kg}/kg "
        f"dari {offer.tenant.name}."
    )
    title = (
        f"{'Penawaran diperbarui' if updated else 'Penawaran baru'} "
        f"#{offer.pk} · {offer.tenant.name}"
    )[:200]
    account_ids = list(
        PartnerLink.objects.filter(
            tenant_id=offer.tenant_id,
            role=PartnerLink.Role.BUYER,
            is_active=True,
        )
        .values_list("account_id", flat=True)
        .distinct()
        .order_by("account_id")
    )
    if not account_ids:
        return
    if updated:
        PortalNotification.objects.filter(
            tenant_id=offer.tenant_id,
            kind=PortalNotification.Kind.OFFER_PUBLISHED,
            offer_id=offer.pk,
            account_id__in=account_ids,
        ).update(title=title, message=message, read_at=None, created_at=timezone.now())

    already_notified = set(
        PortalNotification.objects.filter(
            tenant_id=offer.tenant_id,
            kind=PortalNotification.Kind.OFFER_PUBLISHED,
            offer_id=offer.pk,
            account_id__in=account_ids,
        ).values_list("account_id", flat=True)
    )
    accounts = (
        PortalAccount.objects.filter(pk__in=account_ids)
        .exclude(pk__in=already_notified)
        .order_by("pk")
    )
    for account in accounts:
        create_notification(
            account=account,
            tenant=offer.tenant,
            kind=PortalNotification.Kind.OFFER_PUBLISHED,
            title=title,
            message=message,
            offer_id=offer.pk,
        )


def create_offer(
    *,
    tenant,
    harvest,
    offered_quantity_kg,
    price_per_kg,
    available_from=None,
    available_until=None,
    notes="",
    actor=None,
) -> PortalOffer:
    """Buat penawaran draf untuk satu catatan panen tenant yang sama."""
    with transaction.atomic():
        _lock_tenant(tenant.pk)
        if harvest.tenant_id != tenant.pk:
            raise ValidationError(
                {"harvest": "Catatan panen harus berasal dari tenant yang sama."}
            )
        _lock_harvest(harvest.pk)
        offer = PortalOffer(
            tenant=tenant,
            harvest=harvest,
            offered_quantity_kg=offered_quantity_kg,
            price_per_kg=price_per_kg,
            available_from=available_from,
            available_until=available_until,
            notes=notes or "",
            status=PortalOffer.Status.DRAFT,
            created_by=actor,
        )
        offer.full_clean()
        offer.save()
    return offer


def update_offer(
    offer,
    *,
    offered_quantity_kg,
    price_per_kg,
    available_from=None,
    available_until=None,
    notes="",
) -> PortalOffer:
    """Ubah penawaran draf atau terbuka; penawaran ditutup tidak dapat diubah."""
    with transaction.atomic():
        _lock_tenant(offer.tenant_id)
        _lock_harvest(offer.harvest_id)
        locked = _lock_offer(offer.pk)
        if locked.status == PortalOffer.Status.CLOSED:
            raise ValidationError("Penawaran yang ditutup tidak dapat diubah.")
        locked.offered_quantity_kg = offered_quantity_kg
        locked.price_per_kg = price_per_kg
        locked.available_from = available_from
        locked.available_until = available_until
        locked.notes = notes or ""
        locked.full_clean()
        locked.save()
        if locked.status == PortalOffer.Status.OPEN:
            _notify_buyers(locked, updated=True)
    return locked


def publish_offer(offer, *, actor=None) -> PortalOffer:
    """Terbitkan draf sekali, kunci panen, dan kirim notifikasi ke buyer unik."""
    with transaction.atomic():
        _lock_tenant(offer.tenant_id)
        _lock_harvest(offer.harvest_id)
        locked = _lock_offer(offer.pk)
        if locked.status != PortalOffer.Status.DRAFT:
            raise ValidationError("Hanya penawaran draf yang dapat diterbitkan.")
        if PortalOffer.objects.filter(
            harvest_id=locked.harvest_id,
            status=PortalOffer.Status.OPEN,
        ).exists():
            raise ValidationError(
                "Sudah ada penawaran terbuka untuk catatan panen ini."
            )
        locked.full_clean()
        locked.status = PortalOffer.Status.OPEN
        locked.published_at = timezone.now()
        try:
            with transaction.atomic():
                locked.save(update_fields=["status", "published_at", "updated_at"])
        except IntegrityError:
            raise ValidationError(
                "Sudah ada penawaran terbuka untuk catatan panen ini."
            ) from None
        _notify_buyers(locked)
    return locked


def close_offer(offer, *, actor=None) -> PortalOffer:
    """Tutup penawaran terbuka; draf dan penawaran ditutup ditolak."""
    with transaction.atomic():
        _lock_tenant(offer.tenant_id)
        _lock_harvest(offer.harvest_id)
        locked = _lock_offer(offer.pk)
        if locked.status != PortalOffer.Status.OPEN:
            raise ValidationError("Hanya penawaran terbuka yang dapat ditutup.")
        locked.status = PortalOffer.Status.CLOSED
        locked.closed_at = timezone.now()
        locked.save(update_fields=["status", "closed_at", "updated_at"])
    return locked


def buyer_visible_offers(account) -> QuerySet[PortalOffer]:
    """Penawaran non-draf pada tenant dengan tautan buyer aktif milik akun ini."""
    if account is None or not getattr(account, "pk", None):
        return PortalOffer.objects.none()
    active_tenant_ids = PartnerLink.objects.filter(
        account=account,
        role=PartnerLink.Role.BUYER,
        is_active=True,
    ).values("tenant_id")
    today = timezone.localdate()
    available_open_offer = (
        Q(status=PortalOffer.Status.OPEN)
        & (Q(available_from__isnull=True) | Q(available_from__lte=today))
        & (Q(available_until__isnull=True) | Q(available_until__gte=today))
    )
    return (
        PortalOffer.objects.filter(
            tenant_id__in=active_tenant_ids,
        )
        .filter(available_open_offer | Q(status=PortalOffer.Status.CLOSED))
        .select_related("tenant", "harvest", "harvest__variety")
        .order_by("-created_at", "-id")
    )
