import re
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from core.periods import month_value
from production.models import HarvestRecord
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
