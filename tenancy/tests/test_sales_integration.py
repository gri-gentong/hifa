import re
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from sales.models import Customer, SalesInvoice, SalesOrder
from tenancy.audit_trail import _eligible, audited_model_labels
from tenancy.context_processors import (
    NAV_ACTIVE_PREFIXES,
    NAV_ROUTE_MAP,
    active_feature_code,
    build_command_actions,
)
from tenancy.management.commands.seed_catalog import (
    BASIC_FEATURES,
    PLAN_SPECS,
    PRO_FEATURES,
)
from tenancy.models import (
    Feature,
    Membership,
    Plan,
    PlanFeature,
    Subscription,
    Tenant,
    TenantAuditLog,
)
from tenancy.services import feature_enabled

pytestmark = pytest.mark.django_db


def _enable(plan, code, name):
    feature, _ = Feature.objects.get_or_create(
        code=code,
        defaults={"name": name, "is_active": True},
    )
    PlanFeature.objects.get_or_create(plan=plan, feature=feature)
    return feature


def _module_tabs(html):
    match = re.search(r'<nav class="module-tabs".*?</nav>', html, re.S)
    return match.group(0) if match else ""


def _customer(tenant, name="Pelanggan Zamrud", **extra):
    defaults = {
        "phone": "08127777",
        "email": "zamrud@contoh.id",
        "address": "Jalan Jamur 1",
    }
    defaults.update(extra)
    return Customer.objects.create(tenant=tenant, name=name, **defaults)


# ===== Katalog fitur =====


def test_katalog_seed_basic_memuat_sales_customer_dan_pro_tanpa_duplikasi():
    assert "sales" in BASIC_FEATURES
    assert "customer" in BASIC_FEATURES
    assert len(PRO_FEATURES) == len(set(PRO_FEATURES))
    assert PRO_FEATURES.count("customer") == 1
    pro_description = PLAN_SPECS[Plan.Code.PRO][1].lower()
    assert "pelanggan" not in pro_description


def test_seed_catalog_idempoten_dan_tenant_basic_lama_mendapat_customer():
    call_command("seed_catalog", stdout=StringIO())
    call_command("seed_catalog", stdout=StringIO())

    assert Feature.objects.filter(code="customer").count() == 1
    assert Plan.objects.count() == 3
    basic = Plan.objects.get(code=Plan.Code.BASIC)
    assert basic.features.filter(code="sales").exists()
    assert basic.features.filter(code="customer").exists()
    pro = Plan.objects.get(code=Plan.Code.PRO)
    assert pro.features.filter(code="customer").count() == 1
    assert (
        PlanFeature.objects.filter(plan=pro, feature__code="customer").count() == 1
    )

    old_tenant = Tenant.objects.create(
        name="Basic Lama", slug="basic-lama", status=Tenant.Status.ACTIVE
    )
    Subscription.objects.create(
        tenant=old_tenant, plan=basic, status=Subscription.Status.ACTIVE
    )
    PlanFeature.objects.filter(plan=basic, feature__code="customer").delete()
    assert feature_enabled(old_tenant, "customer") is False

    call_command("seed_catalog", stdout=StringIO())
    assert PlanFeature.objects.filter(
        plan=basic, feature__code="customer"
    ).exists()
    assert feature_enabled(old_tenant, "customer") is True


# ===== Navigasi =====


def test_nav_route_map_prefix_dan_sidebar_penjualan_pelanggan(
    client, tenant, user, plan
):
    assert NAV_ROUTE_MAP["sales"] == "sales-dashboard"
    assert NAV_ROUTE_MAP["customer"] == "sales-customer-list"
    assert NAV_ACTIVE_PREFIXES["sales"] == ("sales-",)
    assert NAV_ACTIVE_PREFIXES["customer"] == ("sales-customer-",)
    keys = list(NAV_ACTIVE_PREFIXES)
    assert keys.index("customer") < keys.index("sales")

    def active_code(url_name):
        request = SimpleNamespace(
            resolver_match=SimpleNamespace(url_name=url_name)
        )
        return active_feature_code(request)

    assert active_code("sales-customer-list") == "customer"
    assert active_code("sales-customer-create") == "customer"
    assert active_code("sales-customer-update") == "customer"
    assert active_code("sales-dashboard") == "sales"
    assert active_code("sales-order-detail") == "sales"

    # Fitur mushroom-sales belum memiliki URL map; tidak boleh membuat shell gagal.
    _enable(plan, "mushroom-sales", "Panen & Jamur Segar")
    client.force_login(user)
    cache.clear()
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    sidebar = (
        response.content.decode()
        .split('<aside id="app-sidebar"', 1)[1]
        .split("</aside>", 1)[0]
    )
    assert "Penjualan &amp; Distribusi" in sidebar
    assert "Penjualan" in sidebar
    assert f'href="{reverse("sales-dashboard")}"' in sidebar
    assert f'href="{reverse("sales-customer-list")}"' not in sidebar

    _enable(plan, "customer", "Pelanggan")
    cache.clear()
    sidebar = (
        client.get(reverse("dashboard"))
        .content.decode()
        .split('<aside id="app-sidebar"', 1)[1]
        .split("</aside>", 1)[0]
    )
    assert "Pelanggan" in sidebar
    assert f'href="{reverse("sales-customer-list")}"' in sidebar


# ===== Tab modul =====


def test_module_tabs_sales_dan_reporting(client, tenant, user, plan):
    client.force_login(user)

    response = client.get(reverse("sales-dashboard"))
    assert response.status_code == 200
    tabs = _module_tabs(response.content.decode())
    for label in (
        "Ringkasan",
        "Pesanan",
        "Tagihan",
        "Piutang",
        "Harga Jual",
        "Laporan",
    ):
        assert label in tabs, label
    assert "Pelanggan" not in tabs
    assert f'href="{reverse("sales-report")}"' in tabs

    _enable(plan, "customer", "Pelanggan")
    cache.clear()
    tabs = _module_tabs(client.get(reverse("sales-dashboard")).content.decode())
    assert "Pelanggan" in tabs
    assert f'href="{reverse("sales-customer-list")}"' in tabs

    report_response = client.get(reverse("sales-report"))
    assert report_response.status_code == 200
    report_tabs = _module_tabs(report_response.content.decode())
    assert "Laporan Penjualan" in report_tabs
    assert f'href="{reverse("sales-report")}"' in report_tabs

    # Template aman dirender tanpa URL/feature konteks tambahan.
    empty_sales_tabs = render_to_string(
        "tenancy/partials/module_tabs.html", {"module": "sales"}
    )
    assert "Ringkasan" in empty_sales_tabs
    assert "Pelanggan" not in empty_sales_tabs
    empty_report_tabs = render_to_string(
        "tenancy/partials/module_tabs.html", {"module": "reporting"}
    )
    assert "Laporan HPP" in empty_report_tabs
    assert "Laporan Penjualan" not in empty_report_tabs
    sales_report_tabs = render_to_string(
        "tenancy/partials/module_tabs.html",
        {"module": "reporting", "sales_report_available": True},
    )
    assert "Laporan Penjualan" in sales_report_tabs


# ===== Command palette =====


def test_command_actions_penjualan_dan_pelanggan_sesuai_peran(
    tenant, user, plan
):
    _enable(plan, "customer", "Pelanggan")
    owner_membership = Membership.objects.get(user=user, tenant=tenant)
    actions = build_command_actions(
        tenant=tenant,
        user=user,
        membership=owner_membership,
        can_audit=False,
    )
    by_label = {action["label"]: action for action in actions}
    assert by_label["Buka penjualan"]["href"] == reverse("sales-dashboard")
    assert by_label["Buat pesanan"]["href"] == reverse("sales-order-create")
    assert by_label["Tambah pelanggan"]["href"] == reverse(
        "sales-customer-create"
    )

    operator = user.__class__.objects.create_user(
        email="operator-penjualan@hifa", password="rahasia-kuat-123"
    )
    operator_membership = Membership.objects.create(
        user=operator, tenant=tenant, role=Membership.Role.OPERATOR
    )
    operator_labels = {
        action["label"]
        for action in build_command_actions(
            tenant=tenant,
            user=operator,
            membership=operator_membership,
            can_audit=False,
        )
    }
    assert "Buka penjualan" in operator_labels
    assert "Buat pesanan" not in operator_labels
    assert "Tambah pelanggan" not in operator_labels


# ===== Global search =====


def test_search_global_penjualan_pelanggan_dan_isolasi_tenant(
    client, tenant, user, plan
):
    _enable(plan, "customer", "Pelanggan")
    today = timezone.localdate()
    customer = _customer(tenant)
    order = SalesOrder.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=today,
        created_by=user,
    )
    invoice = SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=today,
        total=Decimal("125000"),
        created_by=user,
    )
    customer.name = "Pelanggan Terbaru"
    customer.save()

    other = Tenant.objects.create(
        name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE
    )
    other_customer = _customer(other, name="Pelanggan Terbaru Lain")
    other_order = SalesOrder.objects.create(
        tenant=other, customer=other_customer, order_date=today
    )
    SalesInvoice.objects.create(
        tenant=other,
        order=other_order,
        customer=other_customer,
        invoice_date=today,
        total=Decimal("99000"),
    )

    client.force_login(user)
    url = reverse("global-search")

    order_number_results = client.get(
        url, {"q": order.order_number}
    ).json()["results"]
    assert any(
        item["type"] == "order"
        and item["label"] == order.order_number
        and item["url"] == reverse("sales-order-detail", args=[order.pk])
        for item in order_number_results
    ), order_number_results

    # Pencarian nama snapshot pelanggan pada pesanan dan tagihan.
    snapshot_results = client.get(url, {"q": "Pelanggan Zamrud"}).json()[
        "results"
    ]
    assert any(
        item["type"] == "order"
        and order.order_number in item["label"]
        and "Pelanggan Zamrud" in item["meta"]
        and item["url"] == reverse("sales-order-detail", args=[order.pk])
        for item in snapshot_results
    ), snapshot_results
    assert any(
        item["type"] == "invoice"
        and invoice.invoice_number in item["label"]
        and "Pelanggan Zamrud" in item["meta"]
        and item["url"] == reverse("sales-invoice-detail", args=[invoice.pk])
        for item in snapshot_results
    ), snapshot_results
    assert all(item["type"] != "customer" for item in snapshot_results)

    invoice_results = client.get(
        url, {"q": invoice.invoice_number}
    ).json()["results"]
    assert any(
        item["type"] == "invoice"
        and item["label"] == invoice.invoice_number
        and item["url"] == reverse("sales-invoice-detail", args=[invoice.pk])
        for item in invoice_results
    ), invoice_results

    customer_results = client.get(url, {"q": "Terbaru"}).json()["results"]
    assert any(
        item["type"] == "customer"
        and item["label"] == "Pelanggan Terbaru"
        and reverse("sales-customer-list") in item["url"]
        for item in customer_results
    ), customer_results
    assert all("Lain" not in item["label"] for item in customer_results)
    assert all("Lain" not in item["meta"] for item in customer_results)

    contact_results = client.get(url, {"q": "08127777"}).json()["results"]
    assert any(
        item["type"] == "customer"
        and item["label"] == "Pelanggan Terbaru"
        for item in contact_results
    ), contact_results

    # Feature flag: tanpa customer, pelanggan tidak muncul; tanpa sales,
    # dokumen penjualan juga tidak muncul.
    PlanFeature.objects.filter(plan=plan, feature__code="customer").delete()
    no_customer_results = client.get(url, {"q": "Terbaru"}).json()["results"]
    assert all(item["type"] != "customer" for item in no_customer_results)
    PlanFeature.objects.filter(plan=plan, feature__code="sales").delete()
    no_sales_results = client.get(url, {"q": "Pelanggan Zamrud"}).json()[
        "results"
    ]
    assert all(
        item["type"] not in {"order", "invoice"} for item in no_sales_results
    )


# ===== Audit trail =====


def test_audit_sales_eligible_labels_dan_log_sinyal(tenant, user):
    assert _eligible(Customer(tenant=tenant, name="Probe")) is True
    labels = set(audited_model_labels())
    for label in (
        "sales.customer",
        "sales.salesorder",
        "sales.salesorderline",
        "sales.salesinvoice",
        "sales.salesinvoiceline",
        "sales.salesprice",
        "sales.salesproduct",
        "sales.salesreservation",
        "sales.salesreservationmovement",
        "sales.saleslatecost",
        "sales.salespayment",
    ):
        assert label in labels, label

    customer = Customer.objects.create(
        tenant=tenant,
        name="Audit Pelanggan",
        phone="0811",
        created_by=user,
    )
    customer_pk = str(customer.pk)
    logs = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="sales.customer",
        object_id=customer_pk,
    )
    assert logs.filter(action=TenantAuditLog.Action.CREATE).exists()

    customer.phone = "0822"
    customer.save(update_fields=["phone"])
    update_log = logs.filter(action=TenantAuditLog.Action.UPDATE).order_by(
        "-id"
    ).first()
    assert update_log is not None
    assert update_log.before.get("phone") == "0811"
    assert update_log.after.get("phone") == "0822"

    customer.delete()
    assert TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="sales.customer",
        object_id=customer_pk,
        action=TenantAuditLog.Action.DELETE,
    ).exists()

    order = SalesOrder.objects.create(
        tenant=tenant,
        customer=_customer(tenant, name="Audit Pesanan"),
        order_date=timezone.localdate(),
        created_by=user,
    )
    order_logs = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="sales.salesorder",
        object_id=str(order.pk),
    )
    assert order_logs.filter(action=TenantAuditLog.Action.CREATE).exists()
    order.status = SalesOrder.Status.APPROVED
    order.save(update_fields=["status", "updated_at"])
    order_update = order_logs.filter(
        action=TenantAuditLog.Action.UPDATE
    ).order_by("-id").first()
    assert order_update is not None
    assert order_update.after.get("status") == SalesOrder.Status.APPROVED
