from decimal import Decimal

import pytest
from django.urls import reverse

from inventory.models import Material, MaterialMovement
from inventory.services import post_material_movement
from production.models import BibitProduct, Variety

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
    assert [card["filial"] for card in summary] == ["F0", "F1", "F2"]
    assert [[item["variety"].name for item in card["items"]] for card in summary] == [
        ["Tiram Putih"], ["Tiram Putih"], ["Tiram Putih"]
    ]
    assert all(
        item["stock"] == Decimal("0")
        and item["unit_name"] == "Botol"
        for card in summary
        for item in card["items"]
    )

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
    f2_card = next(card for card in response.context["bibit_summary"] if card["filial"] == "F2")
    assert [item["stock"] for item in f2_card["items"]] == [Decimal("4")]


def test_kartu_bibit_memuat_semua_jenis_jamur_aktif_dan_fallback_produk_hilang(
    client, tenant, owner
):
    client.force_login(owner)
    kedua = Variety.objects.create(tenant=tenant, name="Jamur Kuping", code="jamur-kuping")
    Variety.objects.create(tenant=tenant, name="Tiram Putih", code="tiram-putih")
    Variety.objects.create(
        tenant=tenant, name="Tidak Aktif", code="tidak-aktif", is_active=False
    )
    product = BibitProduct.objects.get(tenant=tenant, variety=kedua, filial="F1")
    post_material_movement(
        tenant=tenant,
        material_id=product.material_id,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("2"),
        unit_cost=Decimal("1000"),
        note="Saldo awal",
        user=owner,
    )
    BibitProduct.objects.filter(tenant=tenant, variety=kedua, filial="F0").delete()

    response = client.get(reverse("material-list"))
    html = response.content.decode()
    summary = response.context["bibit_summary"]

    assert [card["filial"] for card in summary] == ["F0", "F1", "F2"]
    assert html.count('data-bibit-filial="') == 3
    summary_html = html.split("Ringkasan bibit per jenis jamur", 1)[1].split(
        "</section>", 1
    )[0]
    assert "Tidak Aktif" not in summary_html
    for card in summary:
        assert [item["variety"].name for item in card["items"]] == [
            "Jamur Kuping",
            "Tiram Putih",
        ]
    f0_card = next(card for card in summary if card["filial"] == "F0")
    assert f0_card["items"][0]["material"] is None
    assert f0_card["items"][0]["stock"] == Decimal("0")
    assert f0_card["items"][0]["unit_name"] == "Botol"
    f1_card = next(card for card in summary if card["filial"] == "F1")
    assert [item["stock"] for item in f1_card["items"]] == [
        Decimal("2"),
        Decimal("0"),
    ]
