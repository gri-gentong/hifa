"""View publik penerimaan undangan Portal Mitra."""

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from portal.forms import PartnerRegistrationForm
from portal.models import PartnerInvitation, PartnerLink
from portal.partners import accept_partner_invitation

User = get_user_model()


def _record(invitation):
    if invitation.role == PartnerLink.Role.BUYER:
        return invitation.customer
    return invitation.supplier


def _invitation_context(invitation):
    return {
        "invitation": invitation,
        "tenant": invitation.tenant,
        "role_label": invitation.get_role_display(),
        "record": _record(invitation),
    }


def _invalid_response(request, *, message, status=200, invitation=None):
    context = {"message": message, "invitation": invitation}
    if invitation is not None:
        context.update(_invitation_context(invitation))
    return render(request, "portal/invitation_invalid.html", context, status=status)


def _mark_expired_if_needed(invitation):
    if (
        invitation.status == PartnerInvitation.Status.PENDING
        and invitation.expires_at <= timezone.now()
    ):
        invitation.status = PartnerInvitation.Status.EXPIRED
        invitation.save(update_fields=["status"])


def invitation_detail(request, token):
    invitation = (
        PartnerInvitation.objects.select_related(
            "tenant", "customer", "supplier", "accepted_by"
        )
        .filter(token=token)
        .first()
    )
    if invitation is None:
        return _invalid_response(
            request,
            message="Undangan tidak ditemukan.",
            status=404,
        )

    _mark_expired_if_needed(invitation)
    if invitation.status != PartnerInvitation.Status.PENDING:
        if invitation.status == PartnerInvitation.Status.EXPIRED:
            message = "Undangan ini sudah kedaluwarsa."
        elif invitation.status == PartnerInvitation.Status.CANCELLED:
            message = "Undangan ini sudah dibatalkan."
        elif invitation.status == PartnerInvitation.Status.ACCEPTED:
            message = "Undangan ini sudah diterima."
        else:
            message = "Undangan ini tidak berlaku."
        return _invalid_response(
            request,
            message=message,
            invitation=invitation,
        )

    existing_user = User.objects.filter(email__iexact=invitation.email).first()
    if existing_user is not None:
        if request.user.is_authenticated:
            if (
                request.user.pk == existing_user.pk
                and (request.user.email or "").strip().lower() == invitation.email.lower()
            ):
                try:
                    accept_partner_invitation(
                        token=invitation.token,
                        user=request.user,
                    )
                except ValueError as error:
                    return _invalid_response(
                        request,
                        message=str(error),
                        invitation=invitation,
                    )
                messages.success(request, "Undangan mitra berhasil diterima.")
                return redirect("portal-home")
            return _invalid_response(
                request,
                message=(
                    "Anda masuk dengan akun yang berbeda dari email undangan. "
                    "Keluar terlebih dahulu lalu buka kembali tautan undangan ini."
                ),
                status=403,
                invitation=invitation,
            )

        login_url = f"{reverse('login')}?{urlencode({'next': request.path})}"
        if request.method == "POST":
            return redirect(login_url)
        context = {
            **_invitation_context(invitation),
            "login_url": login_url,
            "next_url": request.path,
        }
        return render(request, "portal/invitation.html", context)

    if request.user.is_authenticated:
        return _invalid_response(
            request,
            message=(
                "Anda masuk dengan akun yang berbeda dari email undangan. "
                "Keluar terlebih dahulu lalu buka kembali tautan undangan ini."
            ),
            status=403,
            invitation=invitation,
        )

    form = PartnerRegistrationForm(
        request.POST if request.method == "POST" else None,
        email=invitation.email,
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                locked = (
                    PartnerInvitation.objects.select_for_update(of=("self",))
                    .select_related("tenant", "customer", "supplier")
                    .get(pk=invitation.pk)
                )
                if (
                    locked.status != PartnerInvitation.Status.PENDING
                    or locked.expires_at <= timezone.now()
                ):
                    raise ValueError("Undangan sudah tidak berlaku.")
                if User.objects.filter(email__iexact=locked.email).exists():
                    raise ValueError(
                        "Email ini sudah terdaftar. Silakan masuk melalui tautan login."
                    )
                user = User.objects.create_user(
                    email=locked.email,
                    password=form.cleaned_data["password1"],
                )
                accept_partner_invitation(
                    token=locked.token,
                    user=user,
                    display_name=form.cleaned_data["display_name"],
                )
        except (ValueError, IntegrityError) as error:
            invitation.refresh_from_db()
            if (
                invitation.status == PartnerInvitation.Status.PENDING
                and invitation.expires_at <= timezone.now()
            ):
                invitation.status = PartnerInvitation.Status.EXPIRED
                invitation.save(update_fields=["status"])
            if invitation.status != PartnerInvitation.Status.PENDING:
                message = str(error)
                if invitation.status == PartnerInvitation.Status.EXPIRED:
                    message = "Undangan ini sudah kedaluwarsa."
                return _invalid_response(
                    request,
                    message=message,
                    invitation=invitation,
                )
            form.add_error(
                None,
                "Pendaftaran belum berhasil. Periksa kembali data lalu coba lagi.",
            )
            if isinstance(error, ValueError):
                form.add_error(None, str(error))
            context = {**_invitation_context(invitation), "form": form}
            return render(request, "portal/invitation_register.html", context)
        login(request, user)
        messages.success(
            request,
            "Akun mitra berhasil dibuat dan undangan telah diterima.",
        )
        return redirect("portal-home")

    context = {**_invitation_context(invitation), "form": form}
    return render(request, "portal/invitation_register.html", context)
