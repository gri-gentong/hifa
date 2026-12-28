"""Layanan permintaan Portal Mitra."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from finance.models import JournalEntry
from inventory.models import MaterialMovement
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
    cancel_request,
    complete_request,
    decline_request,
    submit_request,
)
from production.models import HarvestRecord, Variety
from sales.models import (
    Customer,
    SalesInvoice,
    SalesOrder,
    SalesPayment,
)
from tenancy.models import Membership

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


def _open_offer(tenant, owner, *, quantity="10"):
    harvest = _harvest(tenant, "20", actor=owner)
    offer = create_offer(
        tenant=tenant,
        harvest=harvest,
        offered_quantity_kg=Decimal(quantity),
        price_per_kg=Decimal("45000.50"),
        actor=owner,
    )
    return publish_offer(offer, actor=owner)


def _request(offer, link, *, quantity="5", message="  Halal  ", actor=None):
    return submit_request(
        offer=offer,
        buyer_link=link,
        quantity_kg=quantity,
        message=message,
        actor=actor if actor is not None else link.account.user,
    )


def test_submit_memvalidasi_tautan_penawaran_kuantitas_dan_aktor(
    tenant, other_tenant, owner, customer, supplier
):
    other, other_owner = other_tenant
    offer = _open_offer(tenant, owner, quantity="10")
    account = _account("pembeli@hifa")
    link = _buyer_link(account, tenant, customer)
    draft_offer = create_offer(
        tenant=tenant,
        harvest=_harvest(tenant, "20", actor=owner),
        offered_quantity_kg=Decimal("10"),
        price_per_kg=Decimal("10000"),
        actor=owner,
    )

    inactive_account = _account("nonaktif@hifa")
    inactive_link = _buyer_link(
        inactive_account,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Nonaktif"),
        is_active=False,
    )
    supplier_account = _account("pemasok@hifa")
    supplier_link = PartnerLink.objects.create(
        tenant=tenant,
        account=supplier_account,
        role=PartnerLink.Role.SUPPLIER,
        supplier=supplier,
    )
    foreign_account = _account("asing@hifa")
    foreign_link = _buyer_link(
        foreign_account,
        other,
        Customer.objects.create(tenant=other, name="Pembeli Asing"),
    )
    other_buyer = _account("pembeli-lain@hifa")
    _buyer_link(
        other_buyer,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Lain"),
    )

    invalid_submissions = [
        {"offer": draft_offer, "buyer_link": link, "quantity_kg": "5"},
        {"offer": offer, "buyer_link": inactive_link, "quantity_kg": "5"},
        {"offer": offer, "buyer_link": supplier_link, "quantity_kg": "5"},
        {"offer": offer, "buyer_link": foreign_link, "quantity_kg": "5"},
        {"offer": offer, "buyer_link": link, "quantity_kg": "5", "actor": owner},
        {"offer": offer, "buyer_link": link, "quantity_kg": "0"},
        {"offer": offer, "buyer_link": link, "quantity_kg": "-1"},
        {"offer": offer, "buyer_link": link, "quantity_kg": "10.0001"},
        {"offer": offer, "buyer_link": link, "quantity_kg": "bukan-angka"},
    ]
    for params in invalid_submissions:
        with pytest.raises(ValidationError):
            submit_request(**params, message="")
    assert PortalRequest.objects.count() == 0
    assert PortalNotification.objects.count() == 0

    request_item = submit_request(
        offer=offer,
        buyer_link=link,
        quantity_kg="10",
        message="  Panen pagi  ",
        actor=account.user,
    )
    assert request_item.pk is not None
    assert request_item.offer == offer
    assert request_item.tenant == tenant
    assert request_item.buyer_link == link
    assert request_item.quantity_kg == Decimal("10")
    assert request_item.message == "Panen pagi"
    assert request_item.status == PortalRequest.Status.NEW
    assert request_item.responded_by is None
    assert request_item.responded_at is None
    assert request_item.created_at is not None
    assert request_item.updated_at is not None

    # Tanpa actor tetap diperbolehkan untuk pemanggil internal.
    second_account = _account("kedua@hifa")
    second_link = _buyer_link(
        second_account,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Kedua"),
    )
    second = submit_request(
        offer=offer,
        buyer_link=second_link,
        quantity_kg="10",
        message=None,
    )
    assert second.message == ""
    assert second.quantity_kg == Decimal("10")
    assert PortalRequest.objects.count() == 2


def test_model_permintaan_field_indeks_dan_constraint(tenant, owner, customer):
    quantity_field = PortalRequest._meta.get_field("quantity_kg")
    assert (quantity_field.max_digits, quantity_field.decimal_places) == (15, 4)
    assert PortalRequest._meta.get_field("offer").remote_field.on_delete.__name__ == "PROTECT"
    assert (
        PortalRequest._meta.get_field("buyer_link").remote_field.on_delete.__name__
        == "PROTECT"
    )
    assert (
        PortalRequest._meta.get_field("responded_by").remote_field.on_delete.__name__
        == "SET_NULL"
    )
    index_fields = {
        tuple(index.fields) for index in PortalRequest._meta.indexes
    }
    assert ("tenant", "status") in index_fields
    assert ("offer",) in index_fields
    constraint = next(
        item
        for item in PortalRequest._meta.constraints
        if item.name == "portal_request_qty_positive"
    )
    assert "quantity_kg" in str(constraint.condition)

    offer = _open_offer(tenant, owner)
    account = _account("batas@hifa")
    link = _buyer_link(account, tenant, customer)
    request_item = _request(offer, link)
    with pytest.raises(IntegrityError), transaction.atomic():
        PortalRequest.objects.filter(pk=request_item.pk).update(
            quantity_kg=Decimal("0")
        )
    assert PortalRequest.objects.get(pk=request_item.pk).status == PortalRequest.Status.NEW


def test_submit_mengunci_baris_dan_membaca_ulang_penawaran_serta_tautan(
    tenant, owner, customer
):
    offer = _open_offer(tenant, owner)
    account = _account("kunci@hifa")
    link = _buyer_link(account, tenant, customer)

    with CaptureQueriesContext(connection) as queries:
        created = _request(offer, link)
    if connection.features.has_select_for_update:
        assert any("FOR UPDATE" in query["sql"].upper() for query in queries.captured_queries)
    assert created.pk is not None

    stale_offer = PortalOffer.objects.get(pk=offer.pk)
    PortalOffer.objects.filter(pk=offer.pk).update(status=PortalOffer.Status.CLOSED)
    with pytest.raises(ValidationError):
        submit_request(
            offer=stale_offer,
            buyer_link=link,
            quantity_kg="1",
            actor=account.user,
        )

    PortalOffer.objects.filter(pk=offer.pk).update(status=PortalOffer.Status.OPEN)
    stale_link = PartnerLink.objects.get(pk=link.pk)
    PartnerLink.objects.filter(pk=link.pk).update(is_active=False)
    with pytest.raises(ValidationError):
        submit_request(
            offer=offer,
            buyer_link=stale_link,
            quantity_kg="1",
            actor=account.user,
        )
    assert PortalRequest.objects.count() == 1


def test_transisi_tenant_membuat_notifikasi_dan_menolak_status_terlarang(
    tenant, owner, customer, make_member
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-transisi@hifa")
    link = _buyer_link(account, tenant, customer)
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)

    first = _request(offer, link, quantity="4")
    accepted = accept_request(first, actor=owner)
    assert accepted.status == PortalRequest.Status.ACCEPTED
    assert accepted.responded_by == owner
    assert accepted.responded_at is not None
    assert PortalNotification.objects.filter(
        kind=PortalNotification.Kind.REQUEST_STATUS,
        account=account,
        tenant=tenant,
        request_id=first.pk,
        offer_id=offer.pk,
    ).count() == 1
    notification = PortalNotification.objects.get(request_id=first.pk)
    assert notification.kind == PortalNotification.Kind.REQUEST_STATUS
    assert notification.read_at is None
    assert notification.title
    assert notification.message

    completed = complete_request(accepted, actor=manager)
    assert completed.status == PortalRequest.Status.COMPLETED
    assert completed.responded_by == manager
    assert PortalNotification.objects.filter(request_id=first.pk).count() == 2

    second = _request(offer, link, quantity="3")
    declined = decline_request(second, actor=owner)
    assert declined.status == PortalRequest.Status.DECLINED
    assert declined.responded_by == owner
    assert declined.responded_at is not None
    assert PortalNotification.objects.filter(
        request_id=second.pk,
        kind=PortalNotification.Kind.REQUEST_STATUS,
    ).count() == 1

    # Transisi tidak sah dan status terminal ditolak.
    with pytest.raises(ValidationError):
        accept_request(second, actor=owner)
    with pytest.raises(ValidationError):
        decline_request(second, actor=owner)
    with pytest.raises(ValidationError):
        complete_request(second, actor=owner)
    with pytest.raises(ValidationError):
        cancel_request(second, actor=account.user)

    with pytest.raises(ValidationError):
        accept_request(completed, actor=owner)
    with pytest.raises(ValidationError):
        decline_request(completed, actor=owner)
    with pytest.raises(ValidationError):
        complete_request(completed, actor=owner)
    with pytest.raises(ValidationError):
        cancel_request(completed, actor=account.user)

    fresh = _request(offer, link, quantity="2")
    with pytest.raises(ValidationError):
        complete_request(fresh, actor=owner)
    cancelled = cancel_request(fresh, actor=account.user)
    assert cancelled.status == PortalRequest.Status.CANCELLED
    with pytest.raises(ValidationError):
        accept_request(cancelled, actor=owner)
    with pytest.raises(ValidationError):
        decline_request(cancelled, actor=owner)
    with pytest.raises(ValidationError):
        complete_request(cancelled, actor=owner)
    assert PortalNotification.objects.filter(request_id=fresh.pk).count() == 0

    with pytest.raises(ValidationError):
        accept_request(_request(offer, link, quantity="1"), actor=account.user)
    assert PortalNotification.objects.count() == 3


def test_aksi_tenant_wajib_peran_aktif_atau_superuser(
    tenant, other_tenant, owner, customer, make_member
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-izin@hifa")
    link = _buyer_link(account, tenant, customer)
    _, other_owner = other_tenant

    request_item = _request(offer, link)
    unauthorized_actors = [
        other_owner,
        account.user,
        make_member("operator@hifa", Membership.Role.OPERATOR),
        make_member("pembaca@hifa", Membership.Role.VIEWER),
    ]
    inactive_admin = make_member("admin-nonaktif@hifa", Membership.Role.ADMIN)
    Membership.objects.filter(user=inactive_admin, tenant=tenant).update(is_active=False)
    unauthorized_actors.append(inactive_admin)

    for actor in unauthorized_actors:
        with pytest.raises(ValidationError):
            accept_request(request_item, actor=actor)
        with pytest.raises(ValidationError):
            decline_request(request_item, actor=actor)
        with pytest.raises(ValidationError):
            complete_request(request_item, actor=actor)
    request_item.refresh_from_db()
    assert request_item.status == PortalRequest.Status.NEW
    assert PortalNotification.objects.count() == 0

    for role in (Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER):
        if role == Membership.Role.OWNER:
            actor = owner
        else:
            actor = make_member(f"{role}@hifa", role)
        item = _request(offer, link, quantity="1")
        assert accept_request(item, actor=actor).status == PortalRequest.Status.ACCEPTED
        assert complete_request(item, actor=actor).status == PortalRequest.Status.COMPLETED

    superuser = User.objects.create_superuser(
        email="super@hifa", password="rahasia-kuat-123"
    )
    super_item = _request(offer, link, quantity="1")
    assert accept_request(super_item, actor=superuser).status == PortalRequest.Status.ACCEPTED
    assert PortalNotification.objects.filter(request_id=super_item.pk).count() == 1


def test_cancel_hanya_oleh_akun_tautan_buyer_dan_tanpa_notifikasi(
    tenant, owner, customer, make_member
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-batal@hifa")
    link = _buyer_link(account, tenant, customer)
    other_account = _account("pembeli-lain@hifa")
    _buyer_link(
        other_account,
        tenant,
        Customer.objects.create(tenant=tenant, name="Pembeli Lain"),
    )
    staff = make_member("staf@hifa", Membership.Role.OWNER)

    new_item = _request(offer, link, quantity="2")
    for actor in (other_account.user, owner, staff, None):
        with pytest.raises(ValidationError):
            cancel_request(new_item, actor=actor)
    new_item.refresh_from_db()
    assert new_item.status == PortalRequest.Status.NEW

    cancelled = cancel_request(new_item, actor=account.user)
    assert cancelled.status == PortalRequest.Status.CANCELLED
    assert cancelled.responded_by is None
    assert cancelled.responded_at is None
    assert PortalNotification.objects.count() == 0

    accepted_item = _request(offer, link, quantity="3")
    accepted = accept_request(accepted_item, actor=owner)
    responded_at = accepted.responded_at
    cancelled_accepted = cancel_request(accepted, actor=account.user)
    assert cancelled_accepted.status == PortalRequest.Status.CANCELLED
    assert cancelled_accepted.responded_by == owner
    assert cancelled_accepted.responded_at == responded_at
    assert PortalNotification.objects.filter(
        request_id=accepted_item.pk,
        kind=PortalNotification.Kind.REQUEST_STATUS,
    ).count() == 1


def test_transisi_tanpa_tautan_buyer_aktif_tidak_membuat_notifikasi_baru(
    tenant, owner, customer
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-dicabut@hifa")
    link = _buyer_link(account, tenant, customer)
    request_item = _request(offer, link, quantity="2")

    PartnerLink.objects.filter(pk=link.pk).update(
        is_active=False, revoked_at=timezone.now()
    )
    accepted = accept_request(request_item, actor=owner)

    assert accepted.status == PortalRequest.Status.ACCEPTED
    assert PortalNotification.objects.filter(request_id=request_item.pk).count() == 0


def test_cancel_menolak_tautan_buyer_yang_tidak_aktif(
    tenant, owner, customer
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-batal-dicabut@hifa")
    link = _buyer_link(account, tenant, customer)
    request_item = _request(offer, link, quantity="2")

    PartnerLink.objects.filter(pk=link.pk).update(
        is_active=False, revoked_at=timezone.now()
    )
    with pytest.raises(ValidationError):
        cancel_request(request_item, actor=account.user)
    request_item.refresh_from_db()
    assert request_item.status == PortalRequest.Status.NEW


def test_penawaran_ditutup_tidak_menghalangi_tindak_lanjut_permintaan(
    tenant, owner, customer
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-tutup@hifa")
    link = _buyer_link(account, tenant, customer)
    first = _request(offer, link, quantity="2")
    second = _request(offer, link, quantity="2")
    close_offer(offer, actor=owner)

    assert accept_request(first, actor=owner).status == PortalRequest.Status.ACCEPTED
    assert decline_request(second, actor=owner).status == PortalRequest.Status.DECLINED
    assert PortalNotification.objects.filter(
        request_id__in=[first.pk, second.pk]
    ).count() == 2

    with pytest.raises(ValidationError):
        submit_request(
            offer=offer,
            buyer_link=link,
            quantity_kg="1",
            actor=account.user,
        )


def test_operasi_permintaan_tidak_mengubah_penjualan_stok_atau_jurnal(
    tenant, owner, customer
):
    offer = _open_offer(tenant, owner)
    account = _account("pembeli-dampak@hifa")
    link = _buyer_link(account, tenant, customer)
    before = {
        "orders": SalesOrder.objects.count(),
        "invoices": SalesInvoice.objects.count(),
        "payments": SalesPayment.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    }

    first = _request(offer, link, quantity="3")
    second = _request(offer, link, quantity="4")
    third = _request(offer, link, quantity="2")
    accept_request(first, actor=owner)
    complete_request(first, actor=owner)
    decline_request(second, actor=owner)
    cancel_request(third, actor=account.user)

    assert {
        "orders": SalesOrder.objects.count(),
        "invoices": SalesInvoice.objects.count(),
        "payments": SalesPayment.objects.count(),
        "movements": MaterialMovement.objects.count(),
        "journals": JournalEntry.objects.count(),
    } == before
