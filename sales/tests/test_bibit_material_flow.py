from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from finance.models import JournalEntry
from finance.services import initialize_tenant
from inventory.models import Material, MaterialBalance, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from pricing.models import PriceSnapshot
from production.models import BibitProduct, Variety
from reporting.sales import build_sales_report
from sales.models import (
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesReservation,
    SalesReservationMovement,
    material_available,
)
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    fulfill_sales_order,
    price_product_choices,
    reject_or_cancel_sales_order,
    resolve_bibit_product,
    resolve_material_product,
    sale_price_rows,
    save_customer,
    save_sale_price,
)
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")
SALE = MaterialMovement.Kind.SALE


def _variety(tenant, *, name=None):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
    )


def _finance_ready(tenant, owner):
    today = timezone.localdate()
    initialize_tenant(
        tenant,
        user=owner,
        start_date=date(today.year, 1, 1),
    )


def _opening(tenant, owner, material, *, quantity, unit_cost):
    return post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal(quantity),
        unit_cost=Decimal(unit_cost),
        user=owner,
    )


def _bibit_product(tenant, owner, *, name="Varietas Bibit"):
    variety = _variety(tenant, name=name)
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    product = resolve_bibit_product(tenant, bibit, user=owner)
    return bibit, product


def _material_product(tenant, owner, *, name="Bahan Baku", unit_code="kg"):
    material = Material.objects.create(
        tenant=tenant,
        name=name,
        unit=ensure_default_units(tenant)[unit_code],
    )
    product = resolve_material_product(tenant, material, user=owner)
    return material, product


def _price(tenant, owner, product, amount, *, on_date=None):
    return save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit=Decimal(amount),
        effective_from=on_date or (timezone.localdate() - timedelta(days=30)),
    )


def _customer(tenant, owner, name="Toko Alur"):
    return save_customer(tenant=tenant, user=owner, name=name)


def _order(tenant, owner, customer, lines, *, order_date=None):
    return create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=order_date or timezone.localdate(),
        note="",
        lines=lines,
    )


def _lines_by_code(entry):
    lines = {}
    for line in entry.lines.select_related("account"):
        lines.setdefault(line.account.code, []).append(line)
    return lines


def test_bibit_and_material_fulfillment_posts_single_sales_journal_and_movements(
    tenant, owner
):
    today = timezone.localdate()
    _finance_ready(tenant, owner)

    bibit, bibit_product = _bibit_product(tenant, owner)
    bibit_material = bibit.material
    material, material_product = _material_product(tenant, owner)
    _price(tenant, owner, bibit_product, "12000")
    _price(tenant, owner, material_product, "10000")
    _opening(tenant, owner, bibit_material, quantity="20", unit_cost="5000")
    _opening(tenant, owner, material, quantity="100", unit_cost="8000")
    customer = _customer(tenant, owner)
    order = _order(
        tenant,
        owner,
        customer,
        [
            {"product_id": bibit_product.pk, "quantity": Decimal("3")},
            {"product_id": material_product.pk, "quantity": Decimal("2.5")},
        ],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    assert SalesReservation.objects.filter(order_line__order=order).count() == 2

    order.refresh_from_db()
    lines = list(order.lines.order_by("id"))
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={
            lines[0].pk: Decimal("3"),
            lines[1].pk: Decimal("2.5"),
        },
        invoice_date=today,
    )

    invoice_lines = {
        line.product_type: line for line in invoice.lines.select_related("product")
    }
    assert set(invoice_lines) == {"bibit", "material"}
    bibit_line = invoice_lines["bibit"]
    material_line = invoice_lines["material"]
    assert bibit_line.cost_status == "final"
    assert material_line.cost_status == "final"
    assert bibit_line.unit_cost == Decimal("5000.00000000")
    assert bibit_line.unit_cost.as_tuple().exponent == -8
    assert material_line.unit_cost == Decimal("8000.00000000")
    assert material_line.unit_cost.as_tuple().exponent == -8
    assert bibit_line.cost_total == Decimal("15000.0000")
    assert material_line.cost_total == Decimal("20000.0000")

    sale_movements = list(
        MaterialMovement.objects.filter(tenant=tenant, kind=SALE).order_by("id")
    )
    assert len(sale_movements) == 2
    movements_by_material = {
        movement.material_id: movement for movement in sale_movements
    }
    assert movements_by_material[bibit_material.pk].quantity_delta == Decimal(
        "-3.0000"
    )
    assert movements_by_material[material.pk].quantity_delta == Decimal("-2.5000")
    assert all(movement.finance_journal_id is None for movement in sale_movements)
    assert not JournalEntry.objects.filter(
        tenant=tenant,
        source_type="material_movement",
        source_id__in=[str(movement.pk) for movement in sale_movements],
    ).exists()

    bibit_balance = MaterialBalance.objects.get(material=bibit_material)
    material_balance = MaterialBalance.objects.get(material=material)
    assert bibit_balance.on_hand == Decimal("17.0000")
    assert material_balance.on_hand == Decimal("97.5000")

    sale_snapshots = PriceSnapshot.objects.filter(
        tenant=tenant, event_type=PriceSnapshot.EventType.SALE
    )
    assert sale_snapshots.count() == 2
    assert set(sale_snapshots.values_list("source_type", flat=True)) == {
        "material_movement"
    }

    sales_entries = list(
        JournalEntry.objects.filter(tenant=tenant, source_type="sales_invoice")
    )
    assert len(sales_entries) == 1
    entry = sales_entries[0]
    lines_by_code = _lines_by_code(entry)
    assert lines_by_code["1200"][0].debit == Decimal("61000.00")
    assert lines_by_code["4300"][0].credit == Decimal("36000.00")
    assert lines_by_code["4400"][0].credit == Decimal("25000.00")
    assert lines_by_code["5300"][0].debit == Decimal("15000.00")
    assert lines_by_code["5400"][0].debit == Decimal("20000.00")
    assert sum(
        (line.credit for line in lines_by_code["1300"]), ZERO
    ) == Decimal("35000.00")
    assert entry.total_debit == entry.total_credit == Decimal("96000.00")

    report = build_sales_report(tenant, today.replace(day=1))
    by_type = {row["product_type"]: row for row in report.by_product_type}
    assert set(by_type) == {"bibit", "material"}
    assert by_type["bibit"]["label"] == "Bibit"
    assert by_type["bibit"]["revenue"] == Decimal("36000.00")
    assert by_type["bibit"]["snapshot_cost"] == Decimal("15000.0000")
    assert by_type["bibit"]["margin"] == Decimal("21000.00")
    assert by_type["material"]["label"] == "Bahan baku"
    assert by_type["material"]["revenue"] == Decimal("25000.00")
    assert by_type["material"]["snapshot_cost"] == Decimal("20000.0000")
    assert by_type["material"]["margin"] == Decimal("5000.00")


def test_same_material_backing_bibit_and_material_products_creates_two_sale_movements(
    tenant, owner
):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    shared = Material.objects.create(
        tenant=tenant,
        name="Botol Bersama",
        unit=ensure_default_units(tenant)["botol"],
        usage=Material.Usage.BIBIT,
        production_phase=Material.ProductionPhase.INOCULATION,
    )
    variety = _variety(tenant, name="Varietas Bersama")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    bibit.material = shared
    bibit.save(update_fields=["material"])

    bibit_product = resolve_bibit_product(tenant, bibit, user=owner)
    material_product = resolve_material_product(tenant, shared, user=owner)
    _price(tenant, owner, bibit_product, "15000")
    _price(tenant, owner, material_product, "12000")
    _opening(tenant, owner, shared, quantity="50", unit_cost="1000")
    customer = _customer(tenant, owner, "Toko Material Bersama")
    order = _order(
        tenant,
        owner,
        customer,
        [
            {"product_id": bibit_product.pk, "quantity": Decimal("2")},
            {"product_id": material_product.pk, "quantity": Decimal("5")},
        ],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    reservations = SalesReservation.objects.filter(order_line__order=order)
    assert reservations.count() == 2
    assert set(reservations.values_list("material_id", flat=True)) == {shared.pk}

    assert material_available(shared) == Decimal("43")

    order.refresh_from_db()
    lines = list(order.lines.order_by("id"))
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={lines[0].pk: Decimal("2"), lines[1].pk: Decimal("5")},
        invoice_date=today,
    )
    sale_movements = list(
        MaterialMovement.objects.filter(tenant=tenant, kind=SALE).order_by("id")
    )
    assert [movement.quantity_delta for movement in sale_movements] == [
        Decimal("-2.0000"),
        Decimal("-5.0000"),
    ]
    assert all(movement.material_id == shared.pk for movement in sale_movements)
    assert MaterialBalance.objects.get(material=shared).on_hand == Decimal("43.0000")
    assert material_available(shared) == Decimal("43")

    invoice_lines = {line.product_type: line for line in invoice.lines.all()}
    assert invoice_lines["bibit"].cost_total == Decimal("2000.0000")
    assert invoice_lines["material"].cost_total == Decimal("5000.0000")


def test_fulfillment_rolls_back_when_physical_stock_insufficient(tenant, owner):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    material, product = _material_product(tenant, owner, name="Bahan Rollback")
    _price(tenant, owner, product, "10000")
    _opening(tenant, owner, material, quantity="10", unit_cost="8000")
    customer = _customer(tenant, owner, "Toko Rollback")
    order = _order(
        tenant,
        owner,
        customer,
        [{"product_id": product.pk, "quantity": Decimal("5")}],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    reservation = line.reservations.get()
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=Decimal("8"),
        user=owner,
    )

    with pytest.raises(ValueError, match="Stok tidak cukup"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: Decimal("5")},
            invoice_date=today,
        )

    order.refresh_from_db()
    assert order.status == SalesOrder.Status.APPROVED
    assert SalesInvoice.objects.filter(tenant=tenant).count() == 0
    assert SalesInvoiceLine.objects.filter(invoice__tenant=tenant).count() == 0
    assert not JournalEntry.objects.filter(
        tenant=tenant, source_type="sales_invoice"
    ).exists()
    assert MaterialMovement.objects.filter(tenant=tenant, kind=SALE).count() == 0
    assert MaterialBalance.objects.get(material=material).on_hand == Decimal("2.0000")
    reservation_balance = sum(
        (
            movement.quantity_delta
            for movement in SalesReservationMovement.objects.filter(
                reservation=reservation
            )
        ),
        ZERO,
    )
    assert reservation_balance == Decimal("5")


def test_master_deactivation_and_feature_disable_preserve_history_and_transitions(
    client, tenant, owner, features, plan
):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    bibit, bibit_product = _bibit_product(tenant, owner, name="Bibit Riwayat Alur")
    material, material_product = _material_product(
        tenant, owner, name="Bahan Riwayat Alur"
    )
    _price(tenant, owner, bibit_product, "12000")
    _price(tenant, owner, material_product, "10000")
    _opening(tenant, owner, material, quantity="20", unit_cost="8000")
    customer = _customer(tenant, owner, "Toko Riwayat Alur")
    order = _order(
        tenant,
        owner,
        customer,
        [{"product_id": material_product.pk, "quantity": Decimal("2")}],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    material.is_active = False
    material.save(update_fields=["is_active"])

    rows = sale_price_rows(tenant)
    row_products = {row["product"].pk for row in rows}
    assert {bibit_product.pk, material_product.pk} <= row_products

    choice_values = [
        value
        for _label, options in price_product_choices(tenant)
        for value, _option_label in options
    ]
    assert f"bibit:{bibit.pk}" not in choice_values
    assert f"material:{material.pk}" not in choice_values

    client.force_login(owner)
    create_page = client.get(reverse("sales-price-create"))
    assert create_page.status_code == 200
    create_html = create_page.content.decode()
    assert f"bibit:{bibit.pk}" not in create_html
    assert f"material:{material.pk}" not in create_html

    price_count = len(rows)
    for value, amount in (
        (f"bibit:{bibit.pk}", "13000"),
        (f"material:{material.pk}", "11000"),
    ):
        response = client.post(
            reverse("sales-price-create"),
            {
                "product": value,
                "price_per_unit": amount,
                "effective_from": today.isoformat(),
            },
        )
        assert response.status_code == 200
        assert "tidak tersedia" in response.content.decode()
    assert len(sale_price_rows(tenant)) == price_count

    history_page = client.get(reverse("sales-price-list"))
    assert history_page.status_code == 200
    history_html = history_page.content.decode()
    assert bibit_product.name in history_html
    assert material_product.name in history_html

    order.refresh_from_db()
    line = order.lines.get()
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={line.pk: Decimal("2")},
        invoice_date=today,
    )
    assert invoice.lines.count() == 1
    sale_movement = MaterialMovement.objects.get(tenant=tenant, kind=SALE)
    assert sale_movement.material_id == material.pk
    assert sale_movement.quantity_delta == Decimal("-2.0000")


def test_material_invoice_hpp_matches_sale_movement_on_rounded_average(
    tenant, owner
):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    material, product = _material_product(
        tenant, owner, name="Bahan Pembulatan"
    )
    _price(tenant, owner, product, "10000")
    _opening(tenant, owner, material, quantity="1", unit_cost="1.00000000")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.PURCHASE,
        quantity=Decimal("1"),
        unit_cost=Decimal("1.00000001"),
        user=owner,
    )
    customer = _customer(tenant, owner, "Toko Pembulatan")
    order = _order(
        tenant,
        owner,
        customer,
        [{"product_id": product.pk, "quantity": Decimal("1")}],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={line.pk: Decimal("1")},
        invoice_date=today,
    )
    invoice_line = invoice.lines.get()
    movement = MaterialMovement.objects.get(tenant=tenant, kind=SALE)
    assert movement.unit_cost == Decimal("1.00000001")
    assert invoice_line.unit_cost == movement.unit_cost
    assert invoice_line.cost_total == (
        movement.unit_cost * invoice_line.quantity
    ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def test_shared_material_invoice_hpp_matches_each_sale_movement(tenant, owner):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    shared = Material.objects.create(
        tenant=tenant,
        name="Botol Berurutan",
        unit=ensure_default_units(tenant)["botol"],
        usage=Material.Usage.BIBIT,
        production_phase=Material.ProductionPhase.INOCULATION,
    )
    variety = _variety(tenant, name="Varietas Berurutan")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    bibit.material = shared
    bibit.save(update_fields=["material"])
    bibit_product = resolve_bibit_product(tenant, bibit, user=owner)
    material_product = resolve_material_product(tenant, shared, user=owner)
    _price(tenant, owner, bibit_product, "15000")
    _price(tenant, owner, material_product, "12000")
    _opening(tenant, owner, shared, quantity="2", unit_cost="1.00000000")
    post_material_movement(
        tenant=tenant,
        material_id=shared.pk,
        kind=MaterialMovement.Kind.PURCHASE,
        quantity=Decimal("1"),
        unit_cost=Decimal("1.00000001"),
        user=owner,
    )
    customer = _customer(tenant, owner, "Toko Berurutan")
    order = _order(
        tenant,
        owner,
        customer,
        [
            {"product_id": bibit_product.pk, "quantity": Decimal("1")},
            {"product_id": material_product.pk, "quantity": Decimal("1")},
        ],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    lines = list(order.lines.order_by("id"))
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={lines[0].pk: Decimal("1"), lines[1].pk: Decimal("1")},
        invoice_date=today,
    )
    invoice_lines = {line.product_type: line for line in invoice.lines.all()}
    movements = list(
        MaterialMovement.objects.filter(tenant=tenant, kind=SALE).order_by("id")
    )
    assert len(movements) == 2
    assert [movement.unit_cost for movement in movements] == [
        Decimal("1.00000000"),
        Decimal("1.00000001"),
    ]
    for index, product_type in enumerate(
        order.lines.order_by("id").values_list("product_type", flat=True)
    ):
        movement = movements[index]
        invoice_line = invoice_lines[product_type]
        assert invoice_line.unit_cost == movement.unit_cost
        assert invoice_line.cost_total == (
            movement.unit_cost * invoice_line.quantity
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def test_material_partial_fulfillment_posts_sale_movements_per_invoice(
    tenant, owner
):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    material, product = _material_product(
        tenant, owner, name="Bahan Sebagian"
    )
    _price(tenant, owner, product, "10000")
    _opening(tenant, owner, material, quantity="10", unit_cost="8000")
    customer = _customer(tenant, owner, "Toko Sebagian")
    order = _order(
        tenant,
        owner,
        customer,
        [{"product_id": product.pk, "quantity": Decimal("6")}],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    reservation = line.reservations.get()

    first_invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={line.pk: Decimal("2.5")},
        invoice_date=today,
    )
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.PARTIAL
    first_line = first_invoice.lines.get()
    assert first_line.cost_status == "final"
    assert first_line.unit_cost == Decimal("8000.00000000")
    assert first_line.cost_total == Decimal("20000.0000")
    assert MaterialBalance.objects.get(material=material).on_hand == Decimal("7.5000")
    assert material_available(material) == Decimal("4")
    assert sum(
        (
            movement.quantity_delta
            for movement in SalesReservationMovement.objects.filter(
                reservation=reservation
            )
        ),
        ZERO,
    ) == Decimal("3.5")

    second_invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={line.pk: Decimal("3.5")},
        invoice_date=today,
    )
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.FULFILLED
    second_line = second_invoice.lines.get()
    assert second_line.unit_cost == Decimal("8000.00000000")
    assert second_line.cost_total == Decimal("28000.0000")
    movements = list(
        MaterialMovement.objects.filter(tenant=tenant, kind=SALE).order_by("id")
    )
    assert [movement.quantity_delta for movement in movements] == [
        Decimal("-2.5000"),
        Decimal("-3.5000"),
    ]
    assert [movement.unit_cost for movement in movements] == [
        Decimal("8000.00000000"),
        Decimal("8000.00000000"),
    ]
    assert first_invoice.invoice_number in movements[0].note
    assert second_invoice.invoice_number in movements[1].note
    assert MaterialBalance.objects.get(material=material).on_hand == Decimal("4.0000")
    assert material_available(material) == Decimal("4")


def test_cancel_material_order_after_partial_fulfillment_releases_reservation(
    tenant, owner
):
    today = timezone.localdate()
    _finance_ready(tenant, owner)
    material, product = _material_product(
        tenant, owner, name="Bahan Batal Sebagian"
    )
    _price(tenant, owner, product, "10000")
    _opening(tenant, owner, material, quantity="10", unit_cost="8000")
    customer = _customer(tenant, owner, "Toko Batal Sebagian")
    order = _order(
        tenant,
        owner,
        customer,
        [{"product_id": product.pk, "quantity": Decimal("6")}],
        order_date=today,
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    reservation = line.reservations.get()
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={line.pk: Decimal("2.5")},
        invoice_date=today,
    )
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.PARTIAL
    assert material_available(material) == Decimal("4")

    cancelled = reject_or_cancel_sales_order(
        tenant=tenant, order_id=order.pk, user=owner, cancel=True
    )
    assert cancelled.status == SalesOrder.Status.CANCELLED
    assert sum(
        (
            movement.quantity_delta
            for movement in SalesReservationMovement.objects.filter(
                reservation=reservation
            )
        ),
        ZERO,
    ) == ZERO
    assert material_available(material) == Decimal("7.5")
    assert MaterialBalance.objects.get(material=material).on_hand == Decimal("7.5000")
    sale_movements = MaterialMovement.objects.filter(tenant=tenant, kind=SALE)
    assert sale_movements.count() == 1
    assert sale_movements.get().quantity_delta == Decimal("-2.5000")
    assert invoice.lines.count() == 1
