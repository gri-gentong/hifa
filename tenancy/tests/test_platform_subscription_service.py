from datetime import timedelta

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tenancy.models import (
    Feature,
    Membership,
    Plan,
    PlanFeature,
    Subscription,
    Tenant,
    TenantAuditLog,
    TenantFeatureAddon,
)
from tenancy.services import (
    OPEN_SUBSCRIPTION_STATUSES,
    change_subscription,
    enabled_feature_codes,
    expire_due_subscriptions,
    feature_enabled,
    nav_cache_key,
)

pytestmark = pytest.mark.django_db


def test_latest_subscription_mengikuti_urutan_terbaru_termasuk_status_tertutup(tenant, plan):
    cancelled = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.CANCELLED,
        started_at=timezone.now() + timedelta(days=1),
    )
    assert tenant.latest_subscription == cancelled
    assert tenant.current_subscription.plan == plan

    kosong = Tenant.objects.create(name="Tanpa Langganan", slug="tanpa-langganan")
    assert kosong.latest_subscription is None


def test_change_subscription_paket_sama_memperbarui_baris_di_tempat(tenant, plan):
    original = tenant.current_subscription
    expires = timezone.now() + timedelta(days=10)
    hasil = change_subscription(
        tenant,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=expires,
        auto_renew=True,
    )
    assert hasil.pk == original.pk
    assert tenant.subscriptions.count() == 1
    assert hasil.expires_at == expires
    assert hasil.auto_renew is True
    assert hasil.status == "active"


def test_change_subscription_menutup_baris_terbuka_lama_saat_paket_sama(tenant, plan):
    latest = tenant.current_subscription
    older = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.PAST_DUE,
        started_at=timezone.now() - timedelta(days=2),
    )
    hasil = change_subscription(tenant, plan=plan, status=Subscription.Status.ACTIVE)
    assert hasil.pk == latest.pk
    older.refresh_from_db()
    latest.refresh_from_db()
    assert older.status == "cancelled"
    assert latest.status == "active"


def test_change_subscription_ganti_paket_menutup_lama_dan_membuat_baris_baru(tenant, plan):
    original = tenant.current_subscription
    basic = Plan.objects.create(code="basic", name="Basic", max_users=2)
    hasil = change_subscription(
        tenant,
        plan=basic,
        status=Subscription.Status.ACTIVE,
        auto_renew=True,
    )
    assert hasil.pk != original.pk
    assert hasil.plan == basic
    assert hasil.auto_renew is True
    original.refresh_from_db()
    assert original.status == "cancelled"
    assert tenant.subscriptions.count() == 2


def test_change_subscription_mengaktifkan_kembali_langganan_kedaluwarsa_membuat_baris_penerus(
    tenant, plan
):
    expired = tenant.current_subscription
    expired.status = Subscription.Status.EXPIRED
    expired.save(update_fields=["status"])
    hasil = change_subscription(tenant, plan=plan, status=Subscription.Status.TRIALING)
    assert hasil.pk != expired.pk
    assert hasil.status == "trialing"
    expired.refresh_from_db()
    assert expired.status == "expired"
    assert tenant.subscriptions.count() == 2


def test_change_subscription_menginvalidasi_cache_menu(tenant, plan, user):
    key = nav_cache_key(user.pk, tenant.pk)
    cache.set(key, ["sales"])
    change_subscription(tenant, plan=plan, status=Subscription.Status.ACTIVE)
    assert cache.get(key) is None


def test_expire_due_subscriptions_menandai_terbuka_lewat_dan_tidak_menyentuh_lainnya(
    tenant, plan
):
    now = timezone.now()
    due_active = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=now - timedelta(hours=1),
    )
    due_trialing = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.TRIALING,
        expires_at=now - timedelta(minutes=1),
    )
    due_past_due = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.PAST_DUE,
        expires_at=now,
    )
    future = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=now + timedelta(days=1),
    )
    no_expiry = tenant.current_subscription
    cancelled = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.CANCELLED,
        expires_at=now - timedelta(days=1),
    )
    already_expired = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.EXPIRED,
        expires_at=now - timedelta(days=1),
    )

    count = expire_due_subscriptions(now=now)
    assert count == 3

    for sub in (due_active, due_trialing, due_past_due):
        sub.refresh_from_db()
        assert sub.status == "expired"
    for sub, expected in (
        (future, "active"),
        (no_expiry, "active"),
        (cancelled, "cancelled"),
        (already_expired, "expired"),
    ):
        sub.refresh_from_db()
        assert sub.status == expected

    assert expire_due_subscriptions(now=now) == 0

    audit = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        action=TenantAuditLog.Action.UPDATE,
        object_type="tenancy.subscription",
        object_id=str(due_active.pk),
        after__status="expired",
    )
    assert audit.exists()
    others = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        action=TenantAuditLog.Action.UPDATE,
        object_type="tenancy.subscription",
        object_id=str(due_trialing.pk),
        after__status="expired",
    )
    assert others.exists()


def test_expire_due_subscriptions_menginvalidasi_cache_dan_bisa_dibatasi_tenant(
    tenant, plan, user
):
    tenant_kedua = Tenant.objects.create(
        name="Kedua", slug="kedua", status=Tenant.Status.ACTIVE
    )
    Membership.objects.create(
        user=user, tenant=tenant_kedua, role=Membership.Role.OWNER
    )
    now = timezone.now()
    Subscription.objects.create(
        tenant=tenant_kedua,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=now - timedelta(hours=1),
    )
    cache_key_tenant = nav_cache_key(user.pk, tenant.pk)
    cache_key_kedua = nav_cache_key(user.pk, tenant_kedua.pk)
    cache.set(cache_key_tenant, ["x"])
    cache.set(cache_key_kedua, ["x"])

    assert expire_due_subscriptions(tenant=tenant_kedua) == 1
    assert cache.get(cache_key_kedua) is None
    assert cache.get(cache_key_tenant) == ["x"]
    assert tenant.current_subscription is not None

    fixture_sub = tenant.current_subscription
    fixture_sub.expires_at = now - timedelta(hours=1)
    fixture_sub.save(update_fields=["expires_at"])
    assert expire_due_subscriptions() >= 1
    assert cache.get(cache_key_tenant) is None
    assert feature_enabled(tenant, "sales") is False


def test_expire_due_subscriptions_addon_tidak_diproses(tenant, features):
    ends_at = timezone.now() - timedelta(days=1)
    addon = TenantFeatureAddon.objects.create(
        tenant=tenant,
        feature=features["iot"],
        is_enabled=True,
        ends_at=ends_at,
    )
    expire_due_subscriptions()
    addon.refresh_from_db()
    assert addon.is_enabled is True
    assert addon.ends_at == ends_at
    assert OPEN_SUBSCRIPTION_STATUSES == (
        Subscription.Status.ACTIVE,
        Subscription.Status.TRIALING,
        Subscription.Status.PAST_DUE,
    )


def test_enabled_feature_codes_mengambil_entitlement_dalam_dua_query(tenant, plan, features):
    extra_features = [
        Feature.objects.create(code=f"extra-{index}", name=f"Fitur ekstra {index}")
        for index in range(20)
    ]
    PlanFeature.objects.bulk_create(
        [PlanFeature(plan=plan, feature=feature) for feature in extra_features]
    )
    TenantFeatureAddon.objects.create(
        tenant=tenant, feature=features["iot"], is_enabled=True
    )

    all_features = [*features.values(), *extra_features]
    with CaptureQueriesContext(connection) as queries:
        enabled = enabled_feature_codes(tenant, all_features)

    assert len(queries) == 2
    assert {"dashboard", "sales", "iot", "extra-0", "extra-19"} <= enabled
    assert "unknown-feature" not in enabled
\n
