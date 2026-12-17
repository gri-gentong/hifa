from django.conf import settings
from django.db import models


class AuthEvent(models.Model):
    """Jejak audit peristiwa autentikasi tanpa menyimpan kredensial."""

    class Event(models.TextChoices):
        LOGIN_SUCCESS = "login-success", "Login berhasil"
        LOGIN_FAILED = "login-failed", "Login gagal"
        LOGIN_LOCKED = "login-locked", "Login diblokir throttle"
        LOGOUT = "logout", "Keluar"
        IDLE_LOGOUT = "idle-logout", "Keluar otomatis karena tidak aktif"
        PASSWORD_RESET_REQUESTED = "password-reset-requested", "Reset kata sandi diminta"
        PASSWORD_RESET_COMPLETED = "password-reset-completed", "Reset kata sandi selesai"
        PASSWORD_CHANGED = "password-changed", "Kata sandi berubah"
        EMAIL_VERIFIED = "email-verified", "Email diverifikasi"
        TENANT_REGISTERED = "tenant-registered", "Tenant mendaftar"
        REGISTRATION_FAILED = "registration-failed", "Registrasi gagal"
        REGISTRATION_LOCKED = "registration-locked", "Registrasi diblokir throttle"
        VERIFICATION_RESEND = "verification-resend", "Verifikasi email dikirim ulang"
        VERIFICATION_RESEND_LOCKED = "verification-resend-locked", "Kirim ulang verifikasi diblokir throttle"

    event = models.CharField("peristiwa", max_length=40, choices=Event.choices, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="auth_events",
        verbose_name="pengguna",
    )
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="auth_events",
        verbose_name="tenant",
    )
    email = models.CharField("email", max_length=254, blank=True, db_index=True)
    ip_address = models.GenericIPAddressField("alamat IP", null=True, blank=True)
    user_agent = models.CharField("user agent", max_length=255, blank=True)
    detail = models.CharField("detail", max_length=255, blank=True)
    created_at = models.DateTimeField("waktu", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Peristiwa autentikasi"
        verbose_name_plural = "Peristiwa autentikasi"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["event", "created_at"], name="auth_event_event_created_idx"),
            models.Index(fields=["email", "created_at"], name="auth_event_email_created_idx"),
        ]

    def __str__(self):
        return f"{self.get_event_display()} · {self.email or 'anonim'} · {self.created_at:%Y-%m-%d %H:%M}"
