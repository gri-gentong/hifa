"""Halaman ruang mitra dan notifikasi di `/portal/`."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.access import portal_account_required
from portal.models import PartnerLink, PortalNotification
from portal.notifications import (
    mark_notification_read,
    unread_notification_count,
)

ROLE_META = {
    PartnerLink.Role.BUYER: ("Pembeli", "info", "cart"),
    PartnerLink.Role.SUPPLIER: ("Pemasok", "success", "package"),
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
        for notification in PortalNotification.objects.filter(account=account)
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
        PortalNotification, pk=pk, account=account
    )
    mark_notification_read(notification, account=account)
    messages.success(request, "Notifikasi ditandai sudah dibaca.")
    return redirect("portal-notification-list")
