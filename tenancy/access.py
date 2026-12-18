"""Decorator dan helper akses bersama untuk view tenant."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import render

from .models import Membership


def current_membership(user, tenant):
    if not getattr(user, "is_authenticated", False) or tenant is None:
        return None
    return Membership.objects.filter(user=user, tenant=tenant, is_active=True).first()


def tenant_role(user, tenant):
    if tenant is None:
        return None
    membership = current_membership(user, tenant)
    return membership.role if membership else None


def is_tenant_owner(user, tenant):
    if not getattr(user, "is_authenticated", False) or tenant is None:
        return False
    if user.is_superuser:
        return True
    return Membership.objects.filter(
        user=user, tenant=tenant, role=Membership.Role.OWNER, is_active=True
    ).exists()


def is_tenant_manager(user, tenant):
    if not getattr(user, "is_authenticated", False) or tenant is None:
        return False
    if user.is_superuser:
        return True
    return Membership.objects.filter(
        user=user,
        tenant=tenant,
        role__in=(
            Membership.Role.OWNER,
            Membership.Role.ADMIN,
            Membership.Role.MANAGER,
        ),
        is_active=True,
    ).exists()


def tenant_access_required(view_func):
    """Wajib login, tenant aktif, dan keanggotaan yang sah pada tenant tersebut."""

    @wraps(view_func)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not getattr(request, "tenant", None):
            return render(request, "tenancy/auth/no_tenant.html", status=403)
        if not request.user.is_superuser and current_membership(request.user, request.tenant) is None:
            return HttpResponseForbidden()
        return view_func(request, *args, **kwargs)

    return wrapped


def tenant_roles_required(*roles):
    """Batasi aksi ke peran tenant tertentu; superuser platform selalu diizinkan."""

    def decorator(view_func):
        @wraps(view_func)
        @tenant_access_required
        def wrapped(request, *args, **kwargs):
            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)
            membership = current_membership(request.user, request.tenant)
            if not membership or membership.role not in roles:
                return HttpResponseForbidden("Anda tidak memiliki hak untuk tindakan ini.")
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


def feature_required(code, message):
    """Pastikan fitur katalog aktif untuk tenant sebelum view dijalankan."""

    from .services import feature_enabled

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not feature_enabled(request.tenant, code):
                return HttpResponseForbidden(message)
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
