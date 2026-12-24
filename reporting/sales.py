"""Agregasi laporan bulanan penjualan multi-produk."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from core.periods import month_label as format_month_label
from core.periods import shift_month
from sales.costs import (
    invoice_snapshot_totals,
    period_late_costs,
    sales_month_breakdown,
    sales_month_metrics,
)

ZERO = Decimal("0")
COST_STATUS_LABELS = {
    "provisional": "Provisional",
    "final": "Final",
}


@dataclass(frozen=True)
class SalesInvoiceRow:
    """Ringkasan satu tagihan dengan HPP snapshot awal saja."""

    id: int
    number: str
    date: date
    customer_name: str
    total: Decimal
    snapshot_cost: Decimal
    snapshot_margin: Decimal
    cost_status: str
    cost_status_label: str


@dataclass(frozen=True)
class SalesLateCostRow:
    """Satu late cost periode overhead bulan terpilih."""

    created_at: datetime
    invoice_number: str
    product_name: str
    customer_name: str
    lot_number: str
    overhead_period: date
    amount: Decimal


@dataclass(frozen=True)
class SalesPaymentRow:
    """Pembayaran tagihan pada bulan terpilih."""

    payment_date: date
    invoice_number: str
    customer_name: str
    amount: Decimal
    reference: str


@dataclass(frozen=True)
class SalesReceivableRow:
    """Saldo tagihan per akhir bulan terpilih."""

    number: str
    date: date
    customer_name: str
    total: Decimal
    paid: Decimal
    balance: Decimal


@dataclass(frozen=True)
class SalesReport:
    """Laporan bulanan penjualan beserta rincian pendukung."""

    month_start: date
    month_label: str
    metrics: dict
    by_product_type: list
    by_product: list
    by_customer: list
    invoices: list[SalesInvoiceRow]
    late_costs: list[SalesLateCostRow]
    payments: list[SalesPaymentRow]
    receivables: list[SalesReceivableRow]


def _tenant_id(tenant):
    return getattr(tenant, "pk", None)


def _month_bounds(month_start):
    if isinstance(month_start, datetime):
        month_start = month_start.date()
    start = month_start.replace(day=1)
    return start, shift_month(start, 1)


def _invoice_rows(tenant_id, start, next_start):
    from sales.models import SalesInvoice

    if not tenant_id:
        return []
    invoices = (
        SalesInvoice.objects.filter(
            tenant_id=tenant_id,
            invoice_date__gte=start,
            invoice_date__lt=next_start,
        )
        .prefetch_related("lines")
        .order_by("-invoice_date", "-id")
    )
    rows = []
    for invoice in invoices:
        snapshot = invoice_snapshot_totals(invoice)
        statuses = {line.cost_status for line in invoice.lines.all()}
        cost_status = "provisional" if "provisional" in statuses else "final"
        rows.append(
            SalesInvoiceRow(
                id=invoice.pk,
                number=invoice.invoice_number,
                date=invoice.invoice_date,
                customer_name=invoice.customer_name,
                total=invoice.total,
                snapshot_cost=snapshot["cost"],
                snapshot_margin=snapshot["margin"],
                cost_status=cost_status,
                cost_status_label=COST_STATUS_LABELS.get(cost_status, cost_status),
            )
        )
    return rows


def _late_cost_rows(tenant, start):
    rows = []
    for cost in period_late_costs(tenant, start):
        line = cost.invoice_line
        allocation = line.allocation if line.allocation_id else None
        if allocation is not None:
            lot_number = allocation.lot_number or f"Lot #{allocation.pk}"
        else:
            lot_number = ""
        rows.append(
            SalesLateCostRow(
                created_at=cost.created_at,
                invoice_number=line.invoice.invoice_number,
                product_name=line.product_name,
                customer_name=line.invoice.customer_name,
                lot_number=lot_number,
                overhead_period=cost.overhead_period.period,
                amount=cost.amount,
            )
        )
    return rows


def _payment_rows(tenant_id, start, next_start):
    from sales.models import SalesPayment

    if not tenant_id:
        return []
    payments = (
        SalesPayment.objects.filter(
            invoice__tenant_id=tenant_id,
            payment_date__gte=start,
            payment_date__lt=next_start,
        )
        .select_related("invoice")
        .order_by("payment_date", "id")
    )
    return [
        SalesPaymentRow(
            payment_date=payment.payment_date,
            invoice_number=payment.invoice.invoice_number,
            customer_name=payment.invoice.customer_name,
            amount=payment.amount,
            reference=payment.reference,
        )
        for payment in payments
    ]


def _receivable_rows(tenant_id, end):
    from sales.models import SalesInvoice

    if not tenant_id:
        return []
    invoices = (
        SalesInvoice.objects.filter(
            tenant_id=tenant_id,
            invoice_date__lte=end,
        )
        .prefetch_related("payments")
        .order_by("invoice_date", "invoice_number", "id")
    )
    rows = []
    for invoice in invoices:
        paid = sum(
            (
                payment.amount
                for payment in invoice.payments.all()
                if payment.payment_date <= end
            ),
            ZERO,
        )
        balance = invoice.total - paid
        if balance <= ZERO:
            continue
        rows.append(
            SalesReceivableRow(
                number=invoice.invoice_number,
                date=invoice.invoice_date,
                customer_name=invoice.customer_name,
                total=invoice.total,
                paid=paid,
                balance=balance,
            )
        )
    return rows


def build_sales_report(tenant, month_start):
    """Susun laporan penjualan bulanan memakai helper metrik tunggal."""
    start, next_start = _month_bounds(month_start)
    end = next_start - timedelta(days=1)
    tenant_id = _tenant_id(tenant)
    metrics = sales_month_metrics(tenant, start)
    breakdown = sales_month_breakdown(tenant, start)
    return SalesReport(
        month_start=start,
        month_label=format_month_label(start),
        metrics=metrics,
        by_product_type=breakdown["by_product_type"],
        by_product=breakdown["by_product"],
        by_customer=breakdown["by_customer"],
        invoices=_invoice_rows(tenant_id, start, next_start),
        late_costs=_late_cost_rows(tenant, start),
        payments=_payment_rows(tenant_id, start, next_start),
        receivables=_receivable_rows(tenant_id, end),
    )
