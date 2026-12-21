from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material, MaterialBalance, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from pricing.models import PriceSnapshot
from production.models import Variety
from tenancy.models import Membership

pytestmark = pytest.mark.django_db


def _material(tenant, name="Tali Rafia"):
    unit = ensure_default_units(tenant)["kg"]
    material = Material.objects.create(
        tenant=tenant,
        name=name,
        unit=unit,
        minimum_stock=Decimal("1"),
    )
    MaterialBalance.objects.create(material=material)
    return material


def test_koreksi_harga_material_lewat_view_dengan_pratinjau_dan_hak_akses(
    client, tenant, owner, make_member
):
    material = _material(tenant)
    opening = post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("3000"),
        unit_cost=Decimal("18000"),
        note="Saldo awal",
        user=owner,
    )
    client.force_login(owner)

    list_response = client.get(reverse("material-list"))
    assert list_response.status_code == 200
    list_html = list_response.content.decode()
    assert (
        reverse("pricing-history", args=["inventory", "material", material.pk])
        in list_html
    )
    assert reverse("material-price-correction", args=[material.pk]) in list_html

    url = reverse("material-price-correction", args=[material.pk])
    form_response = client.get(url, {"movement": opening.pk})
    assert form_response.status_code == 200
    html = form_response.content.decode()
    assert 'data-open-on-load="true"' in html
    assert "Koreksi harga" in html

    preview_response = client.post(
        url,
        {
            "movement": opening.pk,
            "new_unit_cost": "180",
            "reason": "Salah ketik harga saldo awal",
            "action": "preview",
        },
    )
    assert preview_response.status_code == 200
    preview_html = preview_response.content.decode()
    assert "Koreksi input/typo" in preview_html
    assert "Rp 54.000.000" in preview_html
    assert "Rp 540.000" in preview_html
    assert "Ekuitas saldo awal (3290)" in preview_html
    balance = MaterialBalance.objects.get(material=material)
    assert balance.inventory_value == Decimal("54000000")

    missing_reason = client.post(
        url,
        {
            "movement": opening.pk,
            "new_unit_cost": "180",
            "reason": "",
            "action": "preview",
        },
    )
    assert missing_reason.status_code == 200
    assert "Alasan koreksi" in missing_reason.content.decode()

    apply_response = client.post(
        url,
        {
            "movement": opening.pk,
            "new_unit_cost": "180",
            "reason": "Salah ketik harga saldo awal",
            "action": "apply",
        },
        follow=True,
    )
    assert apply_response.status_code == 200
    history_html = apply_response.content.decode()
    assert "Riwayat Harga Tali Rafia" in history_html
    assert "Koreksi input" in history_html
    assert "Rp 540.000" in history_html
    balance.refresh_from_db()
    assert balance.inventory_value == Decimal("540000")
    assert balance.average_unit_cost == Decimal("180")
    assert "Rp 540.000" in history_html
    assert PriceSnapshot.objects.filter(
        tenant=tenant, event_type=PriceSnapshot.EventType.INPUT_CORRECTION
    ).count() == 1

    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    assert client.get(url).status_code == 403
    assert client.post(
        url,
        {
            "movement": opening.pk,
            "new_unit_cost": "200",
            "reason": "Tidak boleh",
            "action": "apply",
        },
    ).status_code == 403
    history = client.get(
        reverse("pricing-history", args=["inventory", "material", material.pk])
    )
    assert history.status_code == 200
    assert "Catat perubahan harga pasar" not in history.content.decode()


def test_riwayat_harga_filter_dan_isolasi_tenant(
    client, tenant, other_tenant, owner, features
):
    material = _material(tenant)
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("2"),
        unit_cost=Decimal("1000"),
        user=owner,
    )
    client.force_login(owner)
    url = reverse("pricing-history", args=["inventory", "material", material.pk])
    response = client.get(url)
    assert response.status_code == 200
    html = response.content.decode()
    assert "Riwayat Harga" in html
    assert "Saldo awal" in html

    filtered = client.get(url, {"event": "opening", "peran": "actual_cost"})
    assert filtered.status_code == 200
    assert "Saldo awal" in filtered.content.decode()

    other, other_owner = other_tenant
    other_material = _material(other, "Rahasia Lain")
    client.force_login(other_owner)
    assert client.get(url).status_code == 404
    assert client.get(
        reverse("pricing-history", args=["inventory", "material", other_material.pk])
    ).status_code == 200

    client.force_login(owner)
    features["stock"].is_active = False
    features["stock"].save(update_fields=["is_active"])
    assert client.get(url).status_code == 403


def test_harga_pasar_jenis_jamur_lewat_view_dan_tampil_di_daftar(
    client, tenant, owner, make_member
):
    variety = Variety.objects.create(tenant=tenant, name="Tiram Putih", code="tiram-putih")
    client.force_login(owner)
    market_url = reverse("pricing-market-price", args=["production", "variety", variety.pk])
    response = client.get(market_url)
    assert response.status_code == 200
    html = response.content.decode()
    assert "Catat Harga Pasar" in html
    assert "Nilai persediaan, biaya rata-rata tertimbang, dan jurnal tidak berubah" in html

    posted = client.post(
        market_url,
        {
            "amount": "15.000",
            "effective_date": timezone.localdate().isoformat(),
            "reason": "Harga pasar jamur segar naik",
        },
    )
    assert posted.status_code == 302
    assert posted.url == reverse("production-variety-list")
    snapshot = PriceSnapshot.objects.get(tenant=tenant, object_id=variety.pk)
    assert snapshot.amount == Decimal("15000")
    assert snapshot.event_type == PriceSnapshot.EventType.MARKET_CHANGE

    list_response = client.get(reverse("production-variety-list"))
    assert list_response.status_code == 200
    list_html = list_response.content.decode()
    assert "Rp 15.000" in list_html
    assert reverse("pricing-history", args=["production", "variety", variety.pk]) in list_html

    history = client.get(
        reverse("pricing-history", args=["production", "variety", variety.pk])
    )
    assert history.status_code == 200
    history_html = history.content.decode()
    assert "Harga pasar jamur segar naik" in history_html
    assert "Rp 15.000" in history_html

    invalid = client.post(
        market_url,
        {
            "amount": "15.000",
            "effective_date": timezone.localdate().isoformat(),
            "reason": "",
        },
    )
    assert invalid.status_code == 200
    assert "Alasan perubahan harga wajib diisi" in invalid.content.decode()

    operator = make_member("operator2@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    assert client.get(market_url).status_code == 403


def test_harga_pasar_material_lewat_view_dan_isolasi_tenant(
    client, tenant, other_tenant, owner
):
    material = _material(tenant, "Tali Rafia")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("6"),
        unit_cost=Decimal("180"),
        user=owner,
    )
    client.force_login(owner)
    market_url = reverse("pricing-market-price", args=["inventory", "material", material.pk])
    response = client.post(
        market_url,
        {
            "amount": "250",
            "effective_date": timezone.localdate().isoformat(),
            "reason": "Harga pasar naik",
        },
    )
    assert response.status_code == 302
    material.refresh_from_db()
    assert material.unit_price == Decimal("250")
    balance = MaterialBalance.objects.get(material=material)
    assert balance.inventory_value == Decimal("1080")

    other, other_owner = other_tenant
    client.force_login(other_owner)
    assert client.get(market_url).status_code == 404
    assert client.post(
        market_url,
        {
            "amount": "999",
            "effective_date": timezone.localdate().isoformat(),
            "reason": "Lintas tenant",
        },
    ).status_code == 404
    assert material.unit_price == Decimal("250")
