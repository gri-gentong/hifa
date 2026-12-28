"""Halaman pengelolaan mitra dan undangan di sisi tenant."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.access import portal_manage_required, portal_manage_write_required
from portal.forms import OfferForm, PartnerInviteForm
from portal.models import PartnerInvitation, PartnerLink, PortalOffer
from portal.offers import (
    close_offer,
    create_offer,
    publish_offer,
    update_offer,
)
from portal.partners import (
    PartnerInvitationEmailError,
    cancel_partner_invitation,
    invite_partner,
    reactivate_partner_link,
    resend_partner_invitation,
    revoke_partner_link,
)
from production.models import HarvestRecord
from tenancy.services import feature_enabled

from .common import manage_context

LINK_STATUS_META = {
    True: ("Aktif", "success", "check"),
    False: ("Dicabut", "danger", "close"),
}

INVITATION_STATUS_META = {
    PartnerInvitation.Status.PENDING: ("Menunggu", "warning", "clock"),
    PartnerInvitation.Status.ACCEPTED: ("Diterima", "success", "check"),
    PartnerInvitation.Status.CANCELLED: ("Dibatalkan", "danger", "close"),
    PartnerInvitation.Status.EXPIRED: ("Kedaluwarsa", "danger", "clock"),
}

OFFER_STATUS_META = {
    PortalOffer.Status.DRAFT: ("Draf", "info", "clock"),
    PortalOffer.Status.OPEN: ("Terbuka", "success", "check"),
    PortalOffer.Status.CLOSED: ("Ditutup", "danger", "close"),
}


def _decorate_offer(offer):
    label, tone, icon = OFFER_STATUS_META.get(
        offer.status, (offer.get_status_display(), "info", "clock")
    )
    offer.status_label = label
    offer.status_tone = tone
    offer.status_icon = icon
    return offer


def _validation_error_text(error):
    if hasattr(error, "message_dict"):
        parts = [
            message
            for messages_list in error.message_dict.values()
            for message in messages_list
        ]
        return " ".join(parts)
    return " ".join(error.messages)


def _add_service_errors(form, error):
    if hasattr(error, "message_dict"):
        for field_name, messages_list in error.message_dict.items():
            target = field_name if field_name in form.fields else None
            for message in messages_list:
                form.add_error(target, message)
        return
    for message in error.messages:
        form.add_error(None, message)


def accept_url_builder(request):
    """Bangun tautan penerimaan absolut memakai token undangan yang berlaku."""

    def build(invitation):
        return request.build_absolute_uri(
            reverse("portal-invitation", kwargs={"token": invitation.token})
        )

    return build


def _decorate_link(link):
    label, tone, icon = LINK_STATUS_META.get(link.is_active, ("Aktif", "success", "check"))
    link.status_label = label
    link.status_tone = tone
    link.status_icon = icon
    link.record = link.customer if link.role == PartnerLink.Role.BUYER else link.supplier
    link.record_id = (
        link.customer_id if link.role == PartnerLink.Role.BUYER else link.supplier_id
    )
    return link


def _decorate_invitation(invitation):
    label, tone, icon = INVITATION_STATUS_META.get(
        invitation.status, (invitation.get_status_display(), "info", "clock")
    )
    invitation.status_label = label
    invitation.status_tone = tone
    invitation.status_icon = icon
    invitation.record = (
        invitation.customer
        if invitation.role == PartnerInvitation.Role.BUYER
        else invitation.supplier
    )
    invitation.record_id = (
        invitation.customer_id
        if invitation.role == PartnerInvitation.Role.BUYER
        else invitation.supplier_id
    )
    return invitation


@portal_manage_required
def manage_home(request):
    return render(
        request,
        "portal/manage/home.html",
        manage_context(request, page_title="Portal Mitra", portal_manage_tab="home"),
    )


@portal_manage_required
def partner_list(request):
    tenant = request.tenant
    links = [
        _decorate_link(link)
        for link in PartnerLink.objects.filter(tenant=tenant)
        .select_related("account__user", "customer", "supplier")
        .order_by("-created_at", "-id")
    ]
    invitations = [
        _decorate_invitation(invitation)
        for invitation in PartnerInvitation.objects.filter(tenant=tenant)
        .select_related("customer", "supplier", "invited_by")
        .order_by("-created_at", "-id")
    ]
    return render(
        request,
        "portal/manage/partners.html",
        manage_context(
            request,
            page_title="Mitra Portal Mitra",
            portal_manage_tab="partners",
            links=links,
            invitations=invitations,
        ),
    )


@portal_manage_write_required
def partner_invite(request):
    tenant = request.tenant
    if request.method == "POST":
        form = PartnerInviteForm(request.POST, tenant=tenant)
        if form.is_valid():
            record_kwargs = {}
            if form.cleaned_data["role"] == PartnerLink.Role.BUYER:
                record_kwargs["customer"] = form.cleaned_data["customer"]
            else:
                record_kwargs["supplier"] = form.cleaned_data["supplier"]
            try:
                invitation = invite_partner(
                    tenant=tenant,
                    role=form.cleaned_data["role"],
                    email=form.cleaned_data["email"],
                    invited_by=request.user,
                    accept_url=accept_url_builder(request),
                    **record_kwargs,
                )
            except ValueError as error:
                form.add_error(None, str(error))
            except PartnerInvitationEmailError:
                messages.error(
                    request,
                    "Email undangan gagal terkirim. Undangan tersimpan; kirim ulang dari daftar mitra.",
                )
                return redirect("portal-manage-partner-list")
            else:
                messages.success(
                    request,
                    f"Undangan untuk {invitation.email} berhasil dikirim.",
                )
                return redirect("portal-manage-partner-list")
        else:
            messages.error(
                request,
                "Undangan belum terkirim. Periksa kembali data pada formulir.",
            )
    else:
        form = PartnerInviteForm(tenant=tenant)
    return render(
        request,
        "portal/manage/partner_invite.html",
        manage_context(
            request,
            page_title="Undang Mitra",
            portal_manage_tab="partners",
            form=form,
        ),
    )


@portal_manage_write_required
@require_POST
def partner_invite_cancel(request, pk):
    invitation = get_object_or_404(
        PartnerInvitation, pk=pk, tenant=request.tenant
    )
    try:
        cancel_partner_invitation(invitation)
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Undangan berhasil dibatalkan.")
    return redirect("portal-manage-partner-list")


@portal_manage_write_required
@require_POST
def partner_invite_resend(request, pk):
    invitation = get_object_or_404(
        PartnerInvitation, pk=pk, tenant=request.tenant
    )
    try:
        resend_partner_invitation(
            invitation, accept_url=accept_url_builder(request)
        )
    except PartnerInvitationEmailError:
        messages.error(
            request,
            "Email undangan gagal terkirim. Coba kirim ulang lagi dari daftar mitra.",
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Undangan berhasil dikirim ulang.")
    return redirect("portal-manage-partner-list")


@portal_manage_write_required
@require_POST
def partner_revoke(request, pk):
    link = get_object_or_404(
        PartnerLink.objects.select_related("account__user", "customer", "supplier"),
        pk=pk,
        tenant=request.tenant,
    )
    revoke_partner_link(link)
    messages.success(request, "Tautan mitra berhasil dicabut.")
    return redirect("portal-manage-partner-list")


@portal_manage_write_required
@require_POST
def partner_reactivate(request, pk):
    link = get_object_or_404(
        PartnerLink.objects.select_related("account__user", "customer", "supplier"),
        pk=pk,
        tenant=request.tenant,
    )
    try:
        reactivate_partner_link(link)
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Tautan mitra berhasil diaktifkan kembali.")
    return redirect("portal-manage-partner-list")


@portal_manage_required
def offer_list(request):
    tenant = request.tenant
    offers = [
        _decorate_offer(offer)
        for offer in PortalOffer.objects.filter(tenant=tenant)
        .select_related("harvest", "harvest__variety")
        .order_by("-created_at", "-id")
    ]
    return render(
        request,
        "portal/manage/offers.html",
        manage_context(
            request,
            page_title="Penawaran Mitra",
            portal_manage_tab="offers",
            offers=offers,
            can_create_offer=feature_enabled(tenant, "mushroom-harvest"),
        ),
    )


@portal_manage_write_required
def offer_create(request):
    tenant = request.tenant
    if not feature_enabled(tenant, "mushroom-harvest"):
        return HttpResponseForbidden(
            "Fitur Catatan Panen belum aktif untuk tenant ini."
        )
    if request.method == "POST":
        form = OfferForm(request.POST, tenant=tenant)
        if form.is_valid():
            try:
                offer = create_offer(
                    tenant=tenant,
                    harvest=form.cleaned_data["harvest"],
                    offered_quantity_kg=form.cleaned_data["offered_quantity_kg"],
                    price_per_kg=form.cleaned_data["price_per_kg"],
                    available_from=form.cleaned_data["available_from"],
                    available_until=form.cleaned_data["available_until"],
                    notes=form.cleaned_data["notes"],
                    actor=request.user,
                )
            except ValidationError as error:
                _add_service_errors(form, error)
                messages.error(request, _validation_error_text(error))
            else:
                messages.success(
                    request,
                    f"Penawaran draf #{offer.pk} berhasil dibuat.",
                )
                return redirect("portal-manage-offer-list")
        else:
            messages.error(
                request,
                "Penawaran belum dibuat. Periksa kembali data pada formulir.",
            )
    else:
        initial = {}
        harvest_id = (request.GET.get("harvest") or "").strip()
        if harvest_id.isdigit():
            harvest = (
                HarvestRecord.objects.filter(pk=harvest_id, tenant=tenant)
                .select_related("variety")
                .first()
            )
            if harvest is not None:
                initial["harvest"] = harvest
        form = OfferForm(tenant=tenant, initial=initial)
    return render(
        request,
        "portal/manage/offer_form.html",
        manage_context(
            request,
            page_title="Buat Penawaran",
            portal_manage_tab="offers",
            form=form,
            offer=None,
        ),
    )


@portal_manage_write_required
def offer_update(request, pk):
    tenant = request.tenant
    offer = get_object_or_404(
        PortalOffer.objects.select_related("harvest", "harvest__variety"),
        pk=pk,
        tenant=tenant,
    )
    if offer.status == PortalOffer.Status.CLOSED:
        messages.error(request, "Penawaran yang ditutup tidak dapat diubah.")
        return redirect("portal-manage-offer-list")
    if request.method == "POST":
        form = OfferForm(request.POST, tenant=tenant, instance=offer)
        if form.is_valid():
            try:
                updated = update_offer(
                    offer,
                    offered_quantity_kg=form.cleaned_data["offered_quantity_kg"],
                    price_per_kg=form.cleaned_data["price_per_kg"],
                    available_from=form.cleaned_data["available_from"],
                    available_until=form.cleaned_data["available_until"],
                    notes=form.cleaned_data["notes"],
                )
            except ValidationError as error:
                _add_service_errors(form, error)
                messages.error(request, _validation_error_text(error))
            else:
                messages.success(
                    request,
                    f"Penawaran #{updated.pk} berhasil diperbarui.",
                )
                return redirect("portal-manage-offer-list")
        else:
            messages.error(
                request,
                "Penawaran belum diperbarui. Periksa kembali data pada formulir.",
            )
    else:
        form = OfferForm(tenant=tenant, instance=offer)
    return render(
        request,
        "portal/manage/offer_form.html",
        manage_context(
            request,
            page_title="Ubah Penawaran",
            portal_manage_tab="offers",
            form=form,
            offer=offer,
        ),
    )


@portal_manage_write_required
@require_POST
def offer_publish(request, pk):
    offer = get_object_or_404(
        PortalOffer.objects.select_related("harvest"),
        pk=pk,
        tenant=request.tenant,
    )
    try:
        publish_offer(offer, actor=request.user)
    except ValidationError as error:
        messages.error(request, _validation_error_text(error))
    else:
        messages.success(request, f"Penawaran #{offer.pk} berhasil diterbitkan.")
    return redirect("portal-manage-offer-list")


@portal_manage_write_required
@require_POST
def offer_close(request, pk):
    offer = get_object_or_404(
        PortalOffer.objects.select_related("harvest"),
        pk=pk,
        tenant=request.tenant,
    )
    try:
        close_offer(offer, actor=request.user)
    except ValidationError as error:
        messages.error(request, _validation_error_text(error))
    else:
        messages.success(request, f"Penawaran #{offer.pk} berhasil ditutup.")
    return redirect("portal-manage-offer-list")
