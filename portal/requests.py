"""Layanan permintaan Portal Mitra."""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from tenancy.models import Membership, Tenant

from .models import PartnerLink, PortalNotification, PortalOffer, PortalRequest
from .notifications import create_notification

TENANT_RESPONDER_ROLES = (
    Membership.Role.OWNER,
    Membership.Role.ADMIN,
    Membership.Role.MANAGER,
)


def _lock_tenant(tenant_id):
    return Tenant.objects.select_for_update(of=("self",)).get(pk=tenant_id)


def _parse_quantity(quantity_kg):
    try:
        quantity = (
            quantity_kg
            if isinstance(quantity_kg, Decimal)
            else Decimal(str(quantity_kg))
        )
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(
            {"quantity_kg": "Kuantitas permintaan tidak valid."}
        ) from None
    if not quantity.is_finite():
        raise ValidationError({"quantity_kg": "Kuantitas permintaan tidak valid."})
    return quantity


def _require_tenant_responder(actor, tenant_id):
    actor_pk = getattr(actor, "pk", None)
    if actor_pk is None:
        raise ValidationError("Pengguna tidak berwenang menanggapi permintaan.")
    if getattr(actor, "is_superuser", False):
        return
    allowed = Membership.objects.filter(
        user_id=actor_pk,
        tenant_id=tenant_id,
        is_active=True,
        role__in=TENANT_RESPONDER_ROLES,
    ).exists()
    if not allowed:
        raise ValidationError("Pengguna tidak berwenang menanggapi permintaan.")


def _locked_request_for_transition(request_item):
    if request_item is None or not getattr(request_item, "pk", None):
        raise ValidationError("Permintaan tidak ditemukan.")
    try:
        tenant_id = (
            PortalRequest.objects.filter(pk=request_item.pk)
            .values_list("tenant_id", flat=True)
            .get()
        )
    except PortalRequest.DoesNotExist:
        raise ValidationError("Permintaan tidak ditemukan.") from None

    _lock_tenant(tenant_id)
    try:
        return (
            PortalRequest.objects.select_for_update(of=("self",))
            .select_related("offer", "tenant", "buyer_link__account")
            .get(pk=request_item.pk)
        )
    except PortalRequest.DoesNotExist:
        raise ValidationError("Permintaan tidak ditemukan.") from None


def _notify_status_change(request_item, *, label, verb):
    if request_item.buyer_link is None or not request_item.buyer_link.is_active:
        return
    tenant_name = request_item.tenant.name
    title = (
        f"Permintaan {label} #{request_item.pk} · {tenant_name}"
    )[:200]
    message = (
        f"Permintaan {request_item.quantity_kg} kg untuk penawaran "
        f"#{request_item.offer_id} {verb} oleh {tenant_name}."
    )
    create_notification(
        account=request_item.buyer_link.account,
        tenant=request_item.tenant,
        kind=PortalNotification.Kind.REQUEST_STATUS,
        title=title,
        message=message,
        offer_id=request_item.offer_id,
        request_id=request_item.pk,
    )


def submit_request(*, offer, buyer_link, quantity_kg, message="", actor=None):
    """Kirim permintaan buyer atas penawaran terbuka pada tenant yang sama."""
    if offer is None or not getattr(offer, "pk", None):
        raise ValidationError({"offer": "Penawaran tidak ditemukan."})
    if buyer_link is None or not getattr(buyer_link, "pk", None):
        raise ValidationError({"buyer_link": "Tautan buyer tidak ditemukan."})

    with transaction.atomic():
        try:
            tenant_id = (
                PortalOffer.objects.filter(pk=offer.pk)
                .values_list("tenant_id", flat=True)
                .get()
            )
        except PortalOffer.DoesNotExist:
            raise ValidationError(
                {"offer": "Penawaran tidak ditemukan."}
            ) from None
        _lock_tenant(tenant_id)
        try:
            locked_offer = PortalOffer.objects.select_for_update(
                of=("self",)
            ).get(pk=offer.pk)
        except PortalOffer.DoesNotExist:
            raise ValidationError(
                {"offer": "Penawaran tidak ditemukan."}
            ) from None
        if locked_offer.tenant_id != tenant_id:
            raise ValidationError(
                {"offer": "Penawaran harus berasal dari tenant yang sama."}
            )
        if locked_offer.status != PortalOffer.Status.OPEN:
            raise ValidationError(
                {"offer": "Penawaran harus berstatus terbuka."}
            )

        try:
            locked_link = (
                PartnerLink.objects.select_for_update(of=("self",))
                .select_related("account")
                .get(pk=buyer_link.pk)
            )
        except PartnerLink.DoesNotExist:
            raise ValidationError(
                {"buyer_link": "Tautan buyer tidak ditemukan."}
            ) from None
        if not locked_link.is_active:
            raise ValidationError({"buyer_link": "Tautan buyer tidak aktif."})
        if locked_link.role != PartnerLink.Role.BUYER:
            raise ValidationError({"buyer_link": "Tautan harus berperan buyer."})
        if locked_link.tenant_id != locked_offer.tenant_id:
            raise ValidationError(
                {
                    "buyer_link": (
                        "Tautan buyer harus berasal dari tenant yang sama."
                    )
                }
            )
        if actor is not None:
            actor_pk = getattr(actor, "pk", None)
            if actor_pk is None or actor_pk != locked_link.account.user_id:
                raise ValidationError(
                    {"actor": "Pengguna tidak sesuai dengan akun tautan buyer."}
                )

        quantity = _parse_quantity(quantity_kg)
        if quantity <= 0:
            raise ValidationError(
                {
                    "quantity_kg": (
                        "Kuantitas permintaan harus lebih besar dari nol."
                    )
                }
            )
        if quantity > locked_offer.offered_quantity_kg:
            raise ValidationError(
                {
                    "quantity_kg": (
                        "Kuantitas permintaan tidak boleh melebihi "
                        "kuantitas penawaran."
                    )
                }
            )

        request_item = PortalRequest(
            offer=locked_offer,
            tenant_id=locked_offer.tenant_id,
            buyer_link=locked_link,
            quantity_kg=quantity,
            message=(message or "").strip(),
            status=PortalRequest.Status.NEW,
        )
        request_item.full_clean()
        request_item.save()
    return request_item


def _tenant_transition(
    request_item,
    *,
    actor,
    allowed_status,
    new_status,
    label,
    verb,
):
    with transaction.atomic():
        locked = _locked_request_for_transition(request_item)
        _require_tenant_responder(actor, locked.tenant_id)
        if locked.status not in allowed_status:
            raise ValidationError("Status permintaan tidak dapat diubah.")
        locked.status = new_status
        locked.responded_by = actor
        locked.responded_at = timezone.now()
        locked.save(
            update_fields=[
                "status",
                "responded_by",
                "responded_at",
                "updated_at",
            ]
        )
        _notify_status_change(locked, label=label, verb=verb)
    return locked


def accept_request(request_item, *, actor):
    """Terima permintaan berstatus baru oleh staf tenant berwenang."""
    return _tenant_transition(
        request_item,
        actor=actor,
        allowed_status=(PortalRequest.Status.NEW,),
        new_status=PortalRequest.Status.ACCEPTED,
        label="diterima",
        verb="diterima",
    )


def decline_request(request_item, *, actor):
    """Tolak permintaan berstatus baru oleh staf tenant berwenang."""
    return _tenant_transition(
        request_item,
        actor=actor,
        allowed_status=(PortalRequest.Status.NEW,),
        new_status=PortalRequest.Status.DECLINED,
        label="ditolak",
        verb="ditolak",
    )


def complete_request(request_item, *, actor):
    """Selesaikan permintaan yang sudah diterima oleh staf tenant berwenang."""
    return _tenant_transition(
        request_item,
        actor=actor,
        allowed_status=(PortalRequest.Status.ACCEPTED,),
        new_status=PortalRequest.Status.COMPLETED,
        label="selesai",
        verb="diselesaikan",
    )


def cancel_request(request_item, *, actor):
    """Batalkan permintaan oleh akun pemilik tautan buyer tanpa notifikasi."""
    with transaction.atomic():
        locked = _locked_request_for_transition(request_item)
        if not locked.buyer_link.is_active:
            raise ValidationError("Tautan buyer tidak aktif.")
        actor_pk = getattr(actor, "pk", None)
        if actor_pk is None or actor_pk != locked.buyer_link.account.user_id:
            raise ValidationError(
                "Hanya akun tautan buyer yang dapat membatalkan permintaan."
            )
        if locked.status not in (
            PortalRequest.Status.NEW,
            PortalRequest.Status.ACCEPTED,
        ):
            raise ValidationError("Status permintaan tidak dapat diubah.")
        locked.status = PortalRequest.Status.CANCELLED
        locked.save(update_fields=["status", "updated_at"])
    return locked
