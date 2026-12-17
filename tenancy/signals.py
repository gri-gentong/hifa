"""Sinyal keamanan autentikasi dan pencatatan peristiwa auth."""

from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .auth_events import record_auth_event
from .services import revoke_api_tokens


@receiver(pre_save, sender=get_user_model())
def remember_previous_password(sender, instance, **kwargs):
    if not instance.pk:
        instance._previous_password_hash = None
        return
    instance._previous_password_hash = (
        sender.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
    )


@receiver(post_save, sender=get_user_model())
def revoke_tokens_after_password_change(sender, instance, created, **kwargs):
    if created:
        return
    previous = getattr(instance, "_previous_password_hash", None)
    if previous and previous != instance.password:
        revoked = revoke_api_tokens(instance)
        record_auth_event(
            "password-changed",
            user=instance,
            email=instance.email,
            detail=f"Kata sandi berubah; {revoked} token API dicabut.",
        )


@receiver(user_logged_in)
def record_login_success(sender, request, user, **kwargs):
    record_auth_event("login-success", request=request, user=user, email=user.email, detail="Login berhasil.")


@receiver(user_logged_out)
def record_logout(sender, request, user, **kwargs):
    if user is not None:
        record_auth_event("logout", request=request, user=user, email=user.email, detail="Pengguna keluar.")
