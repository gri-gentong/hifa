import re
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from core.periods import month_value
from production.models import HarvestRecord, IncubationRack, IncubationRackLot
from reporting.tests.helpers import ChainFactory
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db


def _without_modals(html):
    return re.sub(r"<dialog\b.*?</dialog>", "", html, flags=re.S)


def test_operational_report_roles_feature_gate_and_navigation(
    client, tenant, owner, make_member, features
):
    client.force_login(owner)
    response = client.get(reverse("operational-report"), {"month": "2026-12"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "Rekap Operasional" in html
    assert reverse("operational-report") in html
    assert reverse("operational-report-pdf") in html
    assert reverse("operational-report-excel") in html

    for role in (Membership.Role.ADMIN, Membership.Role.MANAGER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        assert client.get(reverse("operational-report")).status_code == 200
    for role in (Membership.Role.OPERATOR, Membership.Role.VIEWER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        assert client.get(reverse("operational-report")).status_code == 403

    PlanFeature.objects.filter(feature=features["reporting"]).delete()
    client.force_login(owner)
    forbidden = client.get(reverse("operational-report"))
    assert forbidden.status_code == 403
    assert "Fitur Rekap Operasional" in forbidden.content.decode()


def test_operational_report_filter_tenant_isolation_and_ui(
    client, tenant, owner, other_tenant
):
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10), lot_number="LOT-DEC"
    )
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 11, 10), lot_number="LOT-NOV"
    )
    other_allocation = ChainFactory(other_tenant[0], other_tenant[1]).chain(
        process_date=date(2026, 12, 10),
        lot_number="LOT-OTHER",
        variety_name="Jamur Tenant Lain",
    )
    HarvestRecord.objects.create(
        tenant=other_tenant[0],
        variety=other_allocation.variety,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("9"),
    )
    client.force_login(owner)
    default = client.get(reverse("operational-report"))
    assert default.context["month_value"] == month_value(timezone.localdate())

    response = client.get(reverse("operational-report"), {"month": "2026-12"})
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["summary"].mixing_batch_count == 1
    assert "?month=2026-11" in html
    assert "?month=2027-01" in html
    assert "LOT-DEC" not in html  # rekap tidak menampilkan daftar lot
    assert "LOT-OTHER" not in html
    assert "Jamur Tenant Lain" not in html
    for text in (
        "Batch Mixing",
        "Baglog baik Inokulasi",
        "Stok baglog aktif",
        "Panen bulan",
        "Rekap tahap produksi",
        "Stok baglog saat ini",
        "Panen per varietas",
        "Rincian panen",
    ):
        assert text in html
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

    client.force_login(other_tenant[1])
    other = client.get(reverse("operational-report"), {"month": "2026-12"})
    other_html = other.content.decode()
    assert other.context["summary"].mixing_batch_count == 1
    assert other.context["summary"].harvest_kg == Decimal("9")
    assert "Jamur Tenant Lain" in other_html
    assert "Tiram Putih" not in other_html


def test_operational_report_empty_month_shows_empty_states(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("operational-report"), {"month": "2026-10"})
    html = response.content.decode()
    assert response.status_code == 200
    assert "Belum ada aktivitas produksi pada bulan ini." in html
    assert "Belum ada stok baglog di rak." in html
    assert "Belum ada catatan panen pada bulan ini." in html


def test_operational_report_pdf_export_and_gate(
    client, tenant, owner, make_member, features
):
    client.force_login(owner)
    response = client.get(reverse("operational-report-pdf"), {"month": "2026-12"})
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert 'inline; filename="operasional-2026-12.pdf"' in response["Content-Disposition"]

    operator = make_member("operator-export@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    assert client.get(reverse("operational-report-pdf")).status_code == 403
    assert client.get(reverse("operational-report-excel")).status_code == 403
    PlanFeature.objects.filter(feature=features["reporting"]).delete()
    client.force_login(owner)
    assert client.get(reverse("operational-report-pdf")).status_code == 403
    assert client.get(reverse("operational-report-excel")).status_code == 403


def test_operational_report_excel_export_contains_sheets_and_sanitized_text(
    client, tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10), variety_name="=SUM(1,1)"
    )
    rack = IncubationRack.objects.create(tenant=tenant, name="Rak XLS", capacity=10)
    IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        inoculation_allocation=allocation,
        quantity=4,
        incubation_start=date(2026, 12, 11),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=allocation.variety,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("1.5"),
    )
    client.force_login(owner)
    response = client.get(reverse("operational-report-excel"), {"month": "2026-12"})
    assert response.status_code == 200
    assert (
        response["Content-Type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert (
        'attachment; filename="operasional-2026-12.xlsx"'
        in response["Content-Disposition"]
    )
    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == [
        "Rekap Produksi",
        "Stok Rak",
        "Panen per Varietas",
        "Rincian Panen",
    ]
    stages = workbook["Rekap Produksi"]
    assert [cell.value for cell in stages[1]] == [
        "Tahap",
        "Dokumen",
        "Qty Masuk",
        "Reject",
        "Qty Baik",
        "Total Biaya",
    ]
    assert stages["A2"].value == "Mixing"
    assert stages["B2"].value == 1
    stock = workbook["Stok Rak"]
    assert stock["A2"].value == "Inkubasi"
    assert stock["B2"].value == "Rak XLS"
    assert stock["E2"].value == 4
    harvest = workbook["Panen per Varietas"]
    assert harvest["A2"].value == "'=SUM(1,1)"
    assert harvest["C2"].value == 1.5
    detail = workbook["Rincian Panen"]
    assert detail["B2"].value == "'=SUM(1,1)"
    assert detail["E2"].value == 1.5
