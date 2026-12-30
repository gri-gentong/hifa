"""Layanan domain tenancy: keanggotaan, hak fitur, dan invalidasi cache."""

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Feature, Membership, Subscription, Tenant, TenantFeatureAddon

OPEN_SUBSCRIPTION_STATUSES = (
    Subscription.Status.ACTIVE,
    Subscription.Status.TRIALING,
    Subscription.Status.PAST_DUE,
)

ADDON_STATUS_LABELS = {
    "active": "Aktif",
    "scheduled": "Terjadwal",
    "expired": "Kedaluwarsa",
    "inactive": "Nonaktif",
}


def addon_status(grant, now=None):
    """Klasifikasikan status efektif add-on terhadap waktu saat ini."""
    if grant is None or not grant.is_enabled:
        return "inactive"
    now = now or timezone.now()
    if grant.ends_at is not None and grant.ends_at <= now:
        return "expired"
    if grant.starts_at > now:
        return "scheduled"
    return "active"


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


def change_subscription(tenant, *, plan, status, expires_at=None, auto_renew=False):
    """Ubah paket/status langganan; paket sama memperbarui baris di tempat."""
    with transaction.atomic():
        open_subs = list(
            Subscription.objects.filter(
                tenant=tenant, status__in=OPEN_SUBSCRIPTION_STATUSES
            ).order_by("-started_at", "-id")
        )
        if open_subs and open_subs[0].plan_id == plan.pk:
            target = open_subs[0]
            target.status = status
            target.expires_at = expires_at
            target.auto_renew = auto_renew
            target.save(update_fields=["status", "expires_at", "auto_renew", "updated_at"])
            for other in open_subs[1:]:
                other.status = Subscription.Status.CANCELLED
                other.save(update_fields=["status", "updated_at"])
        else:
            for old in open_subs:
                old.status = Subscription.Status.CANCELLED
                old.save(update_fields=["status", "updated_at"])
            target = Subscription.objects.create(
                tenant=tenant,
                plan=plan,
                status=status,
                expires_at=expires_at,
                auto_renew=auto_renew,
                started_at=timezone.now(),
            )
    invalidate_tenant_nav_cache(tenant)
    return target


def expire_due_subscriptions(now=None, *, tenant=None):
    """Tandai langganan terbuka yang melewati expires_at sebagai expired."""
    now = now or timezone.now()
    queryset = Subscription.objects.filter(
        status__in=OPEN_SUBSCRIPTION_STATUSES,
        expires_at__isnull=False,
        expires_at__lte=now,
    )
    if tenant is not None:
        queryset = queryset.filter(tenant=tenant)

    # Ambil tenant terdampak sebelum bulk update agar cache entitlement tetap
    # diinvalidasi, tanpa memuat setiap objek Subscription ke dalam memori.
    affected_tenant_ids = list(queryset.values_list("tenant_id", flat=True).distinct())
    count = queryset.update(status=Subscription.Status.EXPIRED, updated_at=now)

    if affected_tenant_ids:
        affected_tenants = Tenant.objects.filter(pk__in=affected_tenant_ids)
        for affected in affected_tenants:
            invalidate_tenant_nav_cache(affected)
    return count


def revoke_api_tokens(user):
    """Blacklist seluruh refresh/access token JWT yang masih beredar milik pengguna."""
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

    tokens = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
    BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in tokens], ignore_conflicts=True
    )
    return len(tokens)
