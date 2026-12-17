"""Middleware konteks tenant aktif dan konteks request untuk audit."""

from django.conf import settings
from django.shortcuts import redirect

from .audit_trail import reset_audit_request, set_audit_request
from .models import Membership, Tenant

# Halaman yang tetap boleh dibuka selama proses registrasi belum disetujui.
PENDING_ALLOWED_PATHS = {
    "/accounts/logout/",
    "/accounts/login/",
    "/registration/status/",
    "/register/resend-verification/",
}


class TenantContextMiddleware:
    """Pasang tenant aktif hanya dari keanggotaan milik pengguna yang sah.

    Session ``tenant_id`` tidak pernah dipercaya mentah: nilai itu selalu
    dicocokkan dengan keanggotaan aktif pada tenant berstatus aktif.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.tenant = None
        if request.user.is_authenticated:
            memberships = Membership.objects.filter(
                user=request.user, is_active=True, tenant__status=Tenant.Status.ACTIVE
            ).select_related("tenant")
            selected = request.session.get("tenant_id")
            if selected:
                membership = memberships.filter(tenant_id=selected).first()
                if membership:
                    request.tenant = membership.tenant
            if request.tenant is None:
                membership = memberships.first()
                if membership:
                    request.tenant = membership.tenant
                    request.session["tenant_id"] = membership.tenant_id
        if (
            request.user.is_authenticated
            and settings.REGISTRATION_EMAIL_VERIFICATION_REQUIRED
            and self._has_pending_owner_verification(request.user)
        ):
            allowed = (
                request.path in PENDING_ALLOWED_PATHS
                or request.path.startswith(("/static/", "/register/verify/", "/health/"))
            )
            if not allowed and not self._is_safe_asset(request.path):
                return redirect("registration-status")
        return self.get_response(request)

    @staticmethod
    def _is_safe_asset(path):
        return path.startswith(("/api/v1/docs", "/api/v1/schema", "/api/v1/redoc"))

    @staticmethod
    def _has_pending_owner_verification(user):
        return Membership.objects.filter(
            user=user,
            is_active=True,
            role=Membership.Role.OWNER,
            tenant__status=Tenant.Status.PENDING,
            tenant__email_verified_at__isnull=True,
        ).exists()


class AuditRequestMiddleware:
    """Set konteks aktor sepanjang request web dan bersihkan setelah selesai."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = set_audit_request(request)
        try:
            return self.get_response(request)
        finally:
            reset_audit_request(token)
