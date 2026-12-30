from datetime import date
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.urls import reverse

from production.models import (
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
)
from reporting.tests.helpers import ChainFactory
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db


def _card_data(tenant, owner, name="Kumbung A"):
    kumbung = Kumbung.objects.create(tenant=tenant, name=name)
    rack = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=100
    )
    allocation = ChainFactory(tenant, owner).chain(baglog_count=100)
    incubation_rack = IncubationRack.objects.create(
        tenant=tenant, name="Rak Inkubasi Dashboard"
    )
    lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=incubation_rack,
        inoculation_allocation=allocation,
        quantity=100,
        incubation_start=date(2026, 1, 1),
    )
    KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        incubation_lot=lot,
        quantity=100,
        remaining_count=70,
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=allocation.variety,
        kumbung_rack=rack,
        harvest_date=date(2025, 12, 1),
        quantity_kg=Decimal("15"),
    )
    return kumbung


def test_dashboard_shows_kumbung_yield_panel_and_isolates_tenant(
    client, tenant, owner, other_tenant
):
    _card_data(tenant, owner)
    _card_data(other_tenant[0], other_tenant[1], name="Kumbung Tenant Lain")
    client.force_login(owner)

    response = client.get(reverse("dashboard"))
    html = response.content.decode()

    assert response.status_code == 200
    assert 'data-panel-id="kumbung-yield"' in html
    assert 'data-panel-label="Hasil kumbung"' in html
    assert "Kumbung A" in html
    assert "Tiram Putih" in html
    assert "Kumbung Tenant Lain" not in html
    assert reverse("production-kumbung-list") in html
    card = response.context["kumbung_cards"][0]
    assert card.kumbung_name == "Kumbung A"
    assert card.varieties[0].active_baglog_count == 70
    assert card.varieties[0].harvest_kg == Decimal("15")


def test_dashboard_kumbung_panel_requires_production_and_reporting(
    client, tenant, owner, features, plan
):
    _card_data(tenant, owner)
    client.force_login(owner)
    assert (
        'data-panel-id="kumbung-yield"'
        in client.get(reverse("dashboard")).content.decode()
    )

    PlanFeature.objects.filter(feature=features["reporting"]).delete()
    cache.clear()
    assert (
        'data-panel-id="kumbung-yield"'
        not in client.get(reverse("dashboard")).content.decode()
    )

    PlanFeature.objects.create(plan=plan, feature=features["reporting"])
    cache.clear()
    PlanFeature.objects.filter(feature=features["production-baglog"]).delete()
    cache.clear()
    assert (
        'data-panel-id="kumbung-yield"'
        not in client.get(reverse("dashboard")).content.decode()
    )


def test_dashboard_kumbung_yield_average_is_rounded(client, tenant, owner):
    # Regresi: 22 kg / 140 baglog adalah pembagian yang tidak berakhir;
    # angka yang dirender harus dibulatkan, bukan 28 digit presisi penuh.
    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung A")
    rack = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=200
    )
    allocation = ChainFactory(tenant, owner).chain(baglog_count=140)
    incubation_rack = IncubationRack.objects.create(
        tenant=tenant, name="Rak Inkubasi Bulat"
    )
    lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=incubation_rack,
        inoculation_allocation=allocation,
        quantity=140,
        incubation_start=date(2026, 1, 1),
    )
    KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        incubation_lot=lot,
        quantity=140,
        remaining_count=140,
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=allocation.variety,
        kumbung_rack=rack,
        harvest_date=date(2025, 12, 1),
        quantity_kg=Decimal("22"),
    )
    client.force_login(owner)

    html = client.get(reverse("dashboard")).content.decode()

    assert "0,1571" in html
    assert "157142857" not in html


def test_dashboard_kumbung_panel_empty_state(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert "Belum ada Kumbung aktif." in response.content.decode()
