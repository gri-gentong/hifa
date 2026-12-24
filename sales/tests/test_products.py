from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import BibitProduct, ProductionOverheadPeriod, Variety
from reporting.tests.helpers import ChainFactory
from sales.models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesProduct,
    SalesReservation,
    SalesReservationMovement,
)
from sales.products import (
    PRODUCT_ADAPTERS,
    SUPPORTED_PRODUCT_TYPES,
    BaglogAdapter,
    BaseProductAdapter,
    BibitAdapter,
    MaterialAdapter,
    MushroomAdapter,
    StockRow,
    get_adapter,
    require_supported_adapter,
)

pytestmark = pytest.mark.django_db

MONEY_QUANTUM = Decimal("0.01")
COST_QUANTUM = Decimal("0.0001")


def _money(value):
    return Decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _cost(value):
    return Decimal(value).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def _variety(tenant, *, name=None, is_active=True):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=is_active,
    )


def _baglog_product(tenant, variety):
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BAGLOG,
        name=variety.name,
        unit_label="baglog",
        variety=variety,
    )


def _bibit_product(tenant):
    variety = _variety(tenant)
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        name=f"Bibit {uuid4().hex[:6]}",
        unit_label="botol",
        bibit_product=bibit,
    )


def _material_product(tenant):
    unit = ensure_default_units(tenant)["kg"]
    material = Material.objects.create(
        tenant=tenant, name=f"Material {uuid4().hex[:8]}", unit=unit
    )
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MATERIAL,
        name=material.name,
        unit_label="kg",
        material=material,
    )


def _mushroom_product(tenant):
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MUSHROOM,
        name=f"Jamur {uuid4().hex[:6]}",
        unit_label="kg",
    )


def _customer(tenant, name=None):
    return Customer.objects.create(
        tenant=tenant, name=name or f"Pelanggan {uuid4().hex[:8]}"
    )


def _order(tenant, owner, customer, *, order_date=None):
    return SalesOrder.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=order_date or timezone.localdate() - timedelta(days=20),
        created_by=owner,
    )


def _order_line(order, product, *, quantity="100", unit_price="10000"):
    return SalesOrderLine.objects.create(
        order=order,
        product=product,
        product_type=product.product_type,
        product_name=product.name,
        unit_label=product.unit_label,
        quantity=Decimal(quantity),
        unit_price=Decimal(unit_price),
    )


def _sold_line(tenant, owner, order_line, allocation, *, quantity="20"):
    product = order_line.product
    invoice = SalesInvoice.objects.create(
        tenant=tenant,
        order=order_line.order,
        customer=order_line.order.customer,
        invoice_date=timezone.localdate(),
        total=Decimal("0"),
        created_by=owner,
    )
    quantity_decimal = Decimal(quantity)
    unit_price = order_line.unit_price
    unit_cost = Decimal("1000")
    return SalesInvoiceLine.objects.create(
        invoice=invoice,
        order_line=order_line,
        product=product,
        product_type=order_line.product_type,
        product_name=order_line.product_name,
        unit_label=order_line.unit_label,
        allocation=allocation,
        quantity=quantity_decimal,
        unit_price=unit_price,
        line_total=_money(unit_price * quantity_decimal),
        unit_cost=unit_cost,
        cost_total=_cost(unit_cost * quantity_decimal),
    )


def _reserve(owner, product, allocation, order_line, *, quantity, note="Reservasi"):
    reservation = SalesReservation.objects.create(
        order_line=order_line,
        product=product,
        allocation=allocation,
        quantity=Decimal(quantity),
        created_by=owner,
    )
    SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal(quantity),
        note=note,
        created_by=owner,
    )
    return reservation


def _setup_baglog(
    tenant,
    owner,
    *,
    good_count=100,
    process_date=None,
    variety_name=None,
    line_quantity="100",
):
    process_date = process_date or timezone.localdate() - timedelta(days=10)
    allocation = ChainFactory(tenant, owner).chain(
        process_date=process_date,
        baglog_count=good_count,
        variety_name=variety_name or f"Tiram {uuid4().hex[:6]}",
        source_cost="100000",
    )
    product = _baglog_product(tenant, allocation.variety)
    customer = _customer(tenant)
    order = _order(tenant, owner, customer)
    line = _order_line(order, product, quantity=line_quantity)
    return SimpleNamespace(
        tenant=tenant,
        owner=owner,
        allocation=allocation,
        product=product,
        customer=customer,
        order=order,
        line=line,
    )


def test_supported_product_types_only_baglog():
    assert SUPPORTED_PRODUCT_TYPES == {SalesProduct.ProductType.BAGLOG}


def test_registry_baglog_and_unknown_product_types(tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(variety_name="Tiram Registry")
    baglog = _baglog_product(tenant, allocation.variety)

    assert isinstance(PRODUCT_ADAPTERS["baglog"], BaglogAdapter)
    assert isinstance(get_adapter(baglog), BaglogAdapter)
    assert isinstance(get_adapter("baglog"), BaglogAdapter)
    assert isinstance(
        get_adapter(SalesProduct.ProductType.BAGLOG), BaglogAdapter
    )
    assert isinstance(require_supported_adapter(baglog), BaglogAdapter)
    assert isinstance(get_adapter("bibit"), BibitAdapter)
    assert isinstance(get_adapter("material"), MaterialAdapter)
    assert isinstance(get_adapter("mushroom"), MushroomAdapter)

    with pytest.raises(ValueError, match="tidak dikenal"):
        get_adapter("tidak-ada")
    with pytest.raises(ValueError, match="tidak dikenal"):
        get_adapter(SimpleNamespace(product_type="lain"))
    with pytest.raises(ValueError, match="tidak dikenal"):
        require_supported_adapter("tidak-ada")


def test_contract_adapters_are_unsupported_and_reject_operations(tenant):
    products = {
        "bibit": _bibit_product(tenant),
        "material": _material_product(tenant),
        "mushroom": _mushroom_product(tenant),
    }
    expectations = {
        "bibit": (
            BibitAdapter,
            {
                "revenue_key": "SALES_REVENUE_BIBIT",
                "cogs_key": "COGS_BIBIT",
                "inventory_key": "RAW_MATERIAL_INVENTORY",
            },
        ),
        "material": (
            MaterialAdapter,
            {
                "revenue_key": "SALES_REVENUE_MATERIAL",
                "cogs_key": "COGS_MATERIAL",
                "inventory_key": "RAW_MATERIAL_INVENTORY",
            },
        ),
        "mushroom": (
            MushroomAdapter,
            {
                "revenue_key": "SALES_REVENUE_MUSHROOM",
                "cogs_key": "COGS_MUSHROOM",
                "inventory_key": "MUSHROOM_INVENTORY",
            },
        ),
    }

    for product_type, (adapter_class, accounts) in expectations.items():
        product = products[product_type]
        adapter = get_adapter(product)
        assert isinstance(adapter, adapter_class)
        assert isinstance(adapter, BaseProductAdapter)
        assert adapter.is_supported is False
        assert adapter.supports_late_cost is False
        assert adapter.journal_accounts() == accounts
        with pytest.raises(
            ValueError,
            match=f"Penjualan jenis {product_type} belum tersedia pada tahap ini.",
        ):
            require_supported_adapter(product)

        with pytest.raises(ValueError, match="belum tersedia pada tahap ini"):
            adapter.validate_quantity(product, Decimal("1"))
        with pytest.raises(ValueError, match="belum tersedia pada tahap ini"):
            adapter.is_source_active(product)
        with pytest.raises(ValueError, match="belum tersedia pada tahap ini"):
            adapter.stock_rows(tenant, product)
        with pytest.raises(ValueError, match="belum tersedia pada tahap ini"):
            adapter.make_reservation(
                product=product,
                order_line=None,
                quantity=Decimal("1"),
                stock_row=None,
                user=None,
            )
        with pytest.raises(ValueError, match="belum tersedia pada tahap ini"):
            adapter.cost_snapshot(stock_row=None, quantity=Decimal("1"))
        assert (
            adapter.after_fulfill(
                tenant=tenant, product=product, invoice_lines=[], user=None
            )
            is None
        )


def test_baglog_journal_accounts_and_late_cost_support():
    adapter = BaglogAdapter()
    assert adapter.is_supported is True
    assert adapter.supports_late_cost is True
    assert adapter.journal_accounts() == {
        "revenue_key": "SALES_REVENUE_BAGLOG",
        "cogs_key": "COGS_BAGLOG",
        "inventory_key": "FINISHED_BAGLOG",
    }


def test_baglog_validate_quantity(tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(variety_name="Tiram Qty")
    product = _baglog_product(tenant, allocation.variety)
    adapter = BaglogAdapter()

    assert adapter.validate_quantity(product, Decimal("10")) == Decimal("10.0000")
    assert adapter.validate_quantity(product, "7") == Decimal("7.0000")
    assert adapter.validate_quantity(product, 3) == Decimal("3.0000")

    with pytest.raises(ValueError, match="Jumlah baglog harus bilangan bulat."):
        adapter.validate_quantity(product, Decimal("10.5"))
    with pytest.raises(ValueError, match="lebih besar dari nol"):
        adapter.validate_quantity(product, Decimal("0"))
    with pytest.raises(ValueError, match="lebih besar dari nol"):
        adapter.validate_quantity(product, Decimal("-2"))


def test_baglog_is_source_active_checks_variety(tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(variety_name="Tiram Aktif")
    variety = allocation.variety
    product = _baglog_product(tenant, variety)
    adapter = BaglogAdapter()

    assert adapter.is_source_active(product) is True

    variety.is_active = False
    variety.save(update_fields=["is_active"])
    assert adapter.is_source_active(product) is False

    without_variety = SalesProduct(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BAGLOG,
        name="Tanpa Varietas",
        unit_label="baglog",
    )
    assert adapter.is_source_active(without_variety) is False


def test_stock_rows_fifo_availability_sold_and_reserved(tenant, owner):
    today = timezone.localdate()
    adapter = BaglogAdapter()
    factory = ChainFactory(tenant, owner)
    later = factory.chain(
        process_date=today - timedelta(days=5),
        baglog_count=50,
        variety_name="Tiram FIFO",
        lot_number="LOT-B",
        source_cost="50000",
    )
    earlier = factory.chain(
        process_date=today - timedelta(days=10),
        baglog_count=100,
        variety_name="Tiram FIFO",
        lot_number="LOT-A",
        source_cost="100000",
    )
    product = _baglog_product(tenant, earlier.variety)
    customer = _customer(tenant)
    order = _order(tenant, owner, customer)
    line = _order_line(order, product, quantity="100")

    _sold_line(tenant, owner, line, earlier, quantity="20")
    _reserve(owner, product, later, line, quantity="30")

    rows = adapter.stock_rows(tenant, product)

    assert [row.source.pk for row in rows] == [earlier.pk, later.pk]
    assert [row.lot_number for row in rows] == ["LOT-A", "LOT-B"]
    assert [row.available for row in rows] == [
        _cost(Decimal("80")),
        _cost(Decimal("20")),
    ]
    assert all(row.available > 0 for row in rows)
    assert rows[0].process_date == today - timedelta(days=10)
    assert rows[1].process_date == today - timedelta(days=5)

    # on_date filters to lots processed on or before the date.
    filtered = adapter.stock_rows(tenant, product, on_date=today - timedelta(days=7))
    assert [row.source.pk for row in filtered] == [earlier.pk]


def test_stock_rows_isolates_tenant_and_variety(tenant, owner, other_tenant):
    other_tenant, other_owner = other_tenant
    today = timezone.localdate()
    chain = ChainFactory(tenant, owner)
    main = chain.chain(
        process_date=today - timedelta(days=10),
        baglog_count=100,
        variety_name="Tiram Isolasi",
        lot_number="LOT-MAIN",
        source_cost="100000",
    )
    product = _baglog_product(tenant, main.variety)
    chain.chain(
        process_date=today - timedelta(days=9),
        baglog_count=25,
        variety_name=f"Varietas Lain {uuid4().hex[:6]}",
        lot_number="LOT-OTHER-VARIETY",
    )
    ChainFactory(other_tenant, other_owner).chain(
        process_date=today - timedelta(days=8),
        baglog_count=30,
        variety_name="Tiram Isolasi",
        lot_number="LOT-FOREIGN",
    )

    rows = BaglogAdapter().stock_rows(tenant, product)

    assert [row.source.pk for row in rows] == [main.pk]
    assert rows[0].available == _cost(Decimal("100"))


def test_stock_rows_reservation_hides_quota_and_release_restores(tenant, owner):
    setup = _setup_baglog(tenant, owner, good_count=40)
    adapter = BaglogAdapter()
    rows = adapter.stock_rows(tenant, setup.product)
    assert len(rows) == 1
    assert rows[0].available == _cost(Decimal("40"))

    reservation = _reserve(
        owner,
        setup.product,
        setup.allocation,
        setup.line,
        quantity="40",
    )
    assert adapter.stock_rows(tenant, setup.product) == []

    SalesReservationMovement.objects.create(
        reservation=reservation,
        quantity_delta=Decimal("-40"),
        note="Lepas reservasi",
        created_by=owner,
    )
    restored = adapter.stock_rows(tenant, setup.product)
    assert [row.available for row in restored] == [_cost(Decimal("40"))]

    _reserve(
        owner,
        setup.product,
        setup.allocation,
        setup.line,
        quantity="15",
    )
    partial = adapter.stock_rows(tenant, setup.product)
    assert [row.available for row in partial] == [_cost(Decimal("25"))]


def test_baglog_make_reservation_creates_reservation_and_positive_movement(
    tenant, owner
):
    setup = _setup_baglog(tenant, owner, good_count=100, line_quantity="30")
    adapter = BaglogAdapter()
    row = adapter.stock_rows(tenant, setup.product)[0]

    reservation = adapter.make_reservation(
        setup.product,
        setup.line,
        Decimal("10"),
        row,
        owner,
    )

    assert reservation.order_line_id == setup.line.pk
    assert reservation.product_id == setup.product.pk
    assert reservation.allocation_id == setup.allocation.pk
    assert reservation.quantity == Decimal("10.0000")
    assert reservation.created_by_id == owner.pk
    movement = reservation.movements.get()
    assert movement.quantity_delta == Decimal("10.0000")
    assert setup.order.order_number in movement.note
    assert movement.created_by_id == owner.pk
    assert adapter.stock_rows(tenant, setup.product)[0].available == _cost(
        Decimal("90")
    )

    # Keyword call with explicit tenant is also supported.
    second_customer = _customer(tenant)
    second_order = _order(tenant, owner, second_customer)
    second_line = _order_line(second_order, setup.product, quantity="5")
    second_row = adapter.stock_rows(tenant, setup.product)[0]
    second = adapter.make_reservation(
        tenant=tenant,
        product=setup.product,
        order_line=second_line,
        quantity=Decimal("5"),
        stock_row=second_row,
        user=owner,
    )
    assert second.quantity == Decimal("5.0000")

    # Over-reservation is rejected atomically (no orphan reservation/movement).
    before_reservations = SalesReservation.objects.count()
    before_movements = SalesReservationMovement.objects.count()
    with pytest.raises(ValueError, match="melebihi"):
        adapter.make_reservation(
            tenant=tenant,
            product=setup.product,
            order_line=setup.line,
            quantity=Decimal("25"),
            stock_row=second_row,
            user=owner,
        )
    assert SalesReservation.objects.count() == before_reservations
    assert SalesReservationMovement.objects.count() == before_movements

    with pytest.raises(ValueError, match="melebihi"):
        adapter.make_reservation(
            tenant=tenant,
            product=setup.product,
            order_line=setup.line,
            quantity=Decimal("200"),
            stock_row=second_row,
            user=owner,
        )
    with pytest.raises(ValueError, match="bilangan bulat"):
        adapter.make_reservation(
            tenant=tenant,
            product=setup.product,
            order_line=setup.line,
            quantity=Decimal("1.5"),
            stock_row=second_row,
            user=owner,
        )

    other_allocation = ChainFactory(tenant, owner).chain(
        process_date=timezone.localdate() - timedelta(days=3),
        variety_name=f"Varietas Lain {uuid4().hex[:6]}",
    )
    wrong_row = StockRow(source=other_allocation, available=Decimal("10"))
    with pytest.raises(ValueError, match="varietas"):
        adapter.make_reservation(
            tenant=tenant,
            product=setup.product,
            order_line=setup.line,
            quantity=Decimal("1"),
            stock_row=wrong_row,
            user=owner,
        )

    foreign_customer = _customer(tenant)
    foreign_order = _order(tenant, owner, foreign_customer)
    foreign_line = _order_line(foreign_order, setup.product, quantity="1")
    with pytest.raises(ValueError, match="tenant yang sama"):
        adapter.make_reservation(
            tenant=SimpleNamespace(pk=999999),
            product=setup.product,
            order_line=foreign_line,
            quantity=Decimal("1"),
            stock_row=second_row,
            user=owner,
        )
    assert SalesReservation.objects.count() == before_reservations


def test_baglog_cost_snapshot_provisional_and_final(tenant, owner):
    adapter = BaglogAdapter()

    provisional_allocation = ChainFactory(tenant, owner).chain(
        baglog_count=3,
        source_cost="100000",
        lot_number="LOT-PROV",
    )
    provisional_row = StockRow(
        source=provisional_allocation,
        available=Decimal("3"),
    )
    provisional = adapter.cost_snapshot(
        stock_row=provisional_row,
        quantity=Decimal("2"),
    )
    assert provisional["allocation"] is provisional_allocation
    assert provisional["material"] is None
    assert provisional["unit_cost"] == Decimal("33333.33333333")
    assert provisional["cost_total"] == Decimal("66666.6667")
    assert provisional["cost_status"] == "provisional"
    assert provisional["cost_finalized_at"] is None

    positional = adapter.cost_snapshot(provisional_row, Decimal("1"))
    assert positional["cost_total"] == Decimal("33333.3333")

    final_allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10),
        baglog_count=100,
        source_cost="100000",
        variety_name="Tiram Final",
        lot_number="LOT-FINAL",
    )
    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 12, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
        baglog_count=100,
        total_cost=Decimal("100000"),
        rate_per_baglog=Decimal("1000"),
        finalized_by=owner,
    )
    final_row = StockRow(source=final_allocation, available=Decimal("100"))
    final = adapter.cost_snapshot(stock_row=final_row, quantity=Decimal("5"))
    assert final["allocation"] is final_allocation
    assert final["material"] is None
    assert final["unit_cost"] == Decimal("1000.00000000")
    assert final["cost_total"] == Decimal("5000.0000")
    assert final["cost_status"] == "final"
    assert final["cost_finalized_at"] is not None
