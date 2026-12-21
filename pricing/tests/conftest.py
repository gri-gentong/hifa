import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from tenancy.models import Feature, Membership, Plan, PlanFeature, Subscription, Tenant

User = get_user_model()


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def features():
    dashboard = Feature.objects.create(
        code="dashboard", name="Dashboard", is_core=True, sort_order=1
    )
    stock = Feature.objects.create(
        code="stock-material", name="Persediaan Bahan", is_core=True, sort_order=2
    )
    production = Feature.objects.create(
        code="production-baglog", name="Produksi Baglog", sort_order=30
    )
    settings = Feature.objects.create(
        code="settings", name="Pengaturan", is_core=True, sort_order=90
    )
    finance = Feature.objects.create(code="finance", name="Keuangan", sort_order=45)
    return {
        "dashboard": dashboard,
        "stock": stock,
        "production-baglog": production,
        "settings": settings,
        "finance": finance,
    }


@pytest.fixture
def plan(features):
    plan = Plan.objects.create(
        code="pro",
        name="Pro",
        monthly_price=150000,
        yearly_price=1500000,
        max_users=5,
    )
    for key in ("dashboard", "stock", "production-baglog", "settings", "finance"):
        PlanFeature.objects.create(plan=plan, feature=features[key])
    return plan


@pytest.fixture
def owner():
    return User.objects.create_user(email="pemilik@hifa", password="rahasia-kuat-123")


@pytest.fixture
def tenant(owner, plan):
    tenant = Tenant.objects.create(
        name="Jamur Jaya",
        slug="jamur-jaya",
        status=Tenant.Status.ACTIVE,
        email=owner.email,
    )
    Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)
    Subscription.objects.create(
        tenant=tenant, plan=plan, status=Subscription.Status.ACTIVE
    )
    return tenant


@pytest.fixture
def make_member(tenant):
    def create(email, role, *, tenant=tenant):
        user = User.objects.create_user(email=email, password="rahasia-kuat-123")
        Membership.objects.create(user=user, tenant=tenant, role=role)
        return user

    return create


@pytest.fixture
def other_tenant(plan):
    user = User.objects.create_user(
        email="pemilik-lain@hifa", password="rahasia-kuat-123"
    )
    tenant = Tenant.objects.create(
        name="Jamur Lain",
        slug="jamur-lain",
        status=Tenant.Status.ACTIVE,
        email=user.email,
    )
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    Subscription.objects.create(
        tenant=tenant, plan=plan, status=Subscription.Status.ACTIVE
    )
    return tenant, user
