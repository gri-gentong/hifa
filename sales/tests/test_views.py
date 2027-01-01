import re
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from production.models import BibitProduct, Variety
from reporting.tests.helpers import ChainFactory
from sales.models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesLateCost,
    SalesOrder,
    SalesPrice,
    SalesReservationMovement,
)
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    fulfill_sales_order,
    invoice_balance,
    invoice_payment_status,
    record_sales_payment,
    resolve_baglog_product,
    resolve_bibit_product,
    resolve_material_product,
    save_sale_price,
)
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def disable_finance(features):
    """Tes view penjualan tidak membutuhkan posting jurnal keuangan."""
    PlanFeature.objects.filter(feature=features["finance"]).delete()


def _today():
    return timezone.localdate()


def _without_modals(html):
    return re.sub(r"<dialog\b.*?</dialog>", "", html, flags=re.S)


def _variety(tenant, *, name=None, is_active=True):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=is_active,
    )


def _customer(tenant, *, name=None, is_active=True, owner=None):
    return Customer.objects.create(
        tenant=tenant,
        name=name or f"Pelanggan {uuid4().hex[:6]}",
        phone="0812-3456",
        email="pelanggan@example.id",
        address="Jalan Jamur 1",
        created_by=owner,
        is_active=is_active,
    )


def _product_with_price(
    tenant,
    owner,
    variety=None,
    *,
    amount="10000",
    effective_from=None,
):
    variety = variety or _variety(tenant)
    product = resolve_baglog_product(tenant, variety, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit=Decimal(amount),
        effective_from=effective_from or (_today() - timedelta(days=30)),
    )
    return product, variety


def _lot(
    tenant,
    owner,
    variety,
    *,
    process_date=None,
    baglog_count=100,
    lot_number=None,
    source_cost="100000",
):
    return ChainFactory(tenant, owner).chain(
        process_date=process_date or (_today() - timedelta(days=20)),
        baglog_count=baglog_count,
        source_cost=source_cost,
        variety_name=variety.name,
        lot_number=lot_number or f"LOT-{uuid4().hex[:8]}",
    )


def _order(
    tenant,
    owner,
    customer,
    product,
    *,
    quantity="10",
    order_date=None,
    note="",
):
    return create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=order_date or _today(),
        note=note,
        lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
    )


def _dataset(tenant, owner, *, quantity="10", stock_count=100):
    variety = _variety(tenant)
    product, _ = _product_with_price(tenant, owner, variety)
    allocation = _lot(
        tenant,
        owner,
        variety,
        baglog_count=stock_count,
        lot_number=f"LOT-{uuid4().hex[:6]}",
    )
    customer = _customer(
        tenant, owner=owner, name=f"Pedagang Jamur {uuid4().hex[:6]}"
    )
    order = _order(tenant, owner, customer, product, quantity=quantity)
    return {
        "variety": variety,
        "product": product,
        "allocation": allocation,
        "customer": customer,
        "order": order,
    }


def _approved_order(tenant, owner, *, quantity="10", stock_count=100):
    data = _dataset(tenant, owner, quantity=quantity, stock_count=stock_count)
    confirm_sales_order(
        tenant=tenant, order_id=data["order"].pk, user=owner
    )
    data["order"].refresh_from_db()
    return data


def _fulfilled_invoice(tenant, owner, *, quantity="10", stock_count=100):
    data = _approved_order(tenant, owner, quantity=quantity, stock_count=stock_count)
    line = data["order"].lines.get()
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=data["order"].pk,
        user=owner,
        quantities={line.pk: Decimal(quantity)},
        invoice_date=_today(),
    )
    data["order"].refresh_from_db()
    data["invoice"] = invoice
    data["line"] = invoice.lines.get()
    return data


def _order_form_data(customer, product, quantity="5", *, order_date=None, lines=None):
    rows = lines if lines is not None else [(product, quantity)]
    data = {
        "customer": str(customer.pk),
        "order_date": (order_date or _today()).isoformat(),
        "note": "",
        "lines-TOTAL_FORMS": str(len(rows)),
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
    }
    for index, (row_product, row_quantity) in enumerate(rows):
        data[f"lines-{index}-product"] = (
            str(row_product.pk) if row_product is not None else ""
        )
        data[f"lines-{index}-quantity"] = row_quantity
    return data


def _direct_invoice(tenant, owner, customer, *, total="1000", invoice_date=None):
    order = SalesOrder.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=invoice_date or _today(),
        created_by=owner,
    )
    return SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=invoice_date or _today(),
        total=Decimal(total),
        created_by=owner,
    )


def _remove_feature(features, code):
    PlanFeature.objects.filter(feature=features[code]).delete()


ALL_GET_PAGES = (
    "sales-dashboard",
    "sales-customer-list",
    "sales-customer-create",
    "sales-price-list",
    "sales-price-create",
    "sales-order-list",
    "sales-order-create",
    "sales-invoice-list",
    "sales-receivable-list",
)


# ===== Akses halaman =====


def test_all_sales_get_pages_200_for_every_role(
    client, tenant, owner, make_member
):
    data = _fulfilled_invoice(tenant, owner)
    detail_urls = [
        reverse("sales-customer-update", args=[data["customer"].pk]),
        reverse("sales-order-detail", args=[data["order"].pk]),
        reverse("sales-invoice-detail", args=[data["invoice"].pk]),
    ]
    urls = [reverse(name) for name in ALL_GET_PAGES] + detail_urls
    users = [owner]
    for role in (
        Membership.Role.ADMIN,
        Membership.Role.MANAGER,
        Membership.Role.OPERATOR,
        Membership.Role.VIEWER,
    ):
        users.append(make_member(f"{role}@hifa", role))
    for user in users:
        client.force_login(user)
        for url in urls:
            response = client.get(url)
            assert response.status_code == 200, (user.email, url, response.status_code)


def test_sales_page_headers_use_multi_product_copy(client, tenant, owner):
    data = _fulfilled_invoice(tenant, owner)
    client.force_login(owner)
    urls = [
        reverse("sales-customer-list"),
        reverse("sales-customer-create"),
        reverse("sales-customer-update", args=[data["customer"].pk]),
        reverse("sales-order-list"),
        reverse("sales-invoice-list"),
        reverse("sales-invoice-detail", args=[data["invoice"].pk]),
        reverse("sales-receivable-list"),
    ]
    for url in urls:
        response = client.get(url)
        html = response.content.decode()
        assert response.status_code == 200, url
        assert "Penjualan baglog" not in html, url
        assert "Penjualan produk" in html, url


def test_sales_pages_require_sales_feature(
    client, tenant, owner, make_member, features
):
    data = _fulfilled_invoice(tenant, owner)
    _remove_feature(features, "sales")
    client.force_login(owner)
    urls = [reverse(name) for name in ALL_GET_PAGES] + [
        reverse("sales-customer-update", args=[data["customer"].pk]),
        reverse("sales-order-detail", args=[data["order"].pk]),
        reverse("sales-invoice-detail", args=[data["invoice"].pk]),
    ]
    for url in urls:
        response = client.get(url)
        assert response.status_code == 403, url
    for url in (
        reverse("sales-customer-create"),
        reverse("sales-price-create"),
        reverse("sales-order-create"),
        reverse("sales-order-confirm", args=[data["order"].pk]),
        reverse("sales-payment-create", args=[data["invoice"].pk]),
    ):
        assert client.post(url, {}).status_code == 403, url
    assert SalesOrder.objects.filter(tenant=tenant).count() == 1


def test_customer_feature_gate_and_sales_still_works(
    client, tenant, owner, make_member, features
):
    data = _dataset(tenant, owner)
    _remove_feature(features, "customer")
    client.force_login(owner)
    for url in (
        reverse("sales-customer-list"),
        reverse("sales-customer-create"),
        reverse("sales-customer-update", args=[data["customer"].pk]),
    ):
        assert client.get(url).status_code == 403, url
        assert client.post(url, {"name": "Tidak Boleh"}).status_code == 403, url
    for name in (
        "sales-dashboard",
        "sales-price-list",
        "sales-order-list",
        "sales-order-create",
        "sales-order-detail",
        "sales-invoice-list",
        "sales-receivable-list",
    ):
        args = [data["order"].pk] if name == "sales-order-detail" else []
        url = reverse(name, args=args)
        response = client.get(url)
        assert response.status_code == 200, url
        html = response.content.decode()
        assert "Tambah pelanggan" not in html
        assert reverse("sales-customer-list") not in html

    # Pesanan tetap dapat dibuat memakai pelanggan aktif yang sudah ada.
    response = client.post(
        reverse("sales-order-create"),
        _order_form_data(data["customer"], data["product"], "2"),
    )
    assert response.status_code == 302
    assert SalesOrder.objects.filter(tenant=tenant).count() == 2


def test_order_create_without_active_customer_shows_empty_state_and_rejects(
    client, tenant, owner, features
):
    data = _dataset(tenant, owner)
    data["customer"].is_active = False
    data["customer"].save(update_fields=["is_active"])
    _remove_feature(features, "customer")
    client.force_login(owner)
    url = reverse("sales-order-create")
    response = client.get(url)
    assert response.status_code == 200
    html = response.content.decode()
    assert "Belum ada pelanggan aktif" in html
    assert "empty-state" in html

    before = SalesOrder.objects.filter(tenant=tenant).count()
    response = client.post(
        url,
        _order_form_data(data["customer"], data["product"], "2"),
    )
    assert response.status_code == 200
    assert SalesOrder.objects.filter(tenant=tenant).count() == before
    assert "Belum ada pelanggan aktif" in response.content.decode()


def test_tenant_isolation_returns_404(
    client, tenant, owner, other_tenant, features
):
    other, other_owner = other_tenant
    mine = _fulfilled_invoice(tenant, owner)
    theirs = _fulfilled_invoice(other, other_owner)
    client.force_login(owner)

    assert client.get(
        reverse("sales-customer-update", args=[theirs["customer"].pk])
    ).status_code == 404
    assert client.post(
        reverse("sales-order-confirm", args=[theirs["order"].pk])
    ).status_code == 404
    assert client.get(
        reverse("sales-order-detail", args=[theirs["order"].pk])
    ).status_code == 404
    assert client.get(
        reverse("sales-invoice-detail", args=[theirs["invoice"].pk])
    ).status_code == 404
    assert client.post(
        reverse("sales-payment-create", args=[theirs["invoice"].pk]),
        {"amount": "1000"},
    ).status_code == 404
    assert theirs["order"].status == SalesOrder.Status.FULFILLED
    assert theirs["invoice"].payments.count() == 0

    # Daftar tenant sendiri tidak menampilkan record tenant lain.
    list_response = client.get(reverse("sales-order-list"))
    html = list_response.content.decode()
    assert mine["order"].order_number in html
    assert mine["customer"].name in html
    assert theirs["customer"].name not in html
    invoice_html = client.get(reverse("sales-invoice-list")).content.decode()
    assert mine["invoice"].invoice_number in invoice_html
    assert theirs["customer"].name not in invoice_html


def test_write_actions_forbidden_for_operator_and_viewer(
    client, tenant, owner, make_member
):
    data = _fulfilled_invoice(tenant, owner)
    approved = _approved_order(tenant, owner)
    submitted = _order(tenant, owner, data["customer"], data["product"], quantity="1")
    price_count = SalesPrice.objects.count()
    for role in (Membership.Role.OPERATOR, Membership.Role.VIEWER):
        user = make_member(f"{role}@hifa", role)
        client.force_login(user)
        assert client.post(
            reverse("sales-customer-create"), {"name": "Dilarang"}
        ).status_code == 403
        assert client.post(
            reverse("sales-customer-update", args=[data["customer"].pk]),
            {"name": "Dilarang"},
        ).status_code == 403
        assert client.post(
            reverse("sales-price-create"),
            {
                "product": f"baglog:{data['variety'].pk}",
                "price_per_unit": "12000",
                "effective_from": _today().isoformat(),
            },
        ).status_code == 403
        assert client.post(
            reverse("sales-order-create"),
            _order_form_data(data["customer"], data["product"], "1"),
        ).status_code == 403
        assert client.post(
            reverse("sales-order-confirm", args=[submitted.pk])
        ).status_code == 403
        assert client.post(
            reverse("sales-order-reject", args=[submitted.pk])
        ).status_code == 403
        assert client.post(
            reverse("sales-order-reserve", args=[approved["order"].pk])
        ).status_code == 403
        assert client.post(
            reverse("sales-order-cancel", args=[approved["order"].pk])
        ).status_code == 403
        assert client.post(
            reverse("sales-order-fulfill", args=[approved["order"].pk]),
            {"invoice_date": _today().isoformat()},
        ).status_code == 403
        assert client.post(
            reverse("sales-payment-create", args=[data["invoice"].pk]),
            {"amount": "1000"},
        ).status_code == 403
    assert Customer.objects.filter(tenant=tenant, name="Dilarang").count() == 0
    assert SalesPrice.objects.count() == price_count
    submitted.refresh_from_db()
    approved["order"].refresh_from_db()
    assert submitted.status == SalesOrder.Status.SUBMITTED
    assert approved["order"].status == SalesOrder.Status.APPROVED
    assert data["invoice"].payments.count() == 0


# ===== Pelanggan =====


def test_customer_list_search_and_status_filter(client, tenant, owner):
    _customer(tenant, name="Toko Aktif", is_active=True)
    _customer(tenant, name="Toko Tutup", is_active=False)
    client.force_login(owner)
    url = reverse("sales-customer-list")

    html = client.get(url, {"q": "Aktif"}).content.decode()
    assert "Toko Aktif" in html
    assert "Toko Tutup" not in html

    html = client.get(url, {"status": "inactive"}).content.decode()
    assert "Toko Tutup" in html
    assert "Toko Aktif" not in html

    html = client.get(url, {"status": "active"}).content.decode()
    assert "Toko Aktif" in html
    assert "Toko Tutup" not in html


def test_customer_create_update_and_no_delete(client, tenant, owner):
    client.force_login(owner)
    create_url = reverse("sales-customer-create")
    response = client.post(
        create_url,
        {
            "name": "  Toko Baru  ",
            "phone": "0812-3456",
            "email": "Toko@Example.ID",
            "address": "Jalan Baru",
            "note": "catatan",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    assert response.url == reverse("sales-customer-list")
    customer = Customer.objects.get(tenant=tenant, name="Toko Baru")
    assert customer.email == "toko@example.id"

    duplicate = client.post(
        create_url,
        {"name": "toko baru", "is_active": "on"},
    )
    assert duplicate.status_code == 200
    assert "sudah digunakan" in duplicate.content.decode()
    assert Customer.objects.filter(tenant=tenant).count() == 1

    update_url = reverse("sales-customer-update", args=[customer.pk])
    response = client.post(
        update_url,
        {"name": "Toko Baru", "phone": "0812-9999"},
    )
    assert response.status_code == 302
    assert response.url == reverse("sales-customer-list")
    customer.refresh_from_db()
    assert customer.phone == "0812-9999"
    assert customer.is_active is False
    assert "Hapus" not in client.get(update_url).content.decode()


# ===== Harga =====


def test_price_list_filter_and_price_create(client, tenant, owner):
    variety_a = _variety(tenant, name="Tiram A")
    variety_b = _variety(tenant, name="Tiram B")
    product_a, _ = _product_with_price(tenant, owner, variety_a, amount="10000")
    product_b, _ = _product_with_price(tenant, owner, variety_b, amount="12000")
    customer = _customer(tenant, name="Toko Khusus")
    material = Material.objects.create(
        tenant=tenant,
        name="Serbuk Uji",
        unit=ensure_default_units(tenant)["kg"],
    )
    material_price = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=resolve_material_product(tenant, material, user=owner).pk,
        customer_id=None,
        price_per_unit=Decimal("8000"),
        effective_from=_today(),
    )
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product_a.pk,
        customer_id=customer.pk,
        price_per_unit=Decimal("11000"),
        effective_from=_today(),
    )
    client.force_login(owner)
    url = reverse("sales-price-list")

    response = client.get(url, {"product_type": "baglog"})
    assert response.status_code == 200
    rows = response.context["rows"]
    assert {row["product"].pk for row in rows} == {product_a.pk, product_b.pk}
    response = client.get(url, {"product": material_price.product_id})
    assert {row["product"].pk for row in response.context["rows"]} == {
        material_price.product_id
    }
    response = client.get(url, {"customer": customer.pk})
    assert {row["price"].customer_id for row in response.context["rows"]} == {
        customer.pk
    }
    html = response.content.decode()
    assert "Jenis" in html
    assert "Toko Khusus" in html

    create_url = reverse("sales-price-create")
    response = client.post(
        create_url,
        {
            "product": f"baglog:{variety_b.pk}",
            "price_per_unit": "12500",
            "effective_from": (_today() + timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 302
    assert response.url == reverse("sales-price-list")
    assert SalesPrice.objects.filter(
        tenant=tenant, product=product_b, customer__isnull=True
    ).exists()

    duplicate = client.post(
        create_url,
        {
            "product": f"baglog:{variety_b.pk}",
            "price_per_unit": "13000",
            "effective_from": (_today() + timedelta(days=1)).isoformat(),
        },
    )
    assert duplicate.status_code == 200
    assert "sudah ada" in duplicate.content.decode()
    before = SalesPrice.objects.count()
    invalid = client.post(
        create_url,
        {
            "product": f"baglog:{variety_b.pk}",
            "price_per_unit": "0",
            "effective_from": _today().isoformat(),
        },
    )
    assert invalid.status_code == 200
    assert SalesPrice.objects.count() == before


def test_price_create_bibit_material_ui_and_history_after_feature_removed(
    client, tenant, owner, features, plan
):
    variety = _variety(tenant, name="Bibit Harga UI")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    material = Material.objects.create(
        tenant=tenant,
        name="Jerami Harga UI",
        unit=ensure_default_units(tenant)["kg"],
    )
    client.force_login(owner)
    create_url = reverse("sales-price-create")

    bibit_response = client.post(
        create_url,
        {
            "product": f"bibit:{bibit.pk}",
            "price_per_unit": "12000",
            "effective_from": _today().isoformat(),
        },
    )
    assert bibit_response.status_code == 302
    assert SalesPrice.objects.filter(
        tenant=tenant, product__bibit_product=bibit
    ).exists()
    material_response = client.post(
        create_url,
        {
            "product": f"material:{material.pk}",
            "price_per_unit": "9000",
            "effective_from": _today().isoformat(),
        },
    )
    assert material_response.status_code == 302
    assert SalesPrice.objects.filter(
        tenant=tenant, product__material=material
    ).exists()

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    form_page = client.get(create_url)
    assert form_page.status_code == 200
    html = form_page.content.decode()
    assert f"bibit:{bibit.pk}" not in html
    assert f"material:{material.pk}" in html

    before = SalesPrice.objects.count()
    rejected = client.post(
        create_url,
        {
            "product": f"bibit:{bibit.pk}",
            "price_per_unit": "13000",
            "effective_from": (_today() + timedelta(days=2)).isoformat(),
        },
    )
    assert rejected.status_code == 200
    assert "tidak tersedia" in rejected.content.decode()
    assert SalesPrice.objects.count() == before

    history = client.get(reverse("sales-price-list"))
    assert history.status_code == 200
    rows = history.context["rows"]
    assert str(bibit) in {row["product_name"] for row in rows}


# ===== Pesanan =====


def test_order_create_valid_snapshot_and_invalid_cases(client, tenant, owner):
    variety = _variety(tenant, name="Jamur Valid")
    product, _ = _product_with_price(tenant, owner, variety, amount="9000")
    customer = _customer(
        tenant,
        name="Pelanggan Snapshot",
        owner=owner,
    )
    client.force_login(owner)
    url = reverse("sales-order-create")
    response = client.post(
        url,
        _order_form_data(
            customer,
            product,
            "5",
            order_date=_today() - timedelta(days=1),
        ),
    )
    assert response.status_code == 302
    order = SalesOrder.objects.get(tenant=tenant)
    assert response.url == reverse("sales-order-detail", args=[order.pk])
    assert order.status == SalesOrder.Status.SUBMITTED
    assert order.customer_name == "Pelanggan Snapshot"
    assert order.customer_email == "pelanggan@example.id"
    line = order.lines.get()
    assert line.product_name == product.name
    assert line.quantity == Decimal("5.0000")
    assert line.unit_price == Decimal("9000.00")
    before = SalesOrder.objects.filter(tenant=tenant).count()

    # Harga belum ada.
    variety_no_price = _variety(tenant, name="Tanpa Harga")
    product_no_price = resolve_baglog_product(tenant, variety_no_price, user=owner)
    response = client.post(
        url,
        _order_form_data(customer, product_no_price, "2"),
    )
    assert response.status_code == 200
    assert SalesOrder.objects.filter(tenant=tenant).count() == before
    assert "Harga jual" in response.content.decode()

    # Kuantitas bukan bilangan bulat.
    response = client.post(
        url,
        _order_form_data(customer, product, "2.5"),
    )
    assert response.status_code == 200
    assert SalesOrder.objects.filter(tenant=tenant).count() == before
    assert "bilangan bulat" in response.content.decode()

    # Produk duplikat.
    response = client.post(
        url,
        _order_form_data(
            customer,
            product,
            lines=[(product, "2"), (product, "3")],
        ),
    )
    assert response.status_code == 200
    assert SalesOrder.objects.filter(tenant=tenant).count() == before
    assert "duplikat" in response.content.decode().lower()


def test_order_list_filter_and_pagination(client, tenant, owner):
    variety = _variety(tenant)
    product, _ = _product_with_price(tenant, owner, variety)
    customer_a = _customer(tenant, name="Alpha Pembeli")
    customer_b = _customer(tenant, name="Beta Pembeli")
    client.force_login(owner)

    orders = []
    for _ in range(26):
        orders.append(_order(tenant, owner, customer_a, product, quantity="1"))
    special = _order(tenant, owner, customer_b, product, quantity="3")
    confirm_sales_order(tenant=tenant, order_id=special.pk, user=owner)
    special.refresh_from_db()

    url = reverse("sales-order-list")
    response = client.get(url)
    assert response.status_code == 200
    assert response.context["page_obj"].paginator.count == 27
    assert len(response.context["orders"]) == 25
    page2 = client.get(url, {"page": 2})
    assert len(page2.context["orders"]) == 2

    response = client.get(url, {"status": SalesOrder.Status.APPROVED.value})
    assert [order.pk for order in response.context["orders"]] == [special.pk]
    response = client.get(url, {"customer": customer_b.pk})
    assert [order.pk for order in response.context["orders"]] == [special.pk]
    response = client.get(url, {"q": orders[0].order_number})
    assert [order.pk for order in response.context["orders"]] == [orders[0].pk]
    assert orders[0].order_number in response.content.decode()


def test_order_detail_and_status_transitions(client, tenant, owner):
    data = _approved_order(tenant, owner, quantity="150", stock_count=100)
    order = data["order"]
    customer = data["customer"]
    product = data["product"]
    client.force_login(owner)

    # Pesanan submitted: tampilkan konfirmasi/tolak.
    submitted = _order(tenant, owner, customer, product, quantity="2")
    detail_url = reverse("sales-order-detail", args=[submitted.pk])
    html = client.get(detail_url).content.decode()
    assert submitted.order_number in html
    assert "Konfirmasi" in html
    assert "Tolak" in html
    assert reverse("sales-order-confirm", args=[submitted.pk]) in html
    assert reverse("sales-order-reject", args=[submitted.pk]) in html

    # Reject transisi.
    response = client.post(reverse("sales-order-reject", args=[submitted.pk]))
    assert response.status_code == 302
    assert response.url == detail_url
    submitted.refresh_from_db()
    assert submitted.status == SalesOrder.Status.REJECTED

    # Detail approved dengan shortage menampilkan progress, reservasi, dan aksi.
    detail_url = reverse("sales-order-detail", args=[order.pk])
    response = client.get(detail_url)
    assert response.status_code == 200
    html = response.content.decode()
    assert data["allocation"].lot_number in html
    assert "Penuhi Pesanan" in html
    assert "Cadangkan Stok Baru" in html
    assert "Batalkan Pesanan" in html
    assert "Kurang" in html or "Kekurangan" in html
    assert response.context["line_rows"][0]["progress"]["reserved"] == Decimal(
        "100.0000"
    )

    # Cadangkan stok baru setelah lot tambahan tersedia.
    _lot(
        tenant,
        owner,
        data["variety"],
        baglog_count=100,
        lot_number=f"LOT-{uuid4().hex[:6]}",
    )
    response = client.post(reverse("sales-order-reserve", args=[order.pk]))
    assert response.status_code == 302
    assert response.url == detail_url
    from sales.services import order_line_progress

    line = order.lines.get()
    assert order_line_progress(line)["reserved"] == Decimal("150.0000")

    # Cancel melepas reservasi aktif.
    response = client.post(reverse("sales-order-cancel", args=[order.pk]))
    assert response.status_code == 302
    assert response.url == detail_url
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.CANCELLED
    assert order_line_progress(line)["reserved"] == Decimal("0.0000")
    balance = sum(
        (
            movement.quantity_delta
            for movement in SalesReservationMovement.objects.filter(
                reservation__order_line__order=order
            )
        ),
        Decimal("0"),
    )
    assert balance == 0

    # Confirm transisi submitted -> approved dan mencadangkan stok.
    ready = _dataset(tenant, owner, quantity="5", stock_count=50)
    confirm_url = reverse("sales-order-confirm", args=[ready["order"].pk])
    response = client.post(confirm_url)
    assert response.status_code == 302
    assert response.url == reverse("sales-order-detail", args=[ready["order"].pk])
    ready["order"].refresh_from_db()
    assert ready["order"].status == SalesOrder.Status.APPROVED
    assert ready["order"].confirmed_by_id == owner.pk
    assert order_line_progress(ready["order"].lines.get())["reserved"] == Decimal(
        "5.0000"
    )


def test_fulfillment_post_success_redirect_invoice_and_error_rollback(
    client, tenant, owner
):
    data = _approved_order(tenant, owner, quantity="10", stock_count=100)
    order = data["order"]
    line = order.lines.get()
    url = reverse("sales-order-fulfill", args=[order.pk])
    client.force_login(owner)

    response = client.post(
        url,
        {
            "invoice_date": _today().isoformat(),
            f"quantity_{line.pk}": "10",
        },
    )
    assert response.status_code == 302
    invoice = SalesInvoice.objects.get(tenant=tenant)
    assert response.url == reverse("sales-invoice-detail", args=[invoice.pk])
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.FULFILLED
    assert invoice.total == Decimal("100000.00")
    assert invoice.lines.count() == 1

    # Error rollback: tanggal tagihan sebelum tanggal proses lot.
    variety = _variety(tenant)
    product, _ = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, name="Pelanggan Backdate")
    order_date = _today() - timedelta(days=2)
    _lot(
        tenant,
        owner,
        variety,
        process_date=_today() - timedelta(days=1),
        baglog_count=50,
        lot_number=f"LOT-{uuid4().hex[:6]}",
    )
    second = _order(
        tenant, owner, customer, product, quantity="2", order_date=order_date
    )
    confirm_sales_order(tenant=tenant, order_id=second.pk, user=owner)
    second.refresh_from_db()
    second_line = second.lines.get()
    before = SalesInvoice.objects.count()
    response = client.post(
        reverse("sales-order-fulfill", args=[second.pk]),
        {
            "invoice_date": order_date.isoformat(),
            f"quantity_{second_line.pk}": "2",
        },
    )
    assert response.status_code == 200
    assert SalesInvoice.objects.count() == before
    second.refresh_from_db()
    assert second.status == SalesOrder.Status.APPROVED
    html = response.content.decode()
    assert "form-alert" in html or "field-error-tooltip" in html
    assert "mendahului" in html
    assert 'data-open-on-load="true"' in html


def test_order_detail_shows_invoice_link_for_fulfilled_order(
    client, tenant, owner
):
    data = _fulfilled_invoice(tenant, owner)
    client.force_login(owner)
    response = client.get(reverse("sales-order-detail", args=[data["order"].pk]))
    html = response.content.decode()
    assert data["invoice"].invoice_number in html
    assert reverse("sales-invoice-detail", args=[data["invoice"].pk]) in html
    assert "Dipenuhi" in html
    assert "Penuhi Pesanan" not in html


# ===== Tagihan, pembayaran, piutang =====


def test_invoice_list_filters(client, tenant, owner):
    first = _fulfilled_invoice(tenant, owner)
    second = _fulfilled_invoice(tenant, owner)
    other_customer = _customer(tenant, name="Pelanggan Lain")
    third = _fulfilled_invoice(tenant, owner)
    # Snapshot customer pada invoice tidak bisa diubah; buat invoice langsung
    # untuk menguji filter pelanggan lain.
    direct = _direct_invoice(tenant, owner, other_customer, total="5000")
    record_sales_payment(
        tenant=tenant,
        invoice_id=first["invoice"].pk,
        user=owner,
        payment_date=_today(),
        amount="40000",
    )
    record_sales_payment(
        tenant=tenant,
        invoice_id=second["invoice"].pk,
        user=owner,
        payment_date=_today(),
        amount="100000",
    )
    line = third["line"]
    line.cost_status = SalesInvoiceLine.CostStatus.FINAL
    line.cost_finalized_at = timezone.now()
    line.save(update_fields=["cost_status", "cost_finalized_at"])

    client.force_login(owner)
    url = reverse("sales-invoice-list")
    response = client.get(url, {"payment_status": "partial"})
    assert [row.pk for row in response.context["invoices"]] == [
        first["invoice"].pk
    ]
    response = client.get(url, {"status": "paid"})
    assert [row.pk for row in response.context["invoices"]] == [
        second["invoice"].pk
    ]
    response = client.get(url, {"payment_status": "unpaid"})
    ids = {row.pk for row in response.context["invoices"]}
    assert third["invoice"].pk in ids and direct.pk in ids
    response = client.get(url, {"cost_status": "final"})
    assert [row.pk for row in response.context["invoices"]] == [
        third["invoice"].pk
    ]
    response = client.get(url, {"cost_status": "provisional"})
    ids = {row.pk for row in response.context["invoices"]}
    assert first["invoice"].pk in ids and second["invoice"].pk in ids
    response = client.get(url, {"customer": other_customer.pk})
    assert [row.pk for row in response.context["invoices"]] == [direct.pk]
    response = client.get(url, {"q": direct.invoice_number})
    assert [row.pk for row in response.context["invoices"]] == [direct.pk]
    html = client.get(url).content.decode()
    assert "font-mono" in html
    assert "status-badge" in html


def test_invoice_detail_snapshot_late_cost_payment_modal_and_payment_flow(
    client, tenant, owner
):
    data = _fulfilled_invoice(tenant, owner)
    invoice = data["invoice"]
    line = data["line"]
    late = SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line,
        amount=Decimal("1500.0000"),
        unit_cost_before=line.unit_cost,
        unit_cost_after=line.unit_cost + Decimal("150"),
        note="Penyesuaian overhead",
        created_by=owner,
    )
    client.force_login(owner)
    url = reverse("sales-invoice-detail", args=[invoice.pk])
    response = client.get(url)
    assert response.status_code == 200
    html = response.content.decode()
    assert invoice.invoice_number in html
    assert data["customer"].name in html
    assert "Provisional" in html
    assert "menunggu penutupan overhead" in html
    assert data["allocation"].lot_number in html
    assert "Penyesuaian overhead" in html
    assert late.amount != 0
    assert reverse("sales-payment-create", args=[invoice.pk]) in html
    assert "<dialog" in html and "mp-form-dialog" in html
    assert "Catat pembayaran" in html
    assert response.context["totals"]["late_cost"] == Decimal("1500.0000")
    assert response.context["balance"] == Decimal("100000.00")
    assert response.context["payment_status"]["status"] == "unpaid"

    payment_url = reverse("sales-payment-create", args=[invoice.pk])
    response = client.post(
        payment_url,
        {
            "payment_date": _today().isoformat(),
            "amount": "40000",
            "reference": "TRF-001",
            "note": "cicilan",
        },
    )
    assert response.status_code == 302
    assert response.url == url
    assert invoice.payments.count() == 1
    assert invoice_balance(invoice) == Decimal("60000.00")
    assert invoice_payment_status(invoice)["status"] == "partial"
    html = client.get(url).content.decode()
    assert "Dibayar sebagian" in html
    assert "TRF-001" in html

    response = client.post(
        payment_url,
        {
            "payment_date": _today().isoformat(),
            "amount": "60000",
        },
    )
    assert response.status_code == 302
    assert invoice_payment_status(invoice)["status"] == "paid"

    # Kelebihan bayar ditolak dan modal dibuka kembali dengan pesan.
    overpay_before = invoice.payments.count()
    response = client.post(
        payment_url,
        {
            "payment_date": _today().isoformat(),
            "amount": "1000",
        },
    )
    assert response.status_code == 200
    assert invoice.payments.count() == overpay_before
    assert 'data-open-on-load="true"' in response.content.decode()
    assert "melebihi" in response.content.decode().lower()


def test_receivable_list_decorates_only_current_page(
    client, tenant, owner, monkeypatch
):
    import sales.views as sales_views

    customer = _customer(tenant, name="Piutang Halaman")
    for _ in range(27):
        _direct_invoice(tenant, owner, customer, total="1000")
    original = sales_views._decorate_invoice
    calls = []

    def spy(invoice):
        calls.append(invoice.pk)
        return original(invoice)

    monkeypatch.setattr(sales_views, "_decorate_invoice", spy)
    client.force_login(owner)
    url = reverse("sales-receivable-list")
    response = client.get(url)
    assert response.status_code == 200
    assert len(response.context["invoices"]) == 25
    assert len(calls) == 25
    assert response.context["total_receivable"] == Decimal("27000.00")

    calls.clear()
    page2 = client.get(url, {"page": 2})
    assert len(page2.context["invoices"]) == 2
    assert len(calls) == 2
    assert page2.context["total_receivable"] == Decimal("27000.00")


def test_order_queryset_decorates_progress_without_extra_queries(
    tenant, owner,
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from sales.services import order_queryset
    from sales.views import _decorate_order

    data = _fulfilled_invoice(tenant, owner, quantity="4", stock_count=10)
    order = data["order"]
    stray = _order(
        tenant, owner, data["customer"], data["product"], quantity="2"
    )
    orders = list(order_queryset(tenant))
    with CaptureQueriesContext(connection) as queries:
        for item in orders:
            _decorate_order(item)
    assert len(queries) == 0
    decorated = {item.pk: item for item in orders}
    assert decorated[order.pk].total_ordered == Decimal("4.0000")
    assert decorated[order.pk].total_fulfilled == Decimal("4.0000")
    assert decorated[order.pk].total_shortage == Decimal("0.0000")
    assert decorated[order.pk].fulfillment_percent == 100
    assert decorated[stray.pk].total_ordered == Decimal("2.0000")
    assert decorated[stray.pk].total_shortage == Decimal("2.0000")
    assert decorated[stray.pk].fulfillment_percent == 0


def test_receivable_list_filters_total_and_pagination(client, tenant, owner):
    customer_a = _customer(tenant, name="Piutang A")
    customer_b = _customer(tenant, name="Piutang B")
    for _ in range(26):
        _direct_invoice(tenant, owner, customer_a, total="1000")
    paid = _direct_invoice(tenant, owner, customer_a, total="2000")
    record_sales_payment(
        tenant=tenant,
        invoice_id=paid.pk,
        user=owner,
        payment_date=_today(),
        amount="2000",
    )
    partial = _direct_invoice(tenant, owner, customer_b, total="5000")
    record_sales_payment(
        tenant=tenant,
        invoice_id=partial.pk,
        user=owner,
        payment_date=_today(),
        amount="1000",
    )
    client.force_login(owner)
    url = reverse("sales-receivable-list")
    response = client.get(url)
    assert response.status_code == 200
    assert response.context["page_obj"].paginator.count == 27
    assert len(response.context["invoices"]) == 25
    assert response.context["total_receivable"] == Decimal("30000.00")
    page2 = client.get(url, {"page": 2})
    assert len(page2.context["invoices"]) == 2
    assert page2.context["total_receivable"] == Decimal("30000.00")

    response = client.get(url, {"customer": customer_b.pk})
    assert [row.pk for row in response.context["invoices"]] == [partial.pk]
    assert response.context["total_receivable"] == Decimal("4000.00")
    response = client.get(url, {"status": "partial"})
    assert [row.pk for row in response.context["invoices"]] == [partial.pk]
    response = client.get(url, {"q": partial.invoice_number})
    assert [row.pk for row in response.context["invoices"]] == [partial.pk]
    assert "font-mono" in response.content.decode()


# ===== Kontrak UI Ledger =====


def test_sales_pages_follow_hifa_ledger_ui_rules(client, tenant, owner):
    data = _fulfilled_invoice(tenant, owner)
    submitted = _order(
        tenant, owner, data["customer"], data["product"], quantity="3"
    )
    approved = _approved_order(tenant, owner, quantity="2", stock_count=50)
    client.force_login(owner)
    pages = [
        reverse("sales-dashboard"),
        reverse("sales-customer-list"),
        reverse("sales-customer-create"),
        reverse("sales-price-list"),
        reverse("sales-price-create"),
        reverse("sales-order-list"),
        reverse("sales-order-create"),
        reverse("sales-order-detail", args=[submitted.pk]),
        reverse("sales-order-detail", args=[approved["order"].pk]),
        reverse("sales-order-detail", args=[data["order"].pk]),
        reverse("sales-invoice-list"),
        reverse("sales-invoice-detail", args=[data["invoice"].pk]),
        reverse("sales-receivable-list"),
    ]
    forbidden = (
        "metric-card",
        "rounded-2xl",
        "text-rose-",
        "bg-emerald-",
        "text-emerald-",
        "text-amber-",
        "bg-amber-",
        "text-[10px]",
        "text-[11px]",
    )
    for url in pages:
        response = client.get(url)
        assert response.status_code == 200, url
        html = response.content.decode()
        for token in forbidden:
            assert token not in html, (url, token)
        outside = _without_modals(html)
        assert outside.count("btn-primary") <= 1, url
        assert "STATIC_VERSION" not in html

    # Status badge, nomor mono, dan modal pada halaman detail.
    list_html = client.get(reverse("sales-order-list")).content.decode()
    assert "status-badge" in list_html
    assert "font-mono" in list_html
    assert data["order"].order_number in list_html
    invoice_html = client.get(
        reverse("sales-invoice-detail", args=[data["invoice"].pk])
    ).content.decode()
    assert "status-badge" in invoice_html
    assert "mp-form-dialog" in invoice_html
    order_detail_html = client.get(
        reverse("sales-order-detail", args=[approved["order"].pk])
    ).content.decode()
    assert "mp-form-dialog" in order_detail_html
    assert "status-badge" in order_detail_html


# ===== Alur bibit dan bahan baku =====


def test_order_create_fulfill_bibit_material_via_ui(client, tenant, owner):
    variety = _variety(tenant, name="Bibit Alur UI")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit, user=owner)
    material = Material.objects.create(
        tenant=tenant,
        name="Serbuk Alur UI",
        unit=ensure_default_units(tenant)["kg"],
    )
    material_product = resolve_material_product(tenant, material, user=owner)
    for product, amount in (
        (bibit_product, "12000"),
        (material_product, "9000"),
    ):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit=amount,
            effective_from=_today() - timedelta(days=10),
        )
    post_material_movement(
        tenant=tenant,
        material_id=bibit.material_id,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("10"),
        unit_cost=Decimal("3000"),
        user=owner,
    )
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("20"),
        unit_cost=Decimal("2000"),
        user=owner,
    )
    customer = _customer(tenant, name="Toko Alur Produk", owner=owner)
    client.force_login(owner)

    response = client.post(
        reverse("sales-order-create"),
        _order_form_data(
            customer,
            None,
            lines=[(bibit_product, "3"), (material_product, "2,5")],
        ),
    )
    assert response.status_code == 302
    order = SalesOrder.objects.get(tenant=tenant, customer=customer)
    assert order.status == SalesOrder.Status.SUBMITTED

    response = client.post(reverse("sales-order-confirm", args=[order.pk]))
    assert response.status_code == 302
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.APPROVED
    lines = list(order.lines.order_by("id"))
    assert [line.quantity for line in lines] == [
        Decimal("3.0000"),
        Decimal("2.5000"),
    ]

    response = client.post(
        reverse("sales-order-fulfill", args=[order.pk]),
        {
            "invoice_date": _today().isoformat(),
            f"quantity_{lines[0].pk}": "3",
            f"quantity_{lines[1].pk}": "2,5",
        },
    )
    assert response.status_code == 302
    invoice = SalesInvoice.objects.get(tenant=tenant, order=order)
    assert invoice.lines.count() == 2
    assert MaterialMovement.objects.filter(
        tenant=tenant, kind=MaterialMovement.Kind.SALE
    ).count() == 2

    detail = client.get(reverse("sales-order-detail", args=[order.pk]))
    assert detail.status_code == 200
    html = detail.content.decode()
    assert material.name in html
    assert material.unit.name in html
    reservation_rows = detail.context["reservations"]
    assert all(row["is_material"] for row in reservation_rows)
    assert {row["source_label"] for row in reservation_rows} == {
        bibit.material.name,
        material.name,
    }
    assert {row["unit_label"] for row in reservation_rows} == {
        bibit_product.unit_label,
        material_product.unit_label,
    }


def test_dashboard_stock_table_lists_baglog_bibit_material(
    client, tenant, owner
):
    baglog_variety = _variety(tenant, name="Tiram Dashboard")
    _product_with_price(tenant, owner, baglog_variety)
    _lot(
        tenant,
        owner,
        baglog_variety,
        baglog_count=25,
        lot_number=f"LOT-{uuid4().hex[:6]}",
    )
    bibit_variety = _variety(tenant, name="Bibit Dashboard")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=bibit_variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit, user=owner)
    post_material_movement(
        tenant=tenant,
        material_id=bibit.material_id,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("15"),
        unit_cost=Decimal("4000"),
        user=owner,
    )
    material = Material.objects.create(
        tenant=tenant,
        name="Serbuk Dashboard",
        unit=ensure_default_units(tenant)["kg"],
    )
    resolve_material_product(tenant, material, user=owner)
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("30"),
        unit_cost=Decimal("2500"),
        user=owner,
    )
    client.force_login(owner)
    response = client.get(reverse("sales-dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert baglog_variety.name in html
    assert bibit_product.name in html
    assert material.name in html
    for column in ("Jenis", "Sumber", "Tersedia", "Satuan"):
        assert column in html
    row_types = {row["product_type_label"] for row in response.context["stock_rows"]}
    assert row_types == {"Baglog", "Bibit", "Bahan baku"}


def test_order_detail_material_reservation_shows_material_and_unit(
    client, tenant, owner
):
    material = Material.objects.create(
        tenant=tenant,
        name="Jerami Reservasi",
        unit=ensure_default_units(tenant)["kg"],
    )
    product = resolve_material_product(tenant, material, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit="9000",
        effective_from=_today() - timedelta(days=10),
    )
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("20"),
        unit_cost=Decimal("2000"),
        user=owner,
    )
    customer = _customer(tenant, name="Pelanggan Reservasi", owner=owner)
    order = _order(tenant, owner, customer, product, quantity="2.5")
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    order.refresh_from_db()
    client.force_login(owner)
    response = client.get(reverse("sales-order-detail", args=[order.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert material.name in html
    assert f"per {material.unit.name}" in html
    rows = response.context["reservations"]
    assert len(rows) == 1
    assert rows[0]["is_material"] is True
    assert rows[0]["source_label"] == material.name
    assert rows[0]["unit_label"] == product.unit_label

def test_daftar_pesanan_mendahulukan_status_aktif(client, tenant, owner):
    variety = _variety(tenant)
    product, _ = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, name="Pelanggan Prioritas")
    client.force_login(owner)

    submitted = _order(tenant, owner, customer, product, quantity="1")
    fulfilled = _order(tenant, owner, customer, product, quantity="2")
    SalesOrder.objects.filter(pk=fulfilled.pk).update(
        status=SalesOrder.Status.FULFILLED.value
    )

    response = client.get(reverse("sales-order-list"))
    assert response.status_code == 200
    orders = response.context["orders"]
    assert [item.pk for item in orders] == [submitted.pk, fulfilled.pk]

    # Filter status yang dipilih tetap stabil.
    response = client.get(reverse("sales-order-list"), {"status": "fulfilled"})
    assert [item.pk for item in response.context["orders"]] == [fulfilled.pk]

def test_daftar_pesanan_punya_kolom_aksi(client, tenant, owner):
    variety = _variety(tenant)
    product, _ = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, name="Pelanggan Aksi")
    client.force_login(owner)

    # Daftar kosong: jumlah kolom header dan colspan empty state sejajar.
    empty_html = client.get(reverse("sales-order-list")).content.decode()
    assert "<th>Aksi</th>" in empty_html
    assert 'colspan="8"' in empty_html

    # Daftar berisi: aksi "Lihat" per baris.
    _order(tenant, owner, customer, product, quantity="1")
    html = client.get(reverse("sales-order-list")).content.decode()
    assert ">Lihat</a>" in html


def test_daftar_tagihan_punya_aksi_bayar_untuk_bersisa(client, tenant, owner):
    customer = _customer(tenant, name="Pelanggan Bayar")
    client.force_login(owner)

    # Daftar kosong: colspan empty state mengikuti jumlah kolom baru.
    empty_html = client.get(reverse("sales-invoice-list")).content.decode()
    assert "<th>Aksi</th>" in empty_html
    assert 'colspan="10"' in empty_html

    # Tagihan dengan sisa: tombol "Bayar" membuka form pembayaran.
    direct = _direct_invoice(tenant, owner, customer, total="5000")
    html = client.get(reverse("sales-invoice-list")).content.decode()
    assert reverse("sales-invoice-detail", args=[direct.pk]) + "?bayar=1" in html
