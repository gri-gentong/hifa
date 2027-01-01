from datetime import time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from tenancy.models import Membership, Plan, Subscription, Tenant, TenantAuditLog

pytestmark = pytest.mark.django_db


def _active_tenant(name, slug, plan, *, expires_at):
    tenant = Tenant.objects.create(name=name, slug=slug, status=Tenant.Status.ACTIVE)
    Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=expires_at,
    )
    return tenant


def test_tenant_admin_menormalkan_expired_dan_menghitung_tenant_segera_expired(
    client, staff_user, tenant, plan
):
    now = timezone.now()
    due = tenant.current_subscription
    due.expires_at = now - timedelta(hours=1)
    due.save(update_fields=["expires_at"])
    _active_tenant("Segera A", "segera-a", plan, expires_at=now + timedelta(days=10))
    _active_tenant("Segera B", "segera-b", plan, expires_at=now + timedelta(days=5))
    _active_tenant("Nanti", "nanti", plan, expires_at=now + timedelta(days=40))
    suspended = Tenant.objects.create(
        name="Ditangguhkan", slug="ditangguhkan", status=Tenant.Status.SUSPENDED
    )
    Subscription.objects.create(
        tenant=suspended,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=now + timedelta(days=5),
    )

    client.force_login(staff_user)
    response = client.get(reverse("tenant-admin"))

    assert response.status_code == 200
    assert response.context["metrics"]["expiring"] == 2
    due.refresh_from_db()
    assert due.status == Subscription.Status.EXPIRED
    assert TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="tenancy.subscription",
        object_id=str(due.pk),
        after__status=Subscription.Status.EXPIRED,
    ).exists()
    assert "Segera kedaluwarsa" in response.content.decode()


def test_tenant_admin_menampilkan_form_langganan_tautan_detail_dan_latest(
    client, staff_user, tenant, plan
):
    subscription = tenant.current_subscription
    subscription.status = Subscription.Status.EXPIRED
    subscription.expires_at = timezone.now() - timedelta(days=1)
    subscription.save(update_fields=["status", "expires_at"])
    client.force_login(staff_user)

    response = client.get(reverse("tenant-admin"))
    html = response.content.decode()

    assert response.status_code == 200
    assert reverse("tenant-detail", args=[tenant.pk]) in html
    assert 'name="status"' in html
    assert 'name="expires_at"' in html
    assert 'name="auto_renew"' in html
    assert "Tanggal kedaluwarsa" in html
    assert "Perpanjangan otomatis" in html
    assert "Ganti paket" in html
    assert "Ubah paket" in html
    assert "Pro" in html
    assert "Kedaluwarsa" in html


def test_tenant_admin_menampilkan_langganan_terbaru_tenant_nonaktif(
    client, staff_user, tenant, plan
):
    subscription = tenant.current_subscription
    subscription.status = Subscription.Status.EXPIRED
    subscription.expires_at = timezone.now() - timedelta(days=1)
    subscription.save(update_fields=["status", "expires_at"])
    tenant.status = Tenant.Status.SUSPENDED
    tenant.save(update_fields=["status"])
    client.force_login(staff_user)

    response = client.get(reverse("tenant-admin"))
    html = response.content.decode()

    assert response.status_code == 200
    assert "Pro" in html
    assert "Kedaluwarsa" in html
    assert "Ditentukan saat disetujui" not in html
    assert f'id="subscription-template-{tenant.pk}"' not in html


def test_tenant_admin_tenant_nonaktif_tanpa_langganan_menampilkan_keterangan(
    client, staff_user
):
    Tenant.objects.create(
        name="Calon Baru", slug="calon-baru", status=Tenant.Status.PENDING
    )
    client.force_login(staff_user)

    response = client.get(reverse("tenant-admin"))

    assert response.status_code == 200
    assert "Ditentukan saat disetujui" in response.content.decode()


def test_subscription_update_paket_sama_memperbarui_dan_paket_beda_membuat_riwayat(
    client, staff_user, tenant, plan
):
    original = tenant.current_subscription
    expiry_date = timezone.localdate() + timedelta(days=10)
    client.force_login(staff_user)
    response = client.post(
        reverse("subscription-update", args=[tenant.pk]),
        {
            "plan": plan.pk,
            "status": Subscription.Status.ACTIVE,
            "expires_at": expiry_date.isoformat(),
            "auto_renew": "on",
        },
    )
    assert response.status_code == 302
    original.refresh_from_db()
    assert tenant.subscriptions.count() == 1
    assert timezone.localtime(original.expires_at).date() == expiry_date
    assert timezone.localtime(original.expires_at).time() == time(23, 59, 59)
    assert original.auto_renew is True
    assert original.status == Subscription.Status.ACTIVE

    basic = Plan.objects.create(code="basic", name="Basic", max_users=2)
    new_expiry = expiry_date + timedelta(days=30)
    response = client.post(
        reverse("subscription-update", args=[tenant.pk]),
        {"plan": basic.pk, "status": Subscription.Status.ACTIVE, "expires_at": new_expiry.isoformat()},
        follow=True,
    )
    assert response.status_code == 200
    original.refresh_from_db()
    current = tenant.subscriptions.get(status=Subscription.Status.ACTIVE)
    assert tenant.subscriptions.count() == 2
    assert original.status == Subscription.Status.CANCELLED
    assert current.plan == basic
    assert "diperbarui" in response.content.decode()


def test_subscription_update_invalid_merender_dialog_dan_tidak_mengubah_data(
    client, staff_user, tenant, plan
):
    original = tenant.current_subscription
    yesterday = timezone.localdate() - timedelta(days=1)
    client.force_login(staff_user)

    response = client.post(
        reverse("subscription-update", args=[tenant.pk]),
        {"plan": plan.pk, "status": Subscription.Status.ACTIVE, "expires_at": yesterday.isoformat()},
    )

    assert response.status_code == 200
    assert "sebelum hari ini" in response.content.decode()
    assert 'data-open-on-load="true"' in response.content.decode()
    assert tenant.subscriptions.count() == 1
    original.refresh_from_db()
    assert original.expires_at is None


def test_subscription_update_invalid_di_halaman_lanjut_menampilkan_modal_target(
    client, staff_user, tenant, plan
):
    for index in range(12):
        Tenant.objects.create(
            name=f"AAA Tenant {index:02d}", slug=f"aaa-tenant-{index:02d}"
        )
    yesterday = timezone.localdate() - timedelta(days=1)
    client.force_login(staff_user)

    response = client.post(
        reverse("subscription-update", args=[tenant.pk]),
        {
            "plan": plan.pk,
            "status": Subscription.Status.ACTIVE,
            "expires_at": yesterday.isoformat(),
        },
    )
    html = response.content.decode()

    assert response.status_code == 200
    assert response.context["page_obj"].number == 2
    assert f'id="subscription-template-{tenant.pk}"' in html
    assert 'data-open-on-load="true"' in html
    assert "sebelum hari ini" in html


def test_modal_tenant_mempertahankan_halaman_dan_filter_pada_action(
    client, staff_user, tenant
):
    for index in range(12):
        Tenant.objects.create(
            name=f"AAA Tenant {index:02d}", slug=f"aaa-tenant-{index:02d}"
        )
    client.force_login(staff_user)

    response = client.get(reverse("tenant-admin") + "?page=2&status=active")
    html = response.content.decode()

    assert response.status_code == 200
    assert (
        f'action="{reverse("subscription-update", args=[tenant.pk])}'
        '?page=2&amp;status=active"'
        in html
    )


def test_subscription_update_menolak_tenant_nonaktif(
    client, staff_user, tenant, plan
):
    original = tenant.current_subscription
    tenant.status = Tenant.Status.SUSPENDED
    tenant.save(update_fields=["status"])
    client.force_login(staff_user)

    response = client.post(
        reverse("subscription-update", args=[tenant.pk]),
        {
            "plan": plan.pk,
            "status": Subscription.Status.ACTIVE,
            "expires_at": (timezone.localdate() + timedelta(days=10)).isoformat(),
        },
        follow=True,
    )

    assert response.status_code == 200
    assert "hanya dapat diperbarui untuk tenant aktif" in response.content.decode()
    assert tenant.subscriptions.count() == 1
    original.refresh_from_db()
    assert original.status == Subscription.Status.ACTIVE
    assert original.expires_at is None


def test_tenant_review_ganti_paket_mewarisi_periode_dan_paket_sama_tidak_mereset(
    client, staff_user, tenant, plan
):
    original = tenant.current_subscription
    expires = timezone.now() + timedelta(days=20)
    original.expires_at = expires
    original.auto_renew = True
    original.save(update_fields=["expires_at", "auto_renew"])
    client.force_login(staff_user)
    basic = Plan.objects.create(code="basic", name="Basic", max_users=2)

    response = client.post(
        reverse("tenant-review", args=[tenant.pk]),
        {"status": Tenant.Status.ACTIVE, "plan": basic.pk, "review_note": "Ganti paket"},
    )
    assert response.status_code == 302
    original.refresh_from_db()
    successor = tenant.subscriptions.get(status=Subscription.Status.ACTIVE)
    assert original.status == Subscription.Status.CANCELLED
    assert successor.plan == basic
    assert successor.expires_at == expires
    assert successor.auto_renew is True
    assert tenant.subscriptions.count() == 2

    started_at = successor.started_at
    response = client.post(
        reverse("tenant-review", args=[tenant.pk]),
        {"status": Tenant.Status.ACTIVE, "plan": basic.pk, "review_note": "Tetap"},
    )
    assert response.status_code == 302
    successor.refresh_from_db()
    assert successor.started_at == started_at
    assert successor.expires_at == expires
    assert successor.auto_renew is True
    assert tenant.subscriptions.count() == 2


def test_tenant_review_mengaktifkan_kembali_expired_dengan_baris_penerus(
    client, staff_user, user, tenant, plan
):
    expired_tenant = Tenant.objects.create(
        name="Aktif Kembali", slug="aktif-kembali", status=Tenant.Status.ACTIVE
    )
    Membership.objects.create(user=user, tenant=expired_tenant, role=Membership.Role.OWNER)
    expired = Subscription.objects.create(
        tenant=expired_tenant,
        plan=plan,
        status=Subscription.Status.EXPIRED,
        started_at=timezone.now() - timedelta(days=20),
    )
    client.force_login(staff_user)

    response = client.post(
        reverse("tenant-review", args=[expired_tenant.pk]),
        {"status": Tenant.Status.ACTIVE, "plan": plan.pk},
    )
    assert response.status_code == 302
    expired.refresh_from_db()
    successor = expired_tenant.subscriptions.exclude(pk=expired.pk).get()
    assert expired.status == Subscription.Status.EXPIRED
    assert successor.status == Subscription.Status.TRIALING
    assert successor.expires_at is None
    assert successor.auto_renew is False
