from datetime import date
from decimal import Decimal

import pytest

from production.models import (
    BaglogLogging,
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    InoculationAllocation,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
    MixingBatch,
    Variety,
)
from reporting.operational import (
    HarvestVarietyRow,
    build_operational_report,
)
from reporting.tests.helpers import ChainFactory

pytestmark = pytest.mark.django_db


def test_build_operational_report_summarizes_stages_stock_harvest_and_isolates(
    tenant, owner, other_tenant
):
    from reporting.operational import build_operational_report

    month = date(2026, 12, 1)
    # Dua chain pada bulan terpilih, satu chain bulan lalu, satu chain tenant lain.
    chain_a = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10),
        baglog_count=100,
        reject_count=5,
        source_cost="100000",
        seed_cost="20000",
        material_cost="5000",
        variety_name="Tiram Putih",
    )
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 12),
        baglog_count=50,
        reject_count=2,
        source_cost="50000",
        seed_cost="10000",
        material_cost="2500",
        variety_name="Tiram Putih",
    )
    ChainFactory(tenant, owner).chain(process_date=date(2026, 11, 10))
    ChainFactory(other_tenant[0], other_tenant[1]).chain(
        process_date=date(2026, 12, 10)
    )
    MixingBatch.objects.filter(
        tenant=tenant, process_date=date(2026, 12, 10)
    ).update(total_cost=Decimal("50000"))
    MixingBatch.objects.filter(
        tenant=tenant, process_date=date(2026, 12, 12)
    ).update(total_cost=Decimal("25000"))
    BaglogLogging.objects.filter(
        tenant=tenant, process_date=date(2026, 12, 10)
    ).update(total_cost=Decimal("15000"))
    BaglogLogging.objects.filter(
        tenant=tenant, process_date=date(2026, 12, 12)
    ).update(total_cost=Decimal("10000"))

    rack_inc = IncubationRack.objects.create(
        tenant=tenant, name="Rak A", capacity=100
    )
    incubation_lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack_inc,
        inoculation_allocation=chain_a,
        quantity=20,
        reject_count=2,
        transferred_count=3,
        incubation_start=date(2026, 12, 11),
    )
    IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack_inc,
        inoculation_allocation=InoculationAllocation.objects.filter(
            run__tenant=tenant, variety__name="Tiram Putih"
        )
        .exclude(pk=chain_a.pk)
        .first(),
        quantity=5,
        transferred_count=5,
        incubation_start=date(2026, 12, 11),
    )
    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung 1")
    rack_kumbung = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=50
    )
    KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack_kumbung,
        incubation_lot=incubation_lot,
        quantity=10,
        remaining_count=7,
    )
    variety = Variety.objects.get(tenant=tenant, name="Tiram Putih")
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        kumbung_rack=rack_kumbung,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("2.5"),
        grade="A",
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        harvest_date=date(2026, 12, 16),
        quantity_kg=Decimal("1.25"),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        harvest_date=date(2026, 11, 16),
        quantity_kg=Decimal("9"),
    )

    report = build_operational_report(tenant, month)

    assert report.month_start == month
    assert report.month_label == "Desember 2026"
    assert [
        (row.key, row.document_count, row.input_count) for row in report.stage_rows
    ] == [
        ("mixing", 2, 150),
        ("logging", 2, 150),
        ("sterilization", 2, 150),
        ("inoculation", 2, 150),
    ]
    assert report.stage_rows[0].total_cost == Decimal("75000")
    assert report.stage_rows[1].total_cost == Decimal("25000")
    inoculation = report.stage_rows[3]
    assert inoculation.reject_count == 7
    assert inoculation.good_count == 143
    assert inoculation.total_cost == Decimal("187500")
    assert report.mixing_batch_count == 2
    assert report.logging_baglog_count == 150
    assert report.sterilization_good_count == 150
    assert report.inoculation_good_count == 143

    assert [
        (row.location, row.rack_name, row.stock_count, row.active_lots)
        for row in report.stock_rows
    ] == [
        ("Inkubasi", "Rak A", 15, 1),
        ("Kumbung", "Kumbung 1 · Rak 1", 7, 1),
    ]
    assert report.incubation_stock_count == 15
    assert report.kumbung_stock_count == 7
    assert report.total_stock_count == 22
    assert report.stock_active_lot_count == 2
    assert report.stock_rows[0].remaining_capacity == 85
    assert report.stock_rows[1].remaining_capacity == 43

    assert report.harvest_record_count == 2
    assert report.harvest_kg == Decimal("3.75")
    assert report.harvest_by_variety == [
        HarvestVarietyRow("Tiram Putih", 2, Decimal("3.75"))
    ]
    assert report.harvest_details[0].harvest_date == date(2026, 12, 16)
    assert report.harvest_details[0].rack_name == "—"
    assert report.harvest_details[1].rack_name == "Kumbung 1 · Rak 1"
    assert report.harvest_details[1].grade == "A"
    assert report.harvest_details[1].quantity_kg == Decimal("2.5")


def test_build_operational_report_empty_month_keeps_current_stock_snapshot(
    tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 11, 10)
    )
    rack = IncubationRack.objects.create(
        tenant=tenant, name="Rak Snapshot", capacity=20
    )
    IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        inoculation_allocation=allocation,
        quantity=5,
        incubation_start=date(2026, 11, 11),
    )

    report = build_operational_report(tenant, date(2026, 10, 1))
    assert report.stage_rows[0].document_count == 0
    assert all(row.input_count == 0 for row in report.stage_rows)
    assert all(row.total_cost == Decimal("0") for row in report.stage_rows)
    assert report.harvest_record_count == 0
    assert report.harvest_kg == Decimal("0")
    assert report.harvest_by_variety == []
    assert report.harvest_details == []
    assert report.stock_rows[0].rack_name == "Rak Snapshot"
    assert report.total_stock_count == 5


def test_harvest_variety_order_is_quantity_desc_then_name(tenant, owner):
    alpha = Variety.objects.create(
        tenant=tenant, name="Alpha", code="alpha", is_active=True
    )
    beta = Variety.objects.create(
        tenant=tenant, name="Beta", code="beta", is_active=True
    )
    gamma = Variety.objects.create(
        tenant=tenant, name="Gamma", code="gamma", is_active=True
    )
    for variety, quantity in (
        (alpha, Decimal("2")),
        (beta, Decimal("2")),
        (gamma, Decimal("4")),
    ):
        HarvestRecord.objects.create(
            tenant=tenant,
            variety=variety,
            harvest_date=date(2026, 12, 15),
            quantity_kg=quantity,
        )

    report = build_operational_report(tenant, date(2026, 12, 1))
    assert [row.variety_name for row in report.harvest_by_variety] == [
        "Gamma",
        "Alpha",
        "Beta",
    ]
