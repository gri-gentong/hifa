from datetime import timedelta
from decimal import Decimal

import pytest
from django.db.models import Sum
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import (
    HarvestRecord,
    IncubationRack,
    InoculationAllocation,
    InoculationRun,
    Kumbung,
    KumbungRack,
    RackTransferReadyNotification,
    Variety,
)
from production.workflow_services import (
    complete_incubation_lot,
    incubation_rack_readiness,
    place_inoculation_on_incubation_rack,
    record_baglog_afkir,
    record_harvest_for_kumbung_rack,
    record_incubation_reject,
    transfer_incubation_to_kumbung,
)

pytestmark = pytest.mark.django_db


def _allocation(tenant, variety, seed_material, process_date, number, quantity=100):
    run = InoculationRun.objects.create(
        tenant=tenant,
        run_number=f"IN-WF-{number}",
        process_date=process_date,
        baglog_count=quantity,
        reject_count=0,
        good_count=quantity,
    )
    return InoculationAllocation.objects.create(
        run=run,
        variety=variety,
        lot_number=f"BGL-WF-{number}",
        baglog_count=quantity,
        reject_count=0,
        good_count=quantity,
        seed_material=seed_material,
        seed_quantity=Decimal("1"),
        seed_unit_cost=Decimal("1"),
        seed_cost=Decimal("1"),
        source_cost=Decimal("1"),
        material_cost=Decimal("0"),
        total_cost=Decimal("1"),
        reject_memo=Decimal("0"),
        cost_per_baglog=Decimal("0.01"),
    )


def _seed_material(tenant):
    unit = ensure_default_units(tenant)["botol"]
    return Material.objects.create(
        tenant=tenant,
        name="Bibit F2 workflow",
        kind=Material.Kind.SUPPORT,
        usage=Material.Usage.BIBIT,
        production_phase=Material.ProductionPhase.INOCULATION,
        unit=unit,
    )


def test_rack_inkubasi_ready_berdasarkan_spread_tanggal_inokulasi_dan_transfer_parsial(
    tenant, owner
):
    today = timezone.localdate()
    variety = Variety.objects.create(tenant=tenant, name="Tiram WF", code="tiram-wf")
    seed = _seed_material(tenant)
    rack = IncubationRack.objects.create(tenant=tenant, name="INK-WF", capacity=300)
    allocations = [
        _allocation(tenant, variety, seed, today - timedelta(days=8), "01"),
        _allocation(tenant, variety, seed, today - timedelta(days=4), "02"),
        _allocation(tenant, variety, seed, today - timedelta(days=1), "03"),
    ]
    lots = [
        place_inoculation_on_incubation_rack(
            tenant=tenant, rack_id=rack.pk, allocation_id=item.pk, quantity=100,
            start_date=today - timedelta(days=8),
        )
        for item in allocations
    ]
    assert not incubation_rack_readiness(rack)["ready"]
    for lot in lots:
        complete_incubation_lot(
            tenant=tenant, rack_lot_id=lot.pk, end_date=today
        )
    readiness = incubation_rack_readiness(rack)
    assert readiness["ready"] is True
    assert readiness["spread_days"] == 7
    assert RackTransferReadyNotification.objects.filter(rack=rack, read_at__isnull=True).exists()

    first = lots[0]
    record_incubation_reject(
        tenant=tenant, rack_lot_id=first.pk, quantity=2, user=owner, reason="Kontaminasi"
    )
    record_incubation_reject(
        tenant=tenant, rack_lot_id=first.pk, quantity=3, user=owner, reason="Rusak"
    )
    first.refresh_from_db()
    assert first.reject_entries.count() == 2
    assert first.available_count == 95

    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung WF")
    destination = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="RK-WF", capacity=120
    )
    placement = transfer_incubation_to_kumbung(
        tenant=tenant, rack_lot_id=first.pk, destination_rack_id=destination.pk,
        quantity=40,
    )
    first.refresh_from_db()
    assert placement.quantity == 40
    assert first.available_count == 55

    second_placement = transfer_incubation_to_kumbung(
        tenant=tenant, rack_lot_id=first.pk, destination_rack_id=destination.pk,
        quantity=10,
    )
    first.refresh_from_db()
    assert second_placement.quantity == 10
    assert first.available_count == 45
    assert destination.stock_lots.count() == 2

    afkir = record_baglog_afkir(
        tenant=tenant, rack_lot_id=placement.pk, quantity=5, user=owner, reason="Tidak produktif"
    )
    placement.refresh_from_db()
    assert afkir.quantity == 5
    assert placement.remaining_count == 35

    harvest = record_harvest_for_kumbung_rack(
        tenant=tenant, rack_id=destination.pk, variety_id=variety.pk,
        quantity_kg=Decimal("2.5"), user=owner,
    )
    assert harvest.kumbung_rack_id == destination.pk
    second_harvest = record_harvest_for_kumbung_rack(
        tenant=tenant, rack_id=destination.pk, variety_id=variety.pk,
        quantity_kg=Decimal("1.25"), harvest_date=timezone.localdate(), user=owner,
    )
    assert second_harvest.harvest_date == harvest.harvest_date
    harvests = HarvestRecord.objects.filter(tenant=tenant, kumbung_rack=destination)
    total_harvest = harvests.aggregate(total=Sum("quantity_kg"))["total"]
    assert harvests.count() == 2
    assert total_harvest == Decimal("3.7500")


def test_satu_alokasi_inokulasi_dapat_dibagi_ke_beberapa_rak_inkubasi(tenant):
    today = timezone.localdate()
    variety = Variety.objects.create(tenant=tenant, name="Tiram Split", code="tiram-split")
    allocation = _allocation(tenant, variety, _seed_material(tenant), today, "04", 100)
    first = IncubationRack.objects.create(tenant=tenant, name="INK-S1")
    second = IncubationRack.objects.create(tenant=tenant, name="INK-S2")
    place_inoculation_on_incubation_rack(
        tenant=tenant, rack_id=first.pk, allocation_id=allocation.pk, quantity=40
    )
    place_inoculation_on_incubation_rack(
        tenant=tenant, rack_id=second.pk, allocation_id=allocation.pk, quantity=60
    )
    with pytest.raises(ValueError, match="sisa lot"):
        place_inoculation_on_incubation_rack(
            tenant=tenant, rack_id=first.pk, allocation_id=allocation.pk, quantity=1
        )



def test_rack_tidak_ready_jika_spread_tanggal_inokulasi_melebihi_tujuh_hari(tenant):
    today = timezone.localdate()
    variety = Variety.objects.create(tenant=tenant, name="Tiram Range", code="tiram-range")
    seed = _seed_material(tenant)
    rack = IncubationRack.objects.create(tenant=tenant, name="INK-RANGE")
    allocations = [
        _allocation(tenant, variety, seed, today - timedelta(days=8), "05"),
        _allocation(tenant, variety, seed, today, "06"),
    ]
    lots = [
        place_inoculation_on_incubation_rack(
            tenant=tenant, rack_id=rack.pk, allocation_id=item.pk, quantity=100,
        )
        for item in allocations
    ]
    for lot in lots:
        complete_incubation_lot(tenant=tenant, rack_lot_id=lot.pk, end_date=today)
    readiness = incubation_rack_readiness(rack)
    assert readiness["ready"] is False
    assert readiness["spread_days"] == 8
    assert not RackTransferReadyNotification.objects.filter(rack=rack).exists()
