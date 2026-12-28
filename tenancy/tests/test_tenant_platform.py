import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from tenancy.models import (
    Feature,
    Membership,
    Plan,
    Subscription,
    Tenant,
    TenantAuditLog,
    TenantFeatureAddon,
)
from tenancy.services import feature_enabled

pytestmark = pytest.mark.django_db
User = get_user_model()


def test_feature_enabled_inti_paket_addon_dan_kedaluwarsa(tenant, features, plan):
    assert feature_enabled(tenant, "dashboard") is True
    assert feature_enabled(tenant, "sales") is True
    assert feature_enabled(tenant, "audit-trail") is True
    assert feature_enabled(tenant, "iot") is False
    assert feature_enabled(tenant, "tidak-ada") is False
    assert feature_enabled(None, "dashboard") is False

    TenantFeatureAddon.objects.create(tenant=tenant, feature=features["iot"], is_enabled=True)
    assert feature_enabled(tenant, "iot") is True

    TenantFeatureAddon.objects.filter(tenant=tenant, feature=features["iot"]).update(
        ends_at=timezone.now() - timezone.timedelta(days=1)
    )
    assert feature_enabled(tenant, "iot") is False

    TenantFeatureAddon.objects.filter(tenant=tenant, feature=features["iot"]).update(
        ends_at=timezone.now() + timezone.timedelta(days=1)
    )
    assert feature_enabled(tenant, "iot") is True

    TenantFeatureAddon.objects.filter(tenant=tenant, feature=features["iot"]).update(is_enabled=False)
    assert feature_enabled(tenant, "iot") is False

    features["iot"].is_active = False
    features["iot"].save()
    TenantFeatureAddon.objects.filter(tenant=tenant, feature=features["iot"]).update(is_enabled=True)
    assert feature_enabled(tenant, "iot") is False
    features["iot"].is_active = True
    features["iot"].save()

    Subscription.objects.filter(tenant=tenant).update(expires_at=timezone.now() - timezone.timedelta(days=1))
    assert feature_enabled(tenant, "sales") is False
    plan.is_active = False
    plan.save()
    Subscription.objects.filter(tenant=tenant).update(expires_at=None)
    assert feature_enabled(tenant, "sales") is False


def test_tanpa_paket_hanya_fitur_inti(tenant, features):
    Subscription.objects.filter(tenant=tenant).delete()
    assert feature_enabled(tenant, "dashboard") is True
    assert feature_enabled(tenant, "audit-trail") is False


def test_audit_append_only_dan_terbentuk_otomatis(tenant, user):
    entry = TenantAuditLog.objects.filter(tenant_key=tenant.pk).first()
    assert entry is not None
    with pytest.raises(ValidationError):
        entry.delete()
    with pytest.raises(ValidationError):
        TenantAuditLog.objects.filter(pk=entry.pk).update(action="delete")
    with pytest.raises(ValidationError):
        entry.save()
    with pytest.raises(ValidationError):
        TenantAuditLog.objects.all().delete()

    before = TenantAuditLog.objects.filter(tenant_key=tenant.pk).count()
    tenant.phone = "08123"
    tenant.save()
    assert TenantAuditLog.objects.filter(tenant_key=tenant.pk).count() == before + 1
    update_log = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk, action=TenantAuditLog.Action.UPDATE
    ).first()
    assert update_log.after["phone"] == "08123"
    assert "phone" in update_log.before


def test_dashboard_dan_akses_tenant_aktif(client, tenant, user):
    client.force_login(user)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Jamur Jaya" in html
    assert "Hari ini" in html
    assert "Pengguna tenant" in html
    assert "Riwayat perubahan" in html
    assert "Status singkat" not in html
    settings_html = client.get(reverse("business-settings")).content.decode()
    assert "Paket aktif" in settings_html
    assert "Pro" in settings_html


def test_pengguna_tanpa_tenant_mendapat_403_atau_redirect_staff(client, staff_user, user):
    client.force_login(user)
    # user tanpa tenant dan tanpa tenant pending -> 403
    Tenant.objects.all().delete()
    response = client.get(reverse("dashboard"))
    assert response.status_code == 403
    client.logout()
    client.force_login(staff_user)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 302
    assert response.url == reverse("tenant-admin")


def test_pilihan_tenant_dan_isolasi_tenant(client, user, plan):
    second = Tenant.objects.create(name="Tenant Dua", slug="tenant-dua", status=Tenant.Status.ACTIVE)
    Membership.objects.create(user=user, tenant=second, role=Membership.Role.OWNER)
    first = Tenant.objects.create(name="Tenant Satu", slug="tenant-satu", status=Tenant.Status.ACTIVE)
    Membership.objects.create(user=user, tenant=first, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=first, plan=plan, status=Subscription.Status.ACTIVE)
    Subscription.objects.create(tenant=second, plan=plan, status=Subscription.Status.ACTIVE)

    client.force_login(user)
    response = client.get(reverse("dashboard"))
    assert b"Tenant Dua" in response.content  # urut nama
    switched = client.post(reverse("select-tenant"), {"tenant_id": first.pk})
    assert switched.status_code == 302
    dashboard = client.get(reverse("dashboard"))
    assert "Tenant Satu" in dashboard.content.decode()
    # tenant lain tidak dapat diakses
    other_tenant = Tenant.objects.create(name="Asing", slug="asing", status=Tenant.Status.ACTIVE)
    forbidden = client.post(reverse("select-tenant"), {"tenant_id": other_tenant.pk})
    assert forbidden.status_code == 404


def test_anggota_dibuat_diubah_dan_proteksi_pemilik_terakhir(client, tenant, user, plan):
    client.force_login(user)
    response = client.post(
        reverse("member-create"),
        {
            "email": "operator@hifa",
            "role": Membership.Role.OPERATOR,
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )
    assert response.status_code == 302
    new_user = User.objects.get(email="operator@hifa")
    membership = Membership.objects.get(user=new_user, tenant=tenant)
    assert membership.invited_by == user
    assert membership.role == Membership.Role.OPERATOR

    response = client.post(
        reverse("member-update", args=[membership.pk]),
        {"role": Membership.Role.MANAGER, "is_active": "1"},
    )
    assert response.status_code == 302
    membership.refresh_from_db()
    assert membership.role == Membership.Role.MANAGER

    owner_membership = Membership.objects.get(user=user, tenant=tenant)
    response = client.post(
        reverse("member-update", args=[owner_membership.pk]),
        {"role": Membership.Role.ADMIN, "is_active": "1"},
    )
    assert response.status_code == 302
    owner_membership.refresh_from_db()
    assert owner_membership.role == Membership.Role.OWNER

    # batas max_users paket
    plan.max_users = 2
    plan.save()
    response = client.post(
        reverse("member-create"),
        {
            "email": "ketiga@hifa",
            "role": Membership.Role.VIEWER,
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )
    assert response.status_code == 200
    assert "Batas pengguna" in response.content.decode()


def test_anggota_bukan_admin_tidak_dapat_mengelola(client, tenant, user, plan):
    other = User.objects.create_user(email="operator@hifa", password="rahasia-kuat-123")
    Membership.objects.create(user=other, tenant=tenant, role=Membership.Role.OPERATOR)
    client.force_login(other)
    assert client.get(reverse("member-list")).status_code == 200
    assert client.get(reverse("member-create")).status_code == 403
    assert client.post(
        reverse("member-update", args=[Membership.objects.get(user=user, tenant=tenant).pk]),
        {"role": "viewer", "is_active": "1"},
    ).status_code == 403


def test_audit_trail_hak_akses_dan_filter(client, tenant, user, features):
    client.force_login(user)
    response = client.get(reverse("audit-trail"))
    assert response.status_code == 200
    assert "Riwayat Perubahan" in response.content.decode()
    assert client.get(reverse("audit-trail"), {"action": "create", "q": "Jamur"}).status_code == 200
    # nonaktifkan fitur lewat paket
    plan = tenant.current_subscription.plan
    plan.planfeature_set.filter(feature=features["audit"]).delete()
    cache = __import__("django.core.cache", fromlist=["cache"]).cache
    cache.clear()
    assert client.get(reverse("audit-trail")).status_code == 403


def test_platform_hanya_staf(client, tenant, user):
    client.force_login(user)
    assert client.get(reverse("tenant-admin")).status_code == 302
    assert client.get(reverse("feature-list")).status_code == 302
    assert client.get(reverse("plan-list")).status_code == 302
    assert client.get(reverse("tenant-features", args=[tenant.pk])).status_code == 302


def test_tinjau_tenant_menyetujui_dan_membuat_langganan(client, staff_user, plan):
    owner = User.objects.create_user(email="calon@hifa", password="rahasia-kuat-123")
    tenant = Tenant.objects.create(name="Calon", slug="calon", email=owner.email)
    Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)
    client.force_login(staff_user)
    response = client.post(
        reverse("tenant-review", args=[tenant.pk]),
        {"status": Tenant.Status.ACTIVE, "plan": plan.pk, "review_note": "Disetujui"},
    )
    assert response.status_code == 302
    tenant.refresh_from_db()
    assert tenant.status == Tenant.Status.ACTIVE
    assert tenant.reviewed_by == staff_user
    subscription = tenant.current_subscription
    assert subscription is not None
    assert subscription.plan == plan
    assert subscription.status == Subscription.Status.TRIALING

    # tanpa paket ditolak
    tenant2 = Tenant.objects.create(name="Calon Dua", slug="calon-dua")
    response = client.post(
        reverse("tenant-review", args=[tenant2.pk]), {"status": Tenant.Status.ACTIVE}
    )
    assert response.status_code == 200
    tenant2.refresh_from_db()
    assert tenant2.status == Tenant.Status.PENDING

    # ditolak
    response = client.post(
        reverse("tenant-review", args=[tenant2.pk]),
        {"status": Tenant.Status.REJECTED, "review_note": "Tidak lengkap"},
    )
    assert response.status_code == 302
    tenant2.refresh_from_db()
    assert tenant2.status == Tenant.Status.REJECTED


def test_tinjau_tenant_verifikasi_email_wajib(client, staff_user, plan, settings):
    settings.REGISTRATION_EMAIL_VERIFICATION_REQUIRED = True
    tenant = Tenant.objects.create(name="Belum Verif", slug="belum-verif")
    client.force_login(staff_user)
    response = client.post(
        reverse("tenant-review", args=[tenant.pk]), {"status": Tenant.Status.ACTIVE, "plan": plan.pk}
    )
    assert response.status_code == 200
    tenant.refresh_from_db()
    assert tenant.status == Tenant.Status.PENDING


def test_edit_tenant_dan_update_langganan(client, staff_user, tenant, plan, features):
    client.force_login(staff_user)
    response = client.post(
        reverse("tenant-edit", args=[tenant.pk]),
        {
            "name": "Jamur Jaya Baru",
            "slug": tenant.slug,
            "email": "usaha@hifa",
            "phone": "0812",
            "address": "Bogor",
        },
    )
    assert response.status_code == 302
    tenant.refresh_from_db()
    assert tenant.name == "Jamur Jaya Baru"

    basic = Plan.objects.create(code="basic", name="Basic", max_users=2)
    response = client.post(
        reverse("subscription-update", args=[tenant.pk]),
        {"plan": basic.pk, "status": Subscription.Status.ACTIVE, "expires_at": ""},
    )
    assert response.status_code == 302
    active = list(tenant.subscriptions.filter(status=Subscription.Status.ACTIVE))
    assert len(active) == 1
    assert active[0].plan == basic
    assert tenant.subscriptions.filter(status=Subscription.Status.CANCELLED).count() == 1


def test_toggle_addon_tenant(client, staff_user, tenant, features):
    client.force_login(staff_user)
    url = reverse("tenant-features", args=[tenant.pk])
    assert client.get(url).status_code == 200
    response = client.post(
        url,
        {
            "feature_id": features["iot"].pk,
            "is_enabled": "on",
            "starts_at": timezone.localdate().isoformat(),
            "ends_at": "",
            "price": "0",
        },
    )
    assert response.status_code == 302
    addon = TenantFeatureAddon.objects.get(tenant=tenant, feature=features["iot"])
    assert addon.is_enabled is True
    assert feature_enabled(tenant, "iot") is True
    response = client.post(
        url,
        {
            "feature_id": features["iot"].pk,
            "starts_at": timezone.localdate().isoformat(),
            "ends_at": "",
            "price": "0",
        },
    )
    addon.refresh_from_db()
    assert addon.is_enabled is False
    assert feature_enabled(tenant, "iot") is False


def test_crud_fitur_dan_paket(client, staff_user, features):
    client.force_login(staff_user)
    assert client.get(reverse("feature-list")).status_code == 200
    create = client.post(
        reverse("feature-create"),
        {
            "code": "reporting",
            "name": "Laporan",
            "description": "Analitik",
            "parent": features["dashboard"].pk,
            "is_core": "",
            "is_addon": "on",
            "is_active": "on",
            "sort_order": "10",
        },
    )
    assert create.status_code == 302
    reporting = Feature.objects.get(code="reporting")
    assert reporting.is_addon is True
    assert reporting.parent == features["dashboard"]

    edit = client.post(
        reverse("feature-edit", args=[reporting.pk]),
        {
            "code": "reporting",
            "name": "Laporan Analitik",
            "parent": "",
            "is_core": "on",
            "is_addon": "",
            "is_active": "on",
            "sort_order": "20",
        },
    )
    assert edit.status_code == 302
    reporting.refresh_from_db()
    assert reporting.is_core is True

    invalid = client.post(
        reverse("feature-create"),
        {
            "code": "invalid-core-addon",
            "name": "Invalid",
            "is_core": "on",
            "is_addon": "on",
            "is_active": "on",
            "sort_order": "1",
        },
    )
    assert invalid.status_code == 200
    assert "tidak dapat sekaligus" in invalid.content.decode()

    assert client.get(reverse("plan-list")).status_code == 200
    plan_create = client.post(
        reverse("plan-create"),
        {
            "code": "premium",
            "name": "Premium",
            "description": "Lengkap",
            "monthly_price": "500000",
            "yearly_price": "5000000",
            "max_users": "20",
            "is_active": "on",
            "sort_order": "2",
            "features": [features["dashboard"].pk, features["sales"].pk],
        },
    )
    assert plan_create.status_code == 302
    premium = Plan.objects.get(code="premium")
    assert set(premium.features.values_list("code", flat=True)) == {"dashboard", "sales"}

    plan_edit = client.post(
        reverse("plan-edit", args=[premium.pk]),
        {
            "code": "premium",
            "name": "Premium Plus",
            "monthly_price": "600000",
            "yearly_price": "6000000",
            "max_users": "0",
            "is_active": "on",
            "sort_order": "3",
            "features": [features["dashboard"].pk, features["stock"].pk],
        },
    )
    assert plan_edit.status_code == 302
    premium.refresh_from_db()
    assert premium.name == "Premium Plus"
    assert set(premium.features.values_list("code", flat=True)) == {"dashboard", "stock-material"}
    plan_edit_page = client.get(reverse("plan-list"))
    assert "Premium Plus" in plan_edit_page.content.decode()


def test_seed_catalog_idempoten_dan_semua_halaman_platform_merender(client, staff_user):
    call_command("seed_catalog")
    call_command("seed_catalog")
    assert Feature.objects.filter(code="dashboard").count() == 1
    assert Plan.objects.count() == 3
    assert Plan.objects.get(code="basic").features.filter(code="dashboard").exists()
    assert Feature.objects.filter(code="iot", is_addon=True).exists()

    client.force_login(staff_user)
    for name in ("tenant-admin", "feature-list", "plan-list"):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert 'class="filter-form"' in html, name
    tenant = Tenant.objects.create(
        name="Untuk Addon", slug="untuk-addon", status=Tenant.Status.ACTIVE
    )
    response = client.get(reverse("tenant-features", args=[tenant.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Monitor IoT" in html
    assert 'class="filter-form"' in html


def test_halaman_ui_workspace_dan_auth_shell_merender(client, tenant, user, plan):
    client.force_login(user)
    for name in ("dashboard", "member-list", "member-create", "audit-trail", "password-change"):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert "data-authenticated-app" in html
        assert "Hifa" in html
    client.logout()
    login = client.get(reverse("login"))
    html = login.content.decode()
    assert "guest-auth-page" in html
    assert "data-authenticated-app" not in html
    assert 'name="username"' not in html


def test_theme_studio_hanya_workspace_dan_merender_kontrol(client, tenant, user, settings):
    from pathlib import Path

    from django.conf import settings as django_settings

    guest = client.get(reverse("login"))
    assert guest.status_code == 200
    guest_html = guest.content.decode()
    assert "js/theme/controller.js" not in guest_html
    assert "hifa-theme:v1" not in guest_html
    assert client.get(reverse("theme-studio")).status_code == 302

    client.force_login(user)
    response = client.get(reverse("theme-studio"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "data-theme-studio" in html
    assert "Tema Tampilan" in html
    assert "js/theme/controller.js" in html
    assert "js/theme/studio.js" in html
    assert "hifa-theme:v1" in html
    assert "Guest/auth" not in html
    assert "#}" not in html
    assert reverse("theme-studio") in html
    dashboard = client.get(reverse("dashboard"))
    assert "js/theme/controller.js" in dashboard.content.decode()

    for asset in (
        "static/css/theme/tokens.css",
        "static/css/theme/components.css",
        "static/js/theme/presets.js",
        "static/js/theme/engine.js",
        "static/js/theme/controller.js",
        "static/js/theme/studio.js",
    ):
        assert (Path(django_settings.BASE_DIR) / asset).exists(), asset


def test_partial_toast_memakai_token_tema_bukan_kelas_warna_hardcoded():
    from django.contrib import messages
    from django.contrib.messages.storage.fallback import FallbackStorage
    from django.template.loader import render_to_string
    from django.test import RequestFactory

    request = RequestFactory().get("/")
    request.session = {}
    request._messages = FallbackStorage(request)
    messages.add_message(request, messages.ERROR, "Gagal menyimpan data.")
    messages.add_message(request, messages.SUCCESS, "Data tersimpan.")

    html = render_to_string("tenancy/partials/toast_host.html", request=request)

    assert 'class="hifa-toast" data-toast-tone="danger" role="alert"' in html
    assert 'class="hifa-toast" data-toast-tone="success" role="status"' in html
    assert 'hifa-toast__icon' in html
    assert 'hifa-toast__close' in html
    assert "border-rose-200" not in html
    assert "bg-emerald-50" not in html
