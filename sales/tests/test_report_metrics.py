from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from core.periods import shift_month
from production.models import ProductionOverheadPeriod, Variety
from reporting.tests.helpers import ChainFactory
from sales.costs import (
    period_late_costs,
    sales_month_breakdown,
    sales_month_metrics,
)
from sales.models import SalesLateCost
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    fulfill_sales_order,
    record_sales_payment,
    resolve_baglog_product,
    save_customer,
    save_sale_price,
)

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")
TOTAL_KEYS = ("revenue", "snapshot_cost", "late_cost", "cogs_total", "margin")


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


def _sell_baglog(
    tenant,
    owner,
    *,
    variety,
    product,
    customer,
    invoice_date,
    quantity="10",
    source_cost="100000",
    baglog_count=100,
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=invoice_date - timedelta(days=10),
        baglog_count=baglog_count,
        source_cost=source_cost,
        variety_name=variety.name,
        lot_number=f"LOT-{uuid4().hex[:8]}",
    )
    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=invoice_date - timedelta(days=1),
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={order.lines.get().pk: Decimal(quantity)},
        invoice_date=invoice_date,
    )
    return invoice, invoice.lines.get(), allocation


def _final_period(tenant, owner, month):
    return ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=month,
        status=ProductionOverheadPeriod.Status.FINAL,
        baglog_count=100,
        total_cost=ZERO,
        rate_per_baglog=ZERO,
        finalized_by=owner,
        finalized_at=timezone.now(),
    )


def _aware_datetime(day):
    return timezone.make_aware(datetime.combine(day, time(12, 0)))


def _totals(rows):
    return {
        key: sum((row[key] for row in rows), ZERO)
        for key in TOTAL_KEYS
    }


def test_sales_month_metrics_and_breakdown_attribution(tenant, owner, features):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    month = shift_month(current, -2)
    previous_month = shift_month(month, -1)
    empty_month = shift_month(month, -10)
    period_m = _final_period(tenant, owner, month)
    period_prev = _final_period(tenant, owner, previous_month)

    customer_a = _customer(tenant, owner, name="Pelanggan Alpha")
    variety_a = _variety(tenant, name="Tiram Alpha")
    product_a = _product_with_price(tenant, owner, variety_a, amount="10000")
    invoice_a, line_a, _ = _sell_baglog(
        tenant,
        owner,
        variety=variety_a,
        product=product_a,
        customer=customer_a,
        invoice_date=month.replace(day=10),
        quantity="10",
        source_cost="100000",
    )
    assert invoice_a.total == Decimal("100000.00")
    assert line_a.cost_total == Decimal("10000.0000")

    customer_b = _customer(tenant, owner, name="Pelanggan Beta")
    variety_b = _variety(tenant, name="Tiram Beta")
    product_b = _product_with_price(tenant, owner, variety_b, amount="8000")
    invoice_b, line_b, _ = _sell_baglog(
        tenant,
        owner,
        variety=variety_b,
        product=product_b,
        customer=customer_b,
        invoice_date=previous_month.replace(day=10),
        quantity="5",
        source_cost="50000",
    )
    assert invoice_b.total == Decimal("40000.00")
    assert line_b.cost_total == Decimal("2500.0000")

    record_sales_payment(
        tenant=tenant,
        invoice_id=invoice_a.pk,
        user=owner,
        payment_date=month.replace(day=20),
        amount="3000",
    )
    record_sales_payment(
        tenant=tenant,
        invoice_id=invoice_b.pk,
        user=owner,
        payment_date=month.replace(day=20),
        amount="1000",
    )

    late_m = SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line_b,
        overhead_period=period_m,
        amount=Decimal("1500.0000"),
        unit_cost_before=Decimal("500.00000000"),
        unit_cost_after=Decimal("800.00000000"),
        created_by=owner,
        created_at=_aware_datetime(previous_month.replace(day=25)),
    )
    SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line_a,
        overhead_period=period_prev,
        amount=Decimal("999.0000"),
        unit_cost_before=Decimal("1000.00000000"),
        unit_cost_after=Decimal("1099.90000000"),
        created_by=owner,
        created_at=_aware_datetime(month.replace(day=15)),
    )

    metrics = sales_month_metrics(tenant, month)
    assert metrics["revenue"] == Decimal("100000.00")
    assert metrics["snapshot_cost"] == Decimal("10000.0000")
    assert metrics["late_cost"] == Decimal("1500.0000")
    assert metrics["cogs_total"] == Decimal("11500.0000")
    assert metrics["margin"] == Decimal("88500.0000")
    assert metrics["invoice_count"] == 1
    assert metrics["payments_total"] == Decimal("4000.00")
    assert metrics["receivable_end"] == Decimal("136000.00")
    assert metrics["receivable_end"] >= ZERO

    breakdown = sales_month_breakdown(tenant, month)
    assert set(breakdown) == {"by_product_type", "by_product", "by_customer"}
    by_type = breakdown["by_product_type"]
    assert len(by_type) == 1
    assert by_type[0]["product_type"] == "baglog"
    assert by_type[0]["label"] == "Baglog"
    assert by_type[0]["qty"] == Decimal("10.0000")
    assert _totals(by_type) == {
        key: metrics[key] for key in TOTAL_KEYS
    }

    by_product = {row["product_name"]: row for row in breakdown["by_product"]}
    assert set(by_product) == {product_a.name, product_b.name}
    assert by_product[product_a.name]["revenue"] == Decimal("100000.00")
    assert by_product[product_a.name]["qty"] == Decimal("10.0000")
    assert by_product[product_a.name]["snapshot_cost"] == Decimal("10000.0000")
    assert by_product[product_a.name]["late_cost"] == ZERO
    assert by_product[product_b.name]["revenue"] == ZERO
    assert by_product[product_b.name]["qty"] == ZERO
    assert by_product[product_b.name]["snapshot_cost"] == ZERO
    assert by_product[product_b.name]["late_cost"] == Decimal("1500.0000")
    assert by_product[product_b.name]["cogs_total"] == Decimal("1500.0000")
    assert by_product[product_b.name]["margin"] == Decimal("-1500.0000")
    assert _totals(breakdown["by_product"]) == {
        key: metrics[key] for key in TOTAL_KEYS
    }

    by_customer = {row["customer_name"]: row for row in breakdown["by_customer"]}
    assert set(by_customer) == {"Pelanggan Alpha", "Pelanggan Beta"}
    assert by_customer["Pelanggan Alpha"]["invoice_count"] == 1
    assert by_customer["Pelanggan Alpha"]["qty"] == Decimal("10.0000")
    assert by_customer["Pelanggan Beta"]["invoice_count"] == 0
    assert by_customer["Pelanggan Beta"]["qty"] == ZERO
    assert by_customer["Pelanggan Beta"]["revenue"] == ZERO
    assert by_customer["Pelanggan Beta"]["late_cost"] == Decimal("1500.0000")
    assert _totals(breakdown["by_customer"]) == {
        key: metrics[key] for key in TOTAL_KEYS
    }

    late_rows = list(period_late_costs(tenant, month))
    assert [row.pk for row in late_rows] == [late_m.pk]
    assert late_rows[0].invoice_line.invoice.customer_name == "Pelanggan Beta"
    later_period_rows = list(period_late_costs(tenant, previous_month))
    assert len(later_period_rows) == 1
    assert later_period_rows[0].amount == Decimal("999.0000")

    empty_metrics = sales_month_metrics(tenant, empty_month)
    assert empty_metrics["revenue"] == ZERO
    assert empty_metrics["snapshot_cost"] == ZERO
    assert empty_metrics["late_cost"] == ZERO
    assert empty_metrics["cogs_total"] == ZERO
    assert empty_metrics["margin"] == ZERO
    assert empty_metrics["invoice_count"] == 0
    assert empty_metrics["payments_total"] == ZERO
    assert empty_metrics["receivable_end"] == ZERO


def test_breakdown_uses_snapshot_customer_name_after_rename(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    month = shift_month(current, -2)
    customer = _customer(tenant, owner, name="Nama Lama")
    variety = _variety(tenant, name="Tiram Rename")
    product = _product_with_price(tenant, owner, variety, amount="10000")
    invoice, line, _ = _sell_baglog(
        tenant,
        owner,
        variety=variety,
        product=product,
        customer=customer,
        invoice_date=month.replace(day=10),
        quantity="4",
        source_cost="100000",
    )
    save_customer(
        tenant=tenant,
        user=owner,
        name="Nama Baru",
        customer=customer,
    )
    customer.refresh_from_db()
    assert customer.name == "Nama Baru"

    metrics = sales_month_metrics(tenant, month)
    breakdown = sales_month_breakdown(tenant, month)
    by_customer = {row["customer_name"]: row for row in breakdown["by_customer"]}
    assert set(by_customer) == {"Nama Lama"}
    assert by_customer["Nama Lama"]["revenue"] == invoice.total
    assert by_customer["Nama Lama"]["qty"] == Decimal("4.0000")
    assert by_customer["Nama Lama"]["snapshot_cost"] == line.cost_total
    assert _totals(breakdown["by_customer"]) == {
        key: metrics[key] for key in TOTAL_KEYS
    }


def test_receivable_end_is_not_negative_when_invoice_fully_paid(
    tenant, owner, features
):
    _set_finance(features, False)
    current = timezone.localdate().replace(day=1)
    month = shift_month(current, -2)
    customer = _customer(tenant, owner, name="Pelanggan Lunas")
    variety = _variety(tenant, name="Tiram Lunas")
    product = _product_with_price(tenant, owner, variety, amount="5000")
    invoice, line, _ = _sell_baglog(
        tenant,
        owner,
        variety=variety,
        product=product,
        customer=customer,
        invoice_date=month.replace(day=10),
        quantity="2",
        source_cost="100000",
    )
    record_sales_payment(
        tenant=tenant,
        invoice_id=invoice.pk,
        user=owner,
        payment_date=month.replace(day=15),
        amount="10000",
    )

    metrics = sales_month_metrics(tenant, month)
    assert metrics["revenue"] == Decimal("10000.00")
    assert metrics["payments_total"] == Decimal("10000.00")
    assert metrics["receivable_end"] == ZERO
    assert metrics["receivable_end"] >= ZERO
    assert line.cost_total == Decimal("2000.0000")
