"""Helper konteks bersama untuk halaman pengelolaan Portal Mitra."""

from tenancy.access import is_tenant_manager

from ..models import PartnerInvitation, PartnerLink


def manage_context(request, **extra):
    """Konteks dasar untuk seluruh halaman `/portal/kelola/`."""
    tenant = request.tenant
    context = {
        "page_title": "Portal Mitra",
        "portal_manage_tab": "",
        # Task 8 akan menghitung jumlah permintaan baru yang belum dibaca.
        "new_request_count": 0,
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
