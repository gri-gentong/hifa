"""Decorator dan pesan akses modul IoT."""

from functools import wraps

from django.http import HttpResponseForbidden

from tenancy.access import current_membership, tenant_access_required
from tenancy.models import Membership
from tenancy.services import feature_enabled

IOT_FEATURE_MESSAGE = "Fitur Monitor IoT belum aktif untuk tenant ini."
IOT_FORBIDDEN_MESSAGE = "Anda tidak memiliki hak untuk tindakan ini."

IOT_MANAGER_ROLES = (
    Membership.Role.OWNER,
    Membership.Role.ADMIN,
    Membership.Role.MANAGER,
)
IOT_DEVICE_ROLES = (Membership.Role.OWNER, Membership.Role.ADMIN)


def iot_required(view_func):
    """Wajib keanggotaan tenant dan fitur katalog IoT aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "iot"):
            return HttpResponseForbidden(IOT_FEATURE_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def iot_roles_required(*roles):
    """Wajib fitur IoT aktif dan peran tenant tertentu; superuser selalu boleh."""

    def decorator(view_func):
        @wraps(view_func)
        @iot_required
        def wrapped(request, *args, **kwargs):
            if getattr(request.user, "is_superuser", False):
                return view_func(request, *args, **kwargs)
            membership = current_membership(request.user, request.tenant)
            if not membership or membership.role not in roles:
                return HttpResponseForbidden(IOT_FORBIDDEN_MESSAGE)
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
