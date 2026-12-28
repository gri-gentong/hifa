"""Layanan penawaran Portal Mitra."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from finance.models import JournalEntry
from inventory.models import MaterialMovement, Supplier
from portal.models import (
    PartnerLink,
    PortalAccount,
    PortalNotification,
    PortalOffer,
)
from portal.offers import (
    buyer_visible_offers,
    close_offer,
    create_offer,
    publish_offer,
    update_offer,
)
from production.models import HarvestRecord, Variety
from sales.models import Customer, SalesOrder

pytestmark = pytest.mark.django_db
User = get_user_model()


def _harvest(tenant, quantity="12.5", *, actor=None, name="Tiram Putih"):
    suffix = HarvestRecord.objects.count() + Variety.objects.count() + 1
    variety = Variety.objects.create(
        tenant=tenant,
        name=f"{name} {suffix}",
        code=f"{name.lower().replace(' ', '-')}-{suffix}",
    )
    return HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        quantity_kg=Decimal(quantity),
        recorded_by=actor,
    )


def _account(email, display_name="Mitra Portal"):
    user = User.objects.create_user(email=email, password="rahasia-kuat-123")
    return PortalAccount.objects.create(user=user, display_name=display_name)


def _buyer_link(account, tenant, customer, *, is_active=True):
    return PartnerLink.objects.create(
        tenant=tenant,
        account=account,
        role=PartnerLink.Role.BUYER,
        customer=customer,
        is_active=is_active,
        accepted_at=timezone.now() if is_active else None,
        revoked_at=None if is_active else timezone.now(),
    )


def _offer_kwargs(base_harvest, **overrides):
    data = {
        "tenant": base_harvest.tenant,
        "harvest": base_harvest,
        "offered_quantity_kg": Decimal("10"),
        "price_per_kg": Decimal("45000.50"),
    }
    data.update(overrides)
    return data


def test_create_memvalidasi_kuantitas_harga_tanggal_dan_tenant_panen(
    tenant, other_tenant, owner
):
    other, _ = other_tenant
    harvest = _harvest(tenant, "12.5", actor=owner)
    foreign_harvest = _harvest(other, "20", actor=owner)
    today = timezone.localdate()

    invalid_cases = [
        {"offered_quantity_kg": Decimal("0")},
        {"offered_quantity_kg": Decimal("-1")},
        {"offered_quantity_kg": Decimal("12.5001")},
        {"price_per_kg": Decimal("0")},
        {"price_per_kg": Decimal("-500")},
        {"available_from": today, "available_until": today - timezone.timedelta(days=1)},
        {"harvest": foreign_harvest},
    ]
    for overrides in invalid_cases:
        with pytest.raises(ValidationError):
            create_offer(**_offer_kwargs(harvest, **overrides), actor=owner)

    assert PortalOffer.objects.count() == 0
    assert PortalNotification.objects.count() == 0

    offer = create_offer(
        **_offer_kwargs(
            harvest,
            offered_quantity_kg="12.5",
            available_from=today,
            available_until=today,
            notes="  Panen pagi  ",
        ),
        actor=owner,
    )
    assert offer.pk is not None
    assert offer.tenant == tenant
    assert offer.harvest == harvest
    assert offer.offered_quantity_kg == Decimal("12.5")
    assert offer.price_per_kg == Decimal("45000.50")
    assert offer.available_from == today
    assert offer.available_until == today
    assert offer.notes == "Panen pagi"
    assert offer.status == PortalOffer.Status.DRAFT
    assert offer.created_by == owner
    assert offer.created_at is not None
    assert offer.updated_at is not None
    assert offer.published_at is None
    assert offer.closed_at is None

    quantity_field = PortalOffer._meta.get_field("offered_quantity_kg")
    price_field = PortalOffer._meta.get_field("price_per_kg")
    assert (quantity_field.max_digits, quantity_field.decimal_places) == (15, 4)
    assert (price_field.max_digits, price_field.decimal_places) == (19, 2)
    with pytest.raises(ValidationError):
        PortalOffer.objects.create(
            tenant=tenant,
            harvest=harvest,
            offered_quantity_kg=Decimal("0"),
            price_per_kg=Decimal("1000"),
        )
    assert PortalOffer.objects.count() == 1


def test_update_mengizinkan_draf_dan_open_menolak_closed(tenant, owner, customer):
    harvest = _harvest(tenant, "20", actor=owner)
    today = timezone.localdate()
    offer = create_offer(**_offer_kwargs(harvest), actor=owner)

    updated = update_offer(
        offer,
        offered_quantity_kg="18.75",
        price_per_kg="40000",
        available_from=today,
        available_until=today + timezone.timedelta(days=3),
        notes="  Revisi draf  ",
    )
    assert updated.pk == offer.pk
    assert updated.offered_quantity_kg == Decimal("18.75")
    assert updated.price_per_kg == Decimal("40000")
    assert updated.notes == "Revisi draf"

    account = _account("pembeli-revisi@hifa")
    revoked_account = _account("pembeli-dicabut@hifa")
    _buyer_link(account, tenant, customer)
    revoked_link = _buyer_link(
        revoked_account,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Dicabut"),
    )
    publish_offer(updated, actor=owner)
    notification = PortalNotification.objects.get(offer_id=updated.pk, account=account)
    revoked_notification = PortalNotification.objects.get(
        offer_id=updated.pk, account=revoked_account
    )
    read_at = timezone.now()
    PortalNotification.objects.filter(pk__in=[notification.pk, revoked_notification.pk]).update(
        read_at=read_at
    )
    revoked_link.is_active = False
    revoked_link.revoked_at = timezone.now()
    revoked_link.save(update_fields=["is_active", "revoked_at", "updated_at"])

    updated_open = update_offer(
        updated,
        offered_quantity_kg="19",
        price_per_kg="41000",
    )
    assert updated_open.status == PortalOffer.Status.OPEN
    assert updated_open.offered_quantity_kg == Decimal("19")
    assert updated_open.price_per_kg == Decimal("41000")
    assert updated_open.available_from is None
    assert updated_open.available_until is None
    assert updated_open.notes == ""
    notification.refresh_from_db()
    assert notification.title.startswith("Penawaran diperbarui")
    assert "19 kg @ Rp 41000/kg" in notification.message
    assert notification.read_at is None
    revoked_notification.refresh_from_db()
    assert "18.7500 kg @ Rp 40000.00/kg" in revoked_notification.message
    assert revoked_notification.read_at == read_at

    close_offer(updated_open, actor=owner)
    with pytest.raises(ValidationError):
        update_offer(
            updated_open,
            offered_quantity_kg="10",
            price_per_kg="45000",
        )

    with pytest.raises(ValidationError):
        update_offer(
            offer,
            offered_quantity_kg="20.0001",
            price_per_kg="45000",
        )
    with pytest.raises(ValidationError):
        update_offer(
            offer,
            offered_quantity_kg="10",
            price_per_kg="0",
        )
    updated_open.refresh_from_db()
    assert updated_open.status == PortalOffer.Status.CLOSED
    assert updated_open.offered_quantity_kg == Decimal("19")


def test_satu_penawaran_open_per_panen_ditegakkan_oleh_layanan_dan_database(
    tenant, owner
):
    harvest = _harvest(tenant, "20", actor=owner)
    first = create_offer(**_offer_kwargs(harvest), actor=owner)
    second = create_offer(**_offer_kwargs(harvest), actor=owner)

    published = publish_offer(first, actor=owner)
    assert published.status == PortalOffer.Status.OPEN
    assert published.published_at is not None

    with pytest.raises(ValidationError):
        publish_offer(second, actor=owner)
    second.refresh_from_db()
    assert second.status == PortalOffer.Status.DRAFT
    assert second.published_at is None

    constraint = next(
        item
        for item in PortalOffer._meta.constraints
        if item.name == "uniq_portal_offer_open_harvest"
    )
    assert tuple(constraint.fields) == ("harvest",)
    assert "status" in str(constraint.condition)
    with pytest.raises(IntegrityError), transaction.atomic():
        PortalOffer.objects.filter(pk=second.pk).update(status=PortalOffer.Status.OPEN)

    closed = close_offer(published, actor=owner)
    assert closed.status == PortalOffer.Status.CLOSED
    assert closed.closed_at is not None
    assert publish_offer(second, actor=owner).status == PortalOffer.Status.OPEN


def test_publish_mengunci_panen_dan_membuat_satu_notifikasi_per_akun_buyer_unik(
    tenant, other_tenant, owner, customer
):
    other, _ = other_tenant
    harvest = _harvest(tenant, "20", actor=owner)
    second_customer = Customer.objects.create(tenant=tenant, name="Pembeli Kedua")
    other_customer = Customer.objects.create(tenant=other, name="Pembeli Tenant Lain")

    multi_account = _account("multi@hifa", "Buyer Dua Tautan")
    single_account = _account("single@hifa", "Buyer Satu Tautan")
    supplier_account = _account("supplier@hifa", "Supplier")
    revoked_account = _account("revoked@hifa", "Buyer Dicabut")
    foreign_account = _account("foreign@hifa", "Buyer Tenant Lain")

    _buyer_link(multi_account, tenant, customer)
    _buyer_link(multi_account, tenant, second_customer)
    _buyer_link(single_account, tenant, second_customer)
    PartnerLink.objects.create(
        tenant=tenant,
        account=supplier_account,
        role=PartnerLink.Role.SUPPLIER,
        supplier=Supplier.objects.create(tenant=tenant, name="Pemasok Mitra"),
    )
    _buyer_link(revoked_account, tenant, customer, is_active=False)
    _buyer_link(foreign_account, other, other_customer)

    offer = create_offer(**_offer_kwargs(harvest), actor=owner)
    with CaptureQueriesContext(connection) as queries:
        publish_offer(offer, actor=owner)

    if connection.features.has_select_for_update:
        assert any("FOR UPDATE" in query["sql"].upper() for query in queries.captured_queries)

    notifications = PortalNotification.objects.order_by("account_id")
    assert notifications.count() == 2
    assert set(notifications.values_list("account_id", flat=True)) == {
        multi_account.pk,
        single_account.pk,
    }
    for notification in notifications:
        assert notification.kind == PortalNotification.Kind.OFFER_PUBLISHED
        assert notification.tenant == tenant
        assert notification.offer_id == offer.pk
        assert notification.request_id is None
        assert notification.read_at is None
        assert notification.title
        assert notification.message

    with pytest.raises(ValidationError):
        publish_offer(offer, actor=owner)
    assert PortalNotification.objects.count() == 2


def test_publish_tanpa_buyer_aktif_tetap_membuka_dan_tidak_mengirim_notifikasi(
    tenant, owner, supplier
):
    harvest = _harvest(tenant, "10", actor=owner)
    account = _account("supplier-only@hifa")
    PartnerLink.objects.create(
        tenant=tenant,
        account=account,
        role=PartnerLink.Role.SUPPLIER,
        supplier=supplier,
    )
    offer = create_offer(**_offer_kwargs(harvest), actor=owner)

    published = publish_offer(offer, actor=owner)
    assert published.status == PortalOffer.Status.OPEN
    assert published.published_at is not None
    assert PortalNotification.objects.count() == 0


def test_publish_dan_close_menolak_transisi_status_tidak_sah(tenant, owner):
    harvest = _harvest(tenant, "10", actor=owner)
    draft = create_offer(**_offer_kwargs(harvest), actor=owner)

    with pytest.raises(ValidationError):
        close_offer(draft, actor=owner)
    draft.refresh_from_db()
    assert draft.status == PortalOffer.Status.DRAFT
    assert draft.closed_at is None

    open_offer = publish_offer(draft, actor=owner)
    with pytest.raises(ValidationError):
        publish_offer(open_offer, actor=owner)

    closed = close_offer(open_offer, actor=owner)
    assert closed.status == PortalOffer.Status.CLOSED
    assert closed.closed_at is not None
    with pytest.raises(ValidationError):
        publish_offer(closed, actor=owner)
    with pytest.raises(ValidationError):
        close_offer(closed, actor=owner)


def test_buyer_visible_offers_hanya_non_draft_dan_tautan_buyer_aktif(
    tenant, other_tenant, owner, customer
):
    other, _ = other_tenant
    harvest_draft = _harvest(tenant, "20", actor=owner)
    harvest_open = _harvest(tenant, "15", actor=owner)
    harvest_closed = _harvest(tenant, "10", actor=owner)
    other_harvest = _harvest(other, "20", actor=owner)
    draft = create_offer(**_offer_kwargs(harvest_draft), actor=owner)
    open_offer = create_offer(**_offer_kwargs(harvest_open), actor=owner)
    closed_offer = create_offer(**_offer_kwargs(harvest_closed), actor=owner)
    publish_offer(open_offer, actor=owner)
    publish_offer(closed_offer, actor=owner)
    close_offer(closed_offer, actor=owner)

    other_customer = Customer.objects.create(tenant=other, name="Pembeli Lain")
    foreign_open = create_offer(**_offer_kwargs(other_harvest), actor=owner)
    publish_offer(foreign_open, actor=owner)

    account = _account("pembeli@hifa")
    _buyer_link(account, tenant, customer)
    _buyer_link(
        account,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Kedua"),
    )
    revoked = _buyer_link(account, other, other_customer, is_active=False)

    visible = list(buyer_visible_offers(account))
    assert set(visible) == {open_offer, closed_offer}
    assert draft not in visible
    assert foreign_open not in visible

    revoked.is_active = True
    revoked.revoked_at = None
    revoked.save(update_fields=["is_active", "revoked_at", "updated_at"])
    assert set(buyer_visible_offers(account)) == {open_offer, closed_offer, foreign_open}

    other_account = _account("tanpa-tautan@hifa")
    assert list(buyer_visible_offers(other_account)) == []


def test_buyer_visible_offers_mengikuti_masa_ketersediaan_dan_mempertahankan_riwayat(
    tenant, owner, customer
):
    today = timezone.localdate()
    offers = {}
    schedules = {
        "starts_today": {"available_from": today},
        "ends_today": {"available_until": today},
        "undated": {},
        "future": {"available_from": today + timezone.timedelta(days=1)},
        "expired": {"available_until": today - timezone.timedelta(days=1)},
        "closed_expired": {"available_until": today - timezone.timedelta(days=1)},
    }
    for name, dates in schedules.items():
        harvest = _harvest(tenant, actor=owner, name=f"Tiram {name}")
        offer = create_offer(**_offer_kwargs(harvest, **dates), actor=owner)
        offers[name] = publish_offer(offer, actor=owner)
    close_offer(offers["closed_expired"], actor=owner)

    account = _account("pembeli-masa@hifa")
    _buyer_link(account, tenant, customer)

    assert set(buyer_visible_offers(account)) == {
        offers["starts_today"],
        offers["ends_today"],
        offers["undated"],
        offers["closed_expired"],
    }


def test_publish_memvalidasi_ulang_kuantitas_panen_yang_berubah(tenant, owner):
    harvest = _harvest(tenant, "20", actor=owner)
    offer = create_offer(
        **_offer_kwargs(harvest, offered_quantity_kg="18"),
        actor=owner,
    )
    HarvestRecord.objects.filter(pk=harvest.pk).update(quantity_kg=Decimal("10"))

    with pytest.raises(ValidationError):
        publish_offer(offer, actor=owner)

    offer.refresh_from_db()
    assert offer.status == PortalOffer.Status.DRAFT
    assert offer.published_at is None
    assert PortalNotification.objects.count() == 0


def test_operasi_penawaran_tidak_mengubah_penjualan_stok_atau_jurnal(
    tenant, owner, customer
):
    harvest = _harvest(tenant, "10", actor=owner)
    buyer = _account("pembeli@hifa")
    _buyer_link(buyer, tenant, customer)
    before = {
        "orders": SalesOrder.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    }

    offer = create_offer(**_offer_kwargs(harvest), actor=owner)
    update_offer(offer, offered_quantity_kg="9", price_per_kg="40000")
    publish_offer(offer, actor=owner)
    close_offer(offer, actor=owner)
    list(buyer_visible_offers(buyer))
    assert PortalNotification.objects.count() == 1

    assert {
        "orders": SalesOrder.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    } == before
