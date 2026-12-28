from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import BibitProduct, Variety
from reporting.tests.helpers import ChainFactory
from sales.models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesPayment,
    SalesPrice,
    SalesProduct,
    SalesReservation,
    SalesReservationMovement,
)
from sales.services import (
    allowed_sales_products,
    baglog_stock_rows,
    current_sales_price,
    customer_queryset,
    enabled_sales_product_types,
    parse_sales_product_choice,
    price_product_choices,
    resolve_baglog_product,
    resolve_bibit_product,
    resolve_material_product,
    resolve_sales_product_choice,
    sale_price_rows,
    sales_metrics,
    save_baglog_price,
    save_customer,
    save_sale_price,
    stock_rows,
)
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db

MONEY_QUANTUM = Decimal("0.01")
COST_QUANTUM = Decimal("0.0001")
ZERO = Decimal("0")


def _variety(tenant, *, name=None, is_active=True):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=is_active,
    )


def _bibit_product(tenant):
    variety = _variety(tenant)
    bibit = BibitProduct.objects.get(
        tenant=tenant,
        variety=variety,
        filial=BibitProduct.Filial.F0,
    )
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        name=f"Bibit {uuid4().hex[:6]}",
        unit_label="botol",
        bibit_product=bibit,
    )


def _mushroom_product(tenant):
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MUSHROOM,
        name=f"Jamur {uuid4().hex[:6]}",
        unit_label="kg",
    )


def _material(tenant, *, name=None):
    unit = ensure_default_units(tenant)["kg"]
    return Material.objects.create(
        tenant=tenant, name=name or f"Material {uuid4().hex[:8]}", unit=unit
    )


def _money(value):
    return Decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _cost(value):
    return Decimal(value).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def _order(tenant, owner, customer, *, order_date, status=None):
    kwargs = {
        "tenant": tenant,
        "customer": customer,
        "order_date": order_date,
        "created_by": owner,
    }
    if status is not None:
        kwargs["status"] = status
    return SalesOrder.objects.create(**kwargs)


def _order_line(order, product, *, quantity="10", unit_price="10000"):
    return SalesOrderLine.objects.create(
        order=order,
        product=product,
        product_type=product.product_type,
        product_name=product.name,
        unit_label=product.unit_label,
        quantity=Decimal(quantity),
        unit_price=Decimal(unit_price),
    )


def _invoice(
    tenant,
    owner,
    order,
    *,
    invoice_date,
    total,
):
    return SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=order.customer,
        invoice_date=invoice_date,
        total=Decimal(total),
        created_by=owner,
    )


def _invoice_line(
    invoice,
    order_line,
    allocation,
    *,
    quantity,
    unit_price="10000",
    unit_cost="1000",
):
    qty = Decimal(quantity)
    price = Decimal(unit_price)
    cost = Decimal(unit_cost)
    return SalesInvoiceLine.objects.create(
        invoice=invoice,
        order_line=order_line,
        product=order_line.product,
        product_type=order_line.product_type,
        product_name=order_line.product_name,
        unit_label=order_line.unit_label,
        allocation=allocation,
        quantity=qty,
        unit_price=price,
        line_total=_money(price * qty),
        unit_cost=cost,
        cost_total=_cost(cost * qty),
    )


def test_save_customer_create_edit_normalizes_and_preserves_document_snapshots(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant

    customer = save_customer(
        tenant=tenant,
        user=owner,
        name="  Toko Jamur  ",
        phone="  0812-3456  ",
        email="  Toko@Example.ID  ",
        address="  Jalan Jamur 1  ",
        note="  pelanggan tetap  ",
    )
    assert customer.name == "Toko Jamur"
    assert customer.phone == "0812-3456"
    assert customer.email == "toko@example.id"
    assert customer.address == "Jalan Jamur 1"
    assert customer.note == "pelanggan tetap"
    assert customer.is_active is True
    assert customer.created_by == owner

    order = _order(tenant, owner, customer, order_date=timezone.localdate())
    invoice = _invoice(
        tenant,
        owner,
        order,
        invoice_date=timezone.localdate(),
        total="100000",
    )

    updated = save_customer(
        tenant=tenant,
        user=owner,
        customer=customer,
        name="  Toko Jamur Baru  ",
        phone="0813-9999",
        email="baru@example.id",
        address="Jalan Baru 2",
        note="",
        is_active=False,
    )
    assert updated.pk == customer.pk
    assert updated.name == "Toko Jamur Baru"
    assert updated.phone == "0813-9999"
    assert updated.email == "baru@example.id"
    assert updated.address == "Jalan Baru 2"
    assert updated.note == ""
    assert updated.is_active is False
    assert updated.created_by_id == owner.pk

    order.refresh_from_db()
    invoice.refresh_from_db()
    assert order.customer_name == "Toko Jamur"
    assert order.customer_phone == "0812-3456"
    assert order.customer_email == "toko@example.id"
    assert invoice.customer_name == "Toko Jamur"
    assert invoice.customer_phone == "0812-3456"

    # Tenant lain boleh memakai nama yang sama dan tidak bisa mengedit pelanggan ini.
    other_customer = save_customer(
        tenant=other_tenant,
        user=other_owner,
        name="Toko Jamur Baru",
    )
    assert other_customer.tenant_id == other_tenant.pk
    with pytest.raises(ValueError, match="tidak ditemukan"):
        save_customer(
            tenant=other_tenant,
            user=other_owner,
            customer=customer,
            name="Bajak",
        )
    customer.refresh_from_db()
    assert customer.name == "Toko Jamur Baru"
    assert customer.tenant_id == tenant.pk


def test_save_customer_validates_required_name_contacts_and_case_insensitive_unique(
    tenant, owner
):
    with pytest.raises(ValueError, match="wajib diisi"):
        save_customer(tenant=tenant, user=owner, name="   ")

    with pytest.raises(ValueError, match="email"):
        save_customer(
            tenant=tenant,
            user=owner,
            name="Toko Email Salah",
            email="bukan-email",
        )
    with pytest.raises(ValueError, match="telepon"):
        save_customer(
            tenant=tenant,
            user=owner,
            name="Toko Telepon Salah",
            phone="0812-abc",
        )

    saved = save_customer(
        tenant=tenant,
        user=owner,
        name="Toko Satu",
        phone="",
        email="",
    )
    assert saved.phone == ""
    assert saved.email == ""

    with pytest.raises(ValueError, match="sudah digunakan"):
        save_customer(tenant=tenant, user=owner, name="  toko satu  ")

    # Edit diri sendiri tidak dianggap duplikat walau beda kapitalisasi.
    same = save_customer(
        tenant=tenant,
        user=owner,
        customer=saved,
        name="TOKO SATU",
    )
    assert same.name == "TOKO SATU"

    other = save_customer(tenant=tenant, user=owner, name="Toko Dua")
    with pytest.raises(ValueError, match="sudah digunakan"):
        save_customer(
            tenant=tenant,
            user=owner,
            customer=other,
            name="toko satu",
        )


def test_resolve_baglog_product_is_idempotent_and_syncs_variety(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    variety = _variety(tenant, name="Tiram Putih")

    product = resolve_baglog_product(tenant, variety)
    again = resolve_baglog_product(tenant, variety)
    assert again.pk == product.pk
    assert SalesProduct.objects.filter(
        tenant=tenant, product_type=SalesProduct.ProductType.BAGLOG, variety=variety
    ).count() == 1
    assert product.product_type == SalesProduct.ProductType.BAGLOG
    assert product.name == "Tiram Putih"
    assert product.unit_label == "baglog"
    assert product.is_active is True

    variety.name = "Tiram Putih G2"
    variety.is_active = False
    variety.save()
    synced = resolve_baglog_product(tenant, variety)
    assert synced.pk == product.pk
    assert synced.name == "Tiram Putih G2"
    assert synced.unit_label == "baglog"
    assert synced.is_active is False

    other_variety = _variety(other_tenant, is_active=True)
    with pytest.raises(ValueError, match="tenant yang sama"):
        resolve_baglog_product(tenant, other_variety)


def test_save_sale_price_validates_scope_active_state_support_and_duplicate(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    variety = _variety(tenant)
    product = resolve_baglog_product(tenant, variety, user=owner)
    customer = save_customer(tenant=tenant, user=owner, name="Pedagang A")

    price = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit=Decimal("10000.005"),
        effective_from=date(2026, 12, 1),
    )
    assert price.price_per_unit == Decimal("10000.01")
    assert price.effective_from == date(2026, 12, 1)
    assert price.created_by == owner
    assert price.customer_id is None

    specific = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=customer.pk,
        price_per_unit="12000",
        effective_from="2026-12-01",
    )
    assert specific.customer_id == customer.pk
    assert specific.price_per_unit == Decimal("12000.00")

    with pytest.raises(ValueError, match="lebih dari 0"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit="0",
            effective_from=date(2026, 12, 2),
        )
    with pytest.raises(ValueError, match="lebih dari 0"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit="-5",
            effective_from=date(2026, 12, 2),
        )
    with pytest.raises(ValueError, match="Harga jual"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit="bukan angka",
            effective_from=date(2026, 12, 2),
        )
    with pytest.raises(ValueError, match="Tanggal berlaku"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit="10000",
            effective_from="bukan-tanggal",
        )

    # Duplikat cakupan + tanggal ditolak.
    with pytest.raises(ValueError, match="sudah ada"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit="11000",
            effective_from=date(2026, 12, 1),
        )
    with pytest.raises(ValueError, match="sudah ada"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=customer.pk,
            price_per_unit="13000",
            effective_from=date(2026, 12, 1),
        )

    # Produk/pelanggan tenant lain ditolak.
    other_variety = _variety(other_tenant)
    other_product = resolve_baglog_product(other_tenant, other_variety)
    other_customer = save_customer(
        tenant=other_tenant, user=other_owner, name="Pedagang Lain"
    )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=other_product.pk,
            customer_id=None,
            price_per_unit="10000",
            effective_from=date(2026, 12, 2),
        )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=other_customer.pk,
            price_per_unit="10000",
            effective_from=date(2026, 12, 2),
        )

    # Pelanggan nonaktif ditolak.
    customer.is_active = False
    customer.save()
    with pytest.raises(ValueError, match="tidak aktif"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=customer.pk,
            price_per_unit="10000",
            effective_from=date(2026, 12, 2),
        )

    # Produk nonaktif dan produk bibit (belum didukung) ditolak.
    inactive_product = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BAGLOG,
        name="Produk Nonaktif",
        unit_label="baglog",
        variety=_variety(tenant),
        is_active=False,
    )
    with pytest.raises(ValueError, match="tidak aktif"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=inactive_product.pk,
            customer_id=None,
            price_per_unit="10000",
            effective_from=date(2026, 12, 2),
        )

    mushroom_product = _mushroom_product(tenant)
    with pytest.raises(ValueError, match="belum tersedia"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=mushroom_product.pk,
            customer_id=None,
            price_per_unit="10000",
            effective_from=date(2026, 12, 2),
        )

    # Append-only: edit dan hapus harga tidak tersedia di model.
    price.price_per_unit = Decimal("9999")
    with pytest.raises(ValueError, match="tidak dapat diubah"):
        price.save()
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        price.delete()


def test_save_baglog_price_rejects_inactive_variety_even_with_stale_product(
    tenant, owner
):
    active_variety = _variety(tenant, is_active=True)
    customer = save_customer(tenant=tenant, user=owner, name="Pedagang Baglog")

    price = save_baglog_price(
        tenant=tenant,
        user=owner,
        variety_id=active_variety.pk,
        customer_id=customer.pk,
        price_per_unit="15000",
        effective_from=date(2026, 12, 1),
    )
    assert price.product.variety_id == active_variety.pk
    assert price.product.name == active_variety.name
    assert price.product.unit_label == "baglog"

    active_variety.is_active = False
    active_variety.save()
    with pytest.raises(ValueError, match="tidak aktif"):
        save_baglog_price(
            tenant=tenant,
            user=owner,
            variety_id=active_variety.pk,
            customer_id=customer.pk,
            price_per_unit="16000",
            effective_from=date(2026, 12, 2),
        )
    assert SalesPrice.objects.filter(product=price.product).count() == 1

    inactive_variety = _variety(tenant, is_active=False)
    with pytest.raises(ValueError, match="tidak aktif"):
        save_baglog_price(
            tenant=tenant,
            user=owner,
            variety_id=inactive_variety.pk,
            customer_id=None,
            price_per_unit="16000",
            effective_from=date(2026, 12, 2),
        )
    assert not SalesProduct.objects.filter(variety=inactive_variety).exists()


def test_current_sales_price_prefers_customer_then_base_and_respects_date(
    tenant, owner
):
    variety = _variety(tenant)
    product = resolve_baglog_product(tenant, variety, user=owner)
    customer = save_customer(tenant=tenant, user=owner, name="Pedagang Harga")

    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit="10000",
        effective_from=date(2026, 12, 1),
    )
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=customer.pk,
        price_per_unit="12000",
        effective_from=date(2026, 12, 5),
    )

    with pytest.raises(ValueError) as exc_info:
        current_sales_price(
            tenant=tenant,
            customer=customer,
            product=product,
            on_date=date(2026, 11, 30),
        )
    assert str(exc_info.value) == (
        f"Harga jual untuk {product.name} belum diatur pada tanggal 30/11/2026."
    )

    assert current_sales_price(
        tenant=tenant,
        customer=customer,
        product=product,
        on_date=date(2026, 12, 1),
    ) == Decimal("10000.00")

    # Harga khusus pelanggan yang berlaku menang atas harga dasar.
    assert current_sales_price(
        tenant=tenant,
        customer=customer,
        product=product,
        on_date=date(2026, 12, 5),
    ) == Decimal("12000.00")

    # Harga dasar baru tidak mengalahkan harga khusus pelanggan yang berlaku.
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit="11000",
        effective_from=date(2026, 12, 10),
    )
    assert current_sales_price(
        tenant=tenant,
        customer=customer,
        product=product,
        on_date=date(2026, 12, 15),
    ) == Decimal("12000.00")

    # Tanpa harga khusus pada tanggal itu, fallback ke harga dasar terbaru.
    other_customer = save_customer(tenant=tenant, user=owner, name="Pedagang Dasar")
    assert current_sales_price(
        tenant=tenant,
        customer=other_customer,
        product=product,
        on_date=date(2026, 12, 15),
    ) == Decimal("11000.00")


def test_sale_price_rows_filters_labels_current_and_tenant_isolation(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    variety_a = _variety(tenant, name="Varietas A")
    variety_b = _variety(tenant, name="Varietas B")
    product_a = resolve_baglog_product(tenant, variety_a, user=owner)
    product_b = resolve_baglog_product(tenant, variety_b, user=owner)
    bibit_product = _bibit_product(tenant)
    customer = save_customer(tenant=tenant, user=owner, name="Pelanggan Khusus")
    other_customer = save_customer(tenant=tenant, user=owner, name="Pelanggan Lain")

    base_a = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product_a.pk,
        customer_id=None,
        price_per_unit="10000",
        effective_from=date(2026, 12, 1),
    )
    future_a = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product_a.pk,
        customer_id=None,
        price_per_unit="12000",
        effective_from=date(2026, 12, 20),
    )
    customer_a = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product_a.pk,
        customer_id=customer.pk,
        price_per_unit="11500",
        effective_from=date(2026, 12, 5),
    )
    other_customer_a = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product_a.pk,
        customer_id=other_customer.pk,
        price_per_unit="11700",
        effective_from=date(2026, 12, 6),
    )
    base_b = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product_b.pk,
        customer_id=None,
        price_per_unit="9000",
        effective_from=date(2026, 12, 2),
    )
    # Bibit belum didukung untuk harga; buat baris langsung untuk uji filter tipe.
    bibit_price = SalesPrice.objects.create(
        tenant=tenant,
        product=bibit_product,
        price_per_unit=Decimal("5000"),
        effective_from=date(2026, 12, 3),
    )
    other_variety = _variety(other_tenant)
    other_product = resolve_baglog_product(other_tenant, other_variety)
    save_sale_price(
        tenant=other_tenant,
        user=other_owner,
        product_id=other_product.pk,
        customer_id=None,
        price_per_unit="99999",
        effective_from=date(2026, 12, 1),
    )

    on_date = date(2026, 12, 10)
    rows = sale_price_rows(tenant, on_date=on_date)
    by_id = {row["price"].pk: row for row in rows}
    assert set(by_id) == {
        base_a.pk,
        future_a.pk,
        customer_a.pk,
        other_customer_a.pk,
        base_b.pk,
        bibit_price.pk,
    }
    assert rows[0]["price"].effective_from == date(2026, 12, 20)
    assert [row["price"].effective_from for row in rows] == sorted(
        (row["price"].effective_from for row in rows), reverse=True
    )

    assert by_id[base_a.pk]["label"] == "Berlaku"
    assert by_id[base_a.pk]["is_future"] is False
    assert by_id[base_a.pk]["is_current"] is True
    assert by_id[base_a.pk]["current"] is True
    assert by_id[future_a.pk]["label"] == "Akan datang"
    assert by_id[future_a.pk]["is_future"] is True
    assert by_id[future_a.pk]["is_current"] is False
    assert by_id[future_a.pk]["current"] is False
    assert by_id[customer_a.pk]["is_current"] is True
    assert by_id[other_customer_a.pk]["is_current"] is True
    assert by_id[base_b.pk]["is_current"] is True
    assert by_id[bibit_price.pk]["label"] == "Berlaku"

    baglog_rows = sale_price_rows(
        tenant, product_type=SalesProduct.ProductType.BAGLOG, on_date=on_date
    )
    assert bibit_price.pk not in {row["price"].pk for row in baglog_rows}
    assert len(baglog_rows) == 5

    variety_rows = sale_price_rows(tenant, variety_id=variety_a.pk, on_date=on_date)
    assert {row["price"].product_id for row in variety_rows} == {product_a.pk}

    customer_rows = sale_price_rows(
        tenant, customer_id=customer.pk, on_date=on_date
    )
    assert [row["price"].pk for row in customer_rows] == [customer_a.pk]
    assert customer_rows[0]["customer"] == customer
    assert customer_rows[0]["product"] == product_a


def test_customer_queryset_search_active_only_and_tenant_isolation(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    active = save_customer(
        tenant=tenant,
        user=owner,
        name="Warung Tiram",
        phone="0812-1111",
        email="warung@example.id",
    )
    inactive = save_customer(
        tenant=tenant,
        user=owner,
        name="Toko Tutup",
        phone="0813-2222",
        email="tutup@example.id",
        is_active=False,
    )
    other = save_customer(
        tenant=tenant,
        user=owner,
        name="Kios Jamur",
        phone="0857-3333",
        email="kios@example.id",
    )
    save_customer(
        tenant=other_tenant,
        user=other_owner,
        name="Warung Tiram",
        phone="0812-1111",
        email="warung@example.id",
    )

    all_rows = list(customer_queryset(tenant))
    assert {item.pk for item in all_rows} == {active.pk, inactive.pk, other.pk}
    assert [item.name for item in all_rows] == sorted(
        item.name for item in all_rows
    )

    active_rows = list(customer_queryset(tenant, active_only=True))
    assert {item.pk for item in active_rows} == {active.pk, other.pk}

    assert list(customer_queryset(tenant, search="tiram")) == [active]
    assert list(customer_queryset(tenant, search="0812-11")) == [active]
    assert list(customer_queryset(tenant, search="WARUNG@EXAMPLE")) == [active]
    assert list(customer_queryset(tenant, search="kios", active_only=True)) == [other]
    assert list(customer_queryset(tenant, search="tidak-ada")) == []


def test_stock_rows_and_baglog_stock_rows_delegate_to_adapter(tenant, owner):
    today = timezone.localdate()
    chain = ChainFactory(tenant, owner)
    early = chain.chain(
        process_date=today - timedelta(days=10),
        baglog_count=50,
        variety_name="Tiram Awal",
    )
    late = chain.chain(
        process_date=today - timedelta(days=5),
        baglog_count=30,
        variety_name="Tiram Akhir",
    )
    product_early = resolve_baglog_product(tenant, early.variety, user=owner)
    product_late = resolve_baglog_product(tenant, late.variety, user=owner)

    rows = stock_rows(tenant=tenant, product=product_early)
    assert len(rows) == 1
    assert rows[0].source == early
    assert rows[0].lot_number == early.lot_number
    assert rows[0].available == Decimal("50.0000")

    assert stock_rows(
        tenant=tenant, product=product_early, on_date=today - timedelta(days=11)
    ) == []

    combined = baglog_stock_rows(tenant)
    assert [row["source"] for row in combined] == [early, late]
    assert [row["product"] for row in combined] == [product_early, product_late]
    assert combined[0]["variety"] == early.variety
    assert combined[0]["lot_number"] == early.lot_number
    assert combined[0]["available"] == Decimal("50.0000")
    assert combined[0]["stock_row"].source == early

    only_late = baglog_stock_rows(tenant, variety_id=late.variety_id)
    assert len(only_late) == 1
    assert only_late[0]["product"] == product_late
    assert only_late[0]["source"] == late


def test_sales_metrics_computes_baglog_stock_orders_receivables_and_month(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    today = timezone.localdate()
    month_start = today.replace(day=1)
    previous_month_end = month_start - timedelta(days=1)
    process_date = month_start - timedelta(days=40)

    variant = _variety(tenant, name="Tiram Metrik")
    allocation = ChainFactory(tenant, owner).chain(
        process_date=process_date,
        baglog_count=100,
        variety_name=variant.name,
    )
    product = resolve_baglog_product(tenant, variant, user=owner)
    customer = save_customer(tenant=tenant, user=owner, name="Pembeli Metrik")

    active_order = _order(
        tenant,
        owner,
        customer,
        order_date=process_date,
        status=SalesOrder.Status.APPROVED,
    )
    active_line = _order_line(
        active_order, product, quantity="40", unit_price="10000"
    )
    submitted_order = _order(
        tenant, owner, customer, order_date=process_date, status=SalesOrder.Status.SUBMITTED
    )
    _order(
        tenant,
        owner,
        customer,
        order_date=process_date,
        status=SalesOrder.Status.CANCELLED,
    )

    reservation = SalesReservation.objects.create(
        order_line=active_line,
        product=product,
        allocation=allocation,
        quantity=Decimal("20"),
        created_by=owner,
    )
    SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal("20"),
        note="Reservasi",
        created_by=owner,
    )

    invoice_current = _invoice(
        tenant, owner, active_order, invoice_date=month_start, total="100000"
    )
    _invoice_line(invoice_current, active_line, allocation, quantity="10")
    SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal("-10"),
        note="Pemenuhan",
        created_by=owner,
    )
    SalesPayment.objects.create(
        invoice=invoice_current,
        payment_date=month_start,
        amount=Decimal("40000"),
        created_by=owner,
    )

    invoice_previous = _invoice(
        tenant,
        owner,
        active_order,
        invoice_date=previous_month_end,
        total="50000",
    )
    _invoice_line(invoice_previous, active_line, allocation, quantity="5")
    SalesPayment.objects.create(
        invoice=invoice_previous,
        payment_date=previous_month_end,
        amount=Decimal("20000"),
        created_by=owner,
    )

    # Data tenant lain tidak boleh memengaruhi metrik.
    other_customer = Customer.objects.create(
        tenant=other_tenant, name="Pembeli Lain", created_by=other_owner
    )
    ChainFactory(other_tenant, other_owner).chain(
        process_date=process_date,
        baglog_count=50,
        variety_name="Tiram Lain",
    )
    other_order = SalesOrder.objects.create(
        tenant=other_tenant,
        customer=other_customer,
        order_date=process_date,
        status=SalesOrder.Status.APPROVED,
        created_by=other_owner,
    )
    other_invoice = SalesInvoice.objects.create(
        tenant=other_tenant,
        order=other_order,
        customer=other_customer,
        invoice_date=month_start,
        total=Decimal("999999"),
        created_by=other_owner,
    )
    SalesPayment.objects.create(
        invoice=other_invoice,
        payment_date=month_start,
        amount=Decimal("1000"),
        created_by=other_owner,
    )

    metrics = sales_metrics(tenant, month_start=month_start)
    assert metrics == {
        "baglog_stock": Decimal("100"),
        "baglog_sold": Decimal("15.0000"),
        "baglog_reserved": Decimal("10.0000"),
        "baglog_available": Decimal("75.0000"),
        "active_orders": 2,
        "receivable": Decimal("90000.00"),
        "month_revenue": Decimal("100000.00"),
        "invoice_count": 1,
    }
    assert submitted_order.status == SalesOrder.Status.SUBMITTED
    assert sales_metrics(tenant) == metrics


def test_resolve_bibit_and_material_products_sync_master_and_isolate_tenant(
    tenant, other_tenant
):
    other_tenant, _other_owner = other_tenant
    variety = _variety(tenant, name="Tiram Resolver")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )

    bibit_product = resolve_bibit_product(tenant, bibit)
    again = resolve_bibit_product(tenant, bibit)
    assert again.pk == bibit_product.pk
    assert SalesProduct.objects.filter(
        tenant=tenant, product_type=SalesProduct.ProductType.BIBIT, bibit_product=bibit
    ).count() == 1
    assert bibit_product.name == str(bibit)
    assert bibit_product.unit_label == bibit.material.unit.name
    assert bibit_product.is_active is True

    variety.name = "Tiram Resolver Baru"
    variety.save(update_fields=["name"])
    bibit.refresh_from_db()
    synced = resolve_bibit_product(tenant, bibit)
    assert synced.name == str(bibit)
    bibit.is_active = False
    bibit.save(update_fields=["is_active"])
    assert resolve_bibit_product(tenant, bibit).is_active is False

    material = _material(tenant, name="Serbuk Kayu Resolver")
    material_product = resolve_material_product(tenant, material)
    assert resolve_material_product(tenant, material).pk == material_product.pk
    assert material_product.name == material.name
    assert material_product.unit_label == material.unit.name
    assert material_product.is_active is True
    material.is_active = False
    material.save(update_fields=["is_active"])
    assert resolve_material_product(tenant, material).is_active is False

    other_variety = _variety(other_tenant)
    other_bibit = BibitProduct.objects.get(
        tenant=other_tenant, variety=other_variety, filial=BibitProduct.Filial.F0
    )
    other_material = _material(other_tenant)
    with pytest.raises(ValueError, match="tenant yang sama"):
        resolve_bibit_product(tenant, other_bibit)
    with pytest.raises(ValueError, match="tenant yang sama"):
        resolve_material_product(tenant, other_material)


def test_enabled_sales_product_types_and_allowed_products_gate_features(
    tenant, features, plan
):
    baglog_variety = _variety(tenant, name="Tiram Izin")
    baglog_product = resolve_baglog_product(tenant, baglog_variety)
    bibit_variety = _variety(tenant, name="Bibit Izin")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=bibit_variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit)
    material = _material(tenant, name="Material Izin")
    material_product = resolve_material_product(tenant, material)
    mushroom_product = _mushroom_product(tenant)

    assert enabled_sales_product_types(tenant) == ("baglog", "bibit", "material")
    allowed = list(allowed_sales_products(tenant))
    assert baglog_product in allowed
    assert bibit_product in allowed
    assert material_product in allowed
    assert mushroom_product not in allowed

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    assert enabled_sales_product_types(tenant) == ("baglog", "material")
    allowed = list(allowed_sales_products(tenant))
    assert bibit_product not in allowed
    assert material_product in allowed
    assert baglog_product in allowed

    material.is_active = False
    material.save(update_fields=["is_active"])
    allowed = list(allowed_sales_products(tenant))
    assert material_product not in allowed
    assert baglog_product in allowed

    PlanFeature.objects.filter(plan=plan, feature=features["sales"]).delete()
    assert enabled_sales_product_types(tenant) == ()
    assert list(allowed_sales_products(tenant)) == []


def test_price_product_choices_and_resolve_choice(tenant, features, plan):
    variety = _variety(tenant, name="Tiram Pilihan")
    baglog_product = resolve_baglog_product(tenant, variety)
    bibit_variety = _variety(tenant, name="Bibit Pilihan")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=bibit_variety, filial=BibitProduct.Filial.F0
    )
    material = _material(tenant, name="Bahan Pilihan")

    choices = price_product_choices(tenant)
    assert [label for label, _options in choices] == [
        "Baglog",
        "Bibit",
        "Bahan baku",
    ]
    grouped = dict(choices)
    assert (f"baglog:{variety.pk}", variety.name) in grouped["Baglog"]
    assert all(value.startswith("baglog:") for value, _ in grouped["Baglog"])
    assert (f"bibit:{bibit.pk}", str(bibit)) in grouped["Bibit"]
    assert all(value.startswith("bibit:") for value, _ in grouped["Bibit"])
    assert (
        f"material:{material.pk}",
        f"{material.name} ({material.unit.name})",
    ) in grouped["Bahan baku"]
    assert all(
        value.startswith("material:") for value, _ in grouped["Bahan baku"]
    )

    assert parse_sales_product_choice("bibit:3") == ("bibit", 3)
    for invalid in ("bibit", "bibit:abc", "mushroom:1", ":1", "bibit:0", "bibit:1:2", ""):
        with pytest.raises(ValueError, match="tidak valid"):
            parse_sales_product_choice(invalid)

    resolved_bibit = resolve_sales_product_choice(tenant, f"bibit:{bibit.pk}")
    assert resolved_bibit.pk == bibit_product_pk(tenant, bibit)
    assert resolve_sales_product_choice(
        tenant, f"material:{material.pk}"
    ).pk == resolve_material_product(tenant, material).pk
    assert resolve_sales_product_choice(
        tenant, f"baglog:{variety.pk}"
    ).pk == baglog_product.pk

    inactive_material = _material(tenant, name="Material Mati")
    inactive_material.is_active = False
    inactive_material.save(update_fields=["is_active"])
    with pytest.raises(ValueError, match="tidak aktif"):
        resolve_sales_product_choice(tenant, f"material:{inactive_material.pk}")

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    with pytest.raises(
        ValueError, match="Fitur penjualan bibit belum aktif untuk tenant ini."
    ):
        resolve_sales_product_choice(tenant, f"bibit:{bibit.pk}")


def bibit_product_pk(tenant, bibit):
    return SalesProduct.objects.get(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        bibit_product=bibit,
    ).pk


def test_resolve_choice_rejects_foreign_master(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    other_material = _material(other_tenant)
    with pytest.raises(ValueError, match="tidak ditemukan"):
        resolve_sales_product_choice(
            tenant, f"material:{other_material.pk}"
        )


def test_save_sale_price_bibit_material_and_feature_gate(
    tenant, owner, features, plan
):
    bibit_variety = _variety(tenant, name="Bibit Harga")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=bibit_variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit)
    material = _material(tenant, name="Material Harga")
    material_product = resolve_material_product(tenant, material)

    bibit_price = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=bibit_product.pk,
        customer_id=None,
        price_per_unit="12000",
        effective_from=date(2026, 12, 1),
    )
    material_price = save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=material_product.pk,
        customer_id=None,
        price_per_unit="9000",
        effective_from=date(2026, 12, 1),
    )
    assert bibit_price.product_id == bibit_product.pk
    assert material_price.product_id == material_product.pk

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    with pytest.raises(
        ValueError, match="Fitur penjualan bibit belum aktif untuk tenant ini."
    ):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=bibit_product.pk,
            customer_id=None,
            price_per_unit="13000",
            effective_from=date(2026, 12, 2),
        )

    features["stock"].is_active = False
    features["stock"].save(update_fields=["is_active"])
    with pytest.raises(
        ValueError,
        match="Fitur penjualan bahan baku belum aktif untuk tenant ini.",
    ):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=material_product.pk,
            customer_id=None,
            price_per_unit="9500",
            effective_from=date(2026, 12, 2),
        )

    with pytest.raises(ValueError, match="belum tersedia"):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=_mushroom_product(tenant).pk,
            customer_id=None,
            price_per_unit="10000",
            effective_from=date(2026, 12, 2),
        )


def test_sale_price_rows_filter_product_id_and_type_keeps_history_after_feature_disabled(
    tenant, owner, features, plan
):
    variety = _variety(tenant, name="Tiram Riwayat")
    baglog_product = resolve_baglog_product(tenant, variety)
    bibit_variety = _variety(tenant, name="Bibit Riwayat")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=bibit_variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit)
    material = _material(tenant, name="Material Riwayat")
    material_product = resolve_material_product(tenant, material)
    for product, amount in (
        (baglog_product, "10000"),
        (bibit_product, "12000"),
        (material_product, "9000"),
    ):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit=amount,
            effective_from=date(2026, 12, 1),
        )

    by_product = sale_price_rows(
        tenant, product_id=material_product.pk, on_date=date(2026, 12, 10)
    )
    assert [row["product"].pk for row in by_product] == [material_product.pk]
    by_type = sale_price_rows(
        tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        on_date=date(2026, 12, 10),
    )
    assert [row["product"].pk for row in by_type] == [bibit_product.pk]

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    history = sale_price_rows(tenant, on_date=date(2026, 12, 10))
    assert bibit_product.pk in {row["product"].pk for row in history}
    assert material_product.pk in {row["product"].pk for row in history}
