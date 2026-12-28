"""Layanan undangan, penerimaan, dan pengelolaan tautan mitra."""

import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from tenancy.models import Tenant
from tenancy.validators import validate_email_address

from .models import PartnerInvitation, PartnerLink, PortalAccount

INVITATION_TTL = timedelta(days=7)


class PartnerInvitationEmailError(RuntimeError):
    """Email gagal dikirim setelah undangan tersimpan dan dapat dicoba ulang."""

    def __init__(self, invitation_id):
        self.invitation_id = invitation_id
        super().__init__("Email undangan gagal dikirim.")


def _normalize_email(email):
    normalized = (email or "").strip().lower()
    if not normalized:
        raise ValueError("Email wajib diisi.")
    try:
        validate_email_address(normalized)
    except ValidationError as error:
        raise ValueError(error.messages[0]) from None
    return normalized


def _resolve_record(*, tenant, role, customer, supplier):
    if tenant is None:
        raise ValueError("Tenant wajib diisi.")
    if role == PartnerLink.Role.BUYER:
        if customer is None or supplier is not None:
            raise ValueError("Tautan buyer wajib memilih satu pelanggan.")
        record = customer
        label = "Pelanggan"
    elif role == PartnerLink.Role.SUPPLIER:
        if supplier is None or customer is not None:
            raise ValueError("Tautan supplier wajib memilih satu pemasok.")
        record = supplier
        label = "Pemasok"
    else:
        raise ValueError("Peran tautan tidak valid.")
    if record.tenant_id != tenant.pk:
        raise ValueError(f"{label} harus berasal dari tenant yang sama.")
    if not record.is_active:
        raise ValueError(f"{label} tidak aktif.")
    return record


def _record_filter(role, customer, supplier):
    if role == PartnerLink.Role.BUYER:
        return {"customer": customer}
    return {"supplier": supplier}


def _record_name(invitation):
    record = invitation.customer if invitation.role == PartnerLink.Role.BUYER else invitation.supplier
    return str(record) if record is not None else ""


def _resolve_accept_url(accept_url, invitation):
    if callable(accept_url):
        return accept_url(invitation)
    return accept_url


def _send_invitation_email(invitation, accept_url):
    message = render_to_string(
        "portal/emails/partner_invitation.txt",
        {
            "invitation": invitation,
            "tenant": invitation.tenant,
            "role_label": invitation.get_role_display(),
            "record_name": _record_name(invitation),
            "accept_url": accept_url,
            "expires_days": INVITATION_TTL.days,
        },
    )
    send_mail(
        subject=f"Undangan Portal Mitra {invitation.tenant.name}",
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[invitation.email],
        fail_silently=False,
    )


def _deliver_invitation_email(invitation, accept_url):
    try:
        _send_invitation_email(invitation, _resolve_accept_url(accept_url, invitation))
    except Exception as error:
        raise PartnerInvitationEmailError(invitation.pk) from error


def _has_active_link(*, tenant, role, email, customer, supplier):
    filters = {
        "tenant": tenant,
        "role": role,
        "is_active": True,
        "account__user__email__iexact": email,
        **_record_filter(role, customer, supplier),
    }
    return PartnerLink.objects.filter(**filters).exists()


def invite_partner(
    *,
    tenant,
    role,
    customer=None,
    supplier=None,
    email,
    invited_by,
    accept_url,
):
    normalized_email = _normalize_email(email)
    _resolve_record(
        tenant=tenant,
        role=role,
        customer=customer,
        supplier=supplier,
    )
    record_filter = _record_filter(role, customer, supplier)

    with transaction.atomic():
        Tenant.objects.select_for_update(of=("self",)).get(pk=tenant.pk)
        if _has_active_link(
            tenant=tenant,
            role=role,
            email=normalized_email,
            customer=customer,
            supplier=supplier,
        ):
            raise ValueError(
                "Email ini sudah memiliki tautan aktif pada record tersebut."
            )
        PartnerInvitation.objects.filter(
            tenant=tenant,
            role=role,
            email=normalized_email,
            status=PartnerInvitation.Status.PENDING,
            **record_filter,
        ).update(status=PartnerInvitation.Status.CANCELLED)
        invitation = PartnerInvitation.objects.create(
            tenant=tenant,
            role=role,
            customer=customer if role == PartnerLink.Role.BUYER else None,
            supplier=supplier if role == PartnerLink.Role.SUPPLIER else None,
            email=normalized_email,
            token=uuid.uuid4(),
            status=PartnerInvitation.Status.PENDING,
            expires_at=timezone.now() + INVITATION_TTL,
            invited_by=invited_by,
        )

    _deliver_invitation_email(invitation, accept_url)
    return invitation


def resend_partner_invitation(invitation, *, accept_url):
    with transaction.atomic():
        Tenant.objects.select_for_update(of=("self",)).get(
            pk=invitation.tenant_id
        )
        locked = (
            PartnerInvitation.objects.select_for_update(of=("self",))
            .select_related("tenant", "customer", "supplier")
            .get(pk=invitation.pk)
        )
        if locked.status == PartnerInvitation.Status.ACCEPTED:
            raise ValueError("Undangan yang sudah diterima tidak dapat dikirim ulang.")
        if locked.status == PartnerInvitation.Status.CANCELLED:
            raise ValueError("Undangan yang sudah dibatalkan tidak dapat dikirim ulang.")
        if _has_active_link(
            tenant=locked.tenant,
            role=locked.role,
            email=locked.email,
            customer=locked.customer,
            supplier=locked.supplier,
        ):
            raise ValueError(
                "Email ini sudah memiliki tautan aktif pada record tersebut."
            )
        _resolve_record(
            tenant=locked.tenant,
            role=locked.role,
            customer=locked.customer,
            supplier=locked.supplier,
        )
        PartnerInvitation.objects.filter(
            tenant=locked.tenant,
            role=locked.role,
            email=locked.email,
            status=PartnerInvitation.Status.PENDING,
            **_record_filter(locked.role, locked.customer, locked.supplier),
        ).exclude(pk=locked.pk).update(status=PartnerInvitation.Status.CANCELLED)
        locked.status = PartnerInvitation.Status.PENDING
        locked.token = uuid.uuid4()
        locked.expires_at = timezone.now() + INVITATION_TTL
        locked.save(update_fields=["status", "token", "expires_at"])

    _deliver_invitation_email(locked, accept_url)
    invitation.refresh_from_db()
    return invitation


def cancel_partner_invitation(invitation):
    with transaction.atomic():
        locked = PartnerInvitation.objects.select_for_update(of=("self",)).get(
            pk=invitation.pk
        )
        if locked.status == PartnerInvitation.Status.ACCEPTED:
            raise ValueError("Undangan yang sudah diterima tidak dapat dibatalkan.")
        if locked.status in (
            PartnerInvitation.Status.PENDING,
            PartnerInvitation.Status.EXPIRED,
        ):
            locked.status = PartnerInvitation.Status.CANCELLED
            locked.save(update_fields=["status"])
    invitation.refresh_from_db()
    return invitation


def accept_partner_invitation(*, token, user, display_name=""):
    if user is None or not getattr(user, "pk", None):
        raise ValueError("Akun pengguna wajib diisi.")
    if not getattr(user, "is_active", False):
        raise ValueError("Akun pengguna tidak aktif.")

    User = get_user_model()
    expired_message = None
    link = None

    with transaction.atomic():
        User.objects.select_for_update(of=("self",)).get(pk=user.pk)
        try:
            invitation = (
                PartnerInvitation.objects.select_for_update(of=("self",))
                .select_related("tenant", "customer", "supplier")
                .get(token=token)
            )
        except (
            PartnerInvitation.DoesNotExist,
            ValidationError,
            ValueError,
            TypeError,
        ):
            raise ValueError("Undangan tidak ditemukan.") from None

        now = timezone.now()
        if invitation.status == PartnerInvitation.Status.ACCEPTED:
            raise ValueError("Undangan sudah diterima.")
        if invitation.status == PartnerInvitation.Status.CANCELLED:
            raise ValueError("Undangan sudah dibatalkan.")
        if invitation.status == PartnerInvitation.Status.EXPIRED or (
            invitation.expires_at <= now
        ):
            if invitation.status != PartnerInvitation.Status.EXPIRED:
                invitation.status = PartnerInvitation.Status.EXPIRED
                invitation.save(update_fields=["status"])
            expired_message = "Undangan sudah kedaluwarsa."
        elif invitation.status != PartnerInvitation.Status.PENDING:
            raise ValueError("Undangan tidak berlaku.")
        else:
            if (user.email or "").strip().lower() != invitation.email.lower():
                raise ValueError("Email akun tidak sesuai dengan undangan.")

            record = (
                invitation.customer
                if invitation.role == PartnerLink.Role.BUYER
                else invitation.supplier
            )
            label = "Pelanggan" if invitation.role == PartnerLink.Role.BUYER else "Pemasok"
            if record is None or record.tenant_id != invitation.tenant_id:
                raise ValueError(f"{label} undangan tidak valid.")
            if not record.is_active:
                raise ValueError(f"{label} undangan tidak aktif.")

            account = (
                PortalAccount.objects.select_for_update(of=("self",))
                .filter(user=user)
                .first()
            )
            cleaned_name = (display_name or "").strip()[:150]
            if account is None:
                fallback_name = (
                    (user.get_full_name() or "").strip() or user.email
                )[:150]
                account = PortalAccount.objects.create(
                    user=user,
                    display_name=cleaned_name or fallback_name,
                )
            elif cleaned_name and not account.display_name:
                account.display_name = cleaned_name
                account.save(update_fields=["display_name", "updated_at"])

            link_filters = {
                "tenant": invitation.tenant,
                "account": account,
                "role": invitation.role,
                **_record_filter(
                    invitation.role,
                    invitation.customer,
                    invitation.supplier,
                ),
            }
            link = (
                PartnerLink.objects.select_for_update(of=("self",))
                .filter(**link_filters)
                .first()
            )
            if link is None:
                link = PartnerLink.objects.create(
                    tenant=invitation.tenant,
                    account=account,
                    role=invitation.role,
                    customer=(
                        invitation.customer
                        if invitation.role == PartnerLink.Role.BUYER
                        else None
                    ),
                    supplier=(
                        invitation.supplier
                        if invitation.role == PartnerLink.Role.SUPPLIER
                        else None
                    ),
                    is_active=True,
                    accepted_at=now,
                )
            else:
                link.is_active = True
                link.revoked_at = None
                if link.accepted_at is None:
                    link.accepted_at = now
                link.save(
                    update_fields=[
                        "is_active",
                        "revoked_at",
                        "accepted_at",
                        "updated_at",
                    ]
                )

            invitation.status = PartnerInvitation.Status.ACCEPTED
            invitation.accepted_at = now
            invitation.accepted_by = user
            invitation.save(
                update_fields=["status", "accepted_at", "accepted_by"]
            )

    if expired_message is not None:
        raise ValueError(expired_message)
    return link


def revoke_partner_link(link):
    with transaction.atomic():
        locked = PartnerLink.objects.select_for_update(of=("self",)).get(pk=link.pk)
        changed = False
        if locked.is_active:
            locked.is_active = False
            changed = True
        if locked.revoked_at is None:
            locked.revoked_at = timezone.now()
            changed = True
        if changed:
            locked.save(update_fields=["is_active", "revoked_at", "updated_at"])
    link.refresh_from_db()
    return link


def reactivate_partner_link(link):
    with transaction.atomic():
        locked = (
            PartnerLink.objects.select_for_update(of=("self",))
            .select_related("customer", "supplier")
            .get(pk=link.pk)
        )
        if not locked.is_active:
            record = (
                locked.customer
                if locked.role == PartnerLink.Role.BUYER
                else locked.supplier
            )
            label = (
                "Pelanggan" if locked.role == PartnerLink.Role.BUYER else "Pemasok"
            )
            if record is None or record.tenant_id != locked.tenant_id:
                raise ValueError(f"{label} tautan tidak valid.")
            if not record.is_active:
                raise ValueError(f"{label} tidak aktif.")
            locked.is_active = True
            locked.revoked_at = None
            if locked.accepted_at is None:
                locked.accepted_at = timezone.now()
            locked.save(
                update_fields=[
                    "is_active",
                    "revoked_at",
                    "accepted_at",
                    "updated_at",
                ]
            )
    link.refresh_from_db()
    return link
