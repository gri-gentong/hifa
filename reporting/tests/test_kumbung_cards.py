from datetime import date
from decimal import Decimal

import pytest

from production.models import (
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
)
from reporting.kumbung import build_kumbung_cards
from reporting.tests.helpers import ChainFactory

pytestmark = pytest.mark.django_db


def _stock(tenant, owner, rack, variety_name, *, quantity, remaining):
    allocation = ChainFactory(tenant, owner).chain(
        baglog_count=quantity, variety_name=variety_name
    )
    incubation_rack, _ = IncubationRack.objects.get_or_create(
        tenant=tenant, name="Rak Inkubasi Kartu"
    )
    lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=incubation_rack,
        inoculation_allocation=allocation,
        quantity=quantity,
        incubation_start=date(2026, 1, 1),
    )
    rack_lot = KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        incubation_lot=lot,
        quantity=quantity,
        remaining_count=remaining,
    )
    return rack_lot, allocation.variety


def test_build_kumbung_cards_aggregates_racks_all_time_and_isolates_tenant(
    tenant, owner, other_tenant
):
    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung A")
    rack_one = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=100
    )
    rack_two = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 2", capacity=100
    )
    putih_one, putih = _stock(
        tenant, owner, rack_one, "Tiram Putih", quantity=80, remaining=50
    )
    putih_two, _ = _stock(
        tenant, owner, rack_two, "Tiram Putih", quantity=20, remaining=20
    )
    kuning, kuning_variety = _stock(
        tenant, owner, rack_one, "Tiram Kuning", quantity=40, remaining=40
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=putih,
        kumbung_rack=rack_one,
        harvest_date=date(2025, 11, 1),
        quantity_kg=Decimal("12.5"),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=putih,
        kumbung_rack=rack_two,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("7.5"),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=kuning_variety,
        kumbung_rack=rack_one,
        harvest_date=date(2026, 12, 16),
        quantity_kg=Decimal("2"),
    )

    inactive = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Nonaktif", is_active=False
    )
    inactive_rack = KumbungRack.objects.create(
        tenant=tenant, kumbung=inactive, name="Rak Mati", capacity=10
    )
    _stock(tenant, owner, inactive_rack, "Tiram Nonaktif", quantity=10, remaining=10)
    Kumbung.objects.create(tenant=other_tenant[0], name="Kumbung Tenant Lain")

    cards = build_kumbung_cards(tenant)

    assert [card.kumbung_name for card in cards] == ["Kumbung A"]
    card = cards[0]
    assert card.kumbung_id == kumbung.pk
    assert [
        (row.variety_name, row.active_baglog_count, row.total_baglog_count)
        for row in card.varieties
    ] == [
        ("Tiram Kuning", 40, 40),
        ("Tiram Putih", 70, 100),
    ]
    assert card.varieties[0].harvest_kg == Decimal("2")
    assert card.varieties[0].kg_per_baglog == Decimal("0.05")
    assert card.varieties[1].harvest_kg == Decimal("20")
    assert card.varieties[1].kg_per_baglog == Decimal("0.2")
    assert card.active_baglog_count == 110
    assert card.total_baglog_count == 140
    assert card.harvest_kg == Decimal("22")
    # 22/140 tidak berakhir: rata-rata dibulatkan 4 desimal (satuan kg)
    assert card.kg_per_baglog == Decimal("0.1571")
    assert putih_one.rack_id == rack_one.pk
    assert putih_two.rack_id == rack_two.pk
    assert kuning.rack_id == rack_one.pk


def test_build_kumbung_cards_keeps_empty_active_kumbung(tenant, other_tenant):
    Kumbung.objects.create(tenant=tenant, name="Kumbung Kosong")
    Kumbung.objects.create(tenant=tenant, name="Kumbung Mati", is_active=False)
    Kumbung.objects.create(tenant=other_tenant[0], name="Kumbung Lain")

    cards = build_kumbung_cards(tenant)

    assert len(cards) == 1
    assert cards[0].kumbung_name == "Kumbung Kosong"
    assert cards[0].varieties == []
    assert cards[0].active_baglog_count == 0
    assert cards[0].harvest_kg == Decimal("0")
    assert cards[0].kg_per_baglog == Decimal("0")
