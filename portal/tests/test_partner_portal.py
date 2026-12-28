from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from inventory.models import Supplier
from portal.models import PartnerLink, PortalAccount, PortalNotification
from portal.notifications import (
    create_notification,
    mark_notification_read,
    unread_notification_count,
)
from sales.models import Customer

pytestmark = pytest.mark.django_db
User = get_user_model()


def _login(client, user):
    client.force_login(user)
    return user


def _account(user, display_name="Mitra Portal"):
    return PortalAccount.objects.create(user=user, display_name=display_name)


def _link(account, tenant, role, record, *, is_active=True):
    kwargs = {
        "tenant": tenant,
        "account": account,
        "role": role,
        "is_active": is_active,
        "accepted_at": timezone.now() - timedelta(days=2),
        "revoked_at": timezone.now() if not is_active else None,
    }
    if role == PartnerLink.Role.BUYER:
        kwargs["customer"] = record
    else:
        kwargs["supplier"] = record
    return PartnerLink.objects.create(**kwargs)


def test_portal_menolak_pengguna_tanpa_akun_mitra(client, owner):
    _login(client, owner)

    home = client.get(reverse("portal-home"))
    assert home.status_code == 403
    assert "portal/no_access.html" in [template.name for template in home.templates]
    assert "Akun Anda belum terdaftar sebagai mitra" in home.content.decode()

    assert client.get(reverse("portal-notification-list")).status_code == 403
    assert (
        client.post(reverse("portal-notification-read", kwargs={"pk": 1})).status_code
        == 403
    )

    client.logout()
    response = client.get(reverse("portal-home"))
    assert response.status_code == 302
    assert reverse("login") in response.url


def test_beranda_menampilkan_tenant_dan_peran_tautan_aktif_saja(
    client, tenant, customer, other_tenant
):
    other, _ = other_tenant
    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    account = _account(user)
    buyer = _link(account, tenant, PartnerLink.Role.BUYER, customer)
    other_customer = Customer.objects.create(
        tenant=other, name="Pembeli Cabang Lain"
    )
    revoked = _link(
        account, other, PartnerLink.Role.BUYER, other_customer, is_active=False
    )
    other_supplier = Supplier.objects.create(tenant=other, name="Pemasok Cabang Lain")
    supplier_link = _link(account, other, PartnerLink.Role.SUPPLIER, other_supplier)

    _login(client, user)
    response = client.get(reverse("portal-home"))
    assert response.status_code == 200
    html = response.content.decode()

    assert "Jamur Jaya" in html
    assert "Jamur Lain" in html
    assert "Pembeli" in html
    assert "Pemasok" in html
    assert customer.name in html
    assert f"#{buyer.customer_id}" in html
    assert other_supplier.name in html
    assert f"#{supplier_link.supplier_id}" in html
    assert other_customer.name not in html
    assert f"#{revoked.customer_id}" not in html

    groups = response.context["tenant_groups"]
    assert len(groups) == 2
    assert [(group["tenant"].name, group["role"]) for group in groups] == [
        ("Jamur Jaya", PartnerLink.Role.BUYER),
        ("Jamur Lain", PartnerLink.Role.SUPPLIER),
    ]
    assert response.context["portal_unread_count"] == 0


def test_supplier_hanya_melihat_tenant_yang_tertaut(client, tenant, other_tenant):
    other, _ = other_tenant
    other_supplier = Supplier.objects.create(tenant=other, name="Pemasok Mitra B")
    user = User.objects.create_user(email="pemasok@hifa", password="rahasia-kuat-123")
    account = _account(user, "Supplier Mitra")
    link = _link(account, other, PartnerLink.Role.SUPPLIER, other_supplier)

    _login(client, user)
    response = client.get(reverse("portal-home"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Jamur Lain" in html
    assert other_supplier.name in html
    assert f"#{link.supplier_id}" in html
    assert "Jamur Jaya" not in html
    assert [group["tenant"].pk for group in response.context["tenant_groups"]] == [
        other.pk
    ]


def test_staf_tenant_a_yang_mitra_di_tenant_b_tidak_melihat_data_tenant_a(
    client, tenant, owner, customer, other_tenant
):
    other, _ = other_tenant
    account = _account(owner, "Staf Juga Mitra")
    other_customer = Customer.objects.create(
        tenant=other, name="Pembeli Tenant B"
    )
    _link(account, other, PartnerLink.Role.BUYER, other_customer)
    create_notification(
        account=account,
        tenant=other,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Penawaran baru di Tenant B",
        message="Tersedia penawaran dari Jamur Lain.",
        offer_id=42,
    )
    create_notification(
        account=_account(
            User.objects.create_user(
                email="staf-lain@hifa", password="rahasia-kuat-123"
            )
        ),
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Rahasia Tenant A",
        message="Tidak boleh bocor ke mitra tenant B.",
    )

    _login(client, owner)
    home = client.get(reverse("portal-home"))
    assert home.status_code == 200
    home_html = home.content.decode()
    assert "Jamur Lain" in home_html
    assert other_customer.name in home_html
    assert "Jamur Jaya" not in home_html
    assert customer.name not in home_html
    assert "app-sidebar" not in home_html
    assert "data-command-palette" not in home_html
    assert "data-context-bar" not in home_html
    assert reverse("portal-manage-home") not in home_html
    assert reverse("select-tenant") not in home_html

    notifications = client.get(reverse("portal-notification-list"))
    assert notifications.status_code == 200
    notif_html = notifications.content.decode()
    assert "Penawaran baru di Tenant B" in notif_html
    assert "Rahasia Tenant A" not in notif_html
    assert "app-sidebar" not in notif_html


def test_notifikasi_hanya_milik_akun_sendiri(
    client, tenant, customer, other_tenant
):
    other, _ = other_tenant
    first_user = User.objects.create_user(
        email="pembeli-satu@hifa", password="rahasia-kuat-123"
    )
    second_user = User.objects.create_user(
        email="pembeli-dua@hifa", password="rahasia-kuat-123"
    )
    first = _account(first_user, "Pembeli Satu")
    second = _account(second_user, "Pembeli Dua")
    _link(first, tenant, PartnerLink.Role.BUYER, customer)
    other_customer = Customer.objects.create(
        tenant=other, name="Pembeli Tenant Lain"
    )
    _link(second, other, PartnerLink.Role.BUYER, other_customer)
    own = create_notification(
        account=first,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Penawaran untuk pembeli satu",
        message="Panen jamur tiram tersedia.",
        offer_id=11,
    )
    foreign = create_notification(
        account=second,
        tenant=other,
        kind=PortalNotification.Kind.REQUEST_STATUS,
        title="Status permintaan pembeli dua",
        message="Permintaan diterima tenant lain.",
        request_id=22,
    )

    assert unread_notification_count(first) == 1
    assert unread_notification_count(second) == 1

    _login(client, first_user)
    response = client.get(reverse("portal-notification-list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Penawaran untuk pembeli satu" in html
    assert "Panen jamur tiram tersedia." in html
    assert "Status permintaan pembeli dua" not in html
    assert list(response.context["notifications"]) == [own]
    assert response.context["portal_unread_count"] == 1

    denied = client.post(reverse("portal-notification-read", kwargs={"pk": foreign.pk}))
    assert denied.status_code == 404
    foreign.refresh_from_db()
    assert foreign.read_at is None
    assert client.get(
        reverse("portal-notification-read", kwargs={"pk": own.pk})
    ).status_code == 405


def test_tandai_dibaca_post_idempoten_dan_hanya_pemilik(client, tenant, customer):
    user = User.objects.create_user(email="baca@hifa", password="rahasia-kuat-123")
    account = _account(user)
    _link(account, tenant, PartnerLink.Role.BUYER, customer)
    notification = create_notification(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.REQUEST_STATUS,
        title="Permintaan diterima",
        message="Tenant menerima permintaan Anda.",
        request_id=7,
    )
    url = reverse("portal-notification-read", kwargs={"pk": notification.pk})
    _login(client, user)

    first = client.post(url)
    assert first.status_code == 302
    assert first.url == reverse("portal-notification-list")
    notification.refresh_from_db()
    assert notification.read_at is not None
    first_read_at = notification.read_at
    assert unread_notification_count(account) == 0

    second = client.post(url)
    assert second.status_code == 302
    notification.refresh_from_db()
    assert notification.read_at == first_read_at


def test_layanan_notifikasi_membuat_dan_mengubah_status_baca(tenant, customer):
    user = User.objects.create_user(email="layanan@hifa", password="rahasia-kuat-123")
    account = _account(user)
    _link(account, tenant, PartnerLink.Role.BUYER, customer)
    other_account = _account(
        User.objects.create_user(email="lain@hifa", password="rahasia-kuat-123")
    )

    notification = create_notification(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Penawaran diterbitkan",
        message="Silakan lihat penawaran terbaru.",
        offer_id=33,
    )
    assert notification.account == account
    assert notification.tenant == tenant
    assert notification.kind == PortalNotification.Kind.OFFER_PUBLISHED
    assert notification.offer_id == 33
    assert notification.request_id is None
    assert notification.read_at is None
    assert PortalNotification._meta.get_field("offer_id").get_internal_type() == "BigIntegerField"
    assert PortalNotification._meta.get_field("request_id").get_internal_type() == "BigIntegerField"
    assert PortalNotification._meta.get_field("offer_id").null is True
    assert PortalNotification._meta.get_field("request_id").null is True

    with pytest.raises(ValueError):
        mark_notification_read(notification, account=other_account)
    assert unread_notification_count(account) == 1

    read = mark_notification_read(notification, account=account)
    assert read.pk == notification.pk
    assert read.read_at is not None
    assert unread_notification_count(account) == 0
    assert mark_notification_read(read, account=account).read_at == read.read_at


def test_notifikasi_tautan_dicabut_tidak_tampil_tidak_bisa_dibaca_dan_badge_nol(
    client, tenant, customer
):
    user = User.objects.create_user(email="cabut@hifa", password="rahasia-kuat-123")
    account = _account(user)
    link = _link(account, tenant, PartnerLink.Role.BUYER, customer)
    notification = create_notification(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Rahasia panen tenant dicabut",
        message="Pesan penawaran rahasia #77.",
        offer_id=77,
    )

    PartnerLink.objects.filter(pk=link.pk).update(
        is_active=False, revoked_at=timezone.now()
    )

    _login(client, user)
    home = client.get(reverse("portal-home"))
    assert home.status_code == 200
    assert home.context["portal_unread_count"] == 0
    home_html = home.content.decode()
    assert "Rahasia panen tenant dicabut" not in home_html
    assert tenant.name not in home_html
    assert "Notifikasi (1 belum dibaca)" not in home_html

    listing = client.get(reverse("portal-notification-list"))
    assert listing.status_code == 200
    assert list(listing.context["notifications"]) == []
    assert listing.context["portal_unread_count"] == 0
    list_html = listing.content.decode()
    assert "Rahasia panen tenant dicabut" not in list_html
    assert "Pesan penawaran rahasia #77." not in list_html
    assert "#77" not in list_html
    assert tenant.name not in list_html
    assert unread_notification_count(account) == 0

    response = client.post(
        reverse("portal-notification-read", kwargs={"pk": notification.pk})
    )
    assert response.status_code == 404
    notification.refresh_from_db()
    assert notification.read_at is None


def test_layanan_notifikasi_mewajibkan_tautan_buyer_aktif(tenant):
    user = User.objects.create_user(
        email="tanpa-tautan@hifa", password="rahasia-kuat-123"
    )
    account = _account(user)
    notification = create_notification(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Notifikasi tanpa tautan",
        message="Tidak boleh terlihat.",
        offer_id=9,
    )

    assert unread_notification_count(account) == 0
    with pytest.raises(ValueError):
        mark_notification_read(notification, account=account)
    notification.refresh_from_db()
    assert notification.read_at is None


def test_shell_portal_terpisah_dengan_badge_email_dan_logout(client, tenant, customer):
    user = User.objects.create_user(email="shell@hifa", password="rahasia-kuat-123")
    account = _account(user)
    _link(account, tenant, PartnerLink.Role.BUYER, customer)
    create_notification(
        account=account,
        tenant=tenant,
        kind=PortalNotification.Kind.OFFER_PUBLISHED,
        title="Penawaran baru",
        message="Ada penawaran baru untuk Anda.",
        offer_id=5,
    )

    _login(client, user)
    html = client.get(reverse("portal-home")).content.decode()
    assert "css/app.css" in html
    assert "js/theme/controller.js" in html
    assert "hifa-theme:v1" in html
    assert "ui-icon" in html
    assert user.email in html
    assert f'action="{reverse("logout")}"' in html
    assert 'method="post"' in html
    assert "Keluar" in html
    assert reverse("portal-notification-list") in html
    assert 'aria-label="Notifikasi (1 belum dibaca)"' in html
    assert "status-badge--info" in html
    assert "app-sidebar" not in html
    assert "data-context-bar" not in html
    assert "data-command-palette" not in html
    assert reverse("portal-manage-home") not in html


def test_header_portal_tinggi_auto_saat_baris_membungkus(
    client, tenant, customer, owner
):
    css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text(encoding="utf-8")
    assert ".app-header.partner-header{height:auto;min-height:4rem;padding:0}" in css
    assert ".app-header.partner-header{min-height:3.5rem}" in css

    user = User.objects.create_user(email="header@hifa", password="rahasia-kuat-123")
    account = _account(user)
    _link(account, tenant, PartnerLink.Role.BUYER, customer)
    _login(client, user)
    home_html = client.get(reverse("portal-home")).content.decode()
    assert 'class="app-header partner-header' in home_html
    assert "partner-header__inner" in home_html
    assert "px-4 py-2.5" in home_html

    client.logout()
    _login(client, owner)
    no_access_html = client.get(reverse("portal-home")).content.decode()
    assert 'class="app-header partner-header' in no_access_html
    assert "partner-header__inner" in no_access_html
    assert "px-4 py-2.5" in no_access_html


def test_halaman_kelola_tetap_berfungsi_dan_rute_beranda_portal(
    client, tenant, owner
):
    assert reverse("portal-home") == "/portal/"
    _login(client, owner)
    assert client.get(reverse("portal-manage-home")).status_code == 200


def test_template_portal_memakai_aturan_hifa_ledger():
    root = Path(settings.BASE_DIR) / "portal/templates/portal"
    forbidden = (
        "metric-card",
        "rounded-2xl",
        "text-rose-",
        "bg-rose-",
        "text-emerald-",
        "bg-emerald-",
        "text-amber-",
        "bg-amber-",
        "text-[10px]",
        "text-[11px]",
    )
    for name in ("base.html", "home.html", "notifications.html", "no_access.html"):
        content = (root / name).read_text(encoding="utf-8")
        assert "{% extends 'base.html' %}" not in content, name
        for token in forbidden:
            assert token not in content, (name, token)
        assert content.count("btn-primary") <= 1, name
        assert "tenancy/partials/icon.html" in content, name

    home = (root / "home.html").read_text(encoding="utf-8")
    notifications = (root / "notifications.html").read_text(encoding="utf-8")
    assert "status_badge.html" in home
    assert "status_badge.html" in notifications
    assert "font-mono" in home
    assert "font-mono" in notifications
    assert "tabular-nums" in home
    assert "tabular-nums" in notifications
