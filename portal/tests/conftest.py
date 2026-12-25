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
        code="dashboard", name="Dashboard", is_core=True, sort_order=10
    )
    stock = Feature.objects.create(
        code="stock-material", name="Persediaan Bahan", is_core=True, sort_order=20
    )
    production = Feature.objects.create(
        code="production-baglog", name="Produksi Baglog", sort_order=30
    )
    sales = Feature.objects.create(
        code="sales", name="Penjualan", is_core=False, sort_order=40
    )
    finance = Feature.objects.create(
        code="finance", name="Keuangan", is_core=False, sort_order=45
    )
    reporting = Feature.objects.create(
        code="reporting",
        name="Laporan & Analitik",
        is_core=False,
        is_addon=True,
        sort_order=47,
    )
    customer = Feature.objects.create(
        code="customer", name="Pelanggan", is_core=False, sort_order=70
    )
    portal_customer = Feature.objects.create(
        code="portal-customer", name="Portal Pelanggan", is_core=False, sort_order=80
    )
    settings = Feature.objects.create(
        code="settings", name="Pengaturan", is_core=True, sort_order=90
    )
    mushroom_sales = Feature.objects.create(
        code="mushroom-sales", name="Panen & Jamur Segar", sort_order=41
    )
    mushroom_harvest = Feature.objects.create(
        code="mushroom-harvest",
        name="Catatan Panen",
        parent=mushroom_sales,
        sort_order=42,
    )
    result = {
        "dashboard": dashboard,
        "stock": stock,
        "production-baglog": production,
        "sales": sales,
        "finance": finance,
        "reporting": reporting,
        "customer": customer,
        "portal-customer": portal_customer,
        "mushroom-sales": mushroom_sales,
        "mushroom-harvest": mushroom_harvest,
        "settings": settings,
    }
    for order, code, name in (
        (35, "production-overhead", "Overhead Produksi"),
        (36, "hpp-report", "Laporan HPP"),
    ):
        result[code] = Feature.objects.create(
            code=code, name=name, sort_order=order
        )
    return result


@pytest.fixture
def plan(features):
    plan = Plan.objects.create(
        code="basic",
        name="Basic",
        monthly_price=100000,
        yearly_price=1000000,
        max_users=5,
    )
    for feature in features.values():
        PlanFeature.objects.create(plan=plan, feature=feature)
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


@pytest.fixture
def customer(tenant):
    from sales.models import Customer

    return Customer.objects.create(tenant=tenant, name="Pembeli Mitra")


@pytest.fixture
def supplier(tenant):
    from inventory.models import Supplier

    return Supplier.objects.create(tenant=tenant, name="Pemasok Mitra")
