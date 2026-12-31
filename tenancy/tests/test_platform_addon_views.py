from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from tenancy.models import Feature, Subscription, TenantFeatureAddon
from tenancy.services import feature_enabled

pytestmark = pytest.mark.django_db


def test_form_addon_menyimpan_tanggal_harga_dan_toggle_tidak_mereset_starts_at(
    client, staff_user, tenant, features
):
    client.force_login(staff_user)
    url = reverse("tenant-features", args=[tenant.pk])
    start = "2027-01-10"
    end = "2027-01-20"
    response = client.post(
        url,
        {
            "feature_id": features["iot"].pk,
            "is_enabled": "on",
            "starts_at": start,
            "ends_at": end,
            "price": "25000",
        },
    )
    assert response.status_code == 302
    addon = TenantFeatureAddon.objects.get(tenant=tenant, feature=features["iot"])
    local_start = timezone.localtime(addon.starts_at)
    local_end = timezone.localtime(addon.ends_at)
    assert (local_start.date().isoformat(), local_start.time().isoformat()) == (start, "00:00:00")
    assert (local_end.date().isoformat(), local_end.time().isoformat()) == (end, "23:59:59")
    assert addon.price == Decimal("25000")
    assert addon.is_enabled is True
    assert feature_enabled(tenant, "iot") is False

    original_starts = addon.starts_at
    response = client.post(
        url,
        {"feature_id": features["iot"].pk, "starts_at": start, "ends_at": end, "price": "25000"},
    )
    assert response.status_code == 302
    addon.refresh_from_db()
    assert addon.is_enabled is False
    assert addon.starts_at == original_starts

    response = client.post(url, {"feature_id": features["iot"].pk})
    assert response.status_code == 200
    assert "wajib diisi" in response.content.decode().lower()
    addon.refresh_from_db()
    assert addon.is_enabled is False
    assert addon.starts_at == original_starts


def test_addon_rentang_terbalik_ditolak_dan_dialog_dibuka(
    client, staff_user, tenant, features
):
    client.force_login(staff_user)
    response = client.post(
        reverse("tenant-features", args=[tenant.pk]),
        {
            "feature_id": features["iot"].pk,
            "is_enabled": "on",
            "starts_at": "2027-02-01",
            "ends_at": "2027-01-31",
            "price": "1000",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Tanggal berakhir tidak boleh mendahului tanggal mulai." in html
    assert f'id="addon-template-{features["iot"].pk}"' in html
    assert 'data-open-on-load="true"' in html
    assert not TenantFeatureAddon.objects.filter(tenant=tenant, feature=features["iot"]).exists()


def test_addon_invalid_di_halaman_lanjut_menampilkan_modal_target(
    client, staff_user, tenant, features
):
    for index in range(10):
        Feature.objects.create(
            code=f"aaa-addon-{index:02d}",
            name=f"AAA Add-on {index:02d}",
            is_addon=True,
            sort_order=0,
        )
    client.force_login(staff_user)

    response = client.post(
        reverse("tenant-features", args=[tenant.pk]),
        {"feature_id": features["iot"].pk},
    )
    html = response.content.decode()

    assert response.status_code == 200
    assert response.context["page_obj"].number == 2
    assert f'id="addon-template-{features["iot"].pk}"' in html
    assert 'data-open-on-load="true"' in html
    assert "wajib diisi" in html.lower()


def test_addon_status_efektif_tampil_dan_gating_mengikuti_tanggal(
    client, staff_user, tenant, features
):
    now = timezone.now()
    scheduled = Feature.objects.create(
        code="scheduled-addon", name="Add-on Terjadwal", is_addon=True
    )
    expired = Feature.objects.create(
        code="expired-addon", name="Add-on Kedaluwarsa", is_addon=True
    )
    inactive = Feature.objects.create(
        code="inactive-addon", name="Add-on Nonaktif", is_addon=True
    )
    TenantFeatureAddon.objects.create(
        tenant=tenant,
        feature=features["iot"],
        is_enabled=True,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=1),
    )
    TenantFeatureAddon.objects.create(
        tenant=tenant, feature=scheduled, is_enabled=True, starts_at=now + timedelta(days=1)
    )
    TenantFeatureAddon.objects.create(
        tenant=tenant,
        feature=expired,
        is_enabled=True,
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(hours=1),
    )
    TenantFeatureAddon.objects.create(
        tenant=tenant, feature=inactive, is_enabled=False, starts_at=now - timedelta(days=1)
    )
    client.force_login(staff_user)

    response = client.get(reverse("tenant-features", args=[tenant.pk]))
    statuses = {row["feature"].code: row["grant_status"] for row in response.context["catalog"]}

    assert response.status_code == 200
    assert statuses["iot"] == "active"
    assert statuses["scheduled-addon"] == "scheduled"
    assert statuses["expired-addon"] == "expired"
    assert statuses["inactive-addon"] == "inactive"
    assert feature_enabled(tenant, "iot") is True
    assert feature_enabled(tenant, "scheduled-addon") is False
    assert feature_enabled(tenant, "expired-addon") is False
    assert feature_enabled(tenant, "inactive-addon") is False
    assert "Terjadwal" in response.content.decode()
    assert "Kedaluwarsa" in response.content.decode()


def test_tenant_features_menormalkan_langganan_kedaluwarsa(client, staff_user, tenant):
    subscription = tenant.current_subscription
    subscription.expires_at = timezone.now() - timedelta(hours=1)
    subscription.save(update_fields=["expires_at"])
    client.force_login(staff_user)

    response = client.get(reverse("tenant-features", args=[tenant.pk]))

    assert response.status_code == 200
    subscription.refresh_from_db()
    assert subscription.status == Subscription.Status.EXPIRED
