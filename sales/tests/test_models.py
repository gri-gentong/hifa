from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import (
    BibitProduct,
    ProductionOverheadPeriod,
    Variety,
)
from reporting.tests.helpers import ChainFactory
from sales.models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesLateCost,
    SalesOrder,
    SalesOrderLine,
    SalesPayment,
    SalesPrice,
    SalesProduct,
    SalesReservation,
    SalesReservationMovement,
)

pytestmark = pytest.mark.django_db

MONEY_QUANTUM = Decimal("0.01")
COST_QUANTUM = Decimal("0.0001")
ZERO = Decimal("0")


def _money(value):
    return Decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _cost(value):
    return Decimal(value).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


@pytest.fixture
def today():
    return timezone.localdate()


@pytest.fixture
def customer(tenant, owner):
    return Customer.objects.create(tenant=tenant, name="Pedagang Jamur", created_by=owner)


def _variety(tenant, name=None):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=True,
    )


def _material(tenant, name=None):
    unit = ensure_default_units(tenant)["kg"]
    return Material.objects.create(
        tenant=tenant,
        name=name or f"Material {uuid4().hex[:8]}",
        unit=unit,
    )


def _baglog_product(tenant, variety, *, name=None, unit_label="baglog"):
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BAGLOG,
        name=(name or variety.name).strip(),
        unit_label=unit_label,
        variety=variety,
    )


def _material_product(tenant, material, *, name=None, unit_label="kg"):
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MATERIAL,
        name=(name or material.name).strip(),
        unit_label=unit_label,
        material=material,
    )


def _bibit_setup(tenant, variety=None):
    variety = variety or _variety(tenant)
    bibit = BibitProduct.objects.get(
        tenant=tenant,
        variety=variety,
        filial=BibitProduct.Filial.F0,
    )
    return bibit, bibit.material


def _order(tenant, owner, customer, *, order_date, note=""):
    return SalesOrder.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=order_date,
        note=note,
        created_by=owner,
    )


def _order_line(
    order,
    product,
    *,
    quantity="10",
    unit_price="10000",
    product_type=None,
    product_name=None,
    unit_label=None,
):
    return SalesOrderLine.objects.create(
        order=order,
        product=product,
        product_type=product_type or product.product_type,
        product_name=product_name if product_name is not None else product.name,
        unit_label=unit_label if unit_label is not None else product.unit_label,
        quantity=Decimal(quantity),
        unit_price=Decimal(unit_price),
    )


def _baglog_setup(
    tenant,
    owner,
    *,
    today,
    quantity="10",
    unit_price="10000",
    order_date=None,
    process_date=None,
    baglog_count=100,
    customer=None,
):
    customer = customer or Customer.objects.create(
        tenant=tenant, name=f"Pelanggan {uuid4().hex[:8]}", created_by=owner
    )
    allocation = ChainFactory(tenant, owner).chain(
        process_date=process_date or today,
        baglog_count=baglog_count,
        source_cost="100000",
    )
    product = _baglog_product(tenant, allocation.variety)
    order = _order(tenant, owner, customer, order_date=order_date or today)
    line = _order_line(
        order,
        product,
        quantity=quantity,
        unit_price=unit_price,
    )
    return SimpleNamespace(
        tenant=tenant,
        owner=owner,
        customer=customer,
        allocation=allocation,
        product=product,
        order=order,
        line=line,
    )


def _invoice(setup, *, invoice_date=None, total="0", customer=None):
    return SalesInvoice.objects.create(
        tenant=setup.tenant,
        order=setup.order,
        customer=customer or setup.customer,
        invoice_date=invoice_date or timezone.localdate(),
        total=Decimal(total),
        created_by=setup.owner,
    )


def _invoice_line(
    setup,
    invoice,
    *,
    quantity="3",
    unit_price=None,
    line_total=None,
    unit_cost="1000.12345678",
    cost_total=None,
    allocation=None,
    material=None,
    order_line=None,
    product=None,
    product_type=None,
    product_name=None,
    unit_label=None,
    **kwargs,
):
    order_line = order_line or setup.line
    product = product or order_line.product
    quantity_decimal = Decimal(quantity)
    unit_price = Decimal(unit_price if unit_price is not None else order_line.unit_price)
    if line_total is None:
        line_total = _money(unit_price * quantity_decimal)
    if cost_total is None:
        cost_total = _cost(Decimal(unit_cost) * quantity_decimal)
    values = {
        "invoice": invoice,
        "order_line": order_line,
        "product": product,
        "product_type": product_type or order_line.product_type,
        "product_name": product_name if product_name is not None else order_line.product_name,
        "unit_label": unit_label if unit_label is not None else order_line.unit_label,
        "allocation": allocation,
        "material": material,
        "quantity": quantity_decimal,
        "unit_price": unit_price,
        "line_total": line_total,
        "unit_cost": Decimal(unit_cost),
        "cost_total": cost_total,
    }
    values.update(kwargs)
    return SalesInvoiceLine.objects.create(**values)


def _reservation(setup, *, quantity="10", allocation=None, **kwargs):
    values = {
        "order_line": setup.line,
        "product": setup.product,
        "allocation": allocation or setup.allocation,
        "quantity": Decimal(quantity),
    }
    values.update(kwargs)
    return SalesReservation.objects.create(**values)


def test_customer_normalizes_name_and_rejects_blank(tenant):
    customer = Customer.objects.create(tenant=tenant, name="  Toko Jamur  ")
    assert customer.name == "Toko Jamur"

    with pytest.raises(ValueError, match="wajib diisi"):
        Customer(tenant=tenant, name="   ").save()


def test_customer_name_unique_per_tenant(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    Customer.objects.create(tenant=tenant, name="Toko A")
    with pytest.raises(IntegrityError), transaction.atomic():
        Customer.objects.create(tenant=tenant, name="  Toko A  ")
    Customer.objects.create(tenant=other_tenant, name="Toko A")


def test_customer_delete_allowed_unused_blocked_when_referenced(tenant, owner, customer, today):
    unused = Customer.objects.create(tenant=tenant, name="Belum Dipakai")
    unused.delete()
    assert not Customer.objects.filter(pk=unused.pk).exists()

    variety = _variety(tenant)
    product = _baglog_product(tenant, variety)
    SalesPrice.objects.create(
        tenant=tenant,
        product=product,
        customer=customer,
        price_per_unit=Decimal("10000"),
        effective_from=today,
    )
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        customer.delete()

    order_customer = Customer.objects.create(tenant=tenant, name="Punya Pesanan")
    _order(tenant, owner, order_customer, order_date=today)
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        order_customer.delete()


def test_sales_product_baglog_reference_validation(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    variety = _variety(tenant)
    other_variety = _variety(other_tenant)
    material = _material(tenant)

    product = _baglog_product(tenant, variety, name="  Baglog Tiram  ", unit_label=" baglog ")
    assert product.name == "Baglog Tiram"
    assert product.unit_label == "baglog"

    with pytest.raises(ValueError, match="wajib"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BAGLOG,
            name="Tanpa Varietas",
            unit_label="baglog",
        ).save()
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BAGLOG,
            name="Varietas Lain",
            unit_label="baglog",
            variety=other_variety,
        ).save()
    with pytest.raises(ValueError, match="tidak boleh"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BAGLOG,
            name="Referensi Ganda",
            unit_label="baglog",
            variety=variety,
            material=material,
        ).save()


def test_sales_product_bibit_material_mushroom_reference_validation(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    bibit, material = _bibit_setup(tenant)
    other_bibit, other_material = _bibit_setup(other_tenant)
    variety = _variety(tenant)

    bibit_product = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        name="Bibit Tiram F0",
        unit_label="botol",
        bibit_product=bibit,
    )
    assert bibit_product.bibit_product_id == bibit.pk

    with pytest.raises(ValueError, match="wajib"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BIBIT,
            name="Bibit Tanpa Referensi",
            unit_label="botol",
        ).save()
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BIBIT,
            name="Bibit Tenant Lain",
            unit_label="botol",
            bibit_product=other_bibit,
        ).save()
    with pytest.raises(ValueError, match="tidak boleh"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BIBIT,
            name="Bibit Referensi Ganda",
            unit_label="botol",
            bibit_product=bibit,
            variety=variety,
        ).save()

    material_product = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MATERIAL,
        name="Bahan Baku",
        unit_label="kg",
        material=material,
    )
    assert material_product.material_id == material.pk

    with pytest.raises(ValueError, match="wajib"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.MATERIAL,
            name="Bahan Tanpa Material",
            unit_label="kg",
        ).save()
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.MATERIAL,
            name="Bahan Tenant Lain",
            unit_label="kg",
            material=other_material,
        ).save()
    with pytest.raises(ValueError, match="tidak boleh"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.MATERIAL,
            name="Bahan Referensi Ganda",
            unit_label="kg",
            material=material,
            bibit_product=bibit,
        ).save()

    mushroom = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MUSHROOM,
        name="Jamur Segar",
        unit_label="kg",
    )
    assert mushroom.variety_id is None
    with pytest.raises(ValueError, match="referensi"):
        SalesProduct(
            tenant=tenant,
            product_type=SalesProduct.ProductType.MUSHROOM,
            name="Jamur Dengan Sumber",
            unit_label="kg",
            material=material,
        ).save()


def test_sales_product_partial_uniques_and_index(tenant):
    variety_a = _variety(tenant)
    variety_b = _variety(tenant)
    _baglog_product(tenant, variety_a)
    with pytest.raises(IntegrityError), transaction.atomic():
        _baglog_product(tenant, variety_a)
    _baglog_product(tenant, variety_b)

    bibit, material = _bibit_setup(tenant)
    SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        name="Bibit A",
        unit_label="botol",
        bibit_product=bibit,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesProduct.objects.create(
            tenant=tenant,
            product_type=SalesProduct.ProductType.BIBIT,
            name="Bibit A Lagi",
            unit_label="botol",
            bibit_product=bibit,
        )

    _material_product(tenant, material)
    with pytest.raises(IntegrityError), transaction.atomic():
        _material_product(tenant, material, name="Bahan Lagi")

    index_fields = {tuple(index.fields) for index in SalesProduct._meta.indexes}
    assert ("tenant", "product_type", "is_active", "name") in index_fields


def test_sales_product_delete_blocked_when_referenced(tenant, owner, today):
    setup = _baglog_setup(tenant, owner, today=today)
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        setup.product.delete()

    unused_variety = _variety(tenant)
    unused_product = _baglog_product(tenant, unused_variety)
    unused_product.delete()
    assert not SalesProduct.objects.filter(pk=unused_product.pk).exists()

    price_variety = _variety(tenant)
    price_product = _baglog_product(tenant, price_variety)
    SalesPrice.objects.create(
        tenant=tenant,
        product=price_product,
        price_per_unit=Decimal("10000"),
        effective_from=today,
    )
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        price_product.delete()


def test_sales_price_append_only_validation_and_uniques(tenant, owner, customer, today):
    variety = _variety(tenant)
    product = _baglog_product(tenant, variety)

    price = SalesPrice.objects.create(
        tenant=tenant,
        product=product,
        customer=customer,
        price_per_unit=Decimal("10000"),
        effective_from=today,
        created_by=owner,
    )
    price.price_per_unit = Decimal("11000")
    with pytest.raises(ValueError):
        price.save()
    with pytest.raises(ValueError):
        price.delete()

    with pytest.raises(ValueError, match="lebih dari 0"):
        SalesPrice(
            tenant=tenant,
            product=product,
            price_per_unit=Decimal("0"),
            effective_from=today,
        ).save()

    other_customer = Customer.objects.create(tenant=tenant, name="Pelanggan Lain")
    other_variety = _variety(tenant)
    other_product = _baglog_product(tenant, other_variety)
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesPrice.objects.create(
            tenant=tenant,
            product=product,
            customer=customer,
            price_per_unit=Decimal("5000"),
            effective_from=today,
        )

    base = SalesPrice.objects.create(
        tenant=tenant,
        product=other_product,
        price_per_unit=Decimal("7000"),
        effective_from=today,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesPrice.objects.create(
            tenant=tenant,
            product=other_product,
            price_per_unit=Decimal("8000"),
            effective_from=today,
        )
    # Harga khusus dan harga dasar pada tanggal sama boleh hidup bersama.
    SalesPrice.objects.create(
        tenant=tenant,
        product=other_product,
        customer=other_customer,
        price_per_unit=Decimal("6000"),
        effective_from=today,
    )
    assert base.customer_id is None


def test_sales_price_tenant_validation(tenant, other_tenant, today):
    other_tenant, other_owner = other_tenant
    variety = _variety(tenant)
    product = _baglog_product(tenant, variety)
    other_variety = _variety(other_tenant)
    other_product = _baglog_product(other_tenant, other_variety)
    other_customer = Customer.objects.create(tenant=other_tenant, name="Pelanggan Luar")

    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesPrice(
            tenant=tenant,
            product=other_product,
            price_per_unit=Decimal("1000"),
            effective_from=today,
        ).save()
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesPrice(
            tenant=tenant,
            product=product,
            customer=other_customer,
            price_per_unit=Decimal("1000"),
            effective_from=today,
            created_by=other_owner,
        ).save()


def test_sales_order_snapshot_update_whitelist_and_delete(tenant, owner, customer, today):
    variety = _variety(tenant)
    _baglog_product(tenant, variety)
    order = _order(tenant, owner, customer, order_date=today, note="awal")
    assert order.order_number == f"SO-{today:%Y%m%d}-001"
    assert order.customer_name == customer.name
    assert order.customer_phone == customer.phone
    assert order.customer_email == customer.email
    assert order.customer_address == customer.address

    order.status = SalesOrder.Status.APPROVED
    order.confirmed_by = owner
    order.confirmed_at = timezone.now()
    order.save(
        update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"]
    )
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.APPROVED
    assert order.confirmed_by_id == owner.pk
    assert order.confirmed_at is not None

    order.note = "ubah"
    with pytest.raises(ValueError):
        order.save()
    order.refresh_from_db()
    order.customer_name = "Snapshot Palsu"
    with pytest.raises(ValueError):
        order.save()
    order.refresh_from_db()
    order.customer = Customer.objects.create(tenant=tenant, name="Pelanggan Pengganti")
    with pytest.raises(ValueError):
        order.save()
    order.refresh_from_db()
    with pytest.raises(ValueError):
        order.save(update_fields=["status", "note"])
    with pytest.raises(ValueError):
        order.delete()

    # Nomor pesanan tidak berubah saat transisi status.
    assert order.order_number == f"SO-{today:%Y%m%d}-001"


def test_sales_order_number_sequences_per_tenant_and_date(tenant, owner, customer, other_tenant, today):
    other_tenant, other_owner = other_tenant
    other_customer = Customer.objects.create(tenant=other_tenant, name="Pelanggan Luar")
    yesterday = today - timedelta(days=1)

    first = _order(tenant, owner, customer, order_date=today)
    second = _order(tenant, owner, customer, order_date=today)
    backdated = _order(tenant, owner, customer, order_date=yesterday)
    other = _order(other_tenant, other_owner, other_customer, order_date=today)

    assert first.order_number == f"SO-{today:%Y%m%d}-001"
    assert second.order_number == f"SO-{today:%Y%m%d}-002"
    assert backdated.order_number == f"SO-{yesterday:%Y%m%d}-001"
    assert other.order_number == f"SO-{today:%Y%m%d}-001"


def test_sales_order_rejects_future_date_and_inactive_customer(tenant, owner, today):
    customer = Customer.objects.create(tenant=tenant, name="Aktif")
    with pytest.raises(ValueError, match="melebihi"):
        _order(tenant, owner, customer, order_date=today + timedelta(days=1))

    inactive = Customer.objects.create(tenant=tenant, name="Nonaktif", is_active=False)
    with pytest.raises(ValueError, match="tidak aktif"):
        _order(tenant, owner, inactive, order_date=today)

    other_customer = Customer.objects.create(
        tenant=tenant, name="Pelanggan Valid", is_active=True
    )
    past = _order(tenant, owner, other_customer, order_date=today - timedelta(days=5))
    assert past.order_date == today - timedelta(days=5)


def test_sales_order_line_append_only_and_validation(tenant, owner, customer, other_tenant, today):
    setup = _baglog_setup(tenant, owner, today=today, customer=customer)
    line = setup.line

    line.unit_price = Decimal("11000")
    with pytest.raises(ValueError):
        line.save()
    with pytest.raises(ValueError):
        line.delete()

    with pytest.raises(ValueError, match="Snapshot"):
        _order_line(
            setup.order,
            setup.product,
            product_name="Nama Salah",
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        _order_line(setup.order, setup.product)

    with pytest.raises(ValueError, match="bilangan bulat"):
        _order_line_fractional(setup)

    other_tenant, other_owner = other_tenant
    other_customer = Customer.objects.create(tenant=other_tenant, name="Luar")
    other_variety = _variety(other_tenant)
    _baglog_product(other_tenant, other_variety)
    other_order = _order(other_tenant, other_owner, other_customer, order_date=today)
    with pytest.raises(ValueError, match="tenant yang sama"):
        _order_line(other_order, setup.product)


def _order_line_fractional(setup):
    variety = _variety(setup.tenant)
    product = _baglog_product(setup.tenant, variety)
    return _order_line(setup.order, product, quantity="1.5")


def test_sales_order_line_check_constraints(tenant, owner, customer, today):
    setup = _baglog_setup(tenant, owner, today=today, customer=customer)
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesOrderLine.objects.filter(pk=setup.line.pk).update(quantity=Decimal("0"))
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesOrderLine.objects.filter(pk=setup.line.pk).update(unit_price=Decimal("0"))


def test_sales_reservation_validation_and_append_only(tenant, owner, other_tenant, today):
    setup = _baglog_setup(tenant, owner, today=today, quantity="10")
    reservation = _reservation(setup, quantity="10")
    assert reservation.pk is not None
    reservation.quantity = Decimal("5")
    with pytest.raises(ValueError):
        reservation.save()
    with pytest.raises(ValueError):
        reservation.delete()

    # Produk reservasi harus produk baris pesanan.
    other_variety = _variety(tenant)
    other_product = _baglog_product(tenant, other_variety)
    with pytest.raises(ValueError, match="produk"):
        SalesReservation(
            order_line=setup.line,
            product=other_product,
            allocation=setup.allocation,
            quantity=Decimal("1"),
        ).save()

    material = _material(tenant)
    with pytest.raises(ValueError, match="(?i)sumber"):
        SalesReservation(
            order_line=setup.line,
            product=setup.product,
            allocation=None,
            material=material,
            quantity=Decimal("1"),
        ).save()
    with pytest.raises(ValueError, match="(?i)sumber"):
        SalesReservation(
            order_line=setup.line,
            product=setup.product,
            allocation=setup.allocation,
            material=material,
            quantity=Decimal("1"),
        ).save()

    other_allocation = ChainFactory(tenant, owner).chain(
        process_date=today, variety_name=f"Lain {uuid4().hex[:6]}"
    )
    with pytest.raises(ValueError, match="varietas"):
        SalesReservation(
            order_line=setup.line,
            product=setup.product,
            allocation=other_allocation,
            quantity=Decimal("1"),
        ).save()

    other_tenant, other_owner = other_tenant
    foreign_allocation = ChainFactory(other_tenant, other_owner).chain(
        process_date=today
    )
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesReservation(
            order_line=setup.line,
            product=setup.product,
            allocation=foreign_allocation,
            quantity=Decimal("1"),
        ).save()

    with pytest.raises(ValueError, match="stok"):
        SalesReservation(
            order_line=setup.line,
            product=setup.product,
            allocation=setup.allocation,
            quantity=Decimal("101"),
        ).save()

    # Constraint sumber wajib & kuantitas positif.
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesReservation.objects.filter(pk=reservation.pk).update(allocation=None, material=None)
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesReservation.objects.filter(pk=reservation.pk).update(quantity=Decimal("0"))


def test_sales_reservation_movement_balance_and_line_total(tenant, owner, today):
    setup = _baglog_setup(tenant, owner, today=today, quantity="10")
    reservation = _reservation(setup, quantity="10")
    movement = SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal("10"),
        note="reservasi penuh",
    )
    movement.quantity_delta = Decimal("-1")
    with pytest.raises(ValueError):
        movement.save()
    with pytest.raises(ValueError):
        movement.delete()

    with pytest.raises(ValueError, match="Saldo"):
        SalesReservationMovement.objects.create(
            reservation=reservation, quantity_delta=Decimal("1")
        )
    # Saldo tidak boleh negatif.
    with pytest.raises(ValueError, match="Saldo"):
        SalesReservationMovement.objects.create(
            reservation=reservation, quantity_delta=Decimal("-11")
        )
    # Delta nol ditolak constraint.
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesReservationMovement.objects.create(
            reservation=reservation, quantity_delta=Decimal("0")
        )

    # Reservasi kedua pada baris yang sama tidak boleh membuat total aktif + terpenuhi > qty.
    second = _reservation(setup, quantity="1")
    with pytest.raises(ValueError, match="melebihi"):
        SalesReservationMovement.objects.create(
            reservation=second, quantity_delta=Decimal("1")
        )

    # Setelah sebagian dipenuhi (dengan pengurangan saldo), total tetap boleh.
    invoice = _invoice(setup, invoice_date=today)
    _invoice_line(
        setup,
        invoice,
        quantity="1",
        allocation=setup.allocation,
        unit_cost="0",
    )
    with pytest.raises(ValueError, match="melebihi"):
        SalesReservationMovement.objects.create(
            reservation=second, quantity_delta=Decimal("1")
        )


def test_sales_invoice_snapshot_numbers_insert_only_and_dates(
    tenant, owner, customer, other_tenant, today
):
    order_date = today - timedelta(days=10)
    order = _order(tenant, owner, customer, order_date=order_date)
    customer.name = "Nama Baru Setelah Pesanan"
    customer.phone = "08123"
    customer.save()

    invoice = SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=order_date,
        total=Decimal("1000.00"),
        created_by=owner,
    )
    second = SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=order_date,
        total=Decimal("2000.00"),
        created_by=owner,
    )
    assert invoice.customer_name == "Pedagang Jamur"
    assert invoice.customer_phone == ""
    assert invoice.invoice_number == f"INV-{order_date:%Y%m%d}-0001"
    assert second.invoice_number == f"INV-{order_date:%Y%m%d}-0002"

    other_tenant, other_owner = other_tenant
    other_customer = Customer.objects.create(tenant=other_tenant, name="Luar")
    other_order = _order(other_tenant, other_owner, other_customer, order_date=order_date)
    other_invoice = SalesInvoice.objects.create(
        tenant=other_tenant,
        order=other_order,
        customer=other_customer,
        invoice_date=order_date,
        created_by=other_owner,
    )
    assert other_invoice.invoice_number == f"INV-{order_date:%Y%m%d}-0001"

    invoice.total = Decimal("9999.00")
    with pytest.raises(ValueError):
        invoice.save()
    with pytest.raises(ValueError):
        invoice.delete()

    with pytest.raises(ValueError, match="mendahului"):
        SalesInvoice.objects.create(
            tenant=tenant,
            order=order,
            customer=customer,
            invoice_date=order_date - timedelta(days=1),
            created_by=owner,
        )
    with pytest.raises(ValueError, match="melebihi"):
        SalesInvoice.objects.create(
            tenant=tenant,
            order=order,
            customer=customer,
            invoice_date=today + timedelta(days=1),
            created_by=owner,
        )

    # Invoice boleh mundur selama >= tanggal pesanan.
    backdated = SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=order_date + timedelta(days=2),
        created_by=owner,
    )
    assert backdated.invoice_date == order_date + timedelta(days=2)


def test_sales_invoice_line_insert_validation_and_cost_finalization(
    tenant, owner, other_tenant, today
):
    order_date = today - timedelta(days=20)
    process_date = today - timedelta(days=10)
    invoice_date = today - timedelta(days=5)
    setup = _baglog_setup(
        tenant,
        owner,
        today=today,
        order_date=order_date,
        process_date=process_date,
    )
    invoice = _invoice(setup, invoice_date=invoice_date)

    line = _invoice_line(
        setup,
        invoice,
        quantity="3",
        unit_cost="1000.12345678",
        allocation=setup.allocation,
    )
    assert line.line_total == Decimal("30000.00")
    assert line.cost_total == _cost(Decimal("1000.12345678") * Decimal("3"))
    assert line.cost_total == Decimal("3000.3704")

    with pytest.raises(ValueError, match="total"):
        _invoice_line(
            setup,
            invoice,
            quantity="3",
            line_total=Decimal("30000.01"),
            allocation=setup.allocation,
        )
    with pytest.raises(ValueError, match="HPP"):
        _invoice_line(
            setup,
            invoice,
            quantity="3",
            cost_total=Decimal("3000.0000"),
            allocation=setup.allocation,
        )
    with pytest.raises(ValueError, match="harga"):
        _invoice_line(
            setup,
            invoice,
            quantity="3",
            unit_price=Decimal("9000"),
            line_total=Decimal("27000.00"),
            allocation=setup.allocation,
        )
    with pytest.raises(ValueError, match="Snapshot"):
        _invoice_line(
            setup,
            invoice,
            quantity="3",
            product_name="Produk Salah",
            allocation=setup.allocation,
        )
    with pytest.raises(ValueError, match="(?i)sumber"):
        _invoice_line(setup, invoice, quantity="3", allocation=None)
    other_tenant, other_owner = other_tenant
    foreign_allocation = ChainFactory(other_tenant, other_owner).chain(
        process_date=today, variety_name=f"Luar {uuid4().hex[:6]}"
    )
    with pytest.raises(ValueError, match="tenant yang sama"):
        _invoice_line(
            setup,
            invoice,
            quantity="3",
            allocation=foreign_allocation,
        )
    with pytest.raises(ValueError, match="varietas"):
        wrong_variety = ChainFactory(tenant, owner).chain(
            process_date=process_date,
            variety_name=f"Varietas Lain {uuid4().hex[:6]}",
        )
        _invoice_line(
            setup,
            invoice,
            quantity="3",
            allocation=wrong_variety,
        )

    # Tanggal invoice tidak boleh mendahului tanggal proses lot.
    early_invoice = _invoice(setup, invoice_date=process_date - timedelta(days=1))
    with pytest.raises(ValueError, match="proses"):
        _invoice_line(
            setup,
            early_invoice,
            quantity="1",
            unit_cost="0",
            allocation=setup.allocation,
        )

    line.cost_status = SalesInvoiceLine.CostStatus.FINAL
    line.cost_finalized_at = timezone.now()
    line.save(update_fields=["cost_status", "cost_finalized_at"])
    line.refresh_from_db()
    assert line.cost_status == SalesInvoiceLine.CostStatus.FINAL
    assert line.cost_finalized_at is not None

    line.product_name = "Diubah"
    with pytest.raises(ValueError):
        line.save(update_fields=["cost_status", "cost_finalized_at"])
    line.refresh_from_db()
    line.cost_finalized_at = timezone.now()
    with pytest.raises(ValueError):
        line.save(update_fields=["cost_finalized_at"])
    with pytest.raises(ValueError):
        line.delete()


def test_sales_invoice_line_material_source_and_order_line_checks(tenant, owner, today):
    material = _material(tenant)
    product = _material_product(tenant, material)
    customer = Customer.objects.create(tenant=tenant, name="Pembeli Bahan")
    order = _order(tenant, owner, customer, order_date=today)
    line = _order_line(order, product, quantity="2", unit_price="5000")
    invoice = SalesInvoice.objects.create(
        tenant=tenant, order=order, customer=customer, invoice_date=today, total=Decimal("10000.00")
    )
    dummy = SimpleNamespace(tenant=tenant, owner=owner)

    with pytest.raises(ValueError, match="(?i)sumber"):
        _invoice_line(
            setup=dummy,
            invoice=invoice,
            order_line=line,
            product=product,
            quantity="2",
            allocation=ChainFactory(tenant, owner).chain(process_date=today),
            unit_cost="0",
        )

    invoice_line = _invoice_line(
        setup=dummy,
        invoice=invoice,
        order_line=line,
        product=product,
        quantity="2",
        material=material,
        unit_cost="0",
    )
    assert invoice_line.material_id == material.pk
    assert invoice_line.allocation_id is None

    # Order line harus milik invoice yang sama.
    other_order = _order(tenant, owner, customer, order_date=today)
    other_material = _material(tenant)
    other_product = _material_product(tenant, other_material)
    other_line = _order_line(other_order, other_product, quantity="1", unit_price="5000")
    other_invoice = SalesInvoice.objects.create(
        tenant=tenant,
        order=other_order,
        customer=customer,
        invoice_date=today,
        total=Decimal("5000.00"),
    )
    assert other_invoice.pk
    with pytest.raises(ValueError, match="tagihan yang sama"):
        _invoice_line(
            setup=dummy,
            invoice=invoice,
            order_line=other_line,
            product=other_product,
            quantity="1",
            material=other_material,
            unit_cost="0",
            line_total=_money(Decimal("5000")),
        )


def test_sales_late_cost_validation_unique_and_append_only(
    tenant, owner, other_tenant, today
):
    setup = _baglog_setup(tenant, owner, today=today)
    invoice = _invoice(setup, invoice_date=today)
    line = _invoice_line(setup, invoice, quantity="3", allocation=setup.allocation)
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=date(2025, 1, 1)
    )
    late = SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line,
        overhead_period=period,
        amount=Decimal("100.0001"),
        unit_cost_before=Decimal("1000"),
        unit_cost_after=Decimal("1010"),
        created_by=owner,
    )
    late.amount = Decimal("200.0000")
    with pytest.raises(ValueError):
        late.save()
    with pytest.raises(ValueError):
        late.delete()

    with pytest.raises(IntegrityError), transaction.atomic():
        SalesLateCost.objects.create(
            tenant=tenant,
            invoice_line=line,
            overhead_period=period,
            amount=Decimal("50.0000"),
            unit_cost_before=Decimal("1000"),
            unit_cost_after=Decimal("1005"),
        )

    other_period = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=date(2025, 2, 1)
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesLateCost.objects.create(
            tenant=tenant,
            invoice_line=line,
            overhead_period=other_period,
            amount=Decimal("0"),
            unit_cost_before=Decimal("1000"),
            unit_cost_after=Decimal("1000"),
        )

    other_tenant, _other_owner = other_tenant
    foreign_period = ProductionOverheadPeriod.objects.create(
        tenant=other_tenant, period=date(2025, 1, 1)
    )
    with pytest.raises(ValueError, match="tenant yang sama"):
        SalesLateCost.objects.create(
            tenant=tenant,
            invoice_line=line,
            overhead_period=foreign_period,
            amount=Decimal("1"),
            unit_cost_before=Decimal("1000"),
            unit_cost_after=Decimal("1000"),
        )

    # Baris non-baglog/material tidak boleh memakai late cost overhead.
    material = _material(tenant)
    material_product = _material_product(tenant, material)
    customer = Customer.objects.create(tenant=tenant, name="Bahan")
    order = _order(tenant, owner, customer, order_date=today)
    order_line = _order_line(order, material_product, quantity="1", unit_price="5000")
    material_invoice = SalesInvoice.objects.create(
        tenant=tenant, order=order, customer=customer, invoice_date=today
    )
    material_line = _invoice_line(
        setup=SimpleNamespace(tenant=tenant, owner=owner),
        invoice=material_invoice,
        order_line=order_line,
        product=material_product,
        quantity="1",
        material=material,
        unit_cost="0",
        line_total=Decimal("5000.00"),
    )
    with pytest.raises(ValueError, match="baglog"):
        SalesLateCost.objects.create(
            tenant=tenant,
            invoice_line=material_line,
            overhead_period=other_period,
            amount=Decimal("10"),
            unit_cost_before=Decimal("0"),
            unit_cost_after=Decimal("10"),
        )


def test_sales_payment_validation_append_only_and_constraint(tenant, owner, today):
    invoice_date = today - timedelta(days=3)
    setup = _baglog_setup(
        tenant,
        owner,
        today=today,
        order_date=invoice_date - timedelta(days=2),
    )
    invoice = _invoice(setup, invoice_date=invoice_date, total="1000.00")

    with pytest.raises(ValueError, match="mendahului"):
        SalesPayment.objects.create(
            invoice=invoice,
            payment_date=invoice_date - timedelta(days=1),
            amount=Decimal("100.00"),
        )
    with pytest.raises(ValueError, match="melebihi"):
        SalesPayment.objects.create(
            invoice=invoice,
            payment_date=today + timedelta(days=1),
            amount=Decimal("100.00"),
        )
    with pytest.raises(ValueError, match="sisa tagihan"):
        SalesPayment.objects.create(
            invoice=invoice,
            payment_date=invoice_date,
            amount=Decimal("1000.01"),
        )

    payment = SalesPayment.objects.create(
        invoice=invoice,
        payment_date=invoice_date,
        amount=Decimal("600.00"),
        reference="TRX-1",
        created_by=owner,
    )
    assert payment.amount == Decimal("600.00")
    payment.amount = Decimal("500.00")
    with pytest.raises(ValueError):
        payment.save()
    with pytest.raises(ValueError):
        payment.delete()

    with pytest.raises(ValueError, match="sisa tagihan"):
        SalesPayment.objects.create(
            invoice=invoice,
            payment_date=invoice_date,
            amount=Decimal("401.00"),
        )
    second = SalesPayment.objects.create(
        invoice=invoice,
        payment_date=today,
        amount=Decimal("400.00"),
    )
    assert second.pk is not None

    with pytest.raises(ValueError, match="lebih dari 0"):
        SalesPayment.objects.create(
            invoice=invoice,
            payment_date=today,
            amount=Decimal("0"),
        )
    with pytest.raises(ValueError, match="lebih dari 0"):
        SalesPayment.objects.create(
            invoice=invoice,
            payment_date=today,
            amount=Decimal("-10.00"),
        )

    # CheckConstraint tetap menjadi lapisan pertahanan di database.
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesPayment.objects.filter(pk=second.pk).update(amount=Decimal("0"))
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesPayment.objects.filter(pk=second.pk).update(amount=Decimal("-10"))


def test_sales_invoice_line_check_constraints(tenant, owner, today):
    setup = _baglog_setup(tenant, owner, today=today)
    invoice = _invoice(setup, invoice_date=today)
    line = _invoice_line(setup, invoice, quantity="3", allocation=setup.allocation)
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesInvoiceLine.objects.filter(pk=line.pk).update(quantity=Decimal("0"))
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesInvoiceLine.objects.filter(pk=line.pk).update(unit_price=Decimal("0"))
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesInvoiceLine.objects.filter(pk=line.pk).update(cost_total=Decimal("-1"))


def test_sales_price_check_constraint(tenant, today, customer):
    variety = _variety(tenant)
    product = _baglog_product(tenant, variety)
    price = SalesPrice.objects.create(
        tenant=tenant,
        product=product,
        customer=customer,
        price_per_unit=Decimal("10000"),
        effective_from=today,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SalesPrice.objects.filter(pk=price.pk).update(price_per_unit=Decimal("0"))
