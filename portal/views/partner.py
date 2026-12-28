"""Halaman ruang mitra dan notifikasi di `/portal/`."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.access import portal_account_required
from portal.forms import RequestForm
from portal.models import PartnerLink, PortalNotification, PortalOffer, PortalRequest
from portal.notifications import (
    active_buyer_notifications,
    mark_notification_read,
    unread_notification_count,
)
from portal.offers import buyer_visible_offers
from portal.requests import cancel_request, submit_request

ROLE_META = {
    PartnerLink.Role.BUYER: ("Pembeli", "info", "cart"),
    PartnerLink.Role.SUPPLIER: ("Pemasok", "success", "package"),
}

OFFER_STATUS_META = {
    PortalOffer.Status.DRAFT: ("Draf", "info", "clock"),
    PortalOffer.Status.OPEN: ("Terbuka", "success", "check"),
    PortalOffer.Status.CLOSED: ("Ditutup", "danger", "close"),
}

REQUEST_STATUS_META = {
    PortalRequest.Status.NEW: ("Baru", "info", "clock"),
    PortalRequest.Status.ACCEPTED: ("Diterima", "success", "check"),
    PortalRequest.Status.DECLINED: ("Ditolak", "danger", "close"),
    PortalRequest.Status.COMPLETED: ("Selesai", "success", "check"),
    PortalRequest.Status.CANCELLED: ("Dibatalkan", "danger", "close"),
}

NOTIFICATION_KIND_META = {
    PortalNotification.Kind.OFFER_PUBLISHED: (
        "Penawaran diterbitkan",
        "info",
        "mail",
    ),
    PortalNotification.Kind.REQUEST_STATUS: (
        "Status permintaan",
        "success",
        "check",
    ),
}

READ_STATUS_META = {
    False: ("Belum dibaca", "warning", "bell"),
    True: ("Dibaca", "success", "check"),
}


def _decorate_link(link):
    link.record = link.customer if link.role == PartnerLink.Role.BUYER else link.supplier
    link.record_id = (
        link.customer_id if link.role == PartnerLink.Role.BUYER else link.supplier_id
    )
    link.status_label = "Aktif"
    link.status_tone = "success"
    link.status_icon = "check"
    return link


def _tenant_role_groups(account):
    """Kelompokkan tautan aktif berdasarkan tenant lalu peran."""
    links = (
        PartnerLink.objects.filter(account=account, is_active=True)
        .select_related("tenant", "customer", "supplier")
        .order_by("tenant__name", "tenant_id", "role", "-id")
    )
    groups = {}
    for link in links:
        key = (link.tenant_id, link.role)
        if key not in groups:
            role_label, role_tone, role_icon = ROLE_META.get(
                link.role, (link.get_role_display(), "info", "users")
            )
            groups[key] = {
                "tenant": link.tenant,
                "role": link.role,
                "role_label": role_label,
                "role_tone": role_tone,
                "role_icon": role_icon,
                "links": [],
            }
        groups[key]["links"].append(_decorate_link(link))
    return list(groups.values())


def _decorate_notification(notification):
    kind_label, kind_tone, kind_icon = NOTIFICATION_KIND_META.get(
        notification.kind, (notification.get_kind_display(), "info", "bell")
    )
    read_label, read_tone, read_icon = READ_STATUS_META[notification.read_at is not None]
    notification.kind_label = kind_label
    notification.kind_tone = kind_tone
    notification.kind_icon = kind_icon
    notification.read_label = read_label
    notification.read_tone = read_tone
    notification.read_icon = read_icon
    return notification


def _decorate_offer(offer):
    label, tone, icon = OFFER_STATUS_META.get(
        offer.status, (offer.get_status_display(), "info", "clock")
    )
    offer.status_label = label
    offer.status_tone = tone
    offer.status_icon = icon
    return offer


def _decorate_request(request_item):
    label, tone, icon = REQUEST_STATUS_META.get(
        request_item.status, (request_item.get_status_display(), "info", "clock")
    )
    request_item.status_label = label
    request_item.status_tone = tone
    request_item.status_icon = icon
    return request_item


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


def _first_active_buyer_link(account, tenant_id):
    return (
        PartnerLink.objects.filter(
            account=account,
            tenant_id=tenant_id,
            role=PartnerLink.Role.BUYER,
            is_active=True,
        )
        .order_by("pk")
        .first()
    )


def _partner_context(account, **extra):
    context = {
        # Ruang mitra tidak boleh memakai tenant sesi workspace.
        "tenant": None,
        "portal_unread_count": unread_notification_count(account),
    }
    context.update(extra)
    return context


@portal_account_required
def home(request):
    account = request.portal_account
    return render(
        request,
        "portal/home.html",
        _partner_context(
            account,
            page_title="Ruang Mitra · Hifa",
            portal_active_tab="home",
            tenant_groups=_tenant_role_groups(account),
        ),
    )


@portal_account_required
def notification_list(request):
    account = request.portal_account
    notifications = [
        _decorate_notification(notification)
        for notification in active_buyer_notifications(account)
        .select_related("tenant")
        .order_by("-created_at", "-id")
    ]
    return render(
        request,
        "portal/notifications.html",
        _partner_context(
            account,
            page_title="Notifikasi · Hifa",
            portal_active_tab="notifications",
            notifications=notifications,
        ),
    )


@portal_account_required
@require_POST
def notification_read(request, pk):
    account = request.portal_account
    notification = get_object_or_404(
        active_buyer_notifications(account), pk=pk
    )
    mark_notification_read(notification, account=account)
    messages.success(request, "Notifikasi ditandai sudah dibaca.")
    return redirect("portal-notification-list")


@portal_account_required
def offer_list(request):
    account = request.portal_account
    offers = [
        _decorate_offer(offer)
        for offer in buyer_visible_offers(account).filter(
            status=PortalOffer.Status.OPEN
        )
    ]
    return render(
        request,
        "portal/offer_list.html",
        _partner_context(
            account,
            page_title="Penawaran · Hifa",
            portal_active_tab="offers",
            offers=offers,
        ),
    )


@portal_account_required
def offer_detail(request, pk):
    account = request.portal_account
    offer = _decorate_offer(
        get_object_or_404(buyer_visible_offers(account), pk=pk)
    )
    buyer_link = _first_active_buyer_link(account, offer.tenant_id)
    can_request = (
        offer.status == PortalOffer.Status.OPEN and buyer_link is not None
    )
    form = None
    if request.method == "POST":
        if not can_request:
            if offer.status != PortalOffer.Status.OPEN:
                messages.error(request, "Penawaran harus berstatus terbuka.")
            else:
                messages.error(request, "Tautan buyer aktif tidak ditemukan.")
        else:
            form = RequestForm(request.POST)
            if form.is_valid():
                try:
                    submitted = submit_request(
                        offer=offer,
                        buyer_link=buyer_link,
                        quantity_kg=form.cleaned_data["quantity_kg"],
                        message=form.cleaned_data["message"],
                        actor=request.user,
                    )
                except ValidationError as error:
                    _add_service_errors(form, error)
                    messages.error(request, _validation_error_text(error))
                else:
                    messages.success(
                        request,
                        f"Permintaan #{submitted.pk} berhasil dikirim.",
                    )
                    return redirect("portal-request-detail", pk=submitted.pk)
            else:
                messages.error(
                    request,
                    "Permintaan belum terkirim. Periksa kembali data pada formulir.",
                )
    elif can_request:
        form = RequestForm()
    return render(
        request,
        "portal/offer_detail.html",
        _partner_context(
            account,
            page_title=f"Penawaran #{offer.pk} · Hifa",
            portal_active_tab="offers",
            offer=offer,
            buyer_link=buyer_link,
            form=form,
        ),
    )


@portal_account_required
def request_list(request):
    account = request.portal_account
    request_items = [
        _decorate_request(request_item)
        for request_item in PortalRequest.objects.filter(
            buyer_link__account=account,
            buyer_link__is_active=True,
        )
        .select_related(
            "offer",
            "offer__harvest",
            "offer__harvest__variety",
            "tenant",
            "buyer_link__customer",
        )
        .order_by("-created_at", "-id")
    ]
    return render(
        request,
        "portal/request_list.html",
        _partner_context(
            account,
            page_title="Permintaan · Hifa",
            portal_active_tab="requests",
            requests=request_items,
        ),
    )


@portal_account_required
def request_detail(request, pk):
    account = request.portal_account
    request_item = _decorate_request(
        get_object_or_404(
            PortalRequest.objects.filter(
                buyer_link__account=account,
                buyer_link__is_active=True,
            ).select_related(
                "offer",
                "offer__harvest",
                "offer__harvest__variety",
                "tenant",
                "buyer_link__customer",
                "responded_by",
            ),
            pk=pk,
        )
    )
    can_cancel = request_item.status in (
        PortalRequest.Status.NEW,
        PortalRequest.Status.ACCEPTED,
    )
    return render(
        request,
        "portal/request_detail.html",
        _partner_context(
            account,
            page_title=f"Permintaan #{request_item.pk} · Hifa",
            portal_active_tab="requests",
            request_item=request_item,
            can_cancel=can_cancel,
        ),
    )


@portal_account_required
@require_POST
def request_cancel(request, pk):
    account = request.portal_account
    request_item = get_object_or_404(
        PortalRequest.objects.filter(
            buyer_link__account=account,
            buyer_link__is_active=True,
        ),
        pk=pk,
    )
    try:
        cancel_request(request_item, actor=request.user)
    except ValidationError as error:
        messages.error(request, _validation_error_text(error))
    else:
        messages.success(
            request,
            f"Permintaan #{request_item.pk} berhasil dibatalkan.",
        )
    return redirect("portal-request-detail", pk=request_item.pk)
