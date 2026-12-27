"""UI permintaan buyer dan antrean permintaan tenant Portal Mitra."""

import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from finance.models import JournalEntry
from inventory.models import MaterialMovement
from portal.forms import RequestForm
from portal.models import (
    PartnerLink,
    PortalAccount,
    PortalNotification,
    PortalOffer,
    PortalRequest,
)
from portal.offers import close_offer, create_offer, publish_offer
from portal.requests import (
    accept_request,
    complete_request,
    decline_request,
    submit_request,
)
from portal.views.common import manage_context
from production.models import HarvestRecord, Variety
from sales.models import (
    Customer,
    SalesInvoice,
    SalesOrder,
    SalesPayment,
)
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db
User = get_user_model()


def _login(client, user):
    client.force_login(user)
    return user


def _variety(tenant, name="Tiram Putih"):
    token = uuid.uuid4().hex[:6]
    return Variety.objects.create(
        tenant=tenant,
        name=f"{name} {token}",
        code=f"var-{token}",
    )


def _harvest(tenant, quantity="20", *, actor=None):
    return HarvestRecord.objects.create(
        tenant=tenant,
        variety=_variety(tenant),
        quantity_kg=Decimal(quantity),
        recorded_by=actor,
    )


def _account(email, display_name="Mitra Portal"):
    user = User.objects.create_user(email=email, password="rahasia-kuat-123")
    return PortalAccount.objects.create(user=user, display_name=display_name)


def _buyer_link(account, tenant, customer, *, active=True):
    return PartnerLink.objects.create(
        tenant=tenant,
        account=account,
        role=PartnerLink.Role.BUYER,
        customer=customer,
        is_active=active,
        accepted_at=timezone.now() if active else None,
        revoked_at=None if active else timezone.now(),
    )


def _offer(tenant, harvest=None, actor=None, *, quantity="10", status="open"):
    if harvest is None:
        harvest = _harvest(tenant, "20", actor=actor)
    offer = create_offer(
        tenant=tenant,
        harvest=harvest,
        offered_quantity_kg=Decimal(quantity),
        price_per_kg=Decimal("45000.50"),
        actor=actor,
    )
    if status in (PortalOffer.Status.OPEN, PortalOffer.Status.CLOSED):
        publish_offer(offer, actor=actor)
    if status == PortalOffer.Status.CLOSED:
        close_offer(offer, actor=actor)
    offer.refresh_from_db()
    return offer


def _submit(offer, link, *, quantity="5", message="Halo", actor=None):
    return submit_request(
        offer=offer,
        buyer_link=link,
        quantity_kg=quantity,
        message=message,
        actor=actor if actor is not None else link.account.user,
    )


def test_request_form_contract_and_buyer_offer_detail_submission(
    client, tenant, owner, customer
):
    form = RequestForm()
    quantity_field = form.fields["quantity_kg"]
    assert quantity_field.required is True
    assert quantity_field.max_digits == 15
    assert quantity_field.decimal_places == 4
    assert "Kuantitas" in quantity_field.label
    message_field = form.fields["message"]
    assert message_field.required is False
    assert "Pesan" in message_field.label
    assert not form.is_valid() or form.errors
    assert not RequestForm({"quantity_kg": "0"}).is_valid()
    assert not RequestForm({"quantity_kg": "-1"}).is_valid()
    assert not RequestForm({"quantity_kg": "bukan-angka"}).is_valid()
    assert RequestForm({"quantity_kg": "1,25"}).is_valid()

    buyer = _account("pembeli-kirim@hifa")
    first_link = _buyer_link(buyer, tenant, customer)
    second_customer = Customer.objects.create(tenant=tenant, name="Pelanggan Kedua")
    second_link = _buyer_link(buyer, tenant, second_customer)
    assert first_link.pk < second_link.pk
    open_offer = _offer(tenant, actor=owner, status="open")
    draft_offer = _offer(tenant, actor=owner, status="draft")
    closed_offer = _offer(tenant, actor=owner, status="closed")

    _login(client, buyer.user)
    detail_url = reverse("portal-offer-detail", args=[open_offer.pk])
    detail = client.get(detail_url)
    assert detail.status_code == 200
    html = detail.content.decode()
    assert detail.context["buyer_link"] == first_link
    assert 'name="quantity_kg"' in html
    assert 'name="message"' in html
    assert "Ajukan permintaan" in html
    assert "csrfmiddlewaretoken" in html

    submitted = client.post(
        detail_url,
        {"quantity_kg": "5,5", "message": "  Tolong kirim pagi  "},
    )
    created = PortalRequest.objects.get()
    assert submitted.status_code == 302
    assert submitted.url == reverse("portal-request-detail", args=[created.pk])
    assert created.offer == open_offer
    assert created.tenant == tenant
    assert created.buyer_link == first_link
    assert created.quantity_kg == Decimal("5.5")
    assert created.message == "Tolong kirim pagi"
    assert created.status == PortalRequest.Status.NEW

    too_large = client.post(
        detail_url,
        {"quantity_kg": "11", "message": "Terlalu banyak"},
    )
    assert too_large.status_code == 200
    assert "quantity_kg" in too_large.context["form"].errors
    assert "tidak boleh melebihi" in too_large.content.decode()
    assert PortalRequest.objects.count() == 1

    zero = client.post(detail_url, {"quantity_kg": "0", "message": ""})
    assert zero.status_code == 200
    assert "quantity_kg" in zero.context["form"].errors
    assert PortalRequest.objects.count() == 1

    closed_url = reverse("portal-offer-detail", args=[closed_offer.pk])
    closed_get = client.get(closed_url)
    assert closed_get.status_code == 200
    closed_html = closed_get.content.decode()
    assert "Ditutup" in closed_html
    assert 'name="quantity_kg"' not in closed_html
    assert "Ajukan permintaan" not in closed_html
    closed_post = client.post(closed_url, {"quantity_kg": "2", "message": ""})
    assert closed_post.status_code == 200
    assert PortalRequest.objects.count() == 1

    assert (
        client.get(reverse("portal-offer-detail", args=[draft_offer.pk])).status_code
        == 404
    )


def test_buyer_request_list_detail_scope_and_revoked_link(
    client, tenant, other_tenant, owner, customer
):
    other, other_owner = other_tenant
    assert reverse("portal-request-list") == "/portal/permintaan/"
    assert reverse("portal-request-detail", args=[1]) == "/portal/permintaan/1/"
    assert reverse("portal-request-cancel", args=[1]) == "/portal/permintaan/1/batal/"

    buyer = _account("pembeli-daftar-permintaan@hifa")
    link = _buyer_link(buyer, tenant, customer)
    other_buyer = _account("pembeli-lain-permintaan@hifa")
    other_link = _buyer_link(
        other_buyer,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Lain"),
    )
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Asing")
    foreign_link = _buyer_link(other_buyer, other, foreign_customer)

    open_offer = _offer(tenant, actor=owner, status="open")
    foreign_offer = _offer(other, actor=other_owner, status="open")
    own = _submit(open_offer, link, quantity="2")
    other_request = _submit(open_offer, other_link, quantity="3")
    foreign_request = _submit(foreign_offer, foreign_link, quantity="4")

    _login(client, buyer.user)
    listing = client.get(reverse("portal-request-list"))
    assert listing.status_code == 200
    assert listing.context["tenant"] is None
    assert [item.pk for item in listing.context["requests"]] == [own.pk]
    html = listing.content.decode()
    assert reverse("portal-request-detail", args=[own.pk]) in html
    assert f"#{own.pk}" in html
    assert reverse("portal-request-detail", args=[other_request.pk]) not in html
    assert reverse("portal-request-detail", args=[foreign_request.pk]) not in html
    assert "status-badge" in html
    assert "font-mono" in html
    assert "tabular-nums" in html
    assert "Permintaan" in html

    detail = client.get(reverse("portal-request-detail", args=[own.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert own.offer.harvest.variety.name in detail_html
    assert "Baru" in detail_html
    assert "status-badge" in detail_html
    assert "font-mono" in detail_html
    assert "tabular-nums" in detail_html
    assert "2" in detail_html
    assert "Halo" in detail_html

    assert (
        client.get(reverse("portal-request-detail", args=[other_request.pk])).status_code
        == 404
    )
    assert (
        client.get(reverse("portal-request-detail", args=[foreign_request.pk])).status_code
        == 404
    )
    assert client.get(reverse("portal-request-cancel", args=[own.pk])).status_code == 405
    assert (
        client.post(reverse("portal-request-cancel", args=[other_request.pk])).status_code
        == 404
    )

    link.is_active = False
    link.revoked_at = timezone.now()
    link.save(update_fields=["is_active", "revoked_at", "updated_at"])
    assert (
        client.get(reverse("portal-request-detail", args=[own.pk])).status_code == 404
    )
    revoked_list = client.get(reverse("portal-request-list"))
    assert revoked_list.status_code == 200
    assert [item.pk for item in revoked_list.context["requests"]] == []
    assert (
        client.post(reverse("portal-request-cancel", args=[own.pk])).status_code == 404
    )


def test_buyer_cancel_uses_service_and_only_valid_statuses(
    client, tenant, owner, customer
):
    buyer = _account("pembeli-batal-ui@hifa")
    link = _buyer_link(buyer, tenant, customer)
    other_buyer = _account("pembeli-batal-lain@hifa")
    _buyer_link(
        other_buyer,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Lain"),
    )
    offer = _offer(tenant, actor=owner, status="open")
    new_item = _submit(offer, link, quantity="1")
    accepted_item = _submit(offer, link, quantity="2")
    accept_request(accepted_item, actor=owner)
    declined_item = _submit(offer, link, quantity="3")
    decline_request(declined_item, actor=owner)

    _login(client, buyer.user)
    notification_count = PortalNotification.objects.count()
    assert client.get(reverse("portal-request-cancel", args=[new_item.pk])).status_code == 405

    cancelled = client.post(reverse("portal-request-cancel", args=[new_item.pk]))
    assert cancelled.status_code == 302
    assert cancelled.url == reverse("portal-request-detail", args=[new_item.pk])
    new_item.refresh_from_db()
    assert new_item.status == PortalRequest.Status.CANCELLED
    assert PortalNotification.objects.count() == notification_count

    accepted_cancel = client.post(
        reverse("portal-request-cancel", args=[accepted_item.pk])
    )
    assert accepted_cancel.status_code == 302
    accepted_item.refresh_from_db()
    assert accepted_item.status == PortalRequest.Status.CANCELLED

    rejected = client.post(
        reverse("portal-request-cancel", args=[declined_item.pk]),
        follow=True,
    )
    assert rejected.status_code == 200
    assert "Status permintaan tidak dapat diubah." in rejected.content.decode()
    declined_item.refresh_from_db()
    assert declined_item.status == PortalRequest.Status.DECLINED

    completed_item = _submit(offer, link, quantity="4")
    accept_request(completed_item, actor=owner)
    complete_request(completed_item, actor=owner)
    completed_cancel = client.post(
        reverse("portal-request-cancel", args=[completed_item.pk]),
        follow=True,
    )
    assert completed_cancel.status_code == 200
    completed_item.refresh_from_db()
    assert completed_item.status == PortalRequest.Status.COMPLETED

    client.logout()
    _login(client, other_buyer.user)
    assert (
        client.post(reverse("portal-request-cancel", args=[new_item.pk])).status_code
        == 404
    )


def test_staff_request_queue_actions_new_count_and_permissions(
    client, rf, tenant, other_tenant, owner, plan, features, make_member, customer
):
    other, other_owner = other_tenant
    assert reverse("portal-manage-request-list") == "/portal/kelola/permintaan/"
    assert reverse("portal-manage-request-detail", args=[1]).startswith(
        "/portal/kelola/permintaan/"
    )
    for name in (
        "portal-manage-request-accept",
        "portal-manage-request-decline",
        "portal-manage-request-complete",
    ):
        assert reverse(name, args=[1]).startswith("/portal/kelola/permintaan/")

    buyer = _account("pembeli-antrean@hifa")
    link = _buyer_link(buyer, tenant, customer)
    other_customer = Customer.objects.create(tenant=other, name="Pembeli Tenant Lain")
    foreign_buyer = _account("pembeli-antrean-asing@hifa")
    foreign_link = _buyer_link(foreign_buyer, other, other_customer)
    offer = _offer(tenant, actor=owner, status="open")
    foreign_offer = _offer(other, actor=other_owner, status="open")

    first = _submit(offer, link, quantity="1", message="Pertama")
    second = _submit(offer, link, quantity="2", message="Kedua")
    accepted = _submit(offer, link, quantity="3")
    accept_request(accepted, actor=owner)
    foreign = _submit(foreign_offer, foreign_link, quantity="4")

    home_context_request = rf.get(reverse("portal-manage-home"))
    home_context_request.user = owner
    home_context_request.tenant = tenant
    assert manage_context(home_context_request)["new_request_count"] == 2
    no_tenant = rf.get(reverse("portal-manage-home"))
    no_tenant.user = owner
    assert manage_context(no_tenant)["new_request_count"] == 0

    _login(client, owner)
    listing = client.get(reverse("portal-manage-request-list"))
    assert listing.status_code == 200
    assert listing.context["new_request_count"] == 2
    assert listing.context["portal_manage_tab"] == "requests"
    html = listing.content.decode()
    assert [item.pk for item in listing.context["requests"]] == [
        accepted.pk,
        second.pk,
        first.pk,
    ]
    assert f"#{first.pk}" in html
    assert f"#{foreign.pk}" not in html
    assert reverse("portal-manage-request-detail", args=[first.pk]) in html
    subnav = reverse("portal-manage-request-list")
    assert f'href="{subnav}"' in html
    assert "Permintaan" in html
    assert "status-badge" in html
    assert "font-mono" in html
    assert "tabular-nums" in html

    home = client.get(reverse("portal-manage-home"))
    assert home.context["new_request_count"] == 2
    assert f'href="{subnav}"' in home.content.decode()

    detail_url = reverse("portal-manage-request-detail", args=[first.pk])
    detail = client.get(detail_url)
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert "Pertama" in detail_html
    assert "Baru" in detail_html
    assert "status-badge" in detail_html
    assert "font-mono" in detail_html
    assert "tabular-nums" in detail_html
    assert reverse("portal-manage-request-accept", args=[first.pk]) in detail_html
    assert reverse("portal-manage-request-decline", args=[first.pk]) in detail_html
    assert reverse("portal-manage-request-complete", args=[first.pk]) not in detail_html

    assert (
        client.get(reverse("portal-manage-request-detail", args=[foreign.pk])).status_code
        == 404
    )
    assert (
        client.get(reverse("portal-manage-request-accept", args=[first.pk])).status_code
        == 405
    )
    for name in (
        "portal-manage-request-accept",
        "portal-manage-request-decline",
        "portal-manage-request-complete",
    ):
        assert (
            client.post(reverse(name, args=[foreign.pk])).status_code == 404
        )

    accepted_response = client.post(
        reverse("portal-manage-request-accept", args=[first.pk])
    )
    assert accepted_response.status_code == 302
    assert accepted_response.url == detail_url
    first.refresh_from_db()
    assert first.status == PortalRequest.Status.ACCEPTED
    assert first.responded_by == owner
    assert first.responded_at is not None
    assert PortalNotification.objects.filter(request_id=first.pk).count() == 1
    home_after = client.get(reverse("portal-manage-home"))
    assert home_after.context["new_request_count"] == 1

    repeat_accept = client.post(
        reverse("portal-manage-request-accept", args=[first.pk]),
        follow=True,
    )
    assert repeat_accept.status_code == 200
    assert "Status permintaan tidak dapat diubah." in repeat_accept.content.decode()
    first.refresh_from_db()
    assert first.status == PortalRequest.Status.ACCEPTED
    assert PortalNotification.objects.filter(request_id=first.pk).count() == 1

    completed = client.post(
        reverse("portal-manage-request-complete", args=[first.pk])
    )
    assert completed.status_code == 302
    first.refresh_from_db()
    assert first.status == PortalRequest.Status.COMPLETED
    assert PortalNotification.objects.filter(request_id=first.pk).count() == 2

    declined = client.post(
        reverse("portal-manage-request-decline", args=[second.pk])
    )
    assert declined.status_code == 302
    second.refresh_from_db()
    assert second.status == PortalRequest.Status.DECLINED
    assert PortalNotification.objects.filter(request_id=second.pk).count() == 1
    assert client.get(reverse("portal-manage-home")).context["new_request_count"] == 0

    invalid_complete = client.post(
        reverse("portal-manage-request-complete", args=[first.pk]),
        follow=True,
    )
    assert invalid_complete.status_code == 200
    assert "Status permintaan tidak dapat diubah." in invalid_complete.content.decode()
    first.refresh_from_db()
    assert first.status == PortalRequest.Status.COMPLETED

    viewer = make_member("viewer-permintaan@hifa", Membership.Role.VIEWER)
    client.logout()
    _login(client, viewer)
    viewer_list = client.get(reverse("portal-manage-request-list"))
    assert viewer_list.status_code == 200
    assert reverse("portal-manage-request-accept", args=[accepted.pk]) not in viewer_list.content.decode()
    viewer_detail = client.get(reverse("portal-manage-request-detail", args=[accepted.pk]))
    assert viewer_detail.status_code == 200
    viewer_html = viewer_detail.content.decode()
    assert reverse("portal-manage-request-complete", args=[accepted.pk]) not in viewer_html
    assert client.post(
        reverse("portal-manage-request-complete", args=[accepted.pk])
    ).status_code == 403
    assert client.post(
        reverse("portal-manage-request-accept", args=[accepted.pk])
    ).status_code == 403

    operator = make_member("operator-permintaan@hifa", Membership.Role.OPERATOR)
    client.logout()
    _login(client, operator)
    assert client.post(
        reverse("portal-manage-request-accept", args=[accepted.pk])
    ).status_code == 403

    PlanFeature.objects.filter(
        plan=plan, feature=features["portal-customer"]
    ).delete()
    client.logout()
    _login(client, owner)
    assert client.get(reverse("portal-manage-request-list")).status_code == 403
    assert client.get(detail_url).status_code == 403
    assert client.post(
        reverse("portal-manage-request-accept", args=[accepted.pk])
    ).status_code == 403


def test_request_notifications_link_to_buyer_request_detail(
    client, tenant, owner, customer
):
    buyer = _account("pembeli-notif-permintaan@hifa")
    link = _buyer_link(buyer, tenant, customer)
    offer = _offer(tenant, actor=owner, status="open")
    item = _submit(offer, link, quantity="2")

    # Notifikasi penawaran tetap menaut ke detail penawaran.
    offer_notification = PortalNotification.objects.get(
        account=buyer,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        offer_id=offer.pk,
    )
    assert offer_notification.request_id is None

    accept_request(item, actor=owner)
    request_notification = PortalNotification.objects.get(
        account=buyer,
        kind=PortalNotification.Kind.REQUEST_STATUS,
        request_id=item.pk,
    )
    assert request_notification.offer_id == offer.pk

    _login(client, buyer.user)
    response = client.get(reverse("portal-notification-list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert reverse("portal-request-detail", args=[item.pk]) in html
    assert reverse("portal-offer-detail", args=[offer.pk]) in html
    assert "Lihat permintaan" in html
    assert "Lihat penawaran" in html

    detail = client.get(reverse("portal-request-detail", args=[item.pk]))
    assert detail.status_code == 200
    assert "Diterima" in detail.content.decode()

    link.is_active = False
    link.revoked_at = timezone.now()
    link.save(update_fields=["is_active", "revoked_at", "updated_at"])
    assert (
        client.get(reverse("portal-request-detail", args=[item.pk])).status_code == 404
    )
    assert (
        client.get(reverse("portal-offer-detail", args=[offer.pk])).status_code == 404
    )


def test_request_templates_follow_hifa_ledger_and_no_finance_effects(
    client, tenant, owner, customer
):
    root = Path(settings.BASE_DIR) / "portal/templates/portal"
    forbidden = (
        "metric-card",
        "rounded-2xl",
        "text-rose-",
        "bg-rose-",
        "text-emerald-",
        "bg-emerald-",
        "text-amber-",
        "bg-amber-",
        "text-[10px]",
        "text-[11px]",
    )
    templates = (
        ("request_list.html", "{% extends 'portal/base.html' %}", True),
        ("request_detail.html", "{% extends 'portal/base.html' %}", True),
        ("manage/requests.html", "{% extends 'base.html' %}", True),
        ("manage/request_detail.html", "{% extends 'base.html' %}", True),
    )
    for relative, extends, needs_badge in templates:
        content = (root / relative).read_text(encoding="utf-8")
        assert extends in content, relative
        for token in forbidden:
            assert token not in content, (relative, token)
        assert content.count("btn-primary") <= 1, relative
        assert "tenancy/partials/icon.html" in content, relative
        assert "font-mono" in content, relative
        assert "tabular-nums" in content, relative
        if needs_badge:
            assert "status_badge.html" in content, relative

    manage_list = (root / "manage/requests.html").read_text(encoding="utf-8")
    manage_detail = (root / "manage/request_detail.html").read_text(encoding="utf-8")
    assert "portal/manage/_subnav.html" in manage_list
    assert "portal/manage/_subnav.html" in manage_detail

    subnav = (root / "manage/_subnav.html").read_text(encoding="utf-8")
    assert "portal-manage-request-list" in subnav
    assert "Permintaan" in subnav
    assert 'href="{% url \'portal-manage-request-list\' %}"' in subnav

    base = (root / "base.html").read_text(encoding="utf-8")
    assert "portal-request-list" in base
    assert "Permintaan" in base
    notifications = (root / "notifications.html").read_text(encoding="utf-8")
    assert "portal-request-detail" in notifications
    assert "portal-offer-detail" in notifications

    offer_detail = (root / "offer_detail.html").read_text(encoding="utf-8")
    assert "form" in offer_detail
    assert "btn-primary" in offer_detail
    assert offer_detail.count("btn-primary") <= 1

    before = {
        "orders": SalesOrder.objects.count(),
        "invoices": SalesInvoice.objects.count(),
        "payments": SalesPayment.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    }
    buyer = _account("pembeli-dampak-ui@hifa")
    link = _buyer_link(buyer, tenant, customer)
    offer = _offer(tenant, actor=owner, status="open")
    item = _submit(offer, link, quantity="5")
    accept_request(item, actor=owner)
    complete_request(item, actor=owner)
    _login(client, buyer.user)
    client.post(reverse("portal-request-cancel", args=[item.pk]))
    assert {
        "orders": SalesOrder.objects.count(),
        "invoices": SalesInvoice.objects.count(),
        "payments": SalesPayment.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    } == before
