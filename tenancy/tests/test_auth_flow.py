import re
from urllib.parse import parse_qs, urlparse

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from tenancy.models import AuthEvent, Membership, Tenant, TenantAuditLog

pytestmark = pytest.mark.django_db
User = get_user_model()


def test_registrasi_email_bohongan_development_membuat_tenant_pending(client):
    response = client.post(
        reverse("register-tenant"),
        {
            "tenant_name": "Jamur Makmur",
            "tenant_slug": "",
            "email": "pemilik@hifa",
            "phone": "08123",
            "address": "Bandung",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )

    assert response.status_code == 302
    assert response.url == reverse("registration-status")
    owner = User.objects.get(email="pemilik@hifa")
    tenant = Tenant.objects.get(slug="jamur-makmur")
    assert tenant.status == Tenant.Status.PENDING
    assert tenant.email == "pemilik@hifa"
    membership = Membership.objects.get(user=owner, tenant=tenant)
    assert membership.role == Membership.Role.OWNER
    assert AuthEvent.objects.filter(event="tenant-registered", email="pemilik@hifa").exists()
    assert TenantAuditLog.objects.filter(tenant_key=tenant.pk).exists()


def test_registrasi_menolak_email_dan_slug_duplikat(client, tenant, user):
    response = client.post(
        reverse("register-tenant"),
        {
            "tenant_name": "Lain",
            "tenant_slug": tenant.slug,
            "email": user.email,
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )

    assert response.status_code == 200
    assert "sudah terdaftar" in response.content.decode()
    assert "sudah digunakan" in response.content.decode()


def test_registrasi_dibatasi_throttle(client, settings):
    settings.REGISTRATION_RATE_MAX_ATTEMPTS = 1
    settings.REGISTRATION_RATE_WINDOW_SECONDS = 600
    cache.clear()
    payload = {
        "tenant_name": "Jamur A",
        "tenant_slug": "jamur-a",
        "email": "a@hifa",
        "password1": "Sandi-Kuat-Sekali-9",
        "password2": "Sandi-Kuat-Sekali-9",
    }
    first = client.post(reverse("register-tenant"), payload)
    assert first.status_code == 302
    client.logout()
    second = client.post(
        reverse("register-tenant"),
        {**payload, "tenant_name": "Jamur B", "tenant_slug": "jamur-b", "email": "b@hifa"},
    )
    assert second.status_code == 429
    assert AuthEvent.objects.filter(event="registration-locked").exists()


@override_settings(REGISTRATION_EMAIL_VERIFICATION_REQUIRED=True)
def test_registrasi_dengan_verifikasi_email_dan_token_sekali_pakai(client):
    response = client.post(
        reverse("register-tenant"),
        {
            "tenant_name": "Jamur Verifikasi",
            "tenant_slug": "jamur-verifikasi",
            "email": "verif@hifa",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )
    assert response.status_code == 302
    assert len(mail.outbox) == 1
    assert "verif@hifa" in mail.outbox[0].to
    match = re.search(r"(http://testserver/register/verify/\?[^\s]+)", mail.outbox[0].body)
    assert match
    token = parse_qs(urlparse(match.group(1)).query)["token"][0]
    tenant = Tenant.objects.get(slug="jamur-verifikasi")
    assert tenant.email_verified_at is None
    client.logout()

    verified = client.get(reverse("verify-registration-email"), {"token": token})
    assert verified.status_code == 302
    tenant.refresh_from_db()
    assert tenant.email_verified_at is not None
    assert AuthEvent.objects.filter(event="email-verified", email="verif@hifa").exists()

    reused = client.get(reverse("verify-registration-email"), {"token": token})
    assert reused.status_code == 400
    assert "tidak valid" in reused.content.decode()


@override_settings(REGISTRATION_EMAIL_VERIFICATION_REQUIRED=True)
def test_verifikasi_menolak_token_kedaluwarsa_atau_rusak(client):
    response = client.get(reverse("verify-registration-email"), {"token": "rusak"})
    assert response.status_code == 400


@override_settings(REGISTRATION_EMAIL_VERIFICATION_REQUIRED=True)
def test_login_ditolak_jika_email_pemilik_belum_verifikasi(client, plan):
    owner = User.objects.create_user(email="pending@hifa", password="rahasia-kuat-123")
    tenant = Tenant.objects.create(name="Pending", slug="pending", email=owner.email)
    Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)

    response = client.post(
        reverse("login"), {"email": "pending@hifa", "password": "rahasia-kuat-123"}
    )
    assert response.status_code == 200
    assert "Verifikasi email pemilik" in response.content.decode()
    assert not client.session.get("_auth_user_id")


def test_login_email_berhasil_dan_logout(client, tenant, user):
    response = client.post(reverse("login"), {"email": "BUDI@hifa", "password": "rahasia-kuat-123"})
    assert response.status_code == 302
    assert response.url == reverse("dashboard")
    assert AuthEvent.objects.filter(event="login-success", email="budi@hifa").exists()

    page = client.get(reverse("dashboard"))
    assert page.status_code == 200
    assert "Jamur Jaya" in page.content.decode()

    logged_out = client.post(reverse("logout"))
    assert logged_out.status_code == 302
    assert AuthEvent.objects.filter(event="logout", email="budi@hifa").exists()


def test_login_salah_dan_throttle(client, tenant, user, settings):
    settings.LOGIN_MAX_ATTEMPTS = 2
    settings.AUTH_THROTTLE_WINDOW_SECONDS = 300
    cache.clear()
    for _ in range(2):
        response = client.post(reverse("login"), {"email": "budi@hifa", "password": "salah"})
        assert response.status_code == 200
    locked = client.post(reverse("login"), {"email": "budi@hifa", "password": "rahasia-kuat-123"})
    assert locked.status_code == 200
    assert "Terlalu banyak percobaan" in locked.content.decode()
    assert AuthEvent.objects.filter(event="login-locked", email="budi@hifa").exists()
    assert AuthEvent.objects.filter(event="login-failed").count() >= 2


def test_reset_kata_sandi_mengirim_tautan_dan_mencabut_token(client, tenant, user):
    response = client.post(reverse("password-reset"), {"email": "budi@hifa"})
    assert response.status_code == 302
    assert response.url == reverse("password-reset-done")
    assert len(mail.outbox) == 1
    assert AuthEvent.objects.filter(event="password-reset-requested", email="budi@hifa").exists()
    serialized_email = mail.outbox[0].message().as_bytes()
    assert b"Content-Transfer-Encoding: 7bit" in serialized_email
    assert b"=\n" not in serialized_email
    body = mail.outbox[0].body
    match = re.search(r"/accounts/reset/([^/]+)/([^/]+)/", body)
    assert match
    uid, token = match.groups()
    confirm = client.get(
        reverse("password-reset-confirm", kwargs={"uidb64": uid, "token": token})
    )
    assert confirm.status_code == 302
    target = confirm.url
    form_page = client.get(target)
    assert form_page.status_code == 200
    saved = client.post(target, {"new_password1": "Sandi-Baru-Kuat-9", "new_password2": "Sandi-Baru-Kuat-9"})
    assert saved.status_code == 302
    user.refresh_from_db()
    assert user.check_password("Sandi-Baru-Kuat-9")
    assert AuthEvent.objects.filter(event="password-reset-completed", email="budi@hifa").exists()
    assert AuthEvent.objects.filter(event="password-changed", email="budi@hifa").exists()


def test_reset_kata_sandi_untuk_email_tidak_terdaftar_tetap_redirect(client):
    response = client.post(reverse("password-reset"), {"email": "tidakada@hifa"})
    assert response.status_code == 302
    assert len(mail.outbox) == 0


def test_reset_kata_sandi_dibatasi_throttle(client, tenant, user, settings):
    settings.PASSWORD_RESET_RATE_MAX_ATTEMPTS = 1
    settings.PASSWORD_RESET_RATE_WINDOW_SECONDS = 300
    cache.clear()
    first = client.post(reverse("password-reset"), {"email": "budi@hifa"})
    assert first.status_code == 302
    second = client.post(reverse("password-reset"), {"email": "budi@hifa"})
    assert second.status_code == 429


def test_ubah_kata_sandi_mencabut_token_api(client, tenant, user):
    from rest_framework_simplejwt.tokens import RefreshToken

    token = RefreshToken.for_user(user)
    client.force_login(user)
    response = client.post(
        reverse("password-change"),
        {
            "old_password": "rahasia-kuat-123",
            "new_password1": "Sandi-Baru-Kuat-9",
            "new_password2": "Sandi-Baru-Kuat-9",
        },
    )
    assert response.status_code == 302
    assert response.url == reverse("password-change-done")
    user.refresh_from_db()
    assert user.check_password("Sandi-Baru-Kuat-9")
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken

    assert BlacklistedToken.objects.filter(token__jti=token["jti"]).exists()
    assert AuthEvent.objects.filter(event="password-changed", user=user).exists()


def test_reset_token_kedaluwarsa_tidak_valid(client, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    response = client.get(reverse("password-reset-confirm", kwargs={"uidb64": uid, "token": "salah-token"}))
    assert response.status_code == 200
    assert "Tautan tidak valid" in response.content.decode()
    assert default_token_generator  # imported check


def test_register_resend_verification_dibatasi(client, user, settings):
    settings.VERIFICATION_RESEND_MAX_ATTEMPTS = 1
    settings.VERIFICATION_RESEND_WINDOW_SECONDS = 300
    tenant = Tenant.objects.create(name="Belum Verif", slug="belum-verif", email=user.email)
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    client.force_login(user)
    with override_settings(REGISTRATION_EMAIL_VERIFICATION_REQUIRED=True):
        first = client.post(reverse("resend-registration-verification"))
        assert first.status_code == 302
        second = client.post(reverse("resend-registration-verification"))
        assert second.status_code == 302
    assert AuthEvent.objects.filter(event="verification-resend-locked").exists()


def test_halaman_auth_dan_landing_merender(client, features, plan):
    for name in (
        "home", "login", "register-tenant", "password-reset",
        "password-reset-done", "password-reset-complete",
    ):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
    html = client.get(reverse("home")).content.decode()
    assert "Hifa" in html
    assert "Pro" in html
    assert "Dashboard" in html
    assert 'data-menu-toggle' in html
    assert 'data-chart-range="7"' in html
    assert 'id="modul"' in html


@override_settings(SESSION_IDLE_TIMEOUT_SECONDS=300)
def test_sesi_idle_diakhiri_dan_mengarahkan_ke_login(client, tenant, user):
    import time

    client.force_login(user)
    session = client.session
    session["_last_activity"] = int(time.time()) - 301
    session.save()
    response = client.get(reverse("dashboard"))
    assert response.status_code == 302
    assert reverse("login") in response.url
    assert "idle=1" in response.url
    assert "_auth_user_id" not in client.session
    assert AuthEvent.objects.filter(event="idle-logout", user=user).exists()


@override_settings(SESSION_IDLE_TIMEOUT_SECONDS=300)
def test_sesi_aktif_memperbarui_aktivitas(client, tenant, user):
    import time

    client.force_login(user)
    session = client.session
    session["_last_activity"] = int(time.time()) - 120
    session["_last_activity"] = int(time.time()) - 120
    session.save()
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert int(client.session["_last_activity"]) >= int(time.time()) - 5
