from datetime import date
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from production.models import (
    BaglogLogging,
    MixingBatch,
    ProductionOverheadAllocation,
    ProductionOverheadItem,
    ProductionOverheadPeriod,
)

pytestmark = pytest.mark.django_db


def _logging(tenant, user, *, process_date=date(2026, 12, 5), number="LG-1"):
    batch = MixingBatch.objects.create(
        tenant=tenant,
        batch_number=f"MX-{number}",
        process_date=process_date,
        estimated_baglog_count=100,
        created_by=user,
    )
    return BaglogLogging.objects.create(
        tenant=tenant,
        log_number=number,
        process_date=process_date,
        mixing_batch=batch,
        baglog_count=100,
        created_by=user,
    )


def _item(tenant, period, **kwargs):
    values = {
        "tenant": tenant,
        "period": period,
        "category": ProductionOverheadItem.Category.RENT,
        "description": "Sewa kumbung",
        "amount": Decimal("1500000"),
    }
    values.update(kwargs)
    return ProductionOverheadItem.objects.create(**values)


def test_period_normalizes_date_and_is_unique_per_tenant(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=date(2026, 12, 15)
    )
    assert period.period == date(2026, 12, 1)
    with pytest.raises(IntegrityError), transaction.atomic():
        ProductionOverheadPeriod.objects.create(
            tenant=tenant, period=date(2026, 12, 1)
        )
    ProductionOverheadPeriod.objects.create(
        tenant=other_tenant, period=date(2026, 12, 1)
    )


def test_final_period_cannot_reopen_or_be_deleted(tenant):
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 12, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
    )
    period.status = ProductionOverheadPeriod.Status.DRAFT
    with pytest.raises(ValueError, match="tidak dapat dibuka"):
        period.save()
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        period.delete()


def test_final_period_blocks_item_edit_and_delete(tenant):
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=date(2026, 12, 1)
    )
    item = _item(tenant, period)
    period.status = ProductionOverheadPeriod.Status.FINAL
    period.save(update_fields=["status"])

    item.description = "Diubah"
    with pytest.raises(ValueError, match="final"):
        item.save()
    with pytest.raises(ValueError, match="final"):
        item.delete()
    with pytest.raises(ValueError, match="final"):
        _item(tenant, period, description="Baru")


def test_item_tenant_must_match_period_and_amount_positive(tenant, other_tenant):
    other_tenant, _other_owner = other_tenant
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=date(2026, 12, 1)
    )
    with pytest.raises(ValueError, match="tenant yang sama"):
        ProductionOverheadItem(
            tenant=other_tenant,
            period=period,
            category=ProductionOverheadItem.Category.RENT,
            description="Salah tenant",
            amount=Decimal("100"),
        ).save()
    with pytest.raises(IntegrityError):
        _item(tenant, period, amount=Decimal("0"))


def test_allocation_requires_final_period_same_tenant_and_month(tenant, owner):
    logging = _logging(tenant, owner)
    final = ProductionOverheadPeriod.objects.create(
        tenant=tenant, period=date(2026, 12, 1)
    )
    with pytest.raises(ValueError, match="periode final"):
        ProductionOverheadAllocation.objects.create(
            tenant=tenant,
            period=final,
            logging=logging,
            baglog_count=100,
            rate_per_baglog=Decimal("1000"),
            amount=Decimal("100000"),
        )
    final.status = ProductionOverheadPeriod.Status.FINAL
    final.save(update_fields=["status"])
    wrong_month = ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 11, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
    )
    with pytest.raises(ValueError, match="bulan periode"):
        ProductionOverheadAllocation.objects.create(
            tenant=tenant,
            period=wrong_month,
            logging=logging,
            baglog_count=100,
            rate_per_baglog=Decimal("1000"),
            amount=Decimal("100000"),
        )
    allocation = ProductionOverheadAllocation.objects.create(
        tenant=tenant,
        period=final,
        logging=logging,
        baglog_count=100,
        rate_per_baglog=Decimal("1000"),
        amount=Decimal("100000"),
    )
    allocation.amount = Decimal("1")
    with pytest.raises(ValueError, match="tidak dapat diedit"):
        allocation.save()
    with pytest.raises(ValueError, match="tidak dapat dihapus"):
        allocation.delete()


def test_allocation_is_immutable_and_related_to_logging(tenant, owner):
    logging = _logging(tenant, owner)
    period = ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=date(2026, 12, 1),
        status=ProductionOverheadPeriod.Status.FINAL,
    )
    allocation = ProductionOverheadAllocation.objects.create(
        tenant=tenant,
        period=period,
        logging=logging,
        baglog_count=100,
        rate_per_baglog=Decimal("1000"),
        amount=Decimal("100000"),
    )
    logging.refresh_from_db()
    assert logging.overhead_allocation == allocation
