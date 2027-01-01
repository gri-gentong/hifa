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
    production_bibit = Feature.objects.create(
        code="production-bibit", name="Produksi Bibit", sort_order=38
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
    hr = Feature.objects.create(
        code="hr", name="SDM / HR", is_core=False, sort_order=48
    )
    customer = Feature.objects.create(
        code="customer", name="Pelanggan", is_core=False, sort_order=70
    )
    iot = Feature.objects.create(
        code="iot",
        name="Monitor IoT",
        is_core=False,
        is_addon=True,
        sort_order=85,
    )
    settings = Feature.objects.create(
        code="settings", name="Pengaturan", is_core=True, sort_order=90
    )
    result = {
        "dashboard": dashboard,
        "stock": stock,
        "production-baglog": production,
        "production-bibit": production_bibit,
        "sales": sales,
        "finance": finance,
        "reporting": reporting,
        "hr": hr,
        "customer": customer,
        "iot": iot,
        "settings": settings,
    }
    for order, code, name in (
        (35, "production-overhead", "Overhead Produksi"),
        (36, "hpp-report", "Laporan HPP"),
    ):
        result[code] = Feature.objects.create(
            code=code, name=name, parent=production, sort_order=order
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
def kumbung(tenant):
    from production.models import Kumbung

    return Kumbung.objects.create(tenant=tenant, name="Kumbung A")


@pytest.fixture
def device_creds(tenant, kumbung):
    from iot.device_auth import generate_device_token
    from iot.models import IoTDevice

    raw, token_hash, last4 = generate_device_token()
    device = IoTDevice.objects.create(
        tenant=tenant,
        name="Sensor 1",
        code="IOT-TEST-1",
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=True,
    )
    return device, raw
