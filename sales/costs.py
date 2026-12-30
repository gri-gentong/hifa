from collections import defaultdict
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from core.periods import shift_month
from reporting.hpp import (
    COST_QUANTUM,
    RATE_PLACES,
    allocation_cost_snapshot,
    overhead_rate_data,
)
from tenancy.models import Tenant

ZERO = Decimal("0")
MONEY = Decimal("0.01")


def invoice_snapshot_totals(invoice):
    lines = list(invoice.lines.all())
    revenue = sum((line.line_total for line in lines), ZERO)
    cost = sum((line.cost_total for line in lines), ZERO)
    return {"revenue": revenue, "cost": cost, "margin": revenue - cost}


def invoice_cost_status(invoice):
    statuses = {line.cost_status for line in invoice.lines.all()}
    return "provisional" if "provisional" in statuses else "final"


def invoice_totals(invoice):
    snapshot = invoice_snapshot_totals(invoice)
    late_cost = sum(
        (cost.amount for line in invoice.lines.all() for cost in line.late_costs.all()),
        ZERO,
    )
    cost = snapshot["cost"] + late_cost
    cost_status = invoice_cost_status(invoice)
    return {
        "revenue": invoice.total,
        "snapshot_cost": snapshot["cost"],
        "late_cost": late_cost,
        "cogs": cost,
        "margin": invoice.total - cost,
        "cost_status": cost_status,
    }


def _line_current_total(line):
    return line.cost_total + sum(
        (item.amount for item in line.late_costs.all()), ZERO
    )


def post_late_costs_for_overhead(*, period, user=None):
    """Catat selisih HPP baris baglog provisional untuk periode overhead final."""
    from production.models import ProductionOverheadPeriod

    from .models import SalesInvoiceLine, SalesLateCost

    if period.status != ProductionOverheadPeriod.Status.FINAL:
        return 0
    with transaction.atomic():
        Tenant.objects.select_for_update(of=("self",)).get(pk=period.tenant_id)
        rates, final_months = overhead_rate_data(period.tenant)
        lines = (
            SalesInvoiceLine.objects.filter(
                invoice__tenant_id=period.tenant_id,
                product_type="baglog",
                allocation__isnull=False,
                cost_status="provisional",
            )
            .select_related(
                "allocation__run__tenant",
                "allocation__variety",
                "invoice__tenant",
            )
            .prefetch_related(
                "late_costs",
                "allocation__run__sources__sterilization_run__inputs__logging__overhead_allocation",
            )
            .order_by("id")
        )
        created = 0
        for line in lines:
            snapshot = allocation_cost_snapshot(
                line.allocation, rates=rates, final_months=final_months
            )
            target = (snapshot.unit_cost * line.quantity).quantize(
                COST_QUANTUM, rounding=ROUND_HALF_UP
            )
            current = _line_current_total(line)
            delta = target - current
            period_exists = any(
                cost.overhead_period_id == period.pk
                for cost in line.late_costs.all()
            )
            if delta != 0 and not period_exists:
                before = (current / line.quantity).quantize(
                    RATE_PLACES, rounding=ROUND_HALF_UP
                )
                SalesLateCost.objects.create(
                    tenant=line.invoice.tenant,
                    invoice_line=line,
                    overhead_period=period,
                    amount=delta,
                    unit_cost_before=before,
                    unit_cost_after=snapshot.unit_cost,
                    note=(
                        f"Penyesuaian HPP periode overhead "
                        f"{period.period:%m/%Y}; mencakup perubahan tarif "
                        f"provisional bulan sumber yang masih draft."
                    ),
                    created_by=user,
                )
                created += 1
            if snapshot.cost_is_final:
                line.cost_status = "final"
                line.cost_finalized_at = timezone.now()
                line.save(update_fields=["cost_status", "cost_finalized_at"])
        return created


def _tenant_id(tenant):
    return getattr(tenant, "pk", None)


def _month_bounds(month_start):
    if isinstance(month_start, datetime):
        month_start = month_start.date()
    start = month_start.replace(day=1)
    return start, shift_month(start, 1)


def _zero_metrics():
    return {
        "revenue": ZERO,
        "snapshot_cost": ZERO,
        "late_cost": ZERO,
        "cogs_total": ZERO,
        "margin": ZERO,
        "invoice_count": 0,
        "payments_total": ZERO,
        "receivable_end": ZERO,
    }


def sales_month_metrics(tenant, month_start):
    """Metrik tunggal laporan penjualan satu bulan dengan agregasi database."""
    start, next_start = _month_bounds(month_start)
    end = next_start - timedelta(days=1)
    tenant_id = _tenant_id(tenant)
    if not tenant_id:
        return _zero_metrics()

    from .models import SalesInvoice, SalesInvoiceLine, SalesLateCost, SalesPayment

    month_filter = Q(invoice_date__gte=start, invoice_date__lt=next_start)
    invoice_totals = SalesInvoice.objects.filter(tenant_id=tenant_id, invoice_date__lte=end).aggregate(
        revenue=Sum("total", filter=month_filter, default=ZERO),
        invoice_count=Count("pk", filter=month_filter),
        invoiced_to_date=Sum("total", filter=Q(invoice_date__lte=end), default=ZERO),
    )
    snapshot_cost = SalesInvoiceLine.objects.filter(
        invoice__tenant_id=tenant_id,
        invoice__invoice_date__gte=start,
        invoice__invoice_date__lt=next_start,
    ).aggregate(total=Sum("cost_total", default=ZERO))["total"]
    late_cost = SalesLateCost.objects.filter(
        tenant_id=tenant_id, overhead_period__period=start
    ).aggregate(total=Sum("amount", default=ZERO))["total"]
    payment_totals = SalesPayment.objects.filter(\n        invoice__tenant_id=tenant_id, payment_date__lte=end\n    ).aggregate(
        payments_total=Sum(
            "amount",
            filter=Q(payment_date__gte=start, payment_date__lt=next_start),
            default=ZERO,
        ),
        paid_to_date=Sum("amount", filter=Q(payment_date__lte=end), default=ZERO),
    )

    revenue = invoice_totals["revenue"]
    cogs_total = snapshot_cost + late_cost
    receivable_end = invoice_totals["invoiced_to_date"] - payment_totals["paid_to_date"]
    if receivable_end < ZERO:
        receivable_end = ZERO
    return {
        "revenue": revenue,
        "snapshot_cost": snapshot_cost,
        "late_cost": late_cost,
        "cogs_total": cogs_total,
        "margin": revenue - cogs_total,
        "invoice_count": invoice_totals["invoice_count"],
        "payments_total": payment_totals["payments_total"],
        "receivable_end": receivable_end,
    }

def period_late_costs(tenant, month_start):
    """Queryset late cost yang overhead_period.period-nya jatuh pada bulan M."""
    start, _next_start = _month_bounds(month_start)
    tenant_id = _tenant_id(tenant)
    from .models import SalesLateCost

    queryset = SalesLateCost.objects.filter(overhead_period__period=start)
    if not tenant_id:
        return queryset.none()
    return (
        queryset.filter(tenant_id=tenant_id)
        .select_related(
            "invoice_line__invoice",
            "invoice_line__invoice__customer",
            "invoice_line__allocation__run",
            "invoice_line__allocation__variety",
            "overhead_period",
            "created_by",
        )
        .order_by("created_at", "id")
    )


def _empty_breakdown_bucket():
    return {
        "revenue": ZERO,
        "qty": ZERO,
        "snapshot_cost": ZERO,
        "late_cost": ZERO,
        "invoice_ids": set(),
    }


def _breakdown_row(bucket, **keys):
    cogs_total = bucket["snapshot_cost"] + bucket["late_cost"]
    return {
        **keys,
        "revenue": bucket["revenue"],
        "qty": bucket["qty"],
        "snapshot_cost": bucket["snapshot_cost"],
        "late_cost": bucket["late_cost"],
        "cogs_total": cogs_total,
        "margin": bucket["revenue"] - cogs_total,
        "invoice_count": len(bucket["invoice_ids"]),
    }


def sales_month_breakdown(tenant, month_start):
    """Breakdown bulan M per jenis produk, produk, dan pelanggan snapshot."""
    start, next_start = _month_bounds(month_start)
    tenant_id = _tenant_id(tenant)
    if not tenant_id:
        return {"by_product_type": [], "by_product": [], "by_customer": []}

    from .models import SalesInvoiceLine, SalesLateCost, SalesProduct

    by_type = defaultdict(_empty_breakdown_bucket)
    by_product = defaultdict(_empty_breakdown_bucket)
    by_customer = defaultdict(_empty_breakdown_bucket)

    lines = (
        SalesInvoiceLine.objects.filter(
            invoice__tenant_id=tenant_id,
            invoice__invoice_date__gte=start,
            invoice__invoice_date__lt=next_start,
        )
        .select_related("invoice")
        .order_by("id")
    )
    for line in lines:
        keys = (
            (by_type, line.product_type),
            (by_product, (line.product_type, line.product_name)),
            (by_customer, line.invoice.customer_name),
        )
        for buckets, key in keys:
            bucket = buckets[key]
            bucket["revenue"] += line.line_total
            bucket["qty"] += line.quantity
            bucket["snapshot_cost"] += line.cost_total
            bucket["invoice_ids"].add(line.invoice_id)

    late_costs = SalesLateCost.objects.filter(
        tenant_id=tenant_id, overhead_period__period=start
    ).select_related("invoice_line__invoice")
    for cost in late_costs:
        line = cost.invoice_line
        keys = (
            (by_type, line.product_type),
            (by_product, (line.product_type, line.product_name)),
            (by_customer, line.invoice.customer_name),
        )
        for buckets, key in keys:
            buckets[key]["late_cost"] += cost.amount

    type_choices = list(SalesProduct.ProductType.choices)
    type_labels = dict(type_choices)
    type_order = {
        value: index for index, (value, _label) in enumerate(type_choices)
    }
    fallback_order = len(type_choices)

    by_type_rows = [
        _breakdown_row(
            by_type[product_type],
            product_type=product_type,
            label=type_labels.get(product_type, product_type),
        )
        for product_type in sorted(
            by_type,
            key=lambda value: (
                type_order.get(value, fallback_order),
                value,
            ),
        )
    ]
    by_product_rows = [
        _breakdown_row(
            by_product[key],
            product_type=key[0],
            product_name=key[1],
        )
        for key in sorted(
            by_product,
            key=lambda value: (
                type_order.get(value[0], fallback_order),
                value[1].casefold(),
                value[1],
                value[0],
            ),
        )
    ]
    by_customer_rows = [
        _breakdown_row(by_customer[customer_name], customer_name=customer_name)
        for customer_name in sorted(
            by_customer,
            key=lambda value: (value.casefold(), value),
        )
    ]
    return {
        "by_product_type": by_type_rows,
        "by_product": by_product_rows,
        "by_customer": by_customer_rows,
    }
