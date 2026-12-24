from datetime import date
from decimal import Decimal

import pytest

from production.models import (
    BaglogLogging,
    MixingBatch,
    ProductionOverheadAllocation,
    ProductionOverheadItem,
    ProductionOverheadPeriod,
)
from production.overhead import (
    category_totals,
    close_overhead_month,
    delete_overhead_item,
    overhead_close_preview,
    overhead_items,
    overhead_summary,
    save_overhead_item,
)
from production.services import create_baglog_logging

pytestmark = pytest.mark.django_db


def _logging_lot(
    tenant,
    user,
    *,
    number="LG-1",
    baglog_count=100,
    process_date=date(2026, 12, 5),
):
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


def _item(
    tenant,
    user,
    *,
    month=date(2026, 12, 1),
    category=ProductionOverheadItem.Category.RENT,
    description="Sewa kumbung",
    amount="1500000",
):
    return save_overhead_item(
        tenant=tenant,
        user=user,
        month_start=month,
        category=category,
        description=description,
        amount=Decimal(amount),
    )


def _final_period(
    tenant,
    user,
    *,
    month=date(2026, 10, 1),
    rate="1000",
):
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=month, created_by=user
    )
    period.status = ProductionOverheadPeriod.Status.FINAL
    period.baglog_count = 100
    period.rate_per_baglog = Decimal(rate)
    period.total_cost = Decimal(rate) * 100
    period.finalized_by = user
    period.save()
    return period


def test_save_item_creates_period_and_summary_decimal(tenant, owner):
    item = _item(tenant, owner)
    assert item.amount == Decimal("1500000.0000")
    assert item.period.period == date(2026, 12, 1)
    _item(
        tenant,
        owner,
        category=ProductionOverheadItem.Category.LABOR,
        description="Upah produksi",
        amount="2000000",
    )
    summary = overhead_summary(tenant, date(2026, 12, 1))
    assert summary["total"] == Decimal("3500000.0000")
    assert summary["labor_total"] == Decimal("2000000.0000")
    assert summary["count"] == 2
    assert summary["status"] == "Draf"
    assert [(row["category"], row["total"]) for row in category_totals(tenant, date(2026, 12, 1))] == [
        ("rent", Decimal("1500000.0000")),
        ("labor", Decimal("2000000.0000")),
    ]


def test_edit_moves_item_and_removes_empty_old_period(tenant, owner):
    item = _item(tenant, owner, description="Sewa lama")
    updated = save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=date(2027, 1, 1),
        category=ProductionOverheadItem.Category.UTILITIES,
        description="Listrik dan air",
        amount=Decimal("275000"),
        item=item,
    )
    assert updated.pk == item.pk
    assert updated.description == "Listrik dan air"
    assert updated.period.period == date(2027, 1, 1)
    assert updated.category == ProductionOverheadItem.Category.UTILITIES
    assert not ProductionOverheadPeriod.objects.filter(
        tenant=tenant, period=date(2026, 12, 1)
    ).exists()


def test_delete_removes_item_and_empty_period(tenant, owner):
    item = _item(tenant, owner)
    delete_overhead_item(tenant=tenant, item_id=item.pk)
    assert not ProductionOverheadItem.objects.filter(pk=item.pk).exists()
    assert not ProductionOverheadPeriod.objects.filter(tenant=tenant).exists()


def test_final_period_blocks_save_edit_delete_and_move(tenant, owner):
    item = _item(tenant, owner)
    period = item.period
    period.status = ProductionOverheadPeriod.Status.FINAL
    period.save(update_fields=["status"])

    with pytest.raises(ValueError, match="final"):
        _item(tenant, owner, description="Baru")
    with pytest.raises(ValueError, match="final"):
        save_overhead_item(
            tenant=tenant,
            user=owner,
            month_start=date(2026, 12, 1),
            category=ProductionOverheadItem.Category.RENT,
            description="Diubah",
            amount=Decimal("1"),
            item=item,
        )
    with pytest.raises(ValueError, match="final"):
        delete_overhead_item(tenant=tenant, item_id=item.pk)


def test_edit_from_final_period_to_new_month_is_rejected(tenant, owner):
    item = _item(tenant, owner)
    item.period.status = ProductionOverheadPeriod.Status.FINAL
    item.period.save(update_fields=["status"])
    with pytest.raises(ValueError, match="final"):
        save_overhead_item(
            tenant=tenant,
            user=owner,
            month_start=date(2027, 1, 1),
            category=ProductionOverheadItem.Category.RENT,
            description="Pindah",
            amount=Decimal("500"),
            item=item,
        )
    item.refresh_from_db()
    assert item.period.period == date(2026, 12, 1)


def test_preview_uses_latest_final_rate_as_provisional(tenant, owner):
    _logging_lot(tenant, owner, number="LG-PROV", baglog_count=100, process_date=date(2026, 12, 5))
    _item(tenant, owner, amount="150000")
    _final_period(tenant, owner, month=date(2026, 10, 1), rate="1000")
    preview = overhead_close_preview(tenant, date(2026, 12, 1))
    assert preview["is_final"] is False
    assert preview["previous_rate"] == Decimal("1000.00000000")
    assert preview["provisional_total"] == Decimal("100000.0000")
    assert preview["true_up_total"] == Decimal("50000.0000")
    assert preview["rate"] == Decimal("1500.00000000")
    assert preview["rows"][0]["provisional_amount"] == Decimal("100000.0000")
    assert preview["rows"][0]["amount"] == Decimal("150000.0000")
    assert preview["rows"][0]["true_up_amount"] == Decimal("50000.0000")
    assert preview["can_close"] is True


def test_close_stores_final_snapshot_and_provisional_true_up(tenant, owner):
    _logging_lot(tenant, owner, number="LG-1", baglog_count=100, process_date=date(2026, 12, 5))
    _logging_lot(tenant, owner, number="LG-2", baglog_count=50, process_date=date(2026, 12, 10))
    _item(tenant, owner, amount="1500000")
    _final_period(tenant, owner, month=date(2026, 10, 1), rate="1000")
    period = close_overhead_month(
        tenant=tenant, user=owner, month_start=date(2026, 12, 1)
    )
    assert period.status == ProductionOverheadPeriod.Status.FINAL
    assert period.baglog_count == 150
    assert period.total_cost == Decimal("1500000.0000")
    assert period.rate_per_baglog == Decimal("10000.00000000")
    assert period.provisional_rate_per_baglog == Decimal("1000.00000000")
    assert period.provisional_total == Decimal("150000.0000")
    assert period.true_up_total == Decimal("1350000.0000")
    assert period.finalized_by == owner
    assert period.finalized_at is not None
    allocations = list(period.allocations.order_by("logging__process_date"))
    assert [row.amount for row in allocations] == [
        Decimal("1000000.0000"),
        Decimal("500000.0000"),
    ]
    assert [row.provisional_amount for row in allocations] == [
        Decimal("100000.0000"),
        Decimal("50000.0000"),
    ]
    assert [row.true_up_amount for row in allocations] == [
        Decimal("900000.0000"),
        Decimal("450000.0000"),
    ]
    assert sum((row.amount for row in allocations), Decimal("0")) == period.total_cost

    final_preview = overhead_close_preview(tenant, date(2026, 12, 1))
    assert final_preview["is_final"] is True
    assert final_preview["can_close"] is False
    assert final_preview["rows"][0]["amount"] == Decimal("1000000.0000")


def test_true_up_can_be_negative_when_provisional_exceeds_final(tenant, owner):
    _logging_lot(tenant, owner, number="LG-NEG", baglog_count=100, process_date=date(2026, 12, 5))
    _item(tenant, owner, amount="150000")
    _final_period(tenant, owner, month=date(2026, 10, 1), rate="2000")
    period = close_overhead_month(
        tenant=tenant, user=owner, month_start=date(2026, 12, 1)
    )
    assert period.provisional_total == Decimal("200000.0000")
    assert period.true_up_total == Decimal("-50000.0000")
    allocation = period.allocations.get()
    assert allocation.true_up_amount == Decimal("-50000.0000")


def test_close_uses_deterministic_residual_on_last_logging(tenant, owner):
    for index in range(3):
        _logging_lot(
            tenant,
            owner,
            number=f"LG-{index + 1}",
            baglog_count=100,
            process_date=date(2026, 12, index + 1),
        )
    _item(tenant, owner, amount="1000")
    period = close_overhead_month(
        tenant=tenant, user=owner, month_start=date(2026, 12, 1)
    )
    amounts = list(
        period.allocations.order_by("logging__process_date").values_list(
            "amount", flat=True
        )
    )
    assert amounts == [
        Decimal("333.3333"),
        Decimal("333.3334"),
        Decimal("333.3333"),
    ]
    assert sum(amounts, Decimal("0")) == Decimal("1000.0000")


def test_close_rejects_missing_logging_missing_items_and_second_close(tenant, owner):
    _item(tenant, owner, amount="1500000")
    with pytest.raises(ValueError, match="Belum ada Logging"):
        close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))
    period = ProductionOverheadPeriod.objects.get(tenant=tenant, period=date(2026, 12, 1))
    assert period.status == ProductionOverheadPeriod.Status.DRAFT

    period.delete()
    _logging_lot(tenant, owner, number="LG-1", process_date=date(2026, 12, 5))
    with pytest.raises(ValueError, match="Belum ada data overhead"):
        close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))

    _item(tenant, owner, amount="1500000")
    close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))
    with pytest.raises(ValueError, match="sudah final"):
        close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))


def test_close_is_isolated_per_tenant(tenant, owner, other_tenant):
    other_tenant_obj, other_owner = other_tenant
    _item(tenant, owner, description="Sewa tenant satu")
    _logging_lot(tenant, owner, number="LG-1", process_date=date(2026, 12, 5))
    with pytest.raises(ValueError, match="Belum ada data overhead"):
        close_overhead_month(
            tenant=other_tenant_obj, user=other_owner, month_start=date(2026, 12, 1)
        )
    period = ProductionOverheadPeriod.objects.get(tenant=tenant, period=date(2026, 12, 1))
    assert period.status == ProductionOverheadPeriod.Status.DRAFT
    assert not period.allocations.exists()
    assert not ProductionOverheadPeriod.objects.filter(tenant=other_tenant_obj).exists()


def test_other_tenant_cannot_read_or_delete_item(tenant, owner, other_tenant):
    other_tenant_obj, other_owner = other_tenant
    other_item = _item(
        other_tenant_obj,
        other_owner,
        description="Sewa tenant lain",
    )
    assert list(overhead_items(tenant, date(2026, 12, 1))) == []
    assert overhead_summary(tenant, date(2026, 12, 1))["total"] == Decimal("0")
    with pytest.raises(ProductionOverheadItem.DoesNotExist):
        delete_overhead_item(tenant=tenant, item_id=other_item.pk)
    assert ProductionOverheadItem.objects.filter(pk=other_item.pk).exists()


def test_logging_in_finalized_overhead_month_is_rejected(tenant, owner):
    _item(tenant, owner, amount="150000")
    _logging_lot(tenant, owner, number="LG-1", process_date=date(2026, 12, 5))
    close_overhead_month(tenant=tenant, user=owner, month_start=date(2026, 12, 1))
    batch = MixingBatch.objects.create(
        tenant=tenant,
        batch_number="MX-LATE",
        process_date=date(2026, 12, 20),
        estimated_baglog_count=10,
        created_by=owner,
    )
    with pytest.raises(ValueError, match="sudah ditutup"):
        create_baglog_logging(
            tenant=tenant,
            user=owner,
            process_date=date(2026, 12, 20),
            mixing_batch_id=batch.pk,
            baglog_count=10,
            material_lines=[],
        )
    assert not BaglogLogging.objects.filter(tenant=tenant, log_number__startswith="LG-20261220").exists()
    # Bulan lain tetap boleh.
    january_batch = MixingBatch.objects.create(
        tenant=tenant,
        batch_number="MX-JAN",
        process_date=date(2027, 1, 5),
        estimated_baglog_count=10,
        created_by=owner,
    )
    created = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=date(2027, 1, 5),
        mixing_batch_id=january_batch.pk,
        baglog_count=10,
        material_lines=[],
    )
    assert created.baglog_count == 10


def test_save_item_update_same_period_keeps_period_and_order(tenant, owner):
    item = _item(tenant, owner)
    period_id = item.period_id
    updated = save_overhead_item(
        tenant=tenant,
        user=owner,
        month_start=date(2026, 12, 15),
        category=ProductionOverheadItem.Category.ADMIN,
        description="Admin kantor",
        amount=Decimal("50000"),
        item=item,
    )
    assert updated.period_id == period_id
    assert ProductionOverheadPeriod.objects.filter(tenant=tenant).count() == 1
    assert ProductionOverheadAllocation.objects.count() == 0
