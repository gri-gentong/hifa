"""Helper konteks bersama untuk halaman pengelolaan Portal Mitra."""

from tenancy.access import is_tenant_manager

from ..models import PartnerInvitation, PartnerLink, PortalRequest


def manage_context(request, **extra):
    """Konteks dasar untuk seluruh halaman `/portal/kelola/`."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        new_request_count = 0
    else:
        new_request_count = PortalRequest.objects.filter(
            tenant=tenant, status=PortalRequest.Status.NEW
        ).count()
    context = {
        "page_title": "Portal Mitra",
        "portal_manage_tab": "",
        "new_request_count": new_request_count,
        "can_manage": is_tenant_manager(request.user, tenant),
        "active_link_count": PartnerLink.objects.filter(
            tenant=tenant, is_active=True
        ).count(),
        "pending_invitation_count": PartnerInvitation.objects.filter(
            tenant=tenant, status=PartnerInvitation.Status.PENDING
        ).count(),
    }
    context.update(extra)
    return context
