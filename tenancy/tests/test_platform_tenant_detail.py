from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from tenancy.models import Plan, Subscription, Tenant, TenantFeatureAddon

pytestmark = pytest.mark.django_db


def test_tenant_detail_hanya_staf_dan_404(client, tenant, user, staff_user):
    url = reverse("tenant-detail", args=[tenant.pk])
    client.force_login(user)
    assert client.get(url).status_code == 302

    client.force_login(staff_user)
    missing_id = Tenant.objects.order_by("-pk").first().pk + 999
    assert client.get(reverse("tenant-detail", args=[missing_id])).status_code == 404
    assert client.get(url).status_code == 200


def test_tenant_detail_menampilkan_profil_riwayat_addon_anggota_dan_audit(
    client, staff_user, tenant, user, plan, features
):
    basic = Plan.objects.create(code="basic", name="Basic", max_users=2)
    old = tenant.current_subscription
    old.status = Subscription.Status.CANCELLED
    old.started_at = timezone.now() - timedelta(days=10)
    old.save(update_fields=["status", "started_at"])
    expires = timezone.now() + timedelta(days=20)
    Subscription.objects.create(
        tenant=tenant,
        plan=basic,
        status=Subscription.Status.ACTIVE,
        expires_at=expires,
        auto_renew=True,
    )
    TenantFeatureAddon.objects.create(
        tenant=tenant,
        feature=features["iot"],
        is_enabled=True,
        starts_at=timezone.now() - timedelta(days=1),
        ends_at=timezone.now() + timedelta(days=10),
        price=Decimal("75000.50"),
    )
    client.force_login(staff_user)

    response = client.get(reverse("tenant-detail", args=[tenant.pk]))
    html = response.content.decode()

    assert response.status_code == 200
    for text in (
        "Detail Tenant", tenant.name, tenant.slug, "Profil dan kontak", user.email,
        "Pemilik", "Riwayat langganan", "Pro", "Basic", "Dibatalkan", "Aktif",
        "Add-on tenant", "Monitor IoT", "75.001", "Anggota tenant", "Audit terbaru",
        "Waktu", "Pelaku", "Aksi", "Objek", "Sumber", "Kelola add-on",
        "Kembali ke Admin Tenant", "module-tabs", "page-header", "signal-strip",
        "record-table",
    ):
        assert text in html
    assert reverse("tenant-features", args=[tenant.pk]) in html
    assert reverse("tenant-admin") in html
    assert 'aria-current="page"' in html
    assert 'data-label="Paket"' in html
    assert 'data-label="Status"' in html
    assert 'data-label="Email"' in html
    assert 'data-label="Harga"' in html
    assert 'data-label="Pelaku"' in html
    assert html.index("Basic") < html.index("Pro")
    assert (
        f'<p class="page-header__description">{tenant.name} ({tenant.slug})</p>'
        in html
    )
    assert response.context["latest_subscription"].plan == basic


def test_tenant_detail_menormalkan_langganan_kedaluwarsa_saat_dibuka(
    client, staff_user, tenant
):
    subscription = tenant.current_subscription
    subscription.expires_at = timezone.now() - timedelta(hours=1)
    subscription.save(update_fields=["expires_at"])
    client.force_login(staff_user)

    response = client.get(reverse("tenant-detail", args=[tenant.pk]))

    assert response.status_code == 200
    subscription.refresh_from_db()
    assert subscription.status == Subscription.Status.EXPIRED
    assert response.context["latest_subscription"].status == Subscription.Status.EXPIRED
    assert "Kedaluwarsa" in response.content.decode()


def test_tenant_detail_tanpa_data_menampilkan_empty_state(client, staff_user):
    tenant = Tenant.objects.create(name="Kosong", slug="kosong")
    client.force_login(staff_user)

    response = client.get(reverse("tenant-detail", args=[tenant.pk]))
    html = response.content.decode()

    assert response.status_code == 200
    assert "Tanpa batas" in html
    assert html.count("empty-state") >= 3
