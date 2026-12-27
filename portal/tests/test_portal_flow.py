"""Tes alur penuh Portal Mitra: panen → undangan → penawaran → permintaan."""

import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from finance.models import JournalEntry
from inventory.models import MaterialMovement
from portal.models import (
    PartnerInvitation,
    PartnerLink,
    PortalAccount,
    PortalNotification,
    PortalOffer,
    PortalRequest,
)
from portal.offers import create_offer, publish_offer
from production.models import HarvestRecord, Variety
from sales.models import (
    SalesInvoice,
    SalesOrder,
    SalesPayment,
)
from tenancy.services import feature_enabled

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


def _side_effect_counts():
    return {
        "orders": SalesOrder.objects.count(),
        "invoices": SalesInvoice.objects.count(),
        "payments": SalesPayment.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    }


def test_alur_penuh_panen_undangan_penawaran_permintaan(
    client, tenant, other_tenant, owner, plan, customer
):
    other, other_owner = other_tenant
    assert feature_enabled(tenant, "portal-customer")
    assert feature_enabled(tenant, "mushroom-harvest")

    before = _side_effect_counts()
    variety = _variety(tenant)
    buyer_email = "pembeli-alur-penuh@hifa"

    # 1. Staf mencatat panen minimal melalui UI Catatan Panen.
    _login(client, owner)
    harvest_response = client.post(
        reverse("production-harvest-create"),
        {
            "harvest_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "quantity_kg": "20",
            "grade": "A",
            "notes": "Panen pagi alur penuh",
        },
    )
    assert harvest_response.status_code == 302
    harvest = HarvestRecord.objects.get(tenant=tenant)
    assert harvest.quantity_kg == Decimal("20")
    assert harvest.recorded_by == owner

    # 2. Staf mengundang buyer melalui email.
    invite_response = client.post(
        reverse("portal-manage-partner-invite"),
        {
            "role": PartnerLink.Role.BUYER,
            "email": buyer_email,
            "customer": customer.pk,
            "supplier": "",
        },
    )
    assert invite_response.status_code == 302
    assert invite_response.url == reverse("portal-manage-partner-list")
    invitation = PartnerInvitation.objects.get(tenant=tenant, email=buyer_email)
    assert invitation.status == PartnerInvitation.Status.PENDING
    assert invitation.customer == customer
    assert invitation.role == PartnerLink.Role.BUYER
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [buyer_email]
    assert reverse("portal-invitation", args=[invitation.token]) in mail.outbox[0].body

    # 3. Buyer membuat akun dan menerima undangan lewat halaman publik.
    client.logout()
    accept_url = reverse("portal-invitation", args=[invitation.token])
    accept_page = client.get(accept_url)
    assert accept_page.status_code == 200
    assert 'name="display_name"' in accept_page.content.decode()
    accept_response = client.post(
        accept_url,
        {
            "display_name": "Budi Pembeli",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )
    assert accept_response.status_code == 302
    assert accept_response.url == reverse("portal-home")
    buyer_user = User.objects.get(email=buyer_email)
    account = PortalAccount.objects.get(user=buyer_user)
    assert account.display_name == "Budi Pembeli"
    buyer_link = PartnerLink.objects.get(
        tenant=tenant, account=account, role=PartnerLink.Role.BUYER
    )
    assert buyer_link.is_active
    assert buyer_link.customer == customer
    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.ACCEPTED
    assert invitation.accepted_by == buyer_user

    buyer_home = client.get(reverse("portal-home"))
    assert buyer_home.status_code == 200
    assert tenant.name in buyer_home.content.decode()
    assert buyer_link.customer.name in buyer_home.content.decode()

    # 4. Staf membuat penawaran dari panen lalu menerbitkannya.
    client.logout()
    _login(client, owner)
    create_offer_response = client.post(
        reverse("portal-manage-offer-create"),
        {
            "harvest": harvest.pk,
            "offered_quantity_kg": "12,5",
            "price_per_kg": "45.000",
            "available_from": "",
            "available_until": "",
            "notes": "Penawaran alur penuh",
        },
    )
    assert create_offer_response.status_code == 302
    offer = PortalOffer.objects.get(tenant=tenant)
    assert offer.status == PortalOffer.Status.DRAFT
    assert offer.harvest == harvest
    assert offer.offered_quantity_kg == Decimal("12.5")
    assert offer.price_per_kg == Decimal("45000")

    publish_response = client.post(
        reverse("portal-manage-offer-publish", args=[offer.pk])
    )
    assert publish_response.status_code == 302
    offer.refresh_from_db()
    assert offer.status == PortalOffer.Status.OPEN
    assert offer.published_at is not None
    offer_notification = PortalNotification.objects.get(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        offer_id=offer.pk,
    )
    assert offer_notification.request_id is None
    assert offer_notification.read_at is None

    # 5. Buyer menerima notifikasi in-app dan membuka detail penawaran.
    other_variety = _variety(other, "Jamur Kuping")
    other_harvest = HarvestRecord.objects.create(
        tenant=other,
        variety=other_variety,
        quantity_kg=Decimal("10"),
        recorded_by=other_owner,
    )
    foreign_offer = create_offer(
        tenant=other,
        harvest=other_harvest,
        offered_quantity_kg=Decimal("5"),
        price_per_kg=Decimal("30000"),
        actor=other_owner,
    )
    publish_offer(foreign_offer, actor=other_owner)

    client.logout()
    _login(client, buyer_user)
    notification_list = client.get(reverse("portal-notification-list"))
    assert notification_list.status_code == 200
    notification_html = notification_list.content.decode()
    assert offer_notification.title in notification_html
    assert "Penawaran baru" in notification_html
    offer_detail_url = reverse("portal-offer-detail", args=[offer.pk])
    assert offer_detail_url in notification_html
    assert "Lihat penawaran" in notification_html
    assert notification_list.context["portal_unread_count"] == 1

    offer_list = client.get(reverse("portal-offer-list"))
    assert offer_list.status_code == 200
    assert [item.pk for item in offer_list.context["offers"]] == [offer.pk]
    assert reverse("portal-offer-detail", args=[foreign_offer.pk]) not in (
        offer_list.content.decode()
    )
    offer_detail = client.get(offer_detail_url)
    assert offer_detail.status_code == 200
    offer_html = offer_detail.content.decode()
    assert variety.name in offer_html
    assert "Penawaran alur penuh" in offer_html
    assert 'name="quantity_kg"' in offer_html
    assert (
        client.get(
            reverse("portal-offer-detail", args=[foreign_offer.pk])
        ).status_code
        == 404
    )

    # 6. Buyer mengirim permintaan atas penawaran terbuka.
    submit_response = client.post(
        offer_detail_url,
        {"quantity_kg": "5,5", "message": "  Kirim pagi hari  "},
    )
    assert submit_response.status_code == 302
    request_item = PortalRequest.objects.get(tenant=tenant)
    assert submit_response.url == reverse(
        "portal-request-detail", args=[request_item.pk]
    )
    assert request_item.offer == offer
    assert request_item.buyer_link == buyer_link
    assert request_item.quantity_kg == Decimal("5.5")
    assert request_item.message == "Kirim pagi hari"
    assert request_item.status == PortalRequest.Status.NEW
    assert request_item.responded_by is None

    # 7. Staf melihat permintaan di antrean tenant dan menerimanya.
    client.logout()
    _login(client, owner)
    manage_list = client.get(reverse("portal-manage-request-list"))
    assert manage_list.status_code == 200
    assert [item.pk for item in manage_list.context["requests"]] == [request_item.pk]
    assert f"#{request_item.pk}" in manage_list.content.decode()
    manage_detail = client.get(
        reverse("portal-manage-request-detail", args=[request_item.pk])
    )
    assert manage_detail.status_code == 200
    assert "Kirim pagi hari" in manage_detail.content.decode()
    manage_home = client.get(reverse("portal-manage-home"))
    assert manage_home.context["new_request_count"] == 1

    accept_response = client.post(
        reverse("portal-manage-request-accept", args=[request_item.pk])
    )
    assert accept_response.status_code == 302
    assert accept_response.url == reverse(
        "portal-manage-request-detail", args=[request_item.pk]
    )
    request_item.refresh_from_db()
    assert request_item.status == PortalRequest.Status.ACCEPTED
    assert request_item.responded_by == owner
    assert request_item.responded_at is not None
    status_notification = PortalNotification.objects.get(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.REQUEST_STATUS,
        request_id=request_item.pk,
    )
    assert status_notification.offer_id == offer.pk
    assert status_notification.request_id == request_item.pk
    assert "diterima" in status_notification.title.lower()

    # 8. Buyer mendapat notifikasi status dan melihat status diterima.
    client.logout()
    _login(client, buyer_user)
    notification_after = client.get(reverse("portal-notification-list"))
    assert notification_after.status_code == 200
    after_html = notification_after.content.decode()
    assert status_notification.title in after_html
    assert "Status permintaan" in after_html
    request_detail_url = reverse(
        "portal-request-detail", args=[request_item.pk]
    )
    assert request_detail_url in after_html
    assert "Lihat permintaan" in after_html

    request_detail = client.get(request_detail_url)
    assert request_detail.status_code == 200
    request_html = request_detail.content.decode()
    assert "Diterima" in request_html
    assert "5,5" in request_html or "5.5" in request_html
    assert "Kirim pagi hari" in request_html

    request_list = client.get(reverse("portal-request-list"))
    assert request_list.status_code == 200
    assert [item.pk for item in request_list.context["requests"]] == [
        request_item.pk
    ]
    list_html = request_list.content.decode()
    assert request_detail_url in list_html
    assert "Diterima" in list_html

    # Isolasi tenant: staf tenant lain tidak dapat mengakses data tenant ini.
    client.logout()
    _login(client, other_owner)
    assert (
        client.get(
            reverse(
                "portal-manage-request-detail", args=[request_item.pk]
            )
        ).status_code
        == 404
    )
    assert (
        client.post(
            reverse("portal-manage-request-accept", args=[request_item.pk])
        ).status_code
        == 404
    )
    other_partners = client.get(reverse("portal-manage-partner-list"))
    assert other_partners.status_code == 200
    assert buyer_email not in other_partners.content.decode()
    other_offers = client.get(reverse("portal-manage-offer-list"))
    assert [item.pk for item in other_offers.context["offers"]] == [
        foreign_offer.pk
    ]
    assert offer.pk not in [item.pk for item in other_offers.context["offers"]]

    # Tidak ada efek samping ke pesanan, tagihan, pembayaran, stok, atau jurnal.
    assert _side_effect_counts() == before
