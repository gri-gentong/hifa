"""Halaman pengelolaan mitra dan undangan di sisi tenant."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from portal.access import portal_manage_required, portal_manage_write_required
from portal.forms import PartnerInviteForm
from portal.models import PartnerInvitation, PartnerLink
from portal.partners import (
    cancel_partner_invitation,
    invite_partner,
    reactivate_partner_link,
    resend_partner_invitation,
    revoke_partner_link,
)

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
