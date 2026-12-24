import re
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from production.models import ProductionOverheadItem, ProductionOverheadPeriod
from production.overhead import close_overhead_month, save_overhead_item
from tenancy.models import Membership, PlanFeature

from .helpers import ChainFactory

pytestmark = pytest.mark.django_db


def _without_modals(html):
    return re.sub(r"<dialog\b.*?</dialog>", "", html, flags=re.S)


def test_report_shows_snapshot_hpp_for_selected_month(client, tenant, owner):
    allocation = ChainFactory(tenant, owner).chain(lot_number="BGL-001")
    client.force_login(owner)
    response = client.get(reverse("hpp-report"), {"month": "2026-12"})
    assert response.status_code == 200
    assert allocation.lot_number in response.content.decode()
    assert "Rp 100.000" in response.content.decode()
    assert "Rp 1.000" in response.content.decode()
    assert 'role="tablist"' in response.content.decode()
    assert 'aria-controls="hpp-lot-panel"' in response.content.decode()
    assert 'aria-controls="hpp-months-panel"' in response.content.decode()
    assert 'role="tabpanel"' in response.content.decode()
    assert response.context["summary"].total_cost == Decimal("100000")
    assert response.context["summary"].cost_per_baglog == Decimal("1000")
    assert response.context["rows"][0].source_cost == Decimal("100000")
    assert response.context["rows"][0].overhead_cost == Decimal("0")
    assert "provisional" in response.content.decode()


def test_report_final_and_provisional_overhead(client, tenant, owner):
    ChainFactory(tenant, owner).chain(lot_number="BGL-FINAL")
    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 11, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
        baglog_count=100,
        total_cost=Decimal("100000"),
        rate_per_baglog=Decimal("1000"),
        finalized_by=owner,
    )
    client.force_login(owner)
    before = client.get(reverse("hpp-report"), {"month": "2026-12"})
    assert before.context["rows"][0].overhead_cost == Decimal("100000.0000")
    assert before.context["rows"][0].total_cost == Decimal("200000.0000")

    save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=date(2026, 12, 1),
        category=ProductionOverheadItem.Category.RENT,
        description="Sewa",
        amount=Decimal("150000"),
    )
    close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))
    after = client.get(reverse("hpp-report"), {"month": "2026-12"})
    assert after.context["rows"][0].overhead_cost == Decimal("150000.0000")
    assert after.context["rows"][0].total_cost == Decimal("250000.0000")
    assert after.context["summary"].cost_per_baglog == Decimal("2500.0000")


def test_report_isolates_month_and_tenant(client, tenant, owner, other_tenant):
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10), lot_number="BGL-DEC"
    )
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 11, 10), lot_number="BGL-NOV"
    )
    other, other_owner = other_tenant
    ChainFactory(other, other_owner).chain(lot_number="BGL-OTHER")
    client.force_login(owner)
    nov = client.get(reverse("hpp-report"), {"month": "2026-11"})
    assert nov.status_code == 200
    assert "BGL-NOV" in nov.content.decode()
    assert "BGL-DEC" not in nov.content.decode()
    assert "BGL-OTHER" not in nov.content.decode()
    assert nov.context["summary"].total_cost == Decimal("100000")

    client.force_login(other_owner)
    other_response = client.get(reverse("hpp-report"), {"month": "2026-12"})
    assert "BGL-DEC" not in other_response.content.decode()
    assert "BGL-OTHER" in other_response.content.decode()
    assert other_response.context["summary"].total_cost == Decimal("100000")


def test_operator_forbidden_and_feature_gate(client, tenant, owner, make_member, features):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    assert client.get(reverse("hpp-report")).status_code == 403
    for url_name in ("hpp-report-pdf", "hpp-report-excel"):
        assert client.get(reverse(url_name)).status_code == 403

    PlanFeature.objects.filter(feature=features["hpp-report"]).delete()
    client.force_login(owner)
    assert client.get(reverse("hpp-report")).status_code == 403
    assert client.get(reverse("hpp-report-pdf")).status_code == 403
    assert client.get(reverse("hpp-report-excel")).status_code == 403


def test_pdf_export_returns_pdf(client, tenant, owner):
    ChainFactory(tenant, owner).chain(lot_number="BGL-PDF")
    client.force_login(owner)
    response = client.get(reverse("hpp-report-pdf"), {"month": "2026-12"})
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert "inline; filename=\"hpp-2026-12.pdf\"" in response["Content-Disposition"]


def test_excel_export_contains_lot_monthly_and_sanitized_text(client, tenant, owner):
    ChainFactory(tenant, owner).chain(
        lot_number="BGL-XLS", variety_name="=SUM(1,1)"
    )
    client.force_login(owner)
    response = client.get(reverse("hpp-report-excel"), {"month": "2026-12"})
    assert response.status_code == 200
    assert response["Content-Type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment; filename=\"hpp-2026-12.xlsx\"" in response["Content-Disposition"]
    workbook = load_workbook(BytesIO(response.content))
    lots = workbook["HPP Lot"]
    monthly = workbook["Rekap Bulanan"]
    assert lots["A5"].value == "Tanggal"
    assert lots["B6"].value == "BGL-XLS"
    assert lots["C6"].value == "'=SUM(1,1)"
    assert lots["J6"].value == 0
    assert lots["K6"].value == 100000
    assert lots["L6"].value == 1000
    assert monthly["A1"].value == "Bulan"
    assert monthly["A2"].value == "Desember 2026"
    assert monthly["D2"].value == 100000


def test_empty_month_renders_empty_state_and_zero_totals(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("hpp-report"), {"month": "2026-11"})
    assert response.status_code == 200
    assert response.context["summary"].total_cost == Decimal("0")
    assert "Belum ada lot Inokulasi pada bulan ini." in response.content.decode()


def test_hpp_page_uses_hifa_ledger_components(client, tenant, owner):
    ChainFactory(tenant, owner).chain(lot_number="BGL-UI")
    client.force_login(owner)
    response = client.get(reverse("hpp-report"), {"month": "2026-12"})
    html = response.content.decode()
    assert "metric-card" not in html
    assert "rounded-2xl" not in html
    for forbidden in (
        "text-rose-",
        "bg-emerald-",
        "text-emerald-",
        "text-amber-",
        "bg-amber-",
        "text-[10px]",
        "text-[11px]",
    ):
        assert forbidden not in html
    outside = _without_modals(html)
    assert outside.count("btn-primary") <= 1
    assert "Laporan HPP" in html
    assert "Rekap 12 bulan" in html
    assert "Ekspor" not in html or "Excel" in html
