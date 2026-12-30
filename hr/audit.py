"""Pencatatan jejak audit pembacaan data upah HR."""

from tenancy.models import TenantAuditLog


def record_hr_read(
    tenant, user, *, object_type, object_id="", object_label="", request=None
):
    """Catat satu entri READ web atas data upah tanpa menulis data sensitif."""
    if tenant is None or getattr(tenant, "pk", None) is None:
        return None
    if user is None or getattr(user, "pk", None) is None:
        return None
    if not getattr(user, "is_authenticated", False):
        return None

    request_path = ""
    if request is not None:
        request_path = str(getattr(request, "path", "") or "")[:255]

    return TenantAuditLog.objects.create(
        tenant_key=tenant.pk,
        tenant_name=str(tenant.name or "")[:120],
        actor_key=user.pk,
        actor_label=str(user.get_username() or "")[:150],
        action=TenantAuditLog.Action.READ,
        object_type=str(object_type or "")[:100],
        object_id=str(object_id or "")[:64],
        object_label=str(object_label or "")[:255],
        source=TenantAuditLog.Source.WEB,
        request_path=request_path,
    )
