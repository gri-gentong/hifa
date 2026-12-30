import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from core.periods import month_label, month_value, shift_month
from inventory.models import Material, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from production.models import BibitProduct, ProductionOverheadPeriod, Variety
from reporting.sales import _receivable_rows, build_sales_report
from reporting.tests.helpers import ChainFactory
from sales.costs import invoice_totals, sales_month_metrics
from sales.models import SalesLateCost
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    fulfill_sales_order,
    record_sales_payment,
    resolve_baglog_product,
    resolve_bibit_product,
    resolve_material_product,
    save_customer,
    save_sale_price,
)
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")
TOTAL_KEYS = ("revenue", "snapshot_cost", "late_cost", "cogs_total", "margin")


@pytest.fixture(autouse=True)
def disable_finance(features):
    """Laporan penjualan tidak membutuhkan posting jurnal keuangan."""
    PlanFeature.objects.filter(feature=features["finance"]).delete()


def _without_modals(html):
    return re.sub(r"<dialog\b.*?</dialog>", "", html, flags=re.S)


def _aware_datetime(day):
    return timezone.make_aware(datetime.combine(day, time(12, 0)))


def _variety(tenant, name):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name,
        code=f"v-{suffix}",
        is_active=True,
    )


def _product_with_price(tenant, owner, variety, *, amount):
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


def _period(tenant, owner, month):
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


def _sell(
    tenant,
    owner,
    *,
    customer,
    variety,
    product,
    invoice_date,
    quantity="10",
    source_cost="100000",
    lot_number=None,
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=invoice_date - timedelta(days=10),
        baglog_count=100,
        source_cost=source_cost,
        variety_name=variety.name,
        lot_number=lot_number or f"LOT-{uuid4().hex[:8]}",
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


def _seed_month_data(tenant, owner, *, month=None, prefix="Pelanggan"):
    current = timezone.localdate().replace(day=1)
    month = month or shift_month(current, -2)
    previous_month = shift_month(month, -1)
    next_month = shift_month(month, 1)
    period_m = _period(tenant, owner, month)
    period_prev = _period(tenant, owner, previous_month)

    customer_a = save_customer(
        tenant=tenant, user=owner, name=f"{prefix} Alpha"
    )
    variety_a = _variety(tenant, f"Tiram {prefix} Alpha")
    product_a = _product_with_price(tenant, owner, variety_a, amount="10000")
    invoice_a, line_a, allocation_a = _sell(
        tenant,
        owner,
        customer=customer_a,
        variety=variety_a,
        product=product_a,
        invoice_date=month.replace(day=10),
        quantity="10",
        source_cost="100000",
    )

    customer_b = save_customer(
        tenant=tenant, user=owner, name=f"{prefix} Beta"
    )
    variety_b = _variety(tenant, f"Tiram {prefix} Beta")
    product_b = _product_with_price(tenant, owner, variety_b, amount="8000")
    invoice_b, line_b, allocation_b = _sell(
        tenant,
        owner,
        customer=customer_b,
        variety=variety_b,
        product=product_b,
        invoice_date=previous_month.replace(day=10),
        quantity="5",
        source_cost="50000",
    )

    payment_a = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice_a.pk,
        user=owner,
        payment_date=month.replace(day=20),
        amount="3000",
        reference="REF-A",
    )
    payment_b = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice_b.pk,
        user=owner,
        payment_date=month.replace(day=20),
        amount="1000",
        reference="REF-B",
    )
    next_month_payment = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice_a.pk,
        user=owner,
        payment_date=next_month + timedelta(days=4),
        amount="50000",
        reference="REF-NEXT",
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
    late_prev = SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line_a,
        overhead_period=period_prev,
        amount=Decimal("999.0000"),
        unit_cost_before=Decimal("1000.00000000"),
        unit_cost_after=Decimal("1099.90000000"),
        created_by=owner,
        created_at=_aware_datetime(month.replace(day=15)),
    )
    return {
        "month": month,
        "previous_month": previous_month,
        "next_month": next_month,
        "period_m": period_m,
        "period_prev": period_prev,
        "customer_a": customer_a,
        "customer_b": customer_b,
        "variety_a": variety_a,
        "variety_b": variety_b,
        "product_a": product_a,
        "product_b": product_b,
        "invoice_a": invoice_a,
        "invoice_b": invoice_b,
        "line_a": line_a,
        "line_b": line_b,
        "allocation_a": allocation_a,
        "allocation_b": allocation_b,
        "payment_a": payment_a,
        "payment_b": payment_b,
        "next_month_payment": next_month_payment,
        "late_m": late_m,
        "late_prev": late_prev,
    }


def test_build_sales_report_breakdowns_snapshot_invoices_late_costs_payments_and_receivables(
    tenant, owner
):
    data = _seed_month_data(tenant, owner)
    month = data["month"]
    invoice_a = data["invoice_a"]
    invoice_b = data["invoice_b"]
    line_a = data["line_a"]
    line_b = data["line_b"]

    report = build_sales_report(tenant, month)
    metrics = sales_month_metrics(tenant, month)

    assert report.metrics == metrics
    assert report.month_start == month
    assert report.month_label == month_label(month)
    assert report.metrics["revenue"] == Decimal("100000.00")
    assert report.metrics["snapshot_cost"] == Decimal("10000.0000")
    assert report.metrics["late_cost"] == Decimal("1500.0000")
    assert report.metrics["cogs_total"] == Decimal("11500.0000")
    assert report.metrics["margin"] == Decimal("88500.0000")
    assert report.metrics["invoice_count"] == 1
    assert report.metrics["payments_total"] == Decimal("4000.00")
    assert report.metrics["receivable_end"] == Decimal("136000.00")

    for field_name in ("by_product_type", "by_product", "by_customer"):
        rows = getattr(report, field_name)
        for key in TOTAL_KEYS:
            assert sum((row[key] for row in rows), ZERO) == metrics[key]

    assert len(report.by_product_type) == 1
    type_row = report.by_product_type[0]
    assert type_row["product_type"] == "baglog"
    assert type_row["label"] == "Baglog"
    assert type_row["qty"] == Decimal("10.0000")
    assert type_row["late_cost"] == Decimal("1500.0000")

    by_product = {row["product_name"]: row for row in report.by_product}
    assert set(by_product) == {data["product_a"].name, data["product_b"].name}
    assert by_product[data["product_a"].name]["qty"] == Decimal("10.0000")
    assert by_product[data["product_a"].name]["late_cost"] == ZERO
    assert by_product[data["product_b"].name]["qty"] == ZERO
    assert by_product[data["product_b"].name]["revenue"] == ZERO
    assert by_product[data["product_b"].name]["late_cost"] == Decimal("1500.0000")
    assert by_product[data["product_b"].name]["margin"] == Decimal("-1500.0000")

    by_customer = {row["customer_name"]: row for row in report.by_customer}
    assert set(by_customer) == {"Pelanggan Alpha", "Pelanggan Beta"}
    assert by_customer["Pelanggan Alpha"]["invoice_count"] == 1
    assert by_customer["Pelanggan Beta"]["invoice_count"] == 0
    assert by_customer["Pelanggan Beta"]["late_cost"] == Decimal("1500.0000")

    assert len(report.invoices) == 1
    invoice_row = report.invoices[0]
    assert invoice_row.number == invoice_a.invoice_number
    assert invoice_row.date == invoice_a.invoice_date
    assert invoice_row.customer_name == "Pelanggan Alpha"
    assert invoice_row.total == invoice_a.total
    assert invoice_row.snapshot_cost == line_a.cost_total
    assert invoice_row.snapshot_cost == Decimal("10000.0000")
    assert invoice_row.snapshot_margin == invoice_a.total - line_a.cost_total
    assert invoice_row.cost_status in {"provisional", "final"}
    assert invoice_row.cost_status_label in {"Provisional", "Final"}
    lifetime = invoice_totals(invoice_a)
    assert lifetime["cogs"] == Decimal("10999.0000")
    assert invoice_row.snapshot_cost != lifetime["cogs"]

    assert len(report.late_costs) == 1
    late_row = report.late_costs[0]
    assert late_row.amount == Decimal("1500.0000")
    assert late_row.invoice_number == invoice_b.invoice_number
    assert late_row.product_name == data["product_b"].name
    assert late_row.customer_name == "Pelanggan Beta"
    assert late_row.lot_number == data["allocation_b"].lot_number
    assert late_row.overhead_period == month
    assert late_row.created_at == data["late_m"].created_at

    assert len(report.payments) == 2
    payments_total = sum((row.amount for row in report.payments), ZERO)
    assert payments_total == Decimal("4000.00")
    assert {row.reference for row in report.payments} == {"REF-A", "REF-B"}
    assert {
        row.invoice_number for row in report.payments
    } == {invoice_a.invoice_number, invoice_b.invoice_number}
    assert data["next_month_payment"].reference not in {
        row.reference for row in report.payments
    }

    receivables = {row.number: row for row in report.receivables}
    assert set(receivables) == {invoice_a.invoice_number, invoice_b.invoice_number}
    assert receivables[invoice_a.invoice_number].total == Decimal("100000.00")
    assert receivables[invoice_a.invoice_number].paid == Decimal("3000.00")
    assert receivables[invoice_a.invoice_number].balance == Decimal("97000.00")
    assert receivables[invoice_b.invoice_number].total == Decimal("40000.00")
    assert receivables[invoice_b.invoice_number].paid == Decimal("1000.00")
    assert receivables[invoice_b.invoice_number].balance == Decimal("39000.00")
    assert receivables[invoice_b.invoice_number].customer_name == "Pelanggan Beta"
    assert (
        sum((row.balance for row in report.receivables), ZERO)
        == report.metrics["receivable_end"]
    )
    assert line_b.cost_total == Decimal("2500.0000")

    empty_month = shift_month(month, -10)
    empty = build_sales_report(tenant, empty_month)
    assert empty.metrics == sales_month_metrics(tenant, empty_month)
    assert empty.metrics["revenue"] == ZERO
    assert empty.invoices == []
    assert empty.late_costs == []
    assert empty.payments == []
    assert empty.receivables == []
    assert empty.by_product_type == []
    assert empty.by_product == []
    assert empty.by_customer == []


def test_sales_report_roles_and_feature_gate(
    client, tenant, owner, make_member, features
):
    client.force_login(owner)
    assert client.get(reverse("sales-report")).status_code == 200

    for role in (Membership.Role.ADMIN, Membership.Role.MANAGER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        assert client.get(reverse("sales-report")).status_code == 200

    for role in (Membership.Role.OPERATOR, Membership.Role.VIEWER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        assert client.get(reverse("sales-report")).status_code == 403
        assert client.get(reverse("sales-report-pdf")).status_code == 403
        assert client.get(reverse("sales-report-excel")).status_code == 403

    PlanFeature.objects.filter(feature=features["sales"]).delete()
    client.force_login(owner)
    response = client.get(reverse("sales-report"))
    assert response.status_code == 403
    assert "Fitur Laporan Penjualan" in response.content.decode()
    assert client.get(reverse("sales-report-pdf")).status_code == 403
    assert client.get(reverse("sales-report-excel")).status_code == 403


def test_sales_report_filter_defaults_navigation_and_tenant_isolation(
    client, tenant, owner, other_tenant
):
    data = _seed_month_data(tenant, owner)
    month = data["month"]
    other, other_owner = other_tenant
    other_data = _seed_month_data(
        other,
        other_owner,
        month=shift_month(month, -3),
        prefix="Mitra Lain",
    )

    client.force_login(owner)
    default_response = client.get(reverse("sales-report"))
    current = timezone.localdate().replace(day=1)
    assert default_response.status_code == 200
    assert default_response.context["month_value"] == month_value(current)
    assert default_response.context["month_label"] == month_label(current)

    response = client.get(reverse("sales-report"), {"month": month_value(month)})
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["month_value"] == month_value(month)
    assert response.context["month_label"] == month_label(month)
    assert f"?month={month_value(shift_month(month, -1))}" in html
    assert f"?month={month_value(shift_month(month, 1))}" in html
    assert data["invoice_a"].invoice_number in html
    assert "Pelanggan Alpha" in html
    assert other_data["invoice_a"].invoice_number not in html
    assert "Mitra Lain Alpha" not in html

    client.force_login(other_owner)
    other_response = client.get(
        reverse("sales-report"), {"month": month_value(other_data["month"])}
    )
    other_html = other_response.content.decode()
    assert other_response.status_code == 200
    assert other_data["invoice_a"].invoice_number in other_html
    assert "Mitra Lain Alpha" in other_html
    assert data["invoice_a"].invoice_number not in other_html
    assert "Pelanggan Alpha" not in other_html


def test_sales_report_renders_signal_strip_tables_tabs_and_ledger_ui(
    client, tenant, owner
):
    data = _seed_month_data(tenant, owner)
    month = data["month"]
    client.force_login(owner)
    response = client.get(reverse("sales-report"), {"month": month_value(month)})
    html = response.content.decode()

    assert response.status_code == 200
    for label in (
        "Pendapatan bulan",
        "HPP total",
        "Margin",
        "Late cost periode",
        "Piutang akhir bulan",
    ):
        assert label in html
    for amount in (
        "Rp 100.000",
        "Rp 11.500",
        "Rp 88.500",
        "Rp 1.500",
        "Rp 136.000",
    ):
        assert amount in html

    assert 'role="tablist"' in html
    assert 'aria-controls="sales-summary-panel"' in html
    assert 'aria-controls="sales-payments-panel"' in html
    assert 'role="tabpanel"' in html
    assert 'id="sales-summary-panel"' in html
    assert 'id="sales-payments-panel"' in html
    assert "Ringkasan" in html
    assert "Piutang & Pembayaran" in html

    expected_texts = (
        "Penjualan per jenis produk",
        "Penjualan per produk",
        "Penjualan per pelanggan",
        "Rincian tagihan",
        "Rincian late cost",
        "Pembayaran",
        "Piutang akhir bulan",
        "Baglog",
        data["product_a"].name,
        data["product_b"].name,
        "Pelanggan Alpha",
        "Pelanggan Beta",
        data["invoice_a"].invoice_number,
        data["invoice_b"].invoice_number,
        data["allocation_b"].lot_number,
        "REF-A",
        "REF-B",
        response.context["invoices"][0].cost_status_label,
        "Late cost mengoreksi HPP tanpa mengubah snapshot awal",
    )
    for text in expected_texts:
        assert text in html

    assert reverse("hpp-report") in html
    assert "Laporan HPP" in html
    assert "window.print()" in html
    assert "font-mono" in html
    assert "tabular" in html
    assert re.search(
        r'class="[^"]*font-mono[^"]*"[^>]*>\s*'
        + re.escape(data["invoice_a"].invoice_number),
        html,
    )

    assert "metric-card" not in html
    assert "rounded-2xl" not in html
    for forbidden in (
        "text-rose-",
        "bg-emerald-",
        "text-emerald-",
        "text-amber-",
        "bg-amber-",
        "text-[10px]",
        "text-[11px]",
    ):
        assert forbidden not in html
    outside = _without_modals(html)
    assert outside.count("btn-primary") <= 1


def test_sales_report_empty_month_shows_empty_states(client, tenant, owner):
    empty_month = shift_month(timezone.localdate().replace(day=1), -8)
    client.force_login(owner)
    response = client.get(
        reverse("sales-report"), {"month": month_value(empty_month)}
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["metrics"]["revenue"] == ZERO
    assert response.context["invoices"] == []
    assert response.context["payments"] == []
    assert response.context["receivables"] == []
    assert "Belum ada transaksi penjualan pada bulan ini." in html
    assert "Belum ada pembayaran pada bulan ini." in html
    assert "Belum ada tagihan dengan saldo pada akhir bulan ini." in html


def test_sales_report_includes_bibit_and_material_product_types(
    client, tenant, owner
):
    today = timezone.localdate()
    month = today.replace(day=1)
    variety = _variety(tenant, "Bibit Laporan")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=bibit_product.pk,
        customer_id=None,
        price_per_unit=Decimal("12000"),
        effective_from=date(2020, 1, 1),
    )
    material = Material.objects.create(
        tenant=tenant,
        name="Bahan Laporan",
        unit=ensure_default_units(tenant)["kg"],
    )
    material_product = resolve_material_product(tenant, material, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=material_product.pk,
        customer_id=None,
        price_per_unit=Decimal("10000"),
        effective_from=date(2020, 1, 1),
    )
    post_material_movement(
        tenant=tenant,
        material_id=bibit.material_id,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("20"),
        unit_cost=Decimal("5000"),
        user=owner,
    )
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("100"),
        unit_cost=Decimal("8000"),
        user=owner,
    )
    customer = save_customer(
        tenant=tenant, user=owner, name="Pelanggan Laporan Produk"
    )
    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=today,
        note="",
        lines=[
            {"product_id": bibit_product.pk, "quantity": Decimal("3")},
            {"product_id": material_product.pk, "quantity": Decimal("2.5")},
        ],
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    lines = list(order.lines.order_by("id"))
    fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={
            lines[0].pk: Decimal("3"),
            lines[1].pk: Decimal("2.5"),
        },
        invoice_date=today,
    )

    report = build_sales_report(tenant, month)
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

    by_product = {
        (row["product_type"], row["product_name"]): row
        for row in report.by_product
    }
    assert ("bibit", bibit_product.name) in by_product
    assert ("material", material_product.name) in by_product
    assert by_product[("bibit", bibit_product.name)]["revenue"] == Decimal(
        "36000.00"
    )
    assert by_product[("material", material_product.name)]["revenue"] == Decimal(
        "25000.00"
    )

    client.force_login(owner)
    response = client.get(
        reverse("sales-report"), {"month": month_value(month)}
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert "Bibit" in html
    assert "Bahan baku" in html
    assert bibit_product.name in html
    assert material_product.name in html


def test_sales_report_pdf_and_excel_exports(client, tenant, owner):
    month = date(2026, 12, 1)
    _period(tenant, owner, month)
    # Data cukup satu pelanggan dengan nama berawalan formula untuk uji sanitasi.
    customer = save_customer(
        tenant=tenant, user=owner, name="=SUM(1,1) Alpha"
    )
    variety = _variety(tenant, "Tiram XLS")
    product = _product_with_price(tenant, owner, variety, amount="10000")
    _invoice, _line, _allocation = _sell(
        tenant,
        owner,
        customer=customer,
        variety=variety,
        product=product,
        invoice_date=month.replace(day=10),
        quantity="2",
        source_cost="100000",
    )
    client.force_login(owner)
    pdf = client.get(reverse("sales-report-pdf"), {"month": "2026-12"})
    assert pdf.status_code == 200
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert (
        'inline; filename="penjualan-2026-12.pdf"' in pdf["Content-Disposition"]
    )

    excel = client.get(reverse("sales-report-excel"), {"month": "2026-12"})
    assert excel.status_code == 200
    assert (
        excel["Content-Type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert (
        'attachment; filename="penjualan-2026-12.xlsx"'
        in excel["Content-Disposition"]
    )
    workbook = load_workbook(BytesIO(excel.content))
    assert workbook.sheetnames == [
        "Ringkasan",
        "Per Jenis Produk",
        "Per Produk",
        "Per Pelanggan",
        "Tagihan",
        "Late Cost",
        "Pembayaran",
        "Piutang",
    ]
    summary = workbook["Ringkasan"]
    assert summary["A2"].value == "Pendapatan bulan"
    assert summary["B2"].value == 20000
    customers = workbook["Per Pelanggan"]
    assert customers["A2"].value == "'=SUM(1,1) Alpha"
    invoices = workbook["Tagihan"]
    assert invoices["C2"].value == "'=SUM(1,1) Alpha"


def test_sales_report_metrics_and_receivables_use_database_aggregates(tenant, owner):
    data = _seed_month_data(tenant, owner)
    month = data["month"]
    end = shift_month(month, 1) - timedelta(days=1)

    with CaptureQueriesContext(connection) as metric_queries:
        metrics = sales_month_metrics(tenant, month)
    assert len(metric_queries) == 4
    assert metrics["revenue"] == Decimal("100000.00")
    assert metrics["receivable_end"] == Decimal("136000.00")

    with CaptureQueriesContext(connection) as receivable_queries:
        rows = _receivable_rows(tenant.pk, end)
    assert len(receivable_queries) == 1
    assert {row.number for row in rows} == {
        data["invoice_a"].invoice_number,
        data["invoice_b"].invoice_number,
    }
\n
