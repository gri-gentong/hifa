"""Kontrol keamanan autentikasi: throttle login/aksi publik dan IP klien."""

import hashlib
import ipaddress
import time
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib.auth import logout
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .auth_events import record_auth_event

AUTH_THROTTLE_PREFIX = "auth-throttle:v1"


def client_ip(request):
    """Ambil IP klien dengan hanya mempercayai proxy sejumlah TRUSTED_PROXY_COUNT."""
    remote = (request.META.get("REMOTE_ADDR") or "").strip() if request else ""
    try:
        trusted = max(0, int(getattr(settings, "TRUSTED_PROXY_COUNT", 0)))
    except (TypeError, ValueError):
        trusted = 0
    if not trusted:
        return remote or "unknown"
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    chain = [part.strip() for part in forwarded.split(",") if part.strip()]
    chain.append(remote)
    valid = []
    for value in chain:
        try:
            valid.append(str(ipaddress.ip_address(value)))
        except ValueError:
            continue
    if not valid:
        return remote or "unknown"
    index = len(valid) - trusted - 1
    return valid[index] if index >= 0 else valid[0]


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cache_key(scope, bucket, value):
    return f"{AUTH_THROTTLE_PREFIX}:{scope}:{bucket}:{_digest(str(value).strip().lower())}"


def throttle_entries(request, identity, *, scope="login"):
    """Kunci throttle login: IP+identitas, identitas, dan IP (longgar)."""
    identity = str(identity or "").strip().lower()
    ip = client_ip(request)
    window = int(getattr(settings, "AUTH_THROTTLE_WINDOW_SECONDS", settings.LOGIN_LOCKOUT_SECONDS))
    entries = [
        (_cache_key(scope, "ip-user", f"{ip}|{identity}"), int(settings.LOGIN_MAX_ATTEMPTS), True),
        (_cache_key(scope, "user", identity), int(getattr(settings, "LOGIN_USER_MAX_ATTEMPTS", 20)), True),
        (_cache_key(scope, "ip", ip), int(getattr(settings, "LOGIN_IP_MAX_ATTEMPTS", 50)), False),
    ]
    return [(key, limit, window, reset) for key, limit, reset in entries]


def login_throttle_keys(request, identity, *, scope="login"):
    return [key for key, _limit, _window, _reset in throttle_entries(request, identity, scope=scope)]


def rate_limit_entries(request, *, scope, identifier, limit, window):
    key = _cache_key(scope, "rate", f"{client_ip(request)}|{identifier}")
    return [(key, int(limit), int(window), False)]


def is_throttled(entries):
    return any(int(cache.get(key, 0) or 0) >= limit for key, limit, *_rest in entries)


def retry_after_seconds(entries):
    longest = 0
    for key, _limit, window, *_rest in entries:
        try:
            ttl = int(cache.ttl(key))
        except (AttributeError, NotImplementedError, TypeError, ValueError):
            ttl = window
        longest = max(longest, ttl or window)
    return max(1, longest or int(settings.LOGIN_LOCKOUT_SECONDS))


def record_failure(entries):
    for key, _limit, window, *_rest in entries:
        if cache.add(key, 1, timeout=window):
            continue
        try:
            value = cache.incr(key)
        except ValueError:
            cache.add(key, 1, timeout=window)
        else:
            if value == 1:
                cache.touch(key, timeout=window)


def clear_failures(entries):
    for key, _limit, _window, reset_on_success in entries:
        if reset_on_success:
            cache.delete(key)


def hit_rate_limit(entries):
    """Catat satu aksi; kembalikan False bila batas sudah tercapai."""
    if is_throttled(entries):
        return False
    record_failure(entries)
    return True


def has_pending_email_verification(user):
    """True bila pengguna adalah pemilik tenant pending yang emailnya belum terverifikasi."""
    if not getattr(settings, "REGISTRATION_EMAIL_VERIFICATION_REQUIRED", False):
        return False
    from .models import Membership, Tenant

    return Membership.objects.filter(
        user=user,
        role=Membership.Role.OWNER,
        is_active=True,
        tenant__status=Tenant.Status.PENDING,
        tenant__email_verified_at__isnull=True,
    ).exists()


class LoginThrottleMixin:
    """Batasi percobaan login berdasarkan IP+email, email, dan IP."""

    throttle_scope = "login"
    throttle_message = "Terlalu banyak percobaan masuk. Coba lagi dalam {minutes} menit."
    identity_field = "email"

    def _identity_value(self):
        value = self.data.get(self.identity_field, "")
        if not value:
            value = self.data.get("email", "")
        return str(value).strip()

    def clean(self):
        identity = self._identity_value()
        entries = throttle_entries(self.request, identity, scope=self.throttle_scope)
        if is_throttled(entries):
            record_auth_event(
                "login-locked", request=self.request, email=identity,
                detail=f"Throttle {self.throttle_scope} aktif.",
            )
            minutes = max(1, retry_after_seconds(entries) // 60)
            raise forms.ValidationError(
                self.throttle_message.format(minutes=minutes), code="login-throttled"
            )
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            record_failure(entries)
            record_auth_event(
                "login-failed", request=self.request, email=identity,
                detail=f"Kredensial ditolak ({self.throttle_scope}).",
            )
            raise
        clear_failures(entries)
        return cleaned


def _session_timeout_seconds(request):
    """Batas idle dalam detik; 0 berarti pemeriksaan dimatikan."""
    try:
        base = int(getattr(settings, "SESSION_IDLE_TIMEOUT_SECONDS", 1800))
    except (TypeError, ValueError):
        base = 1800
    if request.path.startswith("/django-admin/"):
        try:
            admin = int(getattr(settings, "DJANGO_ADMIN_SESSION_IDLE_TIMEOUT_SECONDS", 900))
        except (TypeError, ValueError):
            admin = 900
        if admin > 0:
            base = min(base, admin) if base > 0 else admin
    return base


class SessionIdleTimeoutMiddleware:
    """Akhiri sesi yang menganggur dan catat peristiwa keluar otomatis."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            now = int(time.time())
            try:
                last = int(request.session.get("_last_activity"))
            except (TypeError, ValueError):
                last = None
            timeout = _session_timeout_seconds(request)
            if timeout > 0 and last is not None and now - last > timeout:
                record_auth_event(
                    "idle-logout",
                    request=request,
                    user=user,
                    email=user.email,
                    detail="Sesi berakhir karena tidak aktif.",
                )
                logout(request)
                if request.path.startswith("/api/"):
                    return JsonResponse(
                        {"detail": "Sesi berakhir karena tidak aktif. Silakan login kembali."},
                        status=401,
                    )
                query = urlencode({"next": request.get_full_path(), "idle": "1"})
                return redirect(f"{reverse('login')}?{query}")
            # Tulis aktivitas maksimal sekali per menit agar tidak membebani sesi.
            if timeout > 0 and (last is None or last > now or now - last >= 60):
                request.session["_last_activity"] = now
            if request.path.startswith("/django-admin/") and getattr(
                settings, "DJANGO_ADMIN_SESSION_EXPIRE_AT_BROWSER_CLOSE", True
            ):
                request.session.set_expiry(0)
        return self.get_response(request)
