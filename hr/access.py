"""Decorator dan pesan akses modul HR."""

from functools import wraps

from django.http import HttpResponseForbidden

from tenancy.access import current_membership, tenant_access_required
from tenancy.models import Membership
from tenancy.services import feature_enabled

HR_FEATURE_MESSAGE = "Fitur SDM / HR belum aktif untuk tenant ini."
HR_FORBIDDEN_MESSAGE = "Anda tidak memiliki hak untuk tindakan ini."

HR_MANAGER_ROLES = (
    Membership.Role.OWNER,
    Membership.Role.ADMIN,
    Membership.Role.MANAGER,
)
HR_WAGE_ROLES = (Membership.Role.OWNER, Membership.Role.ADMIN)


def hr_required(view_func):
    """Wajib keanggotaan tenant dan fitur katalog HR aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "hr"):
            return HttpResponseForbidden(HR_FEATURE_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def hr_roles_required(*roles):
    """Wajib fitur HR aktif dan peran tenant tertentu; superuser selalu boleh."""

    def decorator(view_func):
        @wraps(view_func)
        @hr_required
        def wrapped(request, *args, **kwargs):
            if getattr(request.user, "is_superuser", False):
                return view_func(request, *args, **kwargs)
            membership = current_membership(request.user, request.tenant)
            if not membership or membership.role not in roles:
                return HttpResponseForbidden(HR_FORBIDDEN_MESSAGE)
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
