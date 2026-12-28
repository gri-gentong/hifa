from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from inventory.models import Material, MaterialBalance
from inventory.services import ensure_default_units
from production.models import BibitProduct, Variety
from reporting.tests.helpers import ChainFactory
from sales.models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesProduct,
    SalesReservation,
    SalesReservationMovement,
)
from sales.products import require_supported_adapter
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    order_line_progress,
    order_queryset,
    reject_or_cancel_sales_order,
    reserve_new_sales_stock,
    resolve_baglog_product,
    resolve_bibit_product,
    resolve_material_product,
    save_customer,
    save_sale_price,
)
from sales.tests.helpers import SalesFactory
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")


def _money(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _cost(value):
    return Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _customer(tenant, owner, *, name=None, is_active=True):
    return save_customer(
        tenant=tenant,
        user=owner,
        name=name or f"Pelanggan {uuid4().hex[:6]}",
        is_active=is_active,
    )


def _variety(tenant, *, name=None, is_active=True):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=is_active,
    )


def _chain(
    tenant,
    owner,
    *,
    process_date=None,
    baglog_count=100,
    variety_name=None,
    lot_number=None,
):
    return ChainFactory(tenant, owner).chain(
        process_date=process_date or timezone.localdate() - timedelta(days=10),
        baglog_count=baglog_count,
        variety_name=variety_name or f"Tiram {uuid4().hex[:6]}",
        lot_number=lot_number or f"LOT-{uuid4().hex[:8]}",
    )


def _lot(tenant, owner, variety, *, process_date=None, baglog_count=100, lot_number=None):
    return _chain(
        tenant,
        owner,
        process_date=process_date,
        baglog_count=baglog_count,
        variety_name=variety.name,
        lot_number=lot_number,
    )


def _new_lot(tenant, owner, *, process_date=None, baglog_count=100, lot_number=None):
    allocation = _chain(
        tenant,
        owner,
        process_date=process_date,
        baglog_count=baglog_count,
        lot_number=lot_number,
    )
    return allocation, allocation.variety


def _product_with_price(
    tenant,
    owner,
    variety,
    *,
    amount="10000",
    effective_from=None,
    customer=None,
):
    product = resolve_baglog_product(tenant, variety, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=customer.pk if customer else None,
        price_per_unit=Decimal(amount),
        effective_from=effective_from or timezone.localdate() - timedelta(days=20),
    )
    return product


def _create_order(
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
        order_date=order_date or timezone.localdate(),
        note=note,
        lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
    )


def _invoice_line(tenant, owner, order, line, allocation, *, quantity):
    invoice = SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=order.customer,
        invoice_date=timezone.localdate(),
        total=Decimal("0"),
        created_by=owner,
    )
    qty = Decimal(quantity)
    price = Decimal(line.unit_price)
    unit_cost = Decimal("1000")
    return SalesInvoiceLine.objects.create(
        invoice=invoice,
        order_line=line,
        product=line.product,
        product_type=line.product_type,
        product_name=line.product_name,
        unit_label=line.unit_label,
        allocation=allocation,
        quantity=qty,
        unit_price=price,
        line_total=_money(price * qty),
        unit_cost=unit_cost,
        cost_total=_cost(unit_cost * qty),
    )


def test_create_sales_order_snapshots_price_sequence_and_factory_order(tenant, owner):
    today = timezone.localdate()
    order_date = today - timedelta(days=2)
    variety = _variety(tenant, name="Tiram Snapshot")
    product = resolve_baglog_product(tenant, variety, user=owner)
    customer = _customer(tenant, owner, name="Toko Snapshot")
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit="10000",
        effective_from=today - timedelta(days=30),
    )
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=customer.pk,
        price_per_unit="12500",
        effective_from=today - timedelta(days=5),
    )
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit="99999",
        effective_from=today + timedelta(days=5),
    )

    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=order_date,
        note="  kirim pagi  ",
        lines=[{"product_id": product.pk, "quantity": "8"}],
    )

    assert order.status == SalesOrder.Status.SUBMITTED
    assert order.order_number == f"SO-{order_date:%Y%m%d}-001"
    assert order.note == "kirim pagi"
    assert order.created_by_id == owner.pk
    assert order.customer_id == customer.pk
    assert order.customer_name == "Toko Snapshot"
    assert order.customer_phone == ""
    assert order.customer_email == ""
    assert order.customer_address == ""
    line = order.lines.get()
    assert line.product_id == product.pk
    assert line.product_type == SalesProduct.ProductType.BAGLOG
    assert line.product_name == "Tiram Snapshot"
    assert line.unit_label == "baglog"
    assert line.quantity == Decimal("8.0000")
    assert line.unit_price == Decimal("12500.00")

    # Harga diambil pada order_date: sebelum harga khusus berlaku, harga dasar dipakai.
    earlier_order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=today - timedelta(days=10),
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal("3")}],
    )
    assert earlier_order.lines.get().unit_price == Decimal("10000.00")

    # Urutan nomor per tanggal pesanan tetap berurutan.
    second = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=order_date,
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal("1")}],
    )
    assert second.order_number == f"SO-{order_date:%Y%m%d}-002"

    # Perubahan master tidak mengubah snapshot dokumen.
    save_customer(
        tenant=tenant,
        user=owner,
        customer=customer,
        name="Toko Snapshot Baru",
        phone="0812-0000",
        address="Alamat Baru",
    )
    order.refresh_from_db()
    assert order.customer_name == "Toko Snapshot"
    assert order.customer_phone == ""
    assert order.customer_address == ""

    # SalesFactory.order tetap kompatibel dan mendapat nomor berikutnya.
    factory = SalesFactory(tenant, owner)
    factory_product = factory.baglog_product()
    factory.price(
        factory_product,
        amount="9000",
        effective_from=today - timedelta(days=30),
    )
    factory_order = factory.order(
        factory_product,
        "3",
        order_date=order_date,
    )
    assert factory_order.order_number == f"SO-{order_date:%Y%m%d}-003"
    assert factory_order.customer_name == "Pedagang Jamur"
    assert factory_order.lines.get().unit_price == Decimal("9000.00")


def test_create_sales_order_rejects_invalid_lines_customer_dates_and_products(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Validasi")
    product = resolve_baglog_product(tenant, variety, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit="10000",
        effective_from=today - timedelta(days=20),
    )
    customer = _customer(tenant, owner, name="Toko Validasi")
    valid_lines = [{"product_id": product.pk, "quantity": "2"}]

    def make(lines, **overrides):
        params = {
            "tenant": tenant,
            "customer_id": customer.pk,
            "user": owner,
            "order_date": today,
            "note": "",
            "lines": lines,
        }
        params.update(overrides)
        return create_sales_order(**params)

    with pytest.raises(ValueError, match="minimal satu baris"):
        make([])
    with pytest.raises(ValueError, match="minimal satu baris"):
        make(None)
    with pytest.raises(ValueError, match="Produk"):
        make([{"quantity": "1"}])
    with pytest.raises(ValueError, match="Jumlah"):
        make([{"product_id": product.pk, "quantity": ""}])
    with pytest.raises(ValueError, match="duplikat"):
        make(
            [
                {"product_id": product.pk, "quantity": "1"},
                {"product_id": product.pk, "quantity": "2"},
            ]
        )
    with pytest.raises(ValueError, match="lebih besar dari nol"):
        make([{"product_id": product.pk, "quantity": "0"}])
    with pytest.raises(ValueError, match="bilangan bulat"):
        make([{"product_id": product.pk, "quantity": "1.5"}])
    with pytest.raises(ValueError, match="bilangan bulat"):
        make([{"product_id": product.pk, "quantity": "1.99999"}])
    with pytest.raises(ValueError, match="bilangan bulat"):
        make([{"product_id": product.pk, "quantity": "2.00001"}])
    with pytest.raises(ValueError, match="melebihi"):
        make(valid_lines, order_date=today + timedelta(days=1))

    inactive_customer = _customer(tenant, owner, name="Toko Tutup", is_active=False)
    with pytest.raises(ValueError, match="tidak aktif"):
        make(valid_lines, customer_id=inactive_customer.pk)
    with pytest.raises(ValueError, match="wajib diisi"):
        make(valid_lines, customer_id=None)

    other_customer = Customer.objects.create(
        tenant=other_tenant, name="Pelanggan Luar", created_by=other_owner
    )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        make(valid_lines, customer_id=other_customer.pk)
    with pytest.raises(ValueError, match="tidak ditemukan"):
        make(valid_lines, customer_id=999999)

    inactive_variety = _variety(tenant)
    inactive_product = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BAGLOG,
        name="Produk Nonaktif",
        unit_label="baglog",
        variety=inactive_variety,
        is_active=False,
    )
    with pytest.raises(ValueError, match="tidak aktif"):
        make([{"product_id": inactive_product.pk, "quantity": "1"}])

    # Produk masih aktif, tetapi master sumber (varietas) sudah nonaktif.
    stale_variety = _variety(tenant, name="Tiram Master Nonaktif")
    stale_product = _product_with_price(tenant, owner, stale_variety)
    stale_variety.is_active = False
    stale_variety.save(update_fields=["is_active"])
    with pytest.raises(ValueError, match="Sumber produk penjualan tidak aktif"):
        make([{"product_id": stale_product.pk, "quantity": "1"}])

    mushroom_product = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MUSHROOM,
        name="Jamur Belum Didukung",
        unit_label="kg",
    )
    with pytest.raises(ValueError, match="belum tersedia"):
        make([{"product_id": mushroom_product.pk, "quantity": "1"}])

    other_variety = _variety(other_tenant)
    other_product = resolve_baglog_product(other_tenant, other_variety, user=other_owner)
    with pytest.raises(ValueError, match="tidak ditemukan"):
        make([{"product_id": other_product.pk, "quantity": "1"}])

    no_price_variety = _variety(tenant, name="Tiram Tanpa Harga")
    no_price_product = resolve_baglog_product(tenant, no_price_variety, user=owner)
    with pytest.raises(ValueError, match="belum diatur"):
        make([{"product_id": no_price_product.pk, "quantity": "1"}])

    # Validasi gagal tidak meninggalkan pesanan maupun memakai nomor urut.
    assert SalesOrder.objects.filter(tenant=tenant).count() == 0
    created = make(valid_lines)
    assert created.order_number == f"SO-{today:%Y%m%d}-001"


def test_create_sales_order_works_with_sales_feature_without_customer_feature(
    tenant, owner, features, plan
):
    PlanFeature.objects.filter(plan=plan, feature=features["customer"]).delete()
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Fitur")
    product = _product_with_price(tenant, owner, variety)
    customer = Customer.objects.create(
        tenant=tenant, name="Pelanggan Lama", created_by=owner
    )

    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=today,
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal("2")}],
    )
    assert order.status == SalesOrder.Status.SUBMITTED
    assert order.customer_id == customer.pk


def test_confirm_sales_order_reserves_fifo_lots_and_creates_positive_movements(
    tenant, owner
):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram FIFO Order")
    later = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=5),
        baglog_count=50,
        lot_number="LOT-LATE",
    )
    earlier = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=15),
        baglog_count=30,
        lot_number="LOT-EARLY",
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli FIFO")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="70",
        order_date=today - timedelta(days=1),
    )

    confirmed = confirm_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        on_date=today,
    )

    assert confirmed.pk == order.pk
    assert confirmed.status == SalesOrder.Status.APPROVED
    assert confirmed.confirmed_by_id == owner.pk
    assert confirmed.confirmed_at is not None

    reservations = list(
        SalesReservation.objects.filter(order_line__order=order).order_by("id")
    )
    assert [(item.allocation_id, item.quantity) for item in reservations] == [
        (earlier.pk, Decimal("30.0000")),
        (later.pk, Decimal("40.0000")),
    ]
    for reservation in reservations:
        movement = reservation.movements.get()
        assert movement.quantity_delta == reservation.quantity
        assert movement.quantity_delta > ZERO
        assert reservation.order_line.order.order_number in movement.note
        assert movement.created_by_id == owner.pk

    progress = order_line_progress(order.lines.get())
    assert progress == {
        "ordered": Decimal("70.0000"),
        "fulfilled": ZERO,
        "reserved": Decimal("70.0000"),
        "shortage": ZERO,
    }


def test_confirm_sales_order_partial_stock_stays_approved_and_rejects_bad_lots(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Sebagian")
    lot = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=25,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Sebagian")
    order = _create_order(tenant, owner, customer, product, quantity="60")
    line = order.lines.get()

    confirmed = confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)

    assert confirmed.status == SalesOrder.Status.APPROVED
    reservations = list(SalesReservation.objects.filter(order_line=line))
    assert len(reservations) == 1
    assert reservations[0].allocation_id == lot.pk
    assert reservations[0].quantity == Decimal("25.0000")
    progress = order_line_progress(line)
    assert progress["reserved"] == Decimal("25.0000")
    assert progress["shortage"] == Decimal("35.0000")

    adapter = require_supported_adapter(product)
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=8),
        baglog_count=10,
        lot_number="LOT-EXTRA",
    )
    stock_row = adapter.stock_rows(tenant, product)[0]
    with pytest.raises(ValueError, match="melebihi"):
        adapter.make_reservation(
            tenant=tenant,
            product=product,
            order_line=line,
            quantity=Decimal("15"),
            stock_row=stock_row,
            user=owner,
        )

    other_variety = _variety(tenant, name="Tiram Varietas Lain")
    _lot(
        tenant,
        owner,
        other_variety,
        process_date=today - timedelta(days=9),
        baglog_count=10,
    )
    wrong_variety_product = _product_with_price(tenant, owner, other_variety)
    wrong_row = adapter.stock_rows(tenant, wrong_variety_product)[0]
    with pytest.raises(ValueError, match="varietas"):
        adapter.make_reservation(
            tenant=tenant,
            product=product,
            order_line=line,
            quantity=Decimal("1"),
            stock_row=wrong_row,
            user=owner,
        )

    foreign_allocation = ChainFactory(other_tenant, other_owner).chain(
        process_date=today - timedelta(days=10),
        variety_name=f"Tiram Luar {uuid4().hex[:6]}",
    )
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesReservation.objects.create(
            order_line=line,
            product=product,
            allocation=foreign_allocation,
            quantity=Decimal("1"),
            created_by=owner,
        )


def test_confirm_sales_order_allows_only_submitted(tenant, owner):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Konfirmasi")
    _lot(tenant, owner, variety, process_date=today - timedelta(days=10), baglog_count=100)
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Konfirmasi")

    submitted = _create_order(tenant, owner, customer, product, quantity="5")
    rejected = _create_order(tenant, owner, customer, product, quantity="5")
    reject_or_cancel_sales_order(tenant=tenant, order_id=rejected.pk, user=owner)
    approved = _create_order(tenant, owner, customer, product, quantity="5")
    confirm_sales_order(tenant=tenant, order_id=approved.pk, user=owner)
    cancelled = _create_order(tenant, owner, customer, product, quantity="5")
    confirm_sales_order(tenant=tenant, order_id=cancelled.pk, user=owner)
    reject_or_cancel_sales_order(
        tenant=tenant, order_id=cancelled.pk, user=owner, cancel=True
    )

    with pytest.raises(ValueError, match="submitted"):
        confirm_sales_order(tenant=tenant, order_id=rejected.pk, user=owner)
    with pytest.raises(ValueError, match="submitted"):
        confirm_sales_order(tenant=tenant, order_id=approved.pk, user=owner)
    with pytest.raises(ValueError, match="submitted"):
        confirm_sales_order(tenant=tenant, order_id=cancelled.pk, user=owner)

    assert confirm_sales_order(
        tenant=tenant, order_id=submitted.pk, user=owner
    ).status == SalesOrder.Status.APPROVED


def test_confirm_sales_order_on_date_limits_lots(tenant, owner):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram On Date")
    early = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=15),
        baglog_count=20,
    )
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=5),
        baglog_count=50,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli On Date")
    order = _create_order(tenant, owner, customer, product, quantity="40")

    confirm_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        on_date=today - timedelta(days=10),
    )

    reservations = list(SalesReservation.objects.filter(order_line__order=order))
    assert [(item.allocation_id, item.quantity) for item in reservations] == [
        (early.pk, Decimal("20.0000"))
    ]
    progress = order_line_progress(order.lines.get())
    assert progress["shortage"] == Decimal("20.0000")


def test_reserve_new_sales_stock_tops_up_without_changing_status(tenant, owner):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Cadang Baru")
    first = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=15),
        baglog_count=30,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Cadang Baru")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="80",
        order_date=today - timedelta(days=2),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    assert order_line_progress(line)["shortage"] == Decimal("50.0000")

    second = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=4),
        baglog_count=100,
        lot_number="LOT-BARU",
    )
    reserved_order = reserve_new_sales_stock(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        on_date=today,
    )

    reserved_order.refresh_from_db()
    assert reserved_order.status == SalesOrder.Status.APPROVED
    reservations = list(
        SalesReservation.objects.filter(order_line=line).order_by("id")
    )
    assert [(item.allocation_id, item.quantity) for item in reservations] == [
        (first.pk, Decimal("30.0000")),
        (second.pk, Decimal("50.0000")),
    ]
    assert order_line_progress(line)["shortage"] == ZERO
    assert order_line_progress(line)["reserved"] == Decimal("80.0000")

    # Panggilan ulang tidak menambah reservasi melebihi kebutuhan.
    reserve_new_sales_stock(tenant=tenant, order_id=order.pk, user=owner)
    assert SalesReservation.objects.filter(order_line=line).count() == 2
    assert order_line_progress(line)["reserved"] == Decimal("80.0000")


def test_reserve_new_sales_stock_allows_only_approved_or_partial(tenant, owner):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Status Cadang")
    _lot(tenant, owner, variety, process_date=today - timedelta(days=10), baglog_count=50)
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Status Cadang")
    order = _create_order(tenant, owner, customer, product, quantity="10")

    for status in (
        SalesOrder.Status.SUBMITTED,
        SalesOrder.Status.FULFILLED,
        SalesOrder.Status.REJECTED,
        SalesOrder.Status.CANCELLED,
    ):
        order.status = status
        order.save(update_fields=["status", "updated_at"])
        with pytest.raises(ValueError, match="approved"):
            reserve_new_sales_stock(tenant=tenant, order_id=order.pk, user=owner)

    for status in (SalesOrder.Status.APPROVED, SalesOrder.Status.PARTIAL):
        order.status = status
        order.save(update_fields=["status", "updated_at"])
        result = reserve_new_sales_stock(tenant=tenant, order_id=order.pk, user=owner)
        assert result.status == status


def test_transitions_work_after_customer_product_and_source_deactivated(tenant, owner):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Transisi Nonaktif")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=20,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Transisi Nonaktif")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="50",
        order_date=today - timedelta(days=2),
    )

    customer.is_active = False
    customer.save()
    product.is_active = False
    product.save()
    variety.is_active = False
    variety.save()

    confirmed = confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    assert confirmed.status == SalesOrder.Status.APPROVED
    line = order.lines.get()
    assert order_line_progress(line)["reserved"] == Decimal("20.0000")

    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=1),
        baglog_count=40,
        lot_number="LOT-TRANSISI",
    )
    reserve_new_sales_stock(tenant=tenant, order_id=order.pk, user=owner)
    progress = order_line_progress(line)
    assert progress["reserved"] == Decimal("50.0000")
    assert progress["shortage"] == ZERO

    cancelled = reject_or_cancel_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        cancel=True,
    )
    assert cancelled.status == SalesOrder.Status.CANCELLED
    rows = require_supported_adapter(product).stock_rows(tenant, product)
    assert sum((row.available for row in rows), ZERO) == Decimal("60.0000")


def test_reject_sales_order_only_submitted_and_creates_no_movements(tenant, owner):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Tolak")
    _lot(tenant, owner, variety, process_date=today - timedelta(days=10), baglog_count=50)
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Tolak")

    submitted = _create_order(tenant, owner, customer, product, quantity="10")
    rejected = reject_or_cancel_sales_order(
        tenant=tenant,
        order_id=submitted.pk,
        user=owner,
    )
    assert rejected.status == SalesOrder.Status.REJECTED
    assert (
        SalesReservationMovement.objects.filter(
            reservation__order_line__order=submitted
        ).count()
        == 0
    )

    with pytest.raises(ValueError, match="submitted"):
        reject_or_cancel_sales_order(
            tenant=tenant,
            order_id=submitted.pk,
            user=owner,
        )

    approved = _create_order(tenant, owner, customer, product, quantity="10")
    confirm_sales_order(tenant=tenant, order_id=approved.pk, user=owner)
    with pytest.raises(ValueError, match="submitted"):
        reject_or_cancel_sales_order(
            tenant=tenant,
            order_id=approved.pk,
            user=owner,
        )


def test_cancel_sales_order_releases_reservations_with_negative_movements(
    tenant, owner
):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Batal")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=60,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Batal")

    approved = _create_order(tenant, owner, customer, product, quantity="30")
    confirm_sales_order(tenant=tenant, order_id=approved.pk, user=owner)
    approved = reject_or_cancel_sales_order(
        tenant=tenant,
        order_id=approved.pk,
        user=owner,
        cancel=True,
    )
    assert approved.status == SalesOrder.Status.CANCELLED
    reservation = SalesReservation.objects.get(order_line__order=approved)
    balances = list(
        reservation.movements.order_by("id").values_list("quantity_delta", flat=True)
    )
    assert balances == [Decimal("30.0000"), Decimal("-30.0000")]
    release = reservation.movements.order_by("-id").first()
    assert approved.order_number in release.note
    assert release.created_by_id == owner.pk


def test_cancel_sales_order_release_restores_stock_for_partial_and_rejects_other_statuses(
    tenant, owner
):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Batal Sebagian")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=60,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Batal Sebagian")

    order = _create_order(tenant, owner, customer, product, quantity="40")
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    order.status = SalesOrder.Status.PARTIAL
    order.save(update_fields=["status", "updated_at"])
    cancelled = reject_or_cancel_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        cancel=True,
    )
    assert cancelled.status == SalesOrder.Status.CANCELLED
    reservation = SalesReservation.objects.get(order_line__order=order)
    final_balance = sum(
        reservation.movements.values_list("quantity_delta", flat=True), ZERO
    )
    assert final_balance == ZERO
    assert require_supported_adapter(product).stock_rows(tenant, product)[0].available == (
        Decimal("60.0000")
    )

    submitted = _create_order(tenant, owner, customer, product, quantity="5")
    with pytest.raises(ValueError, match="approved"):
        reject_or_cancel_sales_order(
            tenant=tenant,
            order_id=submitted.pk,
            user=owner,
            cancel=True,
        )
    with pytest.raises(ValueError, match="approved"):
        reject_or_cancel_sales_order(
            tenant=tenant,
            order_id=cancelled.pk,
            user=owner,
            cancel=True,
        )
    fulfilled = _create_order(tenant, owner, customer, product, quantity="5")
    fulfilled.status = SalesOrder.Status.FULFILLED
    fulfilled.save(update_fields=["status", "updated_at"])
    with pytest.raises(ValueError, match="approved"):
        reject_or_cancel_sales_order(
            tenant=tenant,
            order_id=fulfilled.pk,
            user=owner,
            cancel=True,
        )
    rejected = _create_order(tenant, owner, customer, product, quantity="5")
    reject_or_cancel_sales_order(tenant=tenant, order_id=rejected.pk, user=owner)
    with pytest.raises(ValueError, match="approved"):
        reject_or_cancel_sales_order(
            tenant=tenant,
            order_id=rejected.pk,
            user=owner,
            cancel=True,
        )


def test_order_line_progress_computes_ordered_fulfilled_reserved_and_shortage(
    tenant, owner
):
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Progress")
    allocation = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=100,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Progress")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="100",
        order_date=today - timedelta(days=5),
    )
    line = order.lines.get()
    reservation = SalesReservation.objects.create(
        order_line=line,
        product=product,
        allocation=allocation,
        quantity=Decimal("60"),
        created_by=owner,
    )
    SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal("60"),
        note="Reservasi",
        created_by=owner,
    )
    _invoice_line(
        tenant,
        owner,
        order,
        line,
        allocation,
        quantity="30",
    )

    initial = order_line_progress(line)
    assert initial["ordered"] == Decimal("100.0000")
    assert initial["fulfilled"] == Decimal("30.0000")
    assert initial["reserved"] == Decimal("60.0000")
    assert initial["shortage"] == Decimal("10.0000")

    SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal("-10"),
        note="Lepas sebagian",
        created_by=owner,
    )
    updated = order_line_progress(line)
    assert updated["reserved"] == Decimal("50.0000")
    assert updated["shortage"] == Decimal("20.0000")


def test_order_queryset_filters_search_prefetch_pagination_and_isolates_tenant(
    tenant, owner, other_tenant
):
    other_tenant, other_owner = other_tenant
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Daftar")
    _lot(tenant, owner, variety, process_date=today - timedelta(days=10), baglog_count=500)
    product = _product_with_price(tenant, owner, variety)
    customer_a = _customer(tenant, owner, name="Pelanggan A")
    customer_b = _customer(tenant, owner, name="Pelanggan B Lama")

    order_a1 = _create_order(
        tenant,
        owner,
        customer_a,
        product,
        quantity="5",
        order_date=today - timedelta(days=5),
    )
    order_a2 = _create_order(
        tenant,
        owner,
        customer_a,
        product,
        quantity="5",
        order_date=today - timedelta(days=2),
    )
    order_b = _create_order(
        tenant,
        owner,
        customer_b,
        product,
        quantity="5",
        order_date=today - timedelta(days=1),
    )
    order_b.status = SalesOrder.Status.APPROVED
    order_b.save(update_fields=["status", "updated_at"])
    save_customer(
        tenant=tenant,
        user=owner,
        customer=customer_b,
        name="Pelanggan B Baru",
    )

    other_variety = _variety(other_tenant, name="Tiram Luar Daftar")
    other_product = resolve_baglog_product(other_tenant, other_variety, user=other_owner)
    save_sale_price(
        tenant=other_tenant,
        user=other_owner,
        product_id=other_product.pk,
        customer_id=None,
        price_per_unit="10000",
        effective_from=today - timedelta(days=20),
    )
    other_customer = save_customer(
        tenant=other_tenant,
        user=other_owner,
        name="Pelanggan Luar",
    )
    other_order = create_sales_order(
        tenant=other_tenant,
        customer_id=other_customer.pk,
        user=other_owner,
        order_date=today,
        note="",
        lines=[{"product_id": other_product.pk, "quantity": Decimal("1")}],
    )

    queryset = order_queryset(tenant)
    assert [item.pk for item in queryset] == [
        order_b.pk,
        order_a2.pk,
        order_a1.pk,
    ]
    assert queryset.count() == 3
    assert [item.pk for item in queryset[:2]] == [order_b.pk, order_a2.pk]
    assert other_order.pk not in {item.pk for item in queryset}

    first = list(queryset)[0]
    assert "customer" in first._state.fields_cache
    assert "created_by" in first._state.fields_cache
    assert "lines" in first._prefetched_objects_cache

    assert [item.pk for item in order_queryset(
        tenant, status=SalesOrder.Status.APPROVED
    )] == [order_b.pk]
    assert list(order_queryset(tenant, status=SalesOrder.Status.CANCELLED)) == []
    assert [item.pk for item in order_queryset(tenant, customer_id=customer_a.pk)] == [
        order_a2.pk,
        order_a1.pk,
    ]
    assert list(order_queryset(tenant, search=order_a1.order_number)) == [order_a1]
    assert list(order_queryset(tenant, search="pelanggan b lama")) == [order_b]
    assert list(order_queryset(tenant, search="Pelanggan B Baru")) == []
    assert list(
        order_queryset(
            tenant,
            status=SalesOrder.Status.APPROVED,
            customer_id=customer_b.pk,
            search="b lama",
        )
    ) == [order_b]
    assert list(order_queryset(None)) == []


def _material_master(tenant, name, unit_code="kg"):
    return Material.objects.create(
        tenant=tenant,
        name=name,
        unit=ensure_default_units(tenant)[unit_code],
    )


def test_create_sales_order_bibit_material_quantity_rules_and_feature_gate(
    tenant, owner, features, plan
):
    today = timezone.localdate()
    bibit_variety = _variety(tenant, name="Bibit Pesanan")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=bibit_variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit, user=owner)
    material = _material_master(tenant, "Serbuk Pesanan")
    material_product = resolve_material_product(tenant, material, user=owner)
    pcs_material = _material_master(tenant, "Plastik Pesanan", "pcs")
    pcs_product = resolve_material_product(tenant, pcs_material, user=owner)
    for product, amount in (
        (bibit_product, "12000"),
        (material_product, "9000"),
        (pcs_product, "1000"),
    ):
        save_sale_price(
            tenant=tenant,
            user=owner,
            product_id=product.pk,
            customer_id=None,
            price_per_unit=amount,
            effective_from=today - timedelta(days=20),
        )
    customer = _customer(tenant, owner, name="Toko Pesanan Bibit Material")

    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=today,
        note="",
        lines=[
            {"product_id": bibit_product.pk, "quantity": "3"},
            {"product_id": material_product.pk, "quantity": "2.5"},
        ],
    )
    lines = list(order.lines.order_by("id"))
    assert [line.quantity for line in lines] == [
        Decimal("3.0000"),
        Decimal("2.5000"),
    ]
    assert [line.unit_label for line in lines] == [
        bibit.material.unit.name,
        material.unit.name,
    ]

    def make(lines):
        return create_sales_order(
            tenant=tenant,
            customer_id=customer.pk,
            user=owner,
            order_date=today,
            note="",
            lines=lines,
        )

    with pytest.raises(ValueError, match="bilangan bulat"):
        make([{"product_id": bibit_product.pk, "quantity": "2.5"}])
    with pytest.raises(ValueError, match="harus bilangan bulat"):
        make([{"product_id": pcs_product.pk, "quantity": "1.5"}])
    with pytest.raises(ValueError, match="maksimal memiliki 4 angka desimal"):
        make([{"product_id": material_product.pk, "quantity": "1.23456"}])

    MaterialBalance.objects.update_or_create(
        material=bibit.material,
        defaults={
            "on_hand": Decimal("10"),
            "inventory_value": Decimal("50000"),
            "average_unit_cost": Decimal("5000"),
        },
    )
    MaterialBalance.objects.update_or_create(
        material=material,
        defaults={
            "on_hand": Decimal("10"),
            "inventory_value": Decimal("40000"),
            "average_unit_cost": Decimal("4000"),
        },
    )

    # Pesanan lama tetap dapat dikonfirmasi walau fitur sumber dimatikan.
    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    features["stock"].is_active = False
    features["stock"].save(update_fields=["is_active"])
    with pytest.raises(
        ValueError, match="Fitur penjualan bibit belum aktif untuk tenant ini."
    ):
        make([{"product_id": bibit_product.pk, "quantity": "1"}])
    with pytest.raises(
        ValueError,
        match="Fitur penjualan bahan baku belum aktif untuk tenant ini.",
    ):
        make([{"product_id": material_product.pk, "quantity": "1"}])

    confirmed = confirm_sales_order(
        tenant=tenant, order_id=order.pk, user=owner
    )
    assert confirmed.status == SalesOrder.Status.APPROVED
    assert SalesReservation.objects.filter(
        order_line__order=order, material__isnull=False
    ).count() == 2
