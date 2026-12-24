from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest

from production.models import (
    BaglogLogging,
    InoculationRunSource,
    MixingBatch,
    ProductionOverheadItem,
    ProductionOverheadPeriod,
    SterilizationInput,
    SterilizationRun,
)
from production.overhead import close_overhead_month, save_overhead_item
from reporting.hpp import (
    COST_QUANTUM,
    _overhead_rate_data,
    allocation_cost_snapshot,
    allocation_source_loggings,
    overhead_rate_data,
)

from .helpers import ChainFactory

pytestmark = pytest.mark.django_db


def _add_source_logging(tenant, owner, allocation, *, process_date, baglog_count=100):
    suffix = uuid4().hex[:8]
    batch = MixingBatch.objects.create(
        tenant=tenant,
        batch_number=f"MX-T{suffix}",
        process_date=process_date,
        estimated_baglog_count=baglog_count,
        created_by=owner,
    )
    logging = BaglogLogging.objects.create(
        tenant=tenant,
        log_number=f"LG-T{suffix}",
        process_date=process_date,
        mixing_batch=batch,
        baglog_count=baglog_count,
        created_by=owner,
    )
    sterilization = SterilizationRun.objects.create(
        tenant=tenant,
        run_number=f"ST-T{suffix}",
        process_date=process_date,
        loaded_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        created_by=owner,
    )
    SterilizationInput.objects.create(
        run=sterilization,
        logging=logging,
        loaded_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        source_cost_per_baglog=Decimal("0"),
        input_cost=Decimal("0"),
    )
    InoculationRunSource.objects.create(
        run=allocation.run,
        sterilization_run=sterilization,
        baglog_count=baglog_count,
        cost_per_baglog=Decimal("0"),
        source_cost=Decimal("0"),
    )
    return logging


def test_overhead_rate_data_matches_private_alias(tenant, owner):
    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 12, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
        baglog_count=100,
        total_cost=Decimal("100000"),
        rate_per_baglog=Decimal("1000"),
        finalized_by=owner,
    )
    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 11, 1),
        status=ProductionOverheadPeriod.Status.DRAFT,
        baglog_count=100,
        total_cost=Decimal("50000"),
        rate_per_baglog=Decimal("500"),
    )

    rates, final_months = overhead_rate_data(tenant)
    assert _overhead_rate_data is overhead_rate_data
    assert rates == {date(2026, 12, 1): Decimal("1000.00000000")}
    assert final_months == {date(2026, 12, 1)}
    assert _overhead_rate_data(tenant) == (rates, final_months)


def test_allocation_source_loggings_returns_unique_loggings(tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(lot_number="BGL-SRC")
    source = allocation.run.sources.get()
    logging = source.sterilization_run.inputs.get().logging
    suffix = uuid4().hex[:8]
    duplicate_run = SterilizationRun.objects.create(
        tenant=tenant,
        run_number=f"ST-DUP{suffix}",
        process_date=logging.process_date,
        loaded_count=100,
        reject_count=0,
        good_count=100,
        created_by=owner,
    )
    SterilizationInput.objects.create(
        run=duplicate_run,
        logging=logging,
        loaded_count=100,
        reject_count=0,
        good_count=100,
        source_cost_per_baglog=Decimal("1000"),
        input_cost=Decimal("100000"),
    )
    InoculationRunSource.objects.create(
        run=allocation.run,
        sterilization_run=duplicate_run,
        baglog_count=100,
        cost_per_baglog=Decimal("1000"),
        source_cost=Decimal("100000"),
    )

    assert allocation_source_loggings(allocation) == {logging}


def test_allocation_cost_snapshot_without_overhead_uses_eight_decimal_unit_cost(
    tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        baglog_count=100,
        source_cost="100000",
        lot_number="BGL-SNAP",
    )

    snapshot = allocation_cost_snapshot(allocation)

    assert snapshot.unit_cost == Decimal("1000.00000000")
    assert snapshot.cost_total_lot == Decimal("100000.0000")
    assert snapshot.cost_is_final is False


def test_allocation_cost_snapshot_includes_final_overhead_and_is_final(tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(
        baglog_count=100,
        source_cost="100000",
        lot_number="BGL-OVER",
    )
    save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=date(2026, 12, 1),
        category=ProductionOverheadItem.Category.RENT,
        description="Sewa Desember",
        amount=Decimal("100000"),
    )
    close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))

    snapshot = allocation_cost_snapshot(allocation)

    assert snapshot.unit_cost == Decimal("2000.00000000")
    assert snapshot.cost_total_lot == Decimal("200000.0000")
    assert snapshot.cost_is_final is True


def test_allocation_cost_snapshot_keeps_eight_decimal_ratio_for_three_baglog_lot(
    tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        baglog_count=3,
        source_cost="100000",
        lot_number="BGL-3",
    )

    snapshot = allocation_cost_snapshot(allocation)

    assert snapshot.unit_cost == Decimal("33333.33333333")
    assert snapshot.cost_total_lot == Decimal("100000.0000")
    assert (
        snapshot.unit_cost * Decimal("1")
    ).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP) == Decimal("33333.3333")
    assert snapshot.cost_is_final is False


def test_cost_is_not_final_when_source_loggings_span_final_and_draft_months(
    tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10),
        lot_number="BGL-2M",
    )
    _add_source_logging(
        tenant,
        owner,
        allocation,
        process_date=date(2026, 11, 10),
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

    loggings = allocation_source_loggings(allocation)
    assert len(loggings) == 2
    assert {logging.process_date.replace(day=1) for logging in loggings} == {
        date(2026, 11, 1),
        date(2026, 12, 1),
    }
    assert allocation_cost_snapshot(allocation).cost_is_final is False


def test_cost_is_final_when_all_source_logging_months_are_final(tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10),
        lot_number="BGL-2F",
    )
    _add_source_logging(
        tenant,
        owner,
        allocation,
        process_date=date(2026, 11, 10),
    )
    for month_start in (date(2026, 11, 1), date(2026, 12, 1)):
        ProductionOverheadPeriod.objects.create(
            tenant=tenant,
            period=month_start,
            status=ProductionOverheadPeriod.Status.FINAL,
            baglog_count=100,
            total_cost=Decimal("100000"),
            rate_per_baglog=Decimal("1000"),
            finalized_by=owner,
        )

    snapshot = allocation_cost_snapshot(allocation)

    assert snapshot.cost_is_final is True
    assert snapshot.unit_cost == Decimal("1000.00000000")
