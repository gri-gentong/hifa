import re
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from production.models import (
    BaglogLogging,
    MixingBatch,
    ProductionOverheadItem,
    ProductionOverheadPeriod,
)
from production.overhead import save_overhead_item
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db


def _logging(tenant, user, *, number="LG-1", baglog_count=100, process_date=date(2026, 12, 5)):
    batch = MixingBatch.objects.create(
        tenant=tenant,
        batch_number=f"MX-{number}",
        process_date=process_date,
        estimated_baglog_count=baglog_count,
        created_by=user,
    )
    return BaglogLogging.objects.create(
        tenant=tenant,
        log_number=number,
        process_date=process_date,
        mixing_batch=batch,
        baglog_count=baglog_count,
        mixing_cost=Decimal("100000"),
        material_cost=Decimal("100000"),
        total_cost=Decimal("200000"),
        cost_per_baglog=Decimal("2000"),
        created_by=user,
    )


def _item(tenant, owner, *, month=date(2026, 12, 1), description="Sewa kumbung", amount="1500000"):
    return save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=month,
        category=ProductionOverheadItem.Category.RENT,
        description=description,
        amount=Decimal(amount),
    )


def _without_modals(html):
    return re.sub(r"<(?:dialog|template)\b.*?</(?:dialog|template)>", "", html, flags=re.S)


def test_owner_can_add_edit_move_and_delete_item_with_indonesian_amount(client, tenant, owner):
    client.force_login(owner)
    url = reverse("production-overhead")
    response = client.post(
        url,
        {
            "action": "save_overhead",
            "month": "2026-12",
            "category": "rent",
            "description": "Sewa kumbung",
            "amount": "1.500.000",
        },
    )
    assert response.status_code == 302
    assert response.url == f"{url}?month=2026-12"
    item = ProductionOverheadItem.objects.get(tenant=tenant)
    assert item.amount == Decimal("1500000.0000")
    assert item.period.period == date(2026, 12, 1)

    response = client.post(
        url,
        {
            "action": "save_overhead",
            "item_id": item.pk,
            "month": "2027-01",
            "category": "utilities",
            "description": "Listrik dan air",
            "amount": "275.000,50",
        },
    )
    assert response.status_code == 302
    assert response.url == f"{url}?month=2027-01"
    item.refresh_from_db()
    assert item.period.period == date(2027, 1, 1)
    assert item.category == ProductionOverheadItem.Category.UTILITIES
    assert item.amount == Decimal("275000.5000")
    assert not ProductionOverheadPeriod.objects.filter(
        tenant=tenant, period=date(2026, 12, 1)
    ).exists()

    response = client.post(
        url,
        {"action": "delete_overhead", "item_id": item.pk, "month": "2027-01"},
    )
    assert response.status_code == 302
    assert response.url == f"{url}?month=2027-01"
    assert not ProductionOverheadItem.objects.filter(pk=item.pk).exists()
    assert not ProductionOverheadPeriod.objects.filter(tenant=tenant).exists()


def test_zero_amount_rejected_and_modal_reopened(client, tenant, owner):
    client.force_login(owner)
    url = reverse("production-overhead")
    response = client.post(
        url,
        {
            "action": "save_overhead",
            "month": "2026-12",
            "category": "rent",
            "description": "Sewa",
            "amount": "0",
        },
    )
    assert response.status_code == 200
    assert not ProductionOverheadItem.objects.filter(tenant=tenant).exists()
    html = response.content.decode()
    assert 'data-open-on-load="true"' in html
    assert "form-alert" in html or "field-error-tooltip" in html


def test_month_filter_only_shows_selected_month(client, tenant, owner):
    client.force_login(owner)
    _item(tenant, owner, month=date(2026, 12, 1), description="Sewa Desember")
    _item(tenant, owner, month=date(2027, 1, 1), description="Sewa Januari")
    response = client.get(reverse("production-overhead"), {"month": "2026-12"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "Sewa Desember" in html
    assert "Sewa Januari" not in html


def test_admin_and_manager_can_access_but_operator_forbidden(client, tenant, make_member):
    for role in (Membership.Role.ADMIN, Membership.Role.MANAGER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        response = client.get(reverse("production-overhead"))
        assert response.status_code == 200
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    response = client.get(reverse("production-overhead"))
    assert response.status_code == 403
    response = client.post(
        reverse("production-overhead"),
        {
            "action": "save_overhead",
            "month": "2026-12",
            "category": "rent",
            "description": "Sewa",
            "amount": "1000",
        },
    )
    assert response.status_code == 403


def test_close_month_owner_only_and_saves_allocations(client, tenant, owner, make_member):
    _logging(tenant, owner)
    _item(tenant, owner, amount="150000")
    url = reverse("production-overhead-close")
    for role in (Membership.Role.ADMIN, Membership.Role.MANAGER, Membership.Role.OPERATOR):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        response = client.post(url, {"month": "2026-12"})
        assert response.status_code == 403
    period = ProductionOverheadPeriod.objects.get(tenant=tenant, period=date(2026, 12, 1))
    assert period.status == ProductionOverheadPeriod.Status.DRAFT

    client.force_login(owner)
    response = client.post(url, {"month": "2026-12"})
    assert response.status_code == 302
    assert response.url == f"{reverse('production-overhead')}?month=2026-12"
    period.refresh_from_db()
    assert period.status == ProductionOverheadPeriod.Status.FINAL
    assert period.allocations.count() == 1


def test_final_period_cannot_be_changed_through_views(client, tenant, owner):
    item = _item(tenant, owner)
    period = item.period
    period.status = ProductionOverheadPeriod.Status.FINAL
    period.save(update_fields=["status"])
    client.force_login(owner)
    url = reverse("production-overhead")
    response = client.post(
        url,
        {
            "action": "save_overhead",
            "item_id": item.pk,
            "month": "2026-12",
            "category": "rent",
            "description": "Diubah",
            "amount": "1000",
        },
        follow=True,
    )
    assert response.status_code == 200
    item.refresh_from_db()
    assert item.description == "Sewa kumbung"
    response = client.post(
        url,
        {"action": "delete_overhead", "item_id": item.pk, "month": "2026-12"},
        follow=True,
    )
    assert response.status_code == 200
    assert ProductionOverheadItem.objects.filter(pk=item.pk).exists()


def test_other_tenant_item_returns_404(client, tenant, owner, other_tenant):
    other_tenant_obj, other_owner = other_tenant
    other_item = _item(other_tenant_obj, other_owner)
    client.force_login(owner)
    response = client.post(
        reverse("production-overhead"),
        {"action": "delete_overhead", "item_id": other_item.pk, "month": "2026-12"},
    )
    assert response.status_code == 404
    assert ProductionOverheadItem.objects.filter(pk=other_item.pk).exists()
    response = client.post(
        reverse("production-overhead"),
        {
            "action": "save_overhead",
            "item_id": other_item.pk,
            "month": "2026-12",
            "category": "rent",
            "description": "Ambil alih",
            "amount": "1000",
        },
    )
    assert response.status_code == 404


def test_feature_flag_gates_overhead_views(client, tenant, owner, features):
    PlanFeature.objects.filter(
        plan__subscriptions__tenant=tenant, feature=features["production-overhead"]
    ).delete()
    # Hapus semua grant untuk fitur overhead pada plan fixture.
    PlanFeature.objects.filter(feature=features["production-overhead"]).delete()
    client.force_login(owner)
    response = client.get(reverse("production-overhead"))
    assert response.status_code == 403
    response = client.post(reverse("production-overhead-close"), {"month": "2026-12"})
    assert response.status_code == 403


def test_overhead_page_uses_hifa_ledger_components(client, tenant, owner):
    _logging(tenant, owner)
    _item(tenant, owner)
    client.force_login(owner)
    response = client.get(reverse("production-overhead"), {"month": "2026-12"})
    html = response.content.decode()
    assert "status-badge" in html
    assert "Draf" in html
    assert "Tutup bulan" in html
    assert 'role="dialog"' in html or "<dialog" in html
    assert "metric-card" not in html
    assert "rounded-2xl" not in html
    for forbidden in ("text-rose-", "bg-emerald-", "text-emerald-", "text-amber-", "bg-amber-"):
        assert forbidden not in html
    outside = _without_modals(html)
    assert outside.count("btn-primary") <= 1
    assert "Sewa kumbung" in html
    assert "1.500.000" in html

def test_overhead_save_message_sebut_item_dan_periode(client, tenant, owner):
    client.force_login(owner)
    response = client.post(
        reverse("production-overhead"),
        {
            "action": "save_overhead",
            "month": "2026-12",
            "category": "rent",
            "description": "Sewa kumbung",
            "amount": "1.500.000",
        },
        follow=True,
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Item overhead Sewa kumbung" in html
