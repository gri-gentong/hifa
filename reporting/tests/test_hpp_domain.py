from datetime import date
from decimal import Decimal

import pytest

from production.models import ProductionOverheadItem, ProductionOverheadPeriod
from production.overhead import close_overhead_month, save_overhead_item
from reporting.hpp import _overhead_rate_data, build_report, hpp_lots, overhead_for_allocation, summarize_lots

from .helpers import ChainFactory

pytestmark = pytest.mark.django_db


def test_snapshot_hpp_includes_hifa_components_and_zero_overhead(tenant, owner):
    factory = ChainFactory(tenant, owner)
    allocation = factory.chain(
        source_cost="100000",
        seed_cost="20000",
        material_cost="5000",
        reject_count=10,
        lot_number="BGL-001",
    )
    rows = hpp_lots(tenant, date(2026, 12, 1))
    assert len(rows) == 1
    row = rows[0]
    assert row.lot_number == "BGL-001"
    assert row.source_cost == Decimal("100000.0000")
    assert row.seed_cost == Decimal("20000.0000")
    assert row.material_cost == Decimal("5000.0000")
    assert row.overhead_cost == Decimal("0.0000")
    assert row.total_cost == Decimal("125000.0000")
    assert row.good_count == allocation.good_count == 90
    assert row.cost_per_baglog == Decimal("1388.8889")
    assert not hasattr(row, "shared_material_cost")
    assert not hasattr(row, "machine_overhead")


def test_final_overhead_is_allocated_through_logging_to_lot(tenant, owner):
    factory = ChainFactory(tenant, owner)
    allocation = factory.chain(source_cost="100000", lot_number="BGL-FINAL")
    save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=date(2026, 12, 1),
        category=ProductionOverheadItem.Category.RENT,
        description="Sewa Desember",
        amount=Decimal("100000"),
    )
    close_overhead_month(
        tenant=tenant, user=owner, month_start=date(2026, 12, 1)
    )
    rates, final_months = _overhead_rate_data(tenant)
    assert overhead_for_allocation(allocation, rates, final_months) == Decimal("100000.0000")
    report = build_report(tenant, date(2026, 12, 1))
    assert report.rows[0].overhead_cost == Decimal("100000.0000")
    assert report.rows[0].total_cost == Decimal("200000.0000")
    assert report.rows[0].cost_per_baglog == Decimal("2000.0000")
    assert report.totals.overhead_cost == Decimal("100000.0000")


def test_provisional_overhead_uses_latest_final_rate_until_closed(tenant, owner):
    factory = ChainFactory(tenant, owner)
    factory.chain(source_cost="100000", lot_number="BGL-PROV")
    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 10, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
        baglog_count=100,
        total_cost=Decimal("100000"),
        rate_per_baglog=Decimal("1000"),
        finalized_by=owner,
    )
    save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=date(2026, 12, 1),
        category=ProductionOverheadItem.Category.RENT,
        description="Sewa Desember",
        amount=Decimal("150000"),
    )
    before = build_report(tenant, date(2026, 12, 1))
    assert before.rows[0].overhead_cost == Decimal("100000.0000")
    assert before.rows[0].total_cost == Decimal("200000.0000")
    close_overhead_month(
        tenant=tenant, user=owner, month_start=date(2026, 12, 1)
    )
    after = build_report(tenant, date(2026, 12, 1))
    assert after.rows[0].overhead_cost == Decimal("150000.0000")
    assert after.rows[0].total_cost == Decimal("250000.0000")
    assert after.totals.cost_per_baglog == Decimal("2500.0000")


def test_monthly_average_is_weighted_by_good_baglog_count(tenant, owner):
    factory = ChainFactory(tenant, owner)
    factory.chain(source_cost="100000", lot_number="BGL-M1")
    factory.chain(
        source_cost="100000",
        reject_count=10,
        lot_number="BGL-M2",
        variety_name="Tiram Mahal",
    )
    report = build_report(tenant, date(2026, 12, 1))
    assert report.totals.good_count == 190
    assert report.totals.total_cost == Decimal("200000.0000")
    assert report.totals.cost_per_baglog == Decimal("1052.6316")
    assert report.months[0].month_start == date(2026, 12, 1)
    assert report.months[0].totals.total_cost == Decimal("200000.0000")


def test_report_has_twelve_month_recap_and_isolates_month_and_tenant(
    tenant, owner, other_tenant
):
    factory = ChainFactory(tenant, owner)
    factory.chain(process_date=date(2026, 12, 10), lot_number="BGL-DEC")
    factory.chain(process_date=date(2026, 11, 10), lot_number="BGL-NOV")
    other, other_owner = other_tenant
    ChainFactory(other, other_owner).chain(lot_number="BGL-OTHER")
    report = build_report(tenant, date(2026, 12, 1))
    assert len(report.months) == 12
    assert report.months[0].label == "Desember 2026"
    assert report.months[1].label == "November 2026"
    assert [row.lot_number for row in report.rows] == ["BGL-DEC"]
    assert report.months[1].totals.total_cost == Decimal("100000.0000")
    assert report.months[0].totals.total_cost == Decimal("100000.0000")
    assert report.months[2].totals.total_cost == Decimal("0")


def test_hpp_trend_query_count_does_not_grow_with_month_count(tenant, owner):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    factory = ChainFactory(tenant, owner)
    factory.chain(process_date=date(2026, 12, 10), lot_number="BGL-DEC")
    factory.chain(process_date=date(2026, 11, 10), lot_number="BGL-NOV")

    with CaptureQueriesContext(connection) as one_month_queries:
        build_report(tenant, date(2026, 12, 1), month_count=1)
    with CaptureQueriesContext(connection) as twelve_month_queries:
        build_report(tenant, date(2026, 12, 1), month_count=12)

    assert len(twelve_month_queries) == len(one_month_queries)


def test_zero_good_count_cost_per_baglog_is_zero():
    from reporting.hpp import HppTotals

    totals = HppTotals(total_cost=Decimal("100"), good_count=0)
    assert totals.cost_per_baglog == Decimal("0")


def test_summarize_empty_lots_returns_zero_totals():
    totals = summarize_lots([])
    assert totals.total_cost == Decimal("0")
    assert totals.good_count == 0
    assert totals.cost_per_baglog == Decimal("0")
