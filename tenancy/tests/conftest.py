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
def user():
    return User.objects.create_user(email="budi@hifa", password="rahasia-kuat-123")


@pytest.fixture
def staff_user():
    return User.objects.create_user(
        email="admin@hifa", password="rahasia-kuat-123", is_staff=True, is_superuser=True
    )


@pytest.fixture
def features():
    dashboard = Feature.objects.create(
        code="dashboard", name="Dashboard", is_core=True, sort_order=1
    )
    stock = Feature.objects.create(code="stock-material", name="Persediaan Bahan", is_core=True, sort_order=2)
    settings = Feature.objects.create(code="settings", name="Pengaturan", is_core=True, sort_order=3)
    audit = Feature.objects.create(code="audit-trail", name="Riwayat Perubahan", sort_order=4)
    iot = Feature.objects.create(code="iot", name="Monitor IoT", is_addon=True, sort_order=5)
    sales = Feature.objects.create(code="sales", name="Penjualan", sort_order=6)
    return {
        "dashboard": dashboard, "stock": stock, "settings": settings,
        "audit": audit, "iot": iot, "sales": sales,
    }


@pytest.fixture
def plan(features):
    plan = Plan.objects.create(
        code="pro", name="Pro", monthly_price=150000, yearly_price=1500000, max_users=5
    )
    for key in ("dashboard", "stock", "settings", "audit", "sales"):
        PlanFeature.objects.create(plan=plan, feature=features[key])
    return plan


@pytest.fixture
def tenant(user, plan):
    tenant = Tenant.objects.create(
        name="Jamur Jaya", slug="jamur-jaya", status=Tenant.Status.ACTIVE, email=user.email
    )
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=tenant, plan=plan, status=Subscription.Status.ACTIVE)
    return tenant
