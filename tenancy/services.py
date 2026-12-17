"""Layanan domain tenancy: keanggotaan, hak fitur, dan invalidasi cache."""

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from .models import Feature, Membership, Subscription, TenantFeatureAddon


def nav_cache_key(user_id, tenant_id):
    return f"nav_features:{user_id}:{tenant_id}"


def membership_for(user, tenant):
    if not getattr(user, "is_authenticated", False) or tenant is None:
        return None
    return Membership.objects.filter(user=user, tenant=tenant, is_active=True).first()


def user_can_access_tenant(user, tenant):
    if not getattr(user, "is_authenticated", False) or tenant is None:
        return False
    return bool(user.is_superuser or membership_for(user, tenant))


def _expiry_query(now, field):
    return Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__gt": now})


def models_q_expiry(now):
    return _expiry_query(now, "expires_at")


def models_q_addon_expiry(now):
    return _expiry_query(now, "ends_at")


def feature_enabled(tenant, code):
    """Cek hak satu fitur secara eksplisit; induk tidak otomatis memberi subfitur."""
    if tenant is None:
        return False
    feature = Feature.objects.filter(code=code, is_active=True).first()
    if feature is None:
        return False
    if feature.is_core:
        return True
    now = timezone.now()
    plan_grant = (
        Subscription.objects.filter(
            tenant=tenant,
            status__in=[Subscription.Status.ACTIVE, Subscription.Status.TRIALING],
            plan__is_active=True,
            plan__features=feature,
        )
        .filter(_expiry_query(now, "expires_at"))
        .exists()
    )
    if plan_grant:
        return True
    return (
        TenantFeatureAddon.objects.filter(
            tenant=tenant,
            feature=feature,
            is_enabled=True,
            starts_at__lte=now,
        )
        .filter(_expiry_query(now, "ends_at"))
        .exists()
    )


def invalidate_nav_cache(user_id, tenant_id):
    cache.delete(nav_cache_key(user_id, tenant_id))


def invalidate_tenant_nav_cache(tenant):
    """Hapus cache menu seluruh anggota tenant setelah entitlement berubah."""
    user_ids = Membership.objects.filter(tenant=tenant).values_list("user_id", flat=True)
    for user_id in user_ids:
        invalidate_nav_cache(user_id, tenant.pk)


def revoke_api_tokens(user):
    """Blacklist seluruh refresh/access token JWT yang masih beredar milik pengguna."""
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

    tokens = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
    BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in tokens], ignore_conflicts=True
    )
    return len(tokens)
