"""Konteks template untuk shell aplikasi Hifa."""

from django.conf import settings
from django.core.cache import cache

from .models import Feature, Membership
from .services import feature_enabled, nav_cache_key

# Peta fitur katalog ke nama route yang sudah tersedia pada tahap berjalan.
NAV_ROUTE_MAP = {
    "dashboard": "dashboard",
    "audit-trail": "audit-trail",
}


def get_nav_features(user_id, tenant):
    """Susun menu fitur aktif tenant dengan cache 5 menit."""
    key = nav_cache_key(user_id, tenant.pk if tenant else "none")
    cached = cache.get(key)
    if cached is not None:
        return cached
    nav_features = []
    if tenant:
        features = (
            Feature.objects.filter(is_active=True, parent__isnull=True)
            .prefetch_related("children")
            .order_by("sort_order", "name")
        )
        for feature in features:
            if not feature_enabled(tenant, feature.code):
                continue
            children = [
                {"feature": child, "url_name": NAV_ROUTE_MAP.get(child.code)}
                for child in feature.children.all()
                if child.is_active
                and child.code in NAV_ROUTE_MAP
                and feature_enabled(tenant, child.code)
            ]
            url_name = NAV_ROUTE_MAP.get(feature.code)
            if url_name or children:
                nav_features.append({"feature": feature, "url_name": url_name, "children": children})
    cache.set(key, nav_features, 300)
    return nav_features


def shell_context(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {
            "tenant": None,
            "tenant_memberships": [],
            "nav_features": [],
            "audit_trail_available": False,
            "STATIC_VERSION": settings.STATIC_VERSION,
        }
    memberships = list(
        Membership.objects.filter(user=user, is_active=True, tenant__status="active")
        .select_related("tenant")
        .order_by("tenant__name")
    )
    tenant = getattr(request, "tenant", None)
    current = next((item for item in memberships if tenant and item.tenant_id == tenant.pk), None)
    can_audit = bool(
        tenant
        and feature_enabled(tenant, "audit-trail")
        and (
            user.is_superuser
            or current is None
            or current.role in ("owner", "admin", "manager")
        )
    )
    return {
        "tenant": tenant,
        "tenant_memberships": memberships,
        "current_membership": current,
        "nav_features": get_nav_features(user.pk, tenant),
        "audit_trail_available": can_audit,
        "STATIC_VERSION": settings.STATIC_VERSION,
    }
