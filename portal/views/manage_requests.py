"""Antrean permintaan mitra di sisi tenant."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from portal.access import portal_manage_required, portal_manage_write_required
from portal.models import PortalRequest
from portal.requests import accept_request, complete_request, decline_request

from .common import manage_context

REQUEST_STATUS_META = {
    PortalRequest.Status.NEW: ("Baru", "info", "clock"),
    PortalRequest.Status.ACCEPTED: ("Diterima", "success", "check"),
    PortalRequest.Status.DECLINED: ("Ditolak", "danger", "close"),
    PortalRequest.Status.COMPLETED: ("Selesai", "success", "check"),
    PortalRequest.Status.CANCELLED: ("Dibatalkan", "danger", "close"),
}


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


def _transition(request, pk, *, service, success_message):
    request_item = get_object_or_404(
        PortalRequest.objects.select_related("offer", "buyer_link"), pk=pk, tenant=request.tenant
    )
    try:
        service(request_item, actor=request.user)
    except ValidationError as error:
        messages.error(request, _validation_error_text(error))
    else:
        messages.success(request, success_message.format(pk=request_item.pk))
    return redirect("portal-manage-request-detail", pk=request_item.pk)


@portal_manage_required
def request_list(request):
    tenant = request.tenant
    request_items = [
        _decorate_request(request_item)
        for request_item in PortalRequest.objects.filter(tenant=tenant)
        .select_related(
            "offer",
            "offer__harvest",
            "offer__harvest__variety",
            "buyer_link__customer",
            "buyer_link__account__user",
        )
        .order_by("-created_at", "-id")
    ]
    return render(
        request,
        "portal/manage/requests.html",
        manage_context(
            request,
            page_title="Permintaan Mitra",
            portal_manage_tab="requests",
            requests=request_items,
        ),
    )


@portal_manage_required
def request_detail(request, pk):
    request_item = _decorate_request(
        get_object_or_404(
            PortalRequest.objects.select_related(
                "offer",
                "offer__harvest",
                "offer__harvest__variety",
                "buyer_link__customer",
                "buyer_link__account__user",
                "responded_by",
            ),
            pk=pk,
            tenant=request.tenant,
        )
    )
    return render(
        request,
        "portal/manage/request_detail.html",
        manage_context(
            request,
            page_title=f"Permintaan #{request_item.pk}",
            portal_manage_tab="requests",
            request_item=request_item,
        ),
    )


@portal_manage_write_required
@require_POST
def request_accept(request, pk):
    return _transition(
        request,
        pk,
        service=accept_request,
        success_message="Permintaan #{pk} berhasil diterima.",
    )


@portal_manage_write_required
@require_POST
def request_decline(request, pk):
    return _transition(
        request,
        pk,
        service=decline_request,
        success_message="Permintaan #{pk} berhasil ditolak.",
    )


@portal_manage_write_required
@require_POST
def request_complete(request, pk):
    return _transition(
        request,
        pk,
        service=complete_request,
        success_message="Permintaan #{pk} berhasil diselesaikan.",
    )
