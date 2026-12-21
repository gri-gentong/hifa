"""Layanan pencatatan snapshot harga global dan perubahan harga pasar."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from .models import PriceSnapshot
from .registry import adapter_for

COST_SCALE = Decimal("0.00000001")
QUANTITY_SCALE = Decimal("0.0001")
ZERO = Decimal("0")


def _decimal(value, label):
    try:
        number = Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Nilai {label} tidak valid.") from None
    if not number.is_finite():
        raise ValueError(f"Nilai {label} tidak valid.")
    return number


def _quantize(value, places, label):
    unit = Decimal("0.1") ** places
    number = _decimal(value, label)
    return number.quantize(unit, rounding=ROUND_HALF_UP)


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def snapshot_queryset(*, tenant, subject):
    adapter = adapter_for(subject)
    if adapter.get_tenant_id(subject) != tenant.pk:
        raise ValueError("Subjek harga tidak ditemukan pada tenant aktif.")
    content_type = ContentType.objects.get_for_model(subject.__class__)
    return (
        PriceSnapshot.objects.filter(
            tenant=tenant,
            content_type=content_type,
            object_id=subject.pk,
        )
        .select_related(
            "created_by",
            "finance_journal",
            "correction_of",
            "content_type",
        )
        .order_by("-effective_at", "-id")
    )


def price_history(subject, *, tenant):
    return snapshot_queryset(tenant=tenant, subject=subject)


def latest_price_snapshot(subject, *, tenant=None, price_role=None):
    if tenant is None:
        adapter = adapter_for(subject)
        from tenancy.models import Tenant

        tenant = Tenant.objects.filter(pk=adapter.get_tenant_id(subject)).first()
        if tenant is None:
            return None
    queryset = snapshot_queryset(tenant=tenant, subject=subject)
    if price_role:
        queryset = queryset.filter(price_role=price_role)
    return queryset.first()


def latest_market_price(subject, *, tenant=None):
    snapshot = latest_price_snapshot(
        subject,
        tenant=tenant,
        price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
    )
    return snapshot.amount if snapshot is not None else ZERO


def record_price_snapshot(
    *,
    tenant,
    subject,
    price_role,
    event_type,
    amount,
    previous_amount=ZERO,
    quantity_affected=ZERO,
    value_delta=ZERO,
    average_unit_cost=None,
    inventory_value=None,
    effective_at=None,
    source_module="",
    source_type="",
    source_id="",
    source_key="",
    reason="",
    correction_of=None,
    finance_journal=None,
    created_by=None,
    unit_label=None,
    subject_name=None,
    category=None,
):
    """Buat satu baris snapshot harga; idempoten bila source_key diisi."""
    adapter = adapter_for(subject)
    if adapter.get_tenant_id(subject) != tenant.pk:
        raise ValueError("Subjek harga tidak ditemukan pada tenant aktif.")
    if source_key:
        existing = PriceSnapshot.objects.filter(
            tenant=tenant, source_key=source_key
        ).first()
        if existing is not None:
            return existing
    price = _quantize(amount, 8, "harga")
    previous = _quantize(previous_amount, 8, "harga sebelumnya")
    quantity = _quantize(quantity_affected, 4, "jumlah terdampak")
    delta = _quantize(value_delta, 8, "selisih nilai")
    if price < 0 or previous < 0:
        raise ValueError("Harga tidak boleh negatif.")
    if quantity < 0:
        raise ValueError("Jumlah terdampak tidak boleh negatif.")
    average = (
        _quantize(average_unit_cost, 8, "biaya rata-rata")
        if average_unit_cost is not None
        else None
    )
    value = (
        _quantize(inventory_value, 8, "nilai persediaan")
        if inventory_value is not None
        else None
    )
    if average is not None and average < 0:
        raise ValueError("Biaya rata-rata tidak boleh negatif.")
    if value is not None and value < 0:
        raise ValueError("Nilai persediaan tidak boleh negatif.")
    if correction_of is not None and correction_of.tenant_id != tenant.pk:
        raise ValueError("Snapshot koreksi harus berasal dari tenant yang sama.")
    content_type = ContentType.objects.get_for_model(subject.__class__)
    now = timezone.now()
    return PriceSnapshot.objects.create(
        tenant=tenant,
        content_type=content_type,
        object_id=subject.pk,
        subject_name=(subject_name or adapter.get_name(subject))[:160],
        category=category or adapter.get_category(subject),
        price_role=price_role,
        event_type=event_type,
        amount=price,
        previous_amount=previous,
        unit_label=(unit_label if unit_label is not None else adapter.get_unit_label(subject))[
            :40
        ],
        quantity_affected=quantity,
        value_delta=delta,
        average_unit_cost=average,
        inventory_value=value,
        effective_at=effective_at or now,
        recorded_at=now,
        source_module=source_module[:40],
        source_type=source_type[:40],
        source_id=str(source_id or "")[:64],
        source_key=source_key[:120],
        reason=(reason or "").strip()[:240],
        correction_of=correction_of,
        finance_journal=finance_journal,
        created_by=created_by,
    )


@transaction.atomic
def record_market_price_change(
    *,
    tenant,
    subject,
    amount,
    reason,
    user=None,
    effective_at=None,
    source_module="pricing",
    source_type="",
    source_id="",
    source_key="",
):
    """Catat perubahan harga pasar/acuan tanpa mengubah nilai persediaan."""
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("Alasan perubahan harga wajib diisi.")
    adapter = adapter_for(subject)
    if adapter.get_tenant_id(subject) != tenant.pk:
        raise ValueError("Subjek harga tidak ditemukan pada tenant aktif.")
    locked = (
        subject.__class__.objects.select_for_update(of=("self",))
        .filter(pk=subject.pk)
        .first()
    )
    if locked is None or adapter.get_tenant_id(locked) != tenant.pk:
        raise ValueError("Subjek harga tidak ditemukan pada tenant aktif.")
    raw_price = _quantize(amount, 8, "harga")
    if raw_price < 0:
        raise ValueError("Harga tidak boleh negatif.")
    new_price = raw_price
    if adapter.normalize_price is not None:
        new_price = _quantize(adapter.normalize_price(raw_price), 8, "harga")
    previous = _quantize(
        adapter.get_reference_price(locked) or ZERO, 8, "harga acuan sebelumnya"
    )
    if new_price == previous:
        raise ValueError("Harga baru sama dengan harga acuan saat ini.")
    if adapter.set_reference_price is not None:
        stored = adapter.set_reference_price(locked, new_price)
        if stored is not None:
            new_price = _quantize(stored, 8, "harga")
    average, value = (
        adapter.get_inventory_context(locked)
        if adapter.get_inventory_context is not None
        else (None, None)
    )
    return record_price_snapshot(
        tenant=tenant,
        subject=locked,
        price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
        event_type=PriceSnapshot.EventType.MARKET_CHANGE,
        amount=new_price,
        previous_amount=previous,
        average_unit_cost=average,
        inventory_value=value,
        effective_at=effective_at,
        source_module=source_module,
        source_type=source_type or adapter.key,
        source_id=source_id or str(locked.pk),
        source_key=source_key,
        reason=clean_reason,
        created_by=user,
        unit_label=adapter.get_unit_label(locked),
        subject_name=adapter.get_name(locked),
        category=adapter.get_category(locked),
    )
