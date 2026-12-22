from decimal import Decimal

import pytest
from django.urls import reverse

from inventory.models import Material, MaterialMovement
from inventory.services import post_material_movement
from production.models import Variety

pytestmark = pytest.mark.django_db


def test_persediaan_menampilkan_peringatan_dan_ringkasan_bibit(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("material-list"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Pengaturan Usaha" in html
    assert reverse("business-settings") in html
    assert "Jenis jamur belum diatur" in html
    assert response.context["bibit_summary"] == []

    variety = Variety.objects.create(
        tenant=tenant, name="Tiram Putih", code="tiram-putih"
    )
    response = client.get(reverse("material-list"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Produksi Bibit" in html
    assert reverse("production-bibit") in html
    assert "Bibit Tiram Putih F2" in html
    summary = response.context["bibit_summary"]
    assert [(card["variety"].pk, card["filial"]) for card in summary] == [
        (variety.pk, "F0"),
        (variety.pk, "F1"),
        (variety.pk, "F2"),
    ]
    assert all(card["stock"] == Decimal("0") for card in summary)

    # Filter jenis bibit hanya menampilkan material filial tersebut di tabel.
    filtered = client.get(reverse("material-list"), {"jenis_bibit": "F2"})
    assert [
        item.name for item in filtered.context["materials"]
    ] == ["Bibit Tiram Putih F2"]

    f2 = Material.objects.get(tenant=tenant, name="Bibit Tiram Putih F2")
    post_material_movement(
        tenant=tenant,
        material_id=f2.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("4"),
        unit_cost=Decimal("2500"),
        note="Saldo awal F2",
        user=owner,
    )
    response = client.get(reverse("material-list"))
    html = response.content.decode()
    assert "Jenis jamur belum diatur" not in html
    assert "Stok Bibit F2 masih nol" not in html
    f2_card = next(
        card for card in response.context["bibit_summary"] if card["filial"] == "F2"
    )
    assert f2_card["stock"] == Decimal("4")
