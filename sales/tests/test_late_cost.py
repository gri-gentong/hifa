from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.periods import shift_month
from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import (
    BaglogLogging,
    InoculationAllocation,
    InoculationRun,
    InoculationRunSource,
    MixingBatch,
    ProductionOverheadAllocation,
    ProductionOverheadItem,
    ProductionOverheadPeriod,
    SterilizationInput,
    SterilizationRun,
    Variety,
)
from production.overhead import close_overhead_month, save_overhead_item
from reporting.hpp import hpp_lots
from reporting.tests.helpers import ChainFactory
from sales.costs import post_late_costs_for_overhead
from sales.models import (
    SalesInvoice,
    SalesInvoiceLine,
    SalesLateCost,
    SalesOrder,
    SalesOrderLine,
    SalesProduct,
)
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    fulfill_sales_order,
    resolve_baglog_product,
    save_customer,
    save_sale_price,
)

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")


def _set_finance(features, active):
    features["finance"].is_active = active
    features["finance"].save(update_fields=["is_active"])


def _variety(tenant, name=None):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=True,
    )


def _customer(tenant, owner, name=None):
    return save_customer(
        tenant=tenant,
        user=owner,
        name=name or f"Pelanggan {uuid4().hex[:6]}",
    )


def _product_with_price(tenant, owner, variety, *, amount="10000"):
    product = resolve_baglog_product(tenant, variety, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit=Decimal(amount),
        effective_from=date(2020, 1, 1),
    )
    return product


def _chain(
    tenant,
    owner,
    variety,
    *,
    process_date,
    baglog_count=100,
    source_cost="100000",
    lot_number=None,
):
    return ChainFactory(tenant, owner).chain(
        process_date=process_date,
        baglog_count=baglog_count,
        source_cost=source_cost,
        variety_name=variety.name,
        lot_number=lot_number or f"LOT-{uuid4().hex[:8]}",
    )


def _sell(
    tenant,
    owner,
    *,
    product,
    customer,
    quantity,
    invoice_date=None,
):
    invoice_date = invoice_date or timezone.localdate()
    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=invoice_date - timedelta(days=1),
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    return fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={order.lines.get().pk: Decimal(quantity)},
        invoice_date=invoice_date,
    )


def _final_period(tenant, owner, *, month, rate="1000", baglog_count=100):
    return ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=month,
        status=ProductionOverheadPeriod.Status.FINAL,
        baglog_count=baglog_count,
        total_cost=Decimal(rate) * baglog_count,
        rate_per_baglog=Decimal(rate),
        finalized_by=owner,
        finalized_at=timezone.now(),
    )


def _overhead_item(tenant, owner, *, month, amount):
    return save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=month,
        category=ProductionOverheadItem.Category.RENT,
        description=f"Overhead {month:%m/%Y}",
        amount=Decimal(amount),
    )


def _simple_invoice(
    tenant,
    owner,
    *,
    source_month,
    quantity="10",
    source_cost="100000",
    customer_name=None,
):
    today = timezone.localdate()
    variety = _variety(tenant)
    allocation = _chain(
        tenant,
        owner,
        variety,
        process_date=source_month.replace(day=5),
        baglog_count=100,
        source_cost=source_cost,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name=customer_name)
    invoice = _sell(
        tenant,
        owner,
        product=product,
        customer=customer,
        quantity=quantity,
        invoice_date=today,
    )
    return invoice, invoice.lines.get(), allocation, product, customer


def test_close_overhead_posts_positive_late_cost_and_finalizes_line(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    _final_period(tenant, owner, month=shift_month(source_month, -1), rate="1000")
    invoice, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    assert line.unit_cost == Decimal("2000.00000000")
    assert line.cost_total == Decimal("20000.0000")
    assert line.cost_status == "provisional"

    _overhead_item(tenant, owner, month=source_month, amount="150000")
    period = close_overhead_month(
        tenant=tenant, user=owner, month_start=source_month
    )
    assert period.status == ProductionOverheadPeriod.Status.FINAL

    late = SalesLateCost.objects.get(invoice_line=line)
    assert late.tenant_id == tenant.pk
    assert late.overhead_period_id == period.pk
    assert late.amount == Decimal("5000.0000")
    assert late.unit_cost_before == Decimal("2000.00000000")
    assert late.unit_cost_after == Decimal("2500.00000000")
    assert late.created_by_id == owner.pk
    assert f"{source_month:%m/%Y}" in late.note

    line.refresh_from_db()
    assert line.cost_status == "final"
    assert line.cost_finalized_at is not None


def test_close_overhead_posts_negative_late_cost(tenant, owner, features):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    _final_period(tenant, owner, month=shift_month(source_month, -1), rate="2000")
    invoice, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    assert line.unit_cost == Decimal("3000.00000000")
    assert line.cost_total == Decimal("30000.0000")

    _overhead_item(tenant, owner, month=source_month, amount="50000")
    close_overhead_month(tenant=tenant, user=owner, month_start=source_month)

    late = SalesLateCost.objects.get(invoice_line=line)
    assert late.amount == Decimal("-15000.0000")
    assert late.unit_cost_before == Decimal("3000.00000000")
    assert late.unit_cost_after == Decimal("1500.00000000")
    line.refresh_from_db()
    assert line.cost_status == "final"
    assert line.cost_finalized_at is not None


def test_zero_delta_creates_no_late_cost_and_still_marks_final(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    _final_period(tenant, owner, month=shift_month(source_month, -1), rate="1000")
    invoice, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    assert line.unit_cost == Decimal("2000.00000000")

    _overhead_item(tenant, owner, month=source_month, amount="100000")
    period = close_overhead_month(
        tenant=tenant, user=owner, month_start=source_month
    )

    assert not SalesLateCost.objects.filter(invoice_line=line).exists()
    line.refresh_from_db()
    assert line.cost_status == "final"
    assert line.cost_finalized_at is not None
    assert post_late_costs_for_overhead(period=period, user=owner) == 0
    assert not SalesLateCost.objects.filter(invoice_line=line).exists()


def test_late_cost_unique_per_line_and_period_and_idempotent(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    _final_period(tenant, owner, month=shift_month(source_month, -1), rate="1000")
    invoice, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    _overhead_item(tenant, owner, month=source_month, amount="150000")
    period = close_overhead_month(
        tenant=tenant, user=owner, month_start=source_month
    )

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            SalesLateCost.objects.create(
                tenant=tenant,
                invoice_line=line,
                overhead_period=period,
                amount=Decimal("1.0000"),
                unit_cost_before=Decimal("2000.00000000"),
                unit_cost_after=Decimal("2500.00000000"),
                created_by=owner,
            )
    assert post_late_costs_for_overhead(period=period, user=owner) == 0
    assert SalesLateCost.objects.filter(invoice_line=line).count() == 1


def test_post_late_costs_existing_period_row_still_finalizes_line(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    invoice, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    assert line.cost_status == "provisional"

    period = _final_period(tenant, owner, month=source_month, rate="0")
    SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line,
        overhead_period=period,
        amount=Decimal("500.0000"),
        unit_cost_before=line.unit_cost,
        unit_cost_after=line.unit_cost,
        created_by=owner,
    )

    assert post_late_costs_for_overhead(period=period, user=owner) == 0
    assert SalesLateCost.objects.filter(invoice_line=line).count() == 1
    line.refresh_from_db()
    assert line.cost_status == "final"
    assert line.cost_finalized_at is not None


def test_post_late_costs_ignores_non_final_period(tenant, owner, features):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    _final_period(tenant, owner, month=shift_month(source_month, -1), rate="1000")
    invoice, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    item = _overhead_item(tenant, owner, month=source_month, amount="150000")
    assert item.period.status == ProductionOverheadPeriod.Status.DRAFT

    assert post_late_costs_for_overhead(period=item.period, user=owner) == 0
    assert not SalesLateCost.objects.filter(invoice_line=line).exists()
    line.refresh_from_db()
    assert line.cost_status == "provisional"
    assert line.cost_finalized_at is None


def test_source_month_without_period_stays_provisional_and_no_late_cost(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -3)
    later_month = shift_month(current, -2)
    # Logging in the later month is used only to trigger one overhead close.
    _chain(
        tenant,
        owner,
        _variety(tenant),
        process_date=later_month.replace(day=5),
        baglog_count=100,
    )
    variety = _variety(tenant)
    _chain(
        tenant,
        owner,
        variety,
        process_date=source_month.replace(day=5),
        baglog_count=100,
        source_cost="100000",
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner)
    invoice = _sell(
        tenant,
        owner,
        product=product,
        customer=customer,
        quantity="10",
        invoice_date=timezone.localdate(),
    )
    line = invoice.lines.get()
    assert line.cost_total == Decimal("10000.0000")
    assert line.cost_status == "provisional"

    _overhead_item(tenant, owner, month=later_month, amount="100000")
    close_overhead_month(tenant=tenant, user=owner, month_start=later_month)

    assert not ProductionOverheadPeriod.objects.filter(
        tenant=tenant, period=source_month
    ).exists()
    assert not SalesLateCost.objects.filter(invoice_line=line).exists()
    line.refresh_from_db()
    assert line.cost_status == "provisional"
    assert line.cost_finalized_at is None


def _two_month_lot(
    tenant,
    owner,
    variety,
    *,
    month_a,
    month_b,
    baglog_count=100,
    source_cost="100000",
    lot_number=None,
):
    factory = ChainFactory(tenant, owner)
    material = factory.material(f"Bibit Uji {uuid4().hex[:8]}")
    half = baglog_count // 2
    loggings = []
    for month in (month_a, month_b):
        suffix = uuid4().hex[:8]
        process_date = month.replace(day=5)
        batch = MixingBatch.objects.create(
            tenant=tenant,
            batch_number=f"MX-{suffix}",
            process_date=process_date,
            estimated_baglog_count=half,
            created_by=owner,
        )
        logging = BaglogLogging.objects.create(
            tenant=tenant,
            log_number=f"LG-{suffix}",
            process_date=process_date,
            mixing_batch=batch,
            baglog_count=half,
            created_by=owner,
        )
        loggings.append(logging)

    sterilization = SterilizationRun.objects.create(
        tenant=tenant,
        run_number=f"ST-{uuid4().hex[:8]}",
        process_date=month_b.replace(day=5),
        loaded_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        created_by=owner,
    )
    total_cost = Decimal(source_cost)
    for logging in loggings:
        SterilizationInput.objects.create(
            run=sterilization,
            logging=logging,
            loaded_count=half,
            reject_count=0,
            good_count=half,
            source_cost_per_baglog=total_cost / Decimal(baglog_count),
            input_cost=total_cost / Decimal(2),
        )
    run = InoculationRun.objects.create(
        tenant=tenant,
        run_number=f"IN-{uuid4().hex[:8]}",
        process_date=month_b.replace(day=5),
        baglog_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        source_cost=total_cost,
        seed_cost=Decimal("0"),
        material_cost=Decimal("0"),
        total_cost=total_cost,
        reject_memo=Decimal("0"),
        created_by=owner,
    )
    InoculationRunSource.objects.create(
        run=run,
        sterilization_run=sterilization,
        baglog_count=baglog_count,
        cost_per_baglog=total_cost / Decimal(baglog_count),
        source_cost=total_cost,
    )
    return InoculationAllocation.objects.create(
        run=run,
        variety=variety,
        lot_number=lot_number or f"BGL-{uuid4().hex[:8]}",
        baglog_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        seed_material=material,
        seed_quantity=Decimal("1"),
        seed_unit_cost=Decimal("0"),
        seed_cost=Decimal("0"),
        source_cost=total_cost,
        material_cost=Decimal("0"),
        total_cost=total_cost,
        cost_per_baglog=total_cost / Decimal(baglog_count),
        reject_memo=Decimal("0"),
    )


def test_two_month_lot_close_reconciles_progressively_with_hpp_report(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    month_a = shift_month(current, -4)
    month_b = shift_month(current, -3)
    variety = _variety(tenant)
    _two_month_lot(
        tenant,
        owner,
        variety,
        month_a=month_a,
        month_b=month_b,
        baglog_count=100,
        source_cost="100000",
        lot_number="LOT-TWO-MONTHS",
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner)
    invoice = _sell(
        tenant,
        owner,
        product=product,
        customer=customer,
        quantity="100",
        invoice_date=timezone.localdate(),
    )
    line = invoice.lines.get()
    assert line.cost_total == Decimal("100000.0000")
    assert line.cost_status == "provisional"

    _overhead_item(tenant, owner, month=month_a, amount="100000")
    _overhead_item(tenant, owner, month=month_b, amount="200000")

    period_a = close_overhead_month(
        tenant=tenant, user=owner, month_start=month_a
    )
    line.refresh_from_db()
    assert line.cost_status == "provisional"
    assert line.cost_finalized_at is None
    late_a = SalesLateCost.objects.get(
        invoice_line=line, overhead_period=period_a
    )
    # Overhead A allocation 100000 + provisional B rate 2000/baglog * 50.
    assert late_a.amount == Decimal("200000.0000")
    report_after_a = hpp_lots(tenant, month_b)
    report_lot_a = next(row for row in report_after_a if row.lot_number == "LOT-TWO-MONTHS")
    total_a = line.cost_total + sum(
        (cost.amount for cost in line.late_costs.all()), ZERO
    )
    assert total_a == report_lot_a.total_cost == Decimal("300000.0000")

    # Repeat posting for the same final period while line is still provisional.
    assert post_late_costs_for_overhead(period=period_a, user=owner) == 0
    assert SalesLateCost.objects.filter(invoice_line=line).count() == 1

    period_b = close_overhead_month(
        tenant=tenant, user=owner, month_start=month_b
    )
    line.refresh_from_db()
    assert line.cost_status == "final"
    assert line.cost_finalized_at is not None
    late_b = SalesLateCost.objects.get(
        invoice_line=line, overhead_period=period_b
    )
    assert late_b.amount == Decimal("100000.0000")
    report_final = hpp_lots(tenant, month_b)
    final_lot = next(row for row in report_final if row.lot_number == "LOT-TWO-MONTHS")
    total_final = line.cost_total + sum(
        (cost.amount for cost in line.late_costs.all()), ZERO
    )
    assert total_final == final_lot.total_cost == Decimal("400000.0000")


def test_late_cost_post_is_tenant_isolated(tenant, owner, features, other_tenant):
    _set_finance(features, False)
    other_tenant_obj, other_owner = other_tenant
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)

    _, line, _, _, _ = _simple_invoice(
        tenant, owner, source_month=source_month, quantity="10"
    )
    _, other_line, _, _, _ = _simple_invoice(
        other_tenant_obj, other_owner, source_month=source_month, quantity="10"
    )
    _overhead_item(tenant, owner, month=source_month, amount="100000")
    close_overhead_month(tenant=tenant, user=owner, month_start=source_month)

    assert SalesLateCost.objects.filter(tenant=tenant, invoice_line=line).exists()
    assert not SalesLateCost.objects.filter(
        tenant=other_tenant_obj, invoice_line=other_line
    ).exists()
    other_line.refresh_from_db()
    assert other_line.cost_status == "provisional"
    assert other_line.cost_finalized_at is None


def _material_invoice_line(tenant, owner, customer):
    today = timezone.localdate()
    unit = ensure_default_units(tenant)["kg"]
    material = Material.objects.create(
        tenant=tenant,
        name=f"Bahan {uuid4().hex[:6]}",
        unit=unit,
        minimum_stock=Decimal("0"),
    )
    product = SalesProduct.objects.create(
        tenant=tenant,
        product_type="material",
        name=material.name,
        unit_label="kg",
        material=material,
    )
    order = SalesOrder.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=today,
        created_by=owner,
    )
    order_line = SalesOrderLine.objects.create(
        order=order,
        product=product,
        product_type="material",
        product_name=product.name,
        unit_label="kg",
        quantity=Decimal("2"),
        unit_price=Decimal("5000"),
    )
    invoice = SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=today,
        total=Decimal("10000.00"),
        created_by=owner,
    )
    return SalesInvoiceLine.objects.create(
        invoice=invoice,
        order_line=order_line,
        product=product,
        product_type="material",
        product_name=product.name,
        unit_label="kg",
        material=material,
        quantity=Decimal("2"),
        unit_price=Decimal("5000"),
        line_total=Decimal("10000.00"),
        unit_cost=Decimal("1000.00000000"),
        cost_total=Decimal("2000.0000"),
        cost_status="provisional",
    )


def test_late_cost_ignores_non_baglog_material_lines(tenant, owner, features):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    customer = _customer(tenant, owner)
    material_line = _material_invoice_line(tenant, owner, customer)
    _chain(
        tenant,
        owner,
        _variety(tenant),
        process_date=source_month.replace(day=5),
        baglog_count=100,
    )
    _overhead_item(tenant, owner, month=source_month, amount="100000")
    close_overhead_month(tenant=tenant, user=owner, month_start=source_month)

    assert not SalesLateCost.objects.filter(invoice_line=material_line).exists()
    assert not SalesLateCost.objects.filter(tenant=tenant).exists()
    material_line.refresh_from_db()
    assert material_line.cost_status == "provisional"
    assert material_line.cost_finalized_at is None


def test_close_overhead_hook_rolls_back_period_when_late_cost_errors(
    tenant, owner, features, monkeypatch
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    source_month = shift_month(current, -2)
    _chain(
        tenant,
        owner,
        _variety(tenant),
        process_date=source_month.replace(day=5),
        baglog_count=100,
    )
    item = _overhead_item(tenant, owner, month=source_month, amount="100000")
    period = item.period
    monkeypatch.setattr(
        "sales.costs.post_late_costs_for_overhead",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("hook gagal")),
    )

    with pytest.raises(RuntimeError, match="hook gagal"):
        close_overhead_month(tenant=tenant, user=owner, month_start=source_month)

    period.refresh_from_db()
    assert period.status == ProductionOverheadPeriod.Status.DRAFT
    assert period.finalized_at is None
    assert not ProductionOverheadAllocation.objects.filter(tenant=tenant).exists()
    assert not period.allocations.exists()
