"""UI penawaran staf dan buyer Portal Mitra."""

import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from core.angka import format_angka
from finance.models import JournalEntry
from inventory.models import MaterialMovement
from portal.forms import OfferForm
from portal.models import (
    PartnerLink,
    PortalAccount,
    PortalNotification,
    PortalOffer,
)
from portal.notifications import create_notification
from portal.offers import (
    close_offer,
    create_offer,
    publish_offer,
)
from production.harvest_forms import HarvestRecordForm
from production.models import HarvestRecord, Variety
from sales.models import Customer, SalesOrder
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


def _harvest(tenant, quantity="20", *, actor=None, name="Tiram Putih"):
    return HarvestRecord.objects.create(
        tenant=tenant,
        variety=_variety(tenant, name),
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


def _offer(tenant, harvest, actor=None, **overrides):
    data = {
        "tenant": tenant,
        "harvest": harvest,
        "offered_quantity_kg": Decimal("10"),
        "price_per_kg": Decimal("45000.50"),
    }
    data.update(overrides)
    return create_offer(**data, actor=actor)


def _offer_payload(harvest, **overrides):
    data = {
        "harvest": harvest.pk,
        "offered_quantity_kg": "10",
        "price_per_kg": "45.000",
        "available_from": "",
        "available_until": "",
        "notes": "Panen pagi",
    }
    data.update(overrides)
    return data


def _harvest_payload(record, **overrides):
    data = {
        "harvest_date": record.harvest_date.isoformat(),
        "variety": record.variety_id,
        "quantity_kg": format_angka(record.quantity_kg, 4),
        "grade": record.grade,
        "notes": record.notes,
    }
    data.update(overrides)
    return data


def test_staff_offer_urls_and_access_controls(
    client, tenant, owner, plan, features, make_member
):
    assert reverse("portal-manage-offer-list") == "/portal/kelola/penawaran/"
    create_url = reverse("portal-manage-offer-create")
    assert create_url.startswith("/portal/kelola/penawaran/")

    harvest = _harvest(tenant, "20", actor=owner)
    draft = _offer(tenant, harvest, owner)
    update_url = reverse("portal-manage-offer-update", args=[draft.pk])
    publish_url = reverse("portal-manage-offer-publish", args=[draft.pk])
    close_url = reverse("portal-manage-offer-close", args=[draft.pk])
    for url in (update_url, publish_url, close_url):
        assert url.startswith("/portal/kelola/penawaran/")

    assert client.get(reverse("portal-manage-offer-list")).status_code == 302
    assert client.get(create_url).status_code == 302

    viewer = make_member("viewer-penawaran@hifa", Membership.Role.VIEWER)
    _login(client, viewer)
    listing = client.get(reverse("portal-manage-offer-list"))
    assert listing.status_code == 200
    html = listing.content.decode()
    assert create_url not in html
    assert update_url not in html
    assert publish_url not in html
    assert close_url not in html

    assert client.get(create_url).status_code == 403
    assert client.post(create_url, _offer_payload(harvest)).status_code == 403
    assert client.get(update_url).status_code == 403
    assert client.post(update_url, _offer_payload(harvest)).status_code == 403
    assert client.post(publish_url).status_code == 403
    assert client.post(close_url).status_code == 403
    assert PortalOffer.objects.count() == 1

    PlanFeature.objects.filter(plan=plan, feature=features["portal-customer"]).delete()
    cache.clear()
    _login(client, owner)
    assert client.get(reverse("portal-manage-offer-list")).status_code == 403
    assert client.get(create_url).status_code == 403
    assert client.post(update_url, _offer_payload(harvest)).status_code == 403
    assert client.post(publish_url).status_code == 403
    assert client.post(close_url).status_code == 403


def test_create_requires_harvest_feature_but_publish_close_update_still_work(
    client, tenant, owner, plan, features
):
    harvest = _harvest(tenant, "20", actor=owner)
    draft = _offer(tenant, harvest, owner)
    PlanFeature.objects.filter(
        plan=plan, feature=features["mushroom-harvest"]
    ).delete()
    cache.clear()

    _login(client, owner)
    listing = client.get(reverse("portal-manage-offer-list"))
    assert listing.status_code == 200
    create_url = reverse("portal-manage-offer-create")
    assert create_url not in listing.content.decode()
    assert client.get(create_url).status_code == 403
    assert (
        client.post(create_url, _offer_payload(_harvest(tenant, "10", actor=owner))).status_code
        == 403
    )
    assert PortalOffer.objects.count() == 1

    update_url = reverse("portal-manage-offer-update", args=[draft.pk])
    assert client.get(update_url).status_code == 200
    updated = client.post(
        update_url,
        _offer_payload(
            harvest,
            offered_quantity_kg="11",
            price_per_kg="40.000",
            notes="Tetap bisa diubah",
        ),
    )
    assert updated.status_code == 302
    draft.refresh_from_db()
    assert draft.offered_quantity_kg == Decimal("11")
    assert draft.price_per_kg == Decimal("40000")

    published = client.post(reverse("portal-manage-offer-publish", args=[draft.pk]))
    assert published.status_code == 302
    draft.refresh_from_db()
    assert draft.status == PortalOffer.Status.OPEN

    closed = client.post(reverse("portal-manage-offer-close", args=[draft.pk]))
    assert closed.status_code == 302
    draft.refresh_from_db()
    assert draft.status == PortalOffer.Status.CLOSED


def test_offer_form_limits_harvests_and_prefills_quantity(
    client, tenant, other_tenant, owner
):
    other, other_owner = other_tenant
    own_first = _harvest(tenant, "12.5", actor=owner)
    own_second = _harvest(tenant, "20", actor=owner)
    foreign = _harvest(other, "25", actor=other_owner)

    form = OfferForm(tenant=tenant)
    choices = list(form.fields["harvest"].queryset)
    assert set(choices) == {own_first, own_second}
    assert foreign not in choices

    prefilled = OfferForm(tenant=tenant, initial={"harvest": own_first})
    assert prefilled.initial["offered_quantity_kg"] == own_first.quantity_kg

    _login(client, owner)
    create_url = reverse("portal-manage-offer-create")
    response = client.get(create_url, {"harvest": own_first.pk})
    assert response.status_code == 200
    assert response.context["form"].initial["offered_quantity_kg"] == own_first.quantity_kg
    html = response.content.decode()
    assert "12,5" in html
    assert foreign.variety.name not in html

    foreign_initial = client.get(create_url, {"harvest": foreign.pk})
    assert foreign_initial.status_code == 200
    assert "offered_quantity_kg" not in foreign_initial.context["form"].initial
    assert foreign.variety.name not in foreign_initial.content.decode()

    rejected = client.post(create_url, _offer_payload(foreign))
    assert rejected.status_code == 200
    assert "harvest" in rejected.context["form"].errors
    assert PortalOffer.objects.count() == 0


def test_staff_offer_workflow_uses_services_and_blocks_foreign_records(
    client, tenant, other_tenant, owner, customer
):
    other, other_owner = other_tenant
    harvest = _harvest(tenant, "20", actor=owner)
    second_harvest = _harvest(tenant, "15", actor=owner)
    foreign_harvest = _harvest(other, "30", actor=other_owner)
    buyer = _account("pembeli-workflow@hifa")
    _buyer_link(buyer, tenant, customer)
    today = timezone.localdate()

    before = {
        "orders": SalesOrder.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    }
    _login(client, owner)

    created = client.post(
        reverse("portal-manage-offer-create"),
        _offer_payload(
            harvest,
            offered_quantity_kg="12,5",
            price_per_kg="45.000,5",
            available_from=today.isoformat(),
            available_until=today.isoformat(),
            notes="  Panen pagi  ",
        ),
    )
    assert created.status_code == 302
    assert created.url == reverse("portal-manage-offer-list")
    offer = PortalOffer.objects.get()
    assert offer.status == PortalOffer.Status.DRAFT
    assert offer.created_by == owner
    assert offer.harvest == harvest
    assert offer.offered_quantity_kg == Decimal("12.5")
    assert offer.price_per_kg == Decimal("45000.50")
    assert offer.available_from == today
    assert offer.available_until == today
    assert offer.notes == "Panen pagi"

    update_url = reverse("portal-manage-offer-update", args=[offer.pk])
    publish_url = reverse("portal-manage-offer-publish", args=[offer.pk])
    close_url = reverse("portal-manage-offer-close", args=[offer.pk])
    listing = client.get(reverse("portal-manage-offer-list"))
    html = listing.content.decode()
    assert f"#{offer.pk}" in html
    assert "Draf" in html
    assert update_url in html
    assert publish_url in html
    assert "status-badge" in html
    assert "font-mono" in html

    changed_harvest = client.post(
        update_url,
        _offer_payload(second_harvest, offered_quantity_kg="11"),
    )
    assert changed_harvest.status_code == 200
    assert "harvest" in changed_harvest.context["form"].errors
    offer.refresh_from_db()
    assert offer.harvest == harvest
    assert offer.offered_quantity_kg == Decimal("12.5")

    updated = client.post(
        update_url,
        _offer_payload(
            harvest,
            offered_quantity_kg="11",
            price_per_kg="40.000",
            notes="Revisi",
        ),
    )
    assert updated.status_code == 302
    offer.refresh_from_db()
    assert offer.offered_quantity_kg == Decimal("11")
    assert offer.price_per_kg == Decimal("40000")
    assert offer.notes == "Revisi"

    assert client.get(publish_url).status_code == 405
    offer.refresh_from_db()
    assert offer.status == PortalOffer.Status.DRAFT
    published = client.post(publish_url)
    assert published.status_code == 302
    offer.refresh_from_db()
    assert offer.status == PortalOffer.Status.OPEN
    notification = PortalNotification.objects.get()
    assert notification.account == buyer
    assert notification.offer_id == offer.pk

    assert client.get(close_url).status_code == 405
    offer.refresh_from_db()
    assert offer.status == PortalOffer.Status.OPEN
    closed = client.post(close_url)
    assert closed.status_code == 302
    offer.refresh_from_db()
    assert offer.status == PortalOffer.Status.CLOSED
    assert offer.closed_at is not None

    closed_update = client.post(
        update_url,
        _offer_payload(harvest, offered_quantity_kg="10"),
        follow=True,
    )
    assert closed_update.status_code == 200
    assert "tidak dapat diubah" in closed_update.content.decode()
    offer.refresh_from_db()
    assert offer.offered_quantity_kg == Decimal("11")

    foreign_offer = _offer(other, foreign_harvest, other_owner)
    foreign_urls = {
        "update": reverse("portal-manage-offer-update", args=[foreign_offer.pk]),
        "publish": reverse("portal-manage-offer-publish", args=[foreign_offer.pk]),
        "close": reverse("portal-manage-offer-close", args=[foreign_offer.pk]),
    }
    assert client.get(foreign_urls["update"]).status_code == 404
    assert (
        client.post(foreign_urls["update"], _offer_payload(foreign_harvest)).status_code
        == 404
    )
    assert client.post(foreign_urls["publish"]).status_code == 404
    assert client.post(foreign_urls["close"]).status_code == 404
    foreign_offer.refresh_from_db()
    assert foreign_offer.status == PortalOffer.Status.DRAFT

    assert {
        "orders": SalesOrder.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    } == before


def test_offer_actions_report_service_validation_errors_without_500(
    client, tenant, owner
):
    harvest = _harvest(tenant, "10", actor=owner)
    _login(client, owner)

    too_large = client.post(
        reverse("portal-manage-offer-create"),
        _offer_payload(harvest, offered_quantity_kg="11"),
    )
    assert too_large.status_code == 200
    assert too_large.context["form"].errors
    assert "tidak boleh melebihi" in too_large.content.decode()
    assert PortalOffer.objects.count() == 0

    first = _offer(tenant, harvest, owner)
    second = _offer(tenant, harvest, owner)
    too_large_update = client.post(
        reverse("portal-manage-offer-update", args=[first.pk]),
        _offer_payload(harvest, offered_quantity_kg="11"),
    )
    assert too_large_update.status_code == 200
    assert too_large_update.context["form"].errors
    assert "tidak boleh melebihi" in too_large_update.content.decode()
    first.refresh_from_db()
    assert first.offered_quantity_kg == Decimal("10")
    assert (
        client.post(reverse("portal-manage-offer-publish", args=[first.pk])).status_code
        == 302
    )
    duplicate = client.post(
        reverse("portal-manage-offer-publish", args=[second.pk]), follow=True
    )
    assert duplicate.status_code == 200
    assert "Sudah ada penawaran terbuka" in duplicate.content.decode()
    second.refresh_from_db()
    assert second.status == PortalOffer.Status.DRAFT

    close_draft = client.post(
        reverse("portal-manage-offer-close", args=[second.pk]), follow=True
    )
    assert close_draft.status_code == 200
    assert "Hanya penawaran terbuka" in close_draft.content.decode()
    second.refresh_from_db()
    assert second.status == PortalOffer.Status.DRAFT


def test_buyer_offer_list_only_open_for_active_buyer_links(
    client, tenant, other_tenant, owner, customer
):
    other, other_owner = other_tenant
    assert reverse("portal-offer-list") == "/portal/penawaran/"

    buyer = _account("pembeli-daftar@hifa")
    _buyer_link(buyer, tenant, customer)
    other_customer = Customer.objects.create(tenant=other, name="Pembeli Tenant Lain")
    _buyer_link(buyer, other, other_customer, active=False)

    open_offer = _offer(tenant, _harvest(tenant, "10", actor=owner), owner)
    publish_offer(open_offer, actor=owner)
    closed_offer = _offer(tenant, _harvest(tenant, "10", actor=owner), owner)
    publish_offer(closed_offer, actor=owner)
    close_offer(closed_offer, actor=owner)
    draft_offer = _offer(tenant, _harvest(tenant, "10", actor=owner), owner)
    foreign_offer = _offer(other, _harvest(other, "10", actor=other_owner), other_owner)
    publish_offer(foreign_offer, actor=other_owner)

    _login(client, buyer.user)
    response = client.get(reverse("portal-offer-list"))
    assert response.status_code == 200
    html = response.content.decode()
    detail_url = reverse("portal-offer-detail", args=[open_offer.pk])
    assert detail_url in html
    assert f"#{open_offer.pk}" in html
    assert open_offer.harvest.variety.name in html
    assert "Terbuka" in html
    assert "status-badge" in html
    assert "font-mono" in html
    assert "tabular-nums" in html
    assert reverse("portal-offer-list") in html
    assert "Penawaran" in html
    assert reverse("portal-offer-detail", args=[closed_offer.pk]) not in html
    assert closed_offer.harvest.variety.name not in html
    assert draft_offer.harvest.variety.name not in html
    assert foreign_offer.harvest.variety.name not in html
    assert [offer.pk for offer in response.context["offers"]] == [open_offer.pk]
    assert response.context["tenant"] is None

    supplier = _account("pemasok-daftar@hifa")
    supplier_link = PartnerLink.objects.create(
        tenant=tenant,
        account=supplier,
        role=PartnerLink.Role.SUPPLIER,
        supplier_id=_supplier(tenant).pk,
        accepted_at=timezone.now(),
    )
    assert supplier_link.is_active
    client.logout()
    _login(client, supplier.user)
    supplier_response = client.get(reverse("portal-offer-list"))
    assert supplier_response.status_code == 200
    assert "Belum ada penawaran" in supplier_response.content.decode()


def _supplier(tenant):
    from inventory.models import Supplier

    return Supplier.objects.create(tenant=tenant, name=f"Pemasok {uuid.uuid4().hex[:6]}")


def test_buyer_offer_detail_scope_and_revoked_link_blocks_notification_link(
    client, tenant, other_tenant, owner, customer
):
    other, other_owner = other_tenant
    assert reverse("portal-offer-detail", args=[1]) == "/portal/penawaran/1/"

    buyer = _account("pembeli-detail@hifa")
    link = _buyer_link(buyer, tenant, customer)
    open_offer = _offer(
        tenant, _harvest(tenant, "10", actor=owner), owner, notes="Panen segar"
    )
    publish_offer(open_offer, actor=owner)
    closed_offer = _offer(tenant, _harvest(tenant, "10", actor=owner), owner)
    publish_offer(closed_offer, actor=owner)
    close_offer(closed_offer, actor=owner)
    draft_offer = _offer(tenant, _harvest(tenant, "10", actor=owner), owner)
    foreign_offer = _offer(other, _harvest(other, "10", actor=other_owner), other_owner)
    publish_offer(foreign_offer, actor=other_owner)

    create_notification(
        account=buyer,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Penawaran baru untuk Anda",
        message="Silakan buka detail penawaran.",
        offer_id=open_offer.pk,
    )
    create_notification(
        account=buyer,
        tenant=tenant,
        kind=PortalNotification.Kind.REQUEST_STATUS,
        title="Status permintaan tanpa penawaran",
        message="Permintaan Anda diperbarui.",
        request_id=99,
    )

    _login(client, buyer.user)
    detail_url = reverse("portal-offer-detail", args=[open_offer.pk])
    detail = client.get(detail_url)
    assert detail.status_code == 200
    html = detail.content.decode()
    assert open_offer.harvest.variety.name in html
    assert "Panen segar" in html
    assert f"#{open_offer.pk}" in html
    assert "Terbuka" in html
    assert "status-badge" in html
    assert "font-mono" in html
    assert "tabular-nums" in html
    assert "Belum ada formulir" not in html

    closed_detail = client.get(reverse("portal-offer-detail", args=[closed_offer.pk]))
    assert closed_detail.status_code == 200
    assert "Ditutup" in closed_detail.content.decode()
    assert client.get(
        reverse("portal-offer-detail", args=[draft_offer.pk])
    ).status_code == 404
    assert client.get(
        reverse("portal-offer-detail", args=[foreign_offer.pk])
    ).status_code == 404

    notifications = client.get(reverse("portal-notification-list"))
    assert notifications.status_code == 200
    notification_html = notifications.content.decode()
    assert f'href="{detail_url}"' in notification_html
    assert "Status permintaan tanpa penawaran" in notification_html

    link.is_active = False
    link.revoked_at = timezone.now()
    link.save(update_fields=["is_active", "revoked_at", "updated_at"])

    assert client.get(detail_url).status_code == 404
    assert client.get(
        reverse("portal-offer-detail", args=[closed_offer.pk])
    ).status_code == 404

    client.logout()
    staff_without_account = User.objects.create_user(
        email="tanpa-akun@hifa", password="rahasia-kuat-123"
    )
    _login(client, staff_without_account)
    assert client.get(reverse("portal-offer-list")).status_code == 403
    assert client.get(detail_url).status_code == 403


def test_harvest_form_locks_core_fields_while_offer_open(client, tenant, owner):
    harvest = _harvest(tenant, "20", actor=owner)
    replacement_variety = _variety(tenant, "Jamur Kuping")
    draft = _offer(tenant, harvest, owner)

    # Draf belum mengunci perubahan panen.
    draft_form = HarvestRecordForm(
        data=_harvest_payload(harvest, quantity_kg="18", notes="Draf masih boleh"),
        tenant=tenant,
        instance=harvest,
    )
    assert draft_form.is_valid(), draft_form.errors
    draft_form.save()
    harvest.refresh_from_db()
    assert harvest.quantity_kg == Decimal("18")

    publish_offer(draft, actor=owner)
    harvest.refresh_from_db()

    notes_form = HarvestRecordForm(
        data=_harvest_payload(harvest, grade="B", notes="Catatan baru"),
        tenant=tenant,
        instance=harvest,
    )
    assert notes_form.is_valid(), notes_form.errors
    notes_form.save()
    harvest.refresh_from_db()
    assert harvest.grade == "B"
    assert harvest.notes == "Catatan baru"

    base = _harvest_payload(harvest)
    changes = {
        "harvest_date": (harvest.harvest_date + timezone.timedelta(days=1)).isoformat(),
        "variety": replacement_variety.pk,
        "quantity_kg": "19",
    }
    for field_name, value in changes.items():
        form = HarvestRecordForm(
            data={**base, field_name: value},
            tenant=tenant,
            instance=harvest,
        )
        assert not form.is_valid(), field_name
        assert field_name in form.errors

    _login(client, owner)
    response = client.post(
        reverse("production-harvest-update", args=[harvest.pk]),
        {**base, "quantity_kg": "19"},
    )
    assert response.status_code == 200
    harvest.refresh_from_db()
    assert harvest.quantity_kg == Decimal("18")

    close_offer(draft, actor=owner)
    unlocked = HarvestRecordForm(
        data=_harvest_payload(harvest, quantity_kg="19"),
        tenant=tenant,
        instance=harvest,
    )
    assert unlocked.is_valid(), unlocked.errors
    unlocked.save()
    harvest.refresh_from_db()
    assert harvest.quantity_kg == Decimal("19")


def test_offer_templates_follow_hifa_ledger_and_navigation():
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
        ("manage/offers.html", "{% extends 'base.html' %}", True),
        ("manage/offer_form.html", "{% extends 'base.html' %}", False),
        ("offer_list.html", "{% extends 'portal/base.html' %}", True),
        ("offer_detail.html", "{% extends 'portal/base.html' %}", True),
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

    subnav = (root / "manage/_subnav.html").read_text(encoding="utf-8")
    assert "portal-manage-offer-list" in subnav
    assert "Penawaran" in subnav
    base = (root / "base.html").read_text(encoding="utf-8")
    assert "portal-offer-list" in base
    assert "Penawaran" in base
    notifications = (root / "notifications.html").read_text(encoding="utf-8")
    assert "portal-offer-detail" in notifications
    for token in forbidden:
        assert token not in notifications, token
