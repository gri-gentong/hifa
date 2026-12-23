from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from finance.models import AccountingPeriod, FiscalYear, JournalEntry
from inventory.models import Material, MaterialPurchase
from inventory.services import ensure_default_units
from production.models import MixingBatch
from tenancy.models import Feature, Membership, PlanFeature, Tenant

pytestmark = pytest.mark.django_db


def _enable(plan, code, name):
    feature, _ = Feature.objects.get_or_create(
        code=code, defaults={"name": name, "is_active": True}
    )
    PlanFeature.objects.get_or_create(plan=plan, feature=feature)
    return feature


def _material(tenant, name="Serbuk Kayu"):
    unit = ensure_default_units(tenant)["kg"]
    return Material.objects.create(
        tenant=tenant,
        name=name,
        unit=unit,
        minimum_stock=Decimal("1"),
        unit_price=Decimal("5000"),
    )


def _journal(tenant, owner, number="JV-2026-001", description="Penjualan jamur segar"):
    today = timezone.localdate()
    fiscal_year, _ = FiscalYear.objects.get_or_create(
        tenant=tenant,
        year=today.year,
        defaults={
            "start_date": date(today.year, 1, 1),
            "end_date": date(today.year, 12, 31),
        },
    )
    period, _ = AccountingPeriod.objects.get_or_create(
        tenant=tenant,
        fiscal_year=fiscal_year,
        period=date(today.year, today.month, 1),
    )
    return JournalEntry.objects.create(
        tenant=tenant,
        number=number,
        date=today,
        period=period,
        description=description,
        status=JournalEntry.Status.DRAFT,
        created_by=owner,
    )


def test_search_global_menemukan_record_tenant_sesuai_fitur(
    client, tenant, plan, user
):
    _enable(plan, "production-baglog", "Produksi Baglog")
    _enable(plan, "finance", "Keuangan")
    material = _material(tenant)
    purchase = MaterialPurchase.objects.create(
        tenant=tenant,
        reference="PO-777",
        payment_type=MaterialPurchase.PaymentType.CASH,
    )
    batch = MixingBatch.objects.create(
        tenant=tenant, batch_number="MX-2026-001", estimated_baglog_count=100
    )
    journal = _journal(tenant, user)

    client.force_login(user)
    url = reverse("global-search")

    material_response = client.get(url, {"q": "serbuk"})
    assert material_response.status_code == 200
    data = material_response.json()
    assert "results" in data and "actions" in data
    results = data["results"]
    assert any(
        item["type"] == "material"
        and "Serbuk Kayu" in item["label"]
        and reverse("material-list") in item["url"]
        for item in results
    ), results
    assert all(item["url"] for item in results)

    purchase_results = client.get(url, {"q": "PO-777"}).json()["results"]
    assert any(
        item["type"] == "purchase"
        and item["url"] == reverse("material-purchase-detail", args=[purchase.pk])
        for item in purchase_results
    ), purchase_results

    batch_results = client.get(url, {"q": "MX-2026-001"}).json()["results"]
    assert any(
        item["type"] == "batch"
        and "MX-2026-001" in item["label"]
        and reverse("production-dashboard") in item["url"]
        for item in batch_results
    ), batch_results

    journal_results = client.get(url, {"q": "JV-2026-001"}).json()["results"]
    assert any(
        item["type"] == "journal"
        and item["url"] == reverse("finance-journal-detail", args=[journal.pk])
        for item in journal_results
    ), journal_results
    assert material.name and batch.batch_number


def test_search_global_isolasi_tenant_dan_feature_flag(client, tenant, plan, user):
    material = _material(tenant, name="Rahasia Tenant Satu")
    other = Tenant.objects.create(
        name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE
    )
    _material(other, name="Rahasia Tenant Lain")
    _journal(tenant, user, number="JV-RAHASIA", description="Jurnal rahasia")
    # finance tidak diberikan ke paket tenant -> jurnal tidak boleh muncul
    client.force_login(user)
    url = reverse("global-search")
    results = client.get(url, {"q": "Rahasia"}).json()["results"]
    labels = " ".join(item["label"] for item in results)
    assert "Rahasia Tenant Satu" in labels
    assert "Rahasia Tenant Lain" not in labels
    assert all(item["type"] != "journal" for item in results)

    # query terlalu pendek mengembalikan hasil kosong tetapi aksi tetap tersedia
    short = client.get(url, {"q": "s"}).json()
    assert short["results"] == []
    assert short["actions"]

    # operator tetap bisa mencari, tetapi aksi pengelolaan tidak dikirim
    operator = user.__class__.objects.create_user(
        email="operator-cari@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(
        user=operator, tenant=tenant, role=Membership.Role.OPERATOR
    )
    client.force_login(operator)
    operator_actions = client.get(url, {"q": "serbuk"}).json()["actions"]
    labels = [item["label"] for item in operator_actions]
    assert "Tambah pengguna" not in labels
    assert "Jurnal baru" not in labels
    assert material.name


def test_dashboard_memuat_command_palette_dan_shortcut(client, tenant, user):
    client.force_login(user)
    html = client.get(reverse("dashboard")).content.decode()
    assert "data-command-palette" in html
    assert 'role="dialog"' in html
    assert 'aria-modal="true"' in html
    assert f'data-command-search-url="{reverse("global-search")}"' in html
    assert 'x-show="commandOpen"' in html
    assert "commandResults" in html

    app_js = (
        __import__("pathlib").Path(__file__).resolve().parents[2]
        / "static/js/app.js"
    ).read_text(encoding="utf-8")
    for marker in ("openCommand", "closeCommand", "searchCommand", "commandOpen"):
        assert marker in app_js, marker
    assert "Ctrl" in app_js or "metaKey" in app_js or "ctrlKey" in app_js
