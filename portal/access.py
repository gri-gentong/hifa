"""Decorator akses untuk halaman pengelolaan mitra di sisi tenant."""

from functools import wraps

from django.http import HttpResponseForbidden

from tenancy.access import tenant_access_required, tenant_roles_required
from tenancy.models import Membership
from tenancy.services import feature_enabled

PORTAL_MANAGE_FORBIDDEN_MESSAGE = (
    "Fitur Portal Mitra belum aktif untuk tenant ini."
)


def portal_manage_required(view_func):
    """Wajib login, anggota tenant aktif, dan fitur `portal-customer`."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "portal-customer"):
            return HttpResponseForbidden(PORTAL_MANAGE_FORBIDDEN_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def portal_manage_write_required(view_func):
    """Aksi tulis pengelolaan mitra hanya untuk owner, admin, atau manajer."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = portal_manage_required(
            tenant_roles_required(
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped
