"""Layanan domain inventori: stok rata-rata tertimbang, pembelian, pembayaran."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Case, Count, F, IntegerField, Q, Sum, Value, When
from django.utils import timezone

from core.material_costing import post_stock_change

from .models import (
    Material,
    MaterialBalance,
    MaterialMovement,
    MaterialPurchase,
    MaterialPurchaseLine,
    MaterialPurchasePayment,
    UnitOfMeasure,
)

COST_SCALE = Decimal("0.00000001")
MONEY = Decimal("0.01")
ZERO = Decimal("0")

DEFAULT_UNITS = (
    ("kg", "Kg"),
    ("pcs", "Pcs"),
    ("pack", "Pack"),
    ("liter", "Liter"),
    ("sak", "Sak"),
    ("paket", "Paket"),
    ("tabung", "Tabung"),
    ("meter", "Meter"),
    ("botol", "Botol"),
)
DEFAULT_UNIT_CODES = tuple(code for code, _ in DEFAULT_UNITS)
_UNIT_ORDER = Case(
    *(
        When(code=code, then=Value(index))
        for index, (code, _) in enumerate(DEFAULT_UNITS)
    ),
    default=Value(len(DEFAULT_UNITS)),
    output_field=IntegerField(),
)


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
    if number != number.quantize(unit):
        raise ValueError(f"Nilai {label} maksimal memiliki {places} angka desimal.")
    return number


def standard_units_queryset(tenant, *, active_only=True):
    """Satuan baku tenant dengan urutan tampilan yang tetap."""
    queryset = UnitOfMeasure.objects.filter(
        tenant=tenant, code__in=DEFAULT_UNIT_CODES
    )
    if active_only:
        queryset = queryset.filter(is_active=True)
    return queryset.order_by(_UNIT_ORDER, "id")


@transaction.atomic
def ensure_default_units(tenant):
    """Siapkan sembilan satuan baku secara idempoten untuk tenant.

    Satuan non-baku yang tidak lagi dipakai bahan dihapus; bila masih
    direferensikan bahan lama, satuan tersebut dinonaktifkan agar riwayat
    tidak rusak dan tidak muncul di pilihan.
    """
    for unit in UnitOfMeasure.objects.filter(tenant=tenant).exclude(
        code__in=DEFAULT_UNIT_CODES
    ):
        if unit.materials.exists():
            if unit.is_active:
                unit.is_active = False
                unit.save(update_fields=["is_active"])
        else:
            unit.delete()
    units = {}
    for code, name in DEFAULT_UNITS:
        unit, _ = UnitOfMeasure.objects.update_or_create(
            tenant=tenant,
            code=code,
            defaults={"name": name, "is_active": True},
        )
        units[code] = unit
    return units


def material_metrics(tenant):
    """Ringkasan material aktif, stok menipis, dan nilai persediaan."""
    materials = Material.objects.filter(tenant=tenant, is_active=True)
    balances = MaterialBalance.objects.filter(material__tenant=tenant, material__is_active=True)
    summary = materials.aggregate(
        material_count=Count("pk"),
        low_stock=Count(
            "pk",
            filter=Q(balance__isnull=True)
            | Q(balance__on_hand__lte=F("minimum_stock")),
        ),
    )
    stock_value = balances.aggregate(total=Sum("inventory_value"))["total"] or Decimal("0")
    return {
        "material_count": summary["material_count"],
        "low_stock": summary["low_stock"],
        "stock_value": stock_value,
    }


@transaction.atomic
def post_material_movement(
    *,
    tenant,
    material_id,
    kind,
    quantity,
    unit_cost=None,
    note="",
    user=None,
    purchase_line=None,
    recorded_at=None,
    wip_key=None,
):
    """Catat mutasi stok append-only dan perbarui saldo rata-rata tertimbang."""
    valid_kinds = {
        MaterialMovement.Kind.OPENING,
        MaterialMovement.Kind.PURCHASE,
        MaterialMovement.Kind.ADJUSTMENT_IN,
        MaterialMovement.Kind.CONSUMPTION,
        MaterialMovement.Kind.ADJUSTMENT_OUT,
        MaterialMovement.Kind.PRODUCTION_IN,
        MaterialMovement.Kind.SALE,
    }
    if kind not in valid_kinds:
        raise ValueError("Jenis mutasi stok tidak dikenal.")
    amount = abs(_quantize(quantity, 4, "jumlah mutasi"))
    if amount <= 0:
        raise ValueError("Jumlah mutasi harus lebih besar dari nol.")
    material = (
        Material.objects.select_for_update(of=("self",))
        .filter(pk=material_id, tenant=tenant)
        .first()
    )
    if material is None:
        raise ValueError("Material tidak ditemukan pada tenant aktif.")
    if (
        not material.is_active
        and kind != MaterialMovement.Kind.ADJUSTMENT_OUT
        and kind != MaterialMovement.Kind.SALE
    ):
        raise ValueError("Material nonaktif tidak dapat menerima mutasi masuk.")

    recorded_at = recorded_at or timezone.now()
    date_value = timezone.localdate(recorded_at)

    if kind == MaterialMovement.Kind.OPENING:
        from finance.posting import material_opening_setup_error

        setup_error = material_opening_setup_error(tenant, date_value, user=user)
        if setup_error:
            raise ValueError(setup_error)

    balance, _ = MaterialBalance.objects.select_for_update(of=("self",)).get_or_create(
        material=material
    )
    signed_quantity = amount if kind in MaterialMovement.INBOUND_KINDS else -amount
    if kind in {
        MaterialMovement.Kind.OPENING,
        MaterialMovement.Kind.PURCHASE,
        MaterialMovement.Kind.PRODUCTION_IN,
    }:
        if unit_cost in (None, ""):
            raise ValueError(
                "Harga aktual wajib diisi untuk saldo awal, pembelian, atau hasil produksi."
            )
        incoming_cost = _quantize(unit_cost, 8, "biaya satuan")
        if incoming_cost < 0:
            raise ValueError("Biaya satuan tidak boleh negatif.")
    elif kind == MaterialMovement.Kind.ADJUSTMENT_IN:
        if unit_cost not in (None, ""):
            incoming_cost = _quantize(unit_cost, 8, "biaya satuan")
            if incoming_cost < 0:
                raise ValueError("Biaya satuan tidak boleh negatif.")
        elif balance.on_hand > 0:
            incoming_cost = balance.average_unit_cost
        else:
            raise ValueError(
                "Isi biaya per unit untuk penyesuaian masuk saat stok masih nol."
            )
    else:
        incoming_cost = Decimal("0")

    try:
        new_qty, new_value, new_average, cost_snapshot = post_stock_change(
            balance.on_hand,
            balance.inventory_value,
            signed_quantity,
            incoming_cost,
        )
    except ValueError as error:
        raise ValueError(str(error)) from error

    movement = MaterialMovement.objects.create(
        tenant=tenant,
        material=material,
        kind=kind,
        quantity_delta=signed_quantity,
        unit_cost=cost_snapshot,
        note=(note or "").strip()[:240],
        created_by=user,
        purchase_line=purchase_line,
        recorded_at=recorded_at,
    )
    balance.on_hand = new_qty
    balance.inventory_value = new_value
    balance.average_unit_cost = new_average
    balance.save(
        update_fields=["on_hand", "inventory_value", "average_unit_cost", "updated_at"]
    )
    old_unit_price = material.unit_price
    if kind in {
        MaterialMovement.Kind.OPENING,
        MaterialMovement.Kind.PURCHASE,
        MaterialMovement.Kind.ADJUSTMENT_IN,
        MaterialMovement.Kind.PRODUCTION_IN,
    }:
        material.unit_price = cost_snapshot.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        material.save(update_fields=["unit_price", "updated_at"])

    journal = _post_movement_journal(movement, user, wip_key=wip_key)
    if journal is not None:
        movement.finance_journal = journal
        movement.save(update_fields=["finance_journal"])
    _record_movement_snapshots(
        movement=movement,
        material=material,
        new_average=new_average,
        new_value=new_value,
        old_unit_price=old_unit_price,
        journal=journal,
        user=user,
    )
    return movement


def _record_movement_snapshots(
    *,
    movement,
    material,
    new_average,
    new_value,
    old_unit_price,
    journal,
    user,
):
    """Rekam snapshot harga aktual/rata-rata dan perubahan acuan otomatis."""
    from pricing.models import PriceSnapshot
    from pricing.services import record_price_snapshot

    event_map = {
        MaterialMovement.Kind.OPENING: PriceSnapshot.EventType.OPENING,
        MaterialMovement.Kind.PURCHASE: PriceSnapshot.EventType.PURCHASE,
        MaterialMovement.Kind.ADJUSTMENT_IN: PriceSnapshot.EventType.ADJUSTMENT_IN,
        MaterialMovement.Kind.CONSUMPTION: PriceSnapshot.EventType.CONSUMPTION,
        MaterialMovement.Kind.ADJUSTMENT_OUT: PriceSnapshot.EventType.ADJUSTMENT_OUT,
        MaterialMovement.Kind.PRODUCTION_IN: PriceSnapshot.EventType.PRODUCTION_IN,
        MaterialMovement.Kind.SALE: PriceSnapshot.EventType.SALE,
    }
    inbound = movement.kind in MaterialMovement.INBOUND_KINDS
    quantity = abs(Decimal(movement.quantity_delta))
    amount = movement.unit_cost
    value_delta = quantity * amount if inbound else -(quantity * amount)
    snapshot_average = Decimal(new_average or 0).quantize(
        COST_SCALE, rounding=ROUND_HALF_UP
    )
    record_price_snapshot(
        tenant=movement.tenant,
        subject=material,
        price_role=(
            PriceSnapshot.PriceRole.ACTUAL_COST
            if inbound
            else PriceSnapshot.PriceRole.AVERAGE_COST
        ),
        event_type=event_map[movement.kind],
        amount=amount,
        previous_amount=max(old_unit_price or ZERO, ZERO)
        if inbound
        else max(amount, ZERO),
        quantity_affected=quantity,
        value_delta=value_delta,
        average_unit_cost=snapshot_average,
        inventory_value=new_value,
        effective_at=movement.recorded_at,
        source_module="inventory",
        source_type="material_movement",
        source_id=str(movement.pk),
        source_key=f"material_movement:{movement.pk}",
        reason=movement.note,
        finance_journal=journal,
        created_by=user,
        unit_label=material.unit.name,
        subject_name=material.name,
    )
    new_reference = material.unit_price
    if (
        movement.kind
        in {
            MaterialMovement.Kind.OPENING,
            MaterialMovement.Kind.PURCHASE,
            MaterialMovement.Kind.ADJUSTMENT_IN,
            MaterialMovement.Kind.PRODUCTION_IN,
        }
        and old_unit_price != new_reference
    ):
        record_price_snapshot(
            tenant=movement.tenant,
            subject=material,
            price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
            event_type=PriceSnapshot.EventType.MARKET_CHANGE,
            amount=new_reference,
            previous_amount=old_unit_price or ZERO,
            average_unit_cost=snapshot_average,
            inventory_value=new_value,
            effective_at=movement.recorded_at,
            source_module="inventory",
            source_type="material_movement_auto",
            source_id=str(movement.pk),
            source_key=f"material_market_auto:{movement.pk}",
            reason=f"Harga acuan otomatis dari {movement.get_kind_display().lower()}",
            created_by=user,
            unit_label=material.unit.name,
            subject_name=material.name,
        )


def _post_movement_journal(movement, user, *, wip_key=None):
    from finance.posting import (
        post_material_adjustment_in,
        post_material_consumption,
        post_material_opening,
        post_material_production_in,
    )

    date_value = timezone.localdate(movement.recorded_at)
    total = abs(Decimal(movement.quantity_delta)) * movement.unit_cost
    if movement.kind == MaterialMovement.Kind.OPENING:
        return post_material_opening(
            tenant=movement.tenant,
            movement_id=movement.pk,
            material_name=movement.material.name,
            date_value=date_value,
            total=total,
            note=movement.note,
            user=user,
        )
    if movement.kind == MaterialMovement.Kind.ADJUSTMENT_IN:
        return post_material_adjustment_in(
            tenant=movement.tenant,
            movement_id=movement.pk,
            material_name=movement.material.name,
            date_value=date_value,
            total=total,
            note=movement.note,
            user=user,
        )
    if movement.kind == MaterialMovement.Kind.CONSUMPTION:
        return post_material_consumption(
            tenant=movement.tenant,
            movement_id=movement.pk,
            date_value=date_value,
            total=total,
            note=movement.note,
            wip_key=wip_key or "WIP_BAGLOG",
            user=user,
        )
    if movement.kind == MaterialMovement.Kind.PRODUCTION_IN:
        return post_material_production_in(
            tenant=movement.tenant,
            movement_id=movement.pk,
            material_name=movement.material.name,
            date_value=date_value,
            total=total,
            note=movement.note,
            wip_key=wip_key or "WIP_BIBIT",
            user=user,
        )
    # SALE sengaja tanpa jurnal: jurnal penjualan sudah mengkredit persediaan.
    return None


def _contra_label_for_movement(movement):
    if movement.kind == MaterialMovement.Kind.OPENING:
        return "Ekuitas saldo awal"
    if movement.kind == MaterialMovement.Kind.PURCHASE:
        purchase = (
            movement.purchase_line.purchase
            if movement.purchase_line_id and movement.purchase_line is not None
            else None
        )
        if purchase is not None and purchase.payment_type == MaterialPurchase.PaymentType.CASH:
            return "Kas"
        return "Utang usaha"
    return "Penyesuaian persediaan"


def _contra_account_for_movement(movement, mode):
    if mode == "revaluation":
        return "6190"
    if movement.kind == MaterialMovement.Kind.OPENING:
        return "3290"
    if movement.kind == MaterialMovement.Kind.PURCHASE:
        purchase = (
            movement.purchase_line.purchase
            if movement.purchase_line_id and movement.purchase_line is not None
            else None
        )
        if purchase is not None and purchase.payment_type == MaterialPurchase.PaymentType.CASH:
            return "1100"
        return "2100"
    return "6190"


def _latest_movement_correction(tenant, movement):
    from pricing.models import PriceSnapshot

    return (
        PriceSnapshot.objects.filter(
            tenant=tenant,
            content_type__app_label="inventory",
            content_type__model="material",
            object_id=movement.material_id,
            event_type=PriceSnapshot.EventType.INPUT_CORRECTION,
            source_type="material_movement",
            source_id=str(movement.pk),
        )
        .order_by("-recorded_at", "-id")
        .first()
    )


def _has_later_outbound(movement):
    return MaterialMovement.objects.filter(
        tenant_id=movement.tenant_id,
        material_id=movement.material_id,
        kind__in=MaterialMovement.OUTBOUND_KINDS,
    ).filter(
        Q(recorded_at__gt=movement.recorded_at)
        | Q(recorded_at=movement.recorded_at, pk__gt=movement.pk)
    ).exists()


def _build_price_correction_plan(*, tenant, movement, material, balance, new_unit_cost):
    if movement.kind not in MaterialMovement.INBOUND_KINDS:
        raise ValueError(
            "Koreksi harga hanya berlaku untuk mutasi masuk (saldo awal, "
            "pembelian, atau penyesuaian masuk)."
        )
    try:
        new_cost = _quantize(new_unit_cost, 8, "harga satuan baru")
    except ValueError:
        raise
    if new_cost < 0:
        raise ValueError("Harga satuan baru tidak boleh negatif.")

    has_outbound = _has_later_outbound(movement)
    if not has_outbound:
        latest = _latest_movement_correction(tenant, movement)
        old_cost = latest.amount if latest is not None else movement.unit_cost
        old_cost = _quantize(old_cost, 8, "biaya lama")
        if new_cost == old_cost:
            raise ValueError("Harga baru sama dengan biaya tercatat mutasi ini.")
        quantity = abs(Decimal(movement.quantity_delta))
        delta = quantity * (new_cost - old_cost)
        new_value = balance.inventory_value + delta
        if new_value < 0:
            raise ValueError(
                "Nilai persediaan hasil koreksi tidak boleh negatif. "
                "Gunakan revaluasi bila stok sudah terpakai."
            )
        new_average = (
            (new_value / balance.on_hand).quantize(COST_SCALE, rounding=ROUND_HALF_UP)
            if balance.on_hand > 0
            else ZERO
        )
        mode = "input_correction"
        contra_label = _contra_label_for_movement(movement)
    else:
        if balance.on_hand <= 0:
            raise ValueError(
                "Stok material sudah habis sehingga tidak dapat direvaluasi."
            )
        old_cost = _quantize(balance.average_unit_cost, 8, "biaya rata-rata")
        if new_cost == old_cost:
            raise ValueError("Harga baru sama dengan biaya rata-rata persediaan saat ini.")
        quantity = balance.on_hand
        new_value = (balance.on_hand * new_cost).quantize(
            COST_SCALE, rounding=ROUND_HALF_UP
        )
        delta = new_value - balance.inventory_value
        if delta == 0:
            raise ValueError("Nilai persediaan sudah sesuai dengan harga baru.")
        new_average = new_cost
        mode = "revaluation"
        contra_label = "Penyesuaian persediaan"

    return {
        "movement": movement,
        "material": material,
        "mode": mode,
        "mode_label": (
            "Koreksi input/typo" if mode == "input_correction" else "Revaluasi persediaan"
        ),
        "quantity": quantity,
        "old_price": old_cost,
        "new_price": new_cost,
        "on_hand": balance.on_hand,
        "value_before": balance.inventory_value,
        "value_after": new_value,
        "average_before": balance.average_unit_cost,
        "average_after": new_average,
        "value_delta": delta,
        "value_delta_abs": abs(delta),
        "has_later_outbound": has_outbound,
        "contra_label": contra_label,
        "contra_account_code": _contra_account_for_movement(movement, mode),
        "source_kind": movement.kind,
    }


def preview_material_price_correction(*, tenant, movement_id, new_unit_cost):
    """Hitung pratinjau koreksi input atau revaluasi tanpa mengubah data."""
    movement = (
        MaterialMovement.objects.select_related(
            "material", "material__unit", "purchase_line__purchase"
        )
        .filter(pk=movement_id, tenant=tenant)
        .first()
    )
    if movement is None:
        raise ValueError("Mutasi stok tidak ditemukan pada tenant aktif.")
    material = movement.material
    balance = MaterialBalance.objects.filter(material_id=material.pk).first()
    if balance is None:
        balance = MaterialBalance(
            material=material,
            on_hand=ZERO,
            inventory_value=ZERO,
            average_unit_cost=ZERO,
        )
    return _build_price_correction_plan(
        tenant=tenant,
        movement=movement,
        material=material,
        balance=balance,
        new_unit_cost=new_unit_cost,
    )


@transaction.atomic
def correct_material_input_price(
    *, tenant, movement_id, new_unit_cost, reason, user=None
):
    """Terapkan koreksi input/typo atau revaluasi stok dengan jurnal dan snapshot."""
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("Alasan koreksi harga wajib diisi.")
    movement = (
        MaterialMovement.objects.select_for_update(of=("self",))
        .select_related("material", "material__unit", "purchase_line__purchase")
        .filter(pk=movement_id, tenant=tenant)
        .first()
    )
    if movement is None:
        raise ValueError("Mutasi stok tidak ditemukan pada tenant aktif.")
    material = (
        Material.objects.select_for_update(of=("self",))
        .filter(pk=movement.material_id, tenant=tenant)
        .first()
    )
    if material is None:
        raise ValueError("Material tidak ditemukan pada tenant aktif.")
    balance, _ = MaterialBalance.objects.select_for_update(of=("self",)).get_or_create(
        material=material
    )
    plan = _build_price_correction_plan(
        tenant=tenant,
        movement=movement,
        material=material,
        balance=balance,
        new_unit_cost=new_unit_cost,
    )
    from pricing.models import PriceSnapshot

    previous_corrections = PriceSnapshot.objects.filter(
        tenant=tenant,
        source_type="material_movement",
        source_id=str(movement.pk),
        event_type__in=[
            PriceSnapshot.EventType.INPUT_CORRECTION,
            PriceSnapshot.EventType.REVALUATION,
        ],
    ).count()
    sequence = previous_corrections + 1
    correction_id = f"{movement.pk}:{sequence}"

    from finance.posting import post_material_price_adjustment

    purchase = (
        movement.purchase_line.purchase
        if movement.purchase_line_id and movement.purchase_line is not None
        else None
    )
    journal = post_material_price_adjustment(
        tenant=tenant,
        correction_id=correction_id,
        movement_id=movement.pk,
        material_name=material.name,
        date_value=timezone.localdate(),
        delta=plan["value_delta"],
        source_kind=movement.kind,
        purchase_payment_type=purchase.payment_type if purchase is not None else "",
        reason=clean_reason,
        mode=plan["mode"],
        user=user,
    )

    balance.inventory_value = plan["value_after"]
    balance.average_unit_cost = plan["average_after"]
    balance.save(update_fields=["inventory_value", "average_unit_cost", "updated_at"])
    if material.unit_price == plan["old_price"]:
        material.unit_price = plan["new_price"].quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        material.save(update_fields=["unit_price", "updated_at"])

    source_snapshot = PriceSnapshot.objects.filter(
        tenant=tenant,
        content_type__app_label="inventory",
        content_type__model="material",
        object_id=material.pk,
        source_key=f"material_movement:{movement.pk}",
    ).first()
    from pricing.services import record_price_snapshot

    event_type = (
        PriceSnapshot.EventType.INPUT_CORRECTION
        if plan["mode"] == "input_correction"
        else PriceSnapshot.EventType.REVALUATION
    )
    price_role = (
        PriceSnapshot.PriceRole.ACTUAL_COST
        if plan["mode"] == "input_correction"
        else PriceSnapshot.PriceRole.AVERAGE_COST
    )
    snapshot = record_price_snapshot(
        tenant=tenant,
        subject=material,
        price_role=price_role,
        event_type=event_type,
        amount=plan["new_price"],
        previous_amount=plan["old_price"],
        quantity_affected=plan["quantity"],
        value_delta=plan["value_delta"],
        average_unit_cost=plan["average_after"],
        inventory_value=plan["value_after"],
        source_module="inventory",
        source_type="material_movement",
        source_id=str(movement.pk),
        source_key=f"material_{event_type}:{movement.pk}:{sequence}",
        reason=clean_reason,
        correction_of=source_snapshot,
        finance_journal=journal,
        created_by=user,
        unit_label=material.unit.name,
        subject_name=material.name,
    )
    plan["journal"] = journal
    plan["snapshot"] = snapshot
    return plan


def allocate_extra_cost(lines, extra_cost):
    """Alokasikan biaya tambahan proporsional terhadap subtotal baris."""
    extra_cost = _decimal(extra_cost, "biaya tambahan")
    if extra_cost < 0:
        raise ValueError("Biaya tambahan tidak boleh negatif.")
    total = sum((line["quantity"] * line["unit_cost"] for line in lines), Decimal("0"))
    if extra_cost and total <= 0:
        raise ValueError(
            "Biaya tambahan tidak dapat dialokasikan karena total nilai bahan nol."
        )
    allocated = []
    remaining = extra_cost
    for index, line in enumerate(lines):
        subtotal = line["quantity"] * line["unit_cost"]
        if index == len(lines) - 1:
            share = remaining
        elif total:
            share = (extra_cost * subtotal / total).quantize(
                COST_SCALE, rounding=ROUND_HALF_UP
            )
            share = min(max(share, Decimal("0")), remaining)
            remaining -= share
        else:
            share = Decimal("0")
        unit_cost = (
            line["unit_cost"] + (share / line["quantity"] if line["quantity"] else 0)
        ).quantize(COST_SCALE, rounding=ROUND_HALF_UP)
        allocated.append(
            {
                "subtotal": subtotal,
                "extra_cost": share,
                "effective_unit_cost": unit_cost,
            }
        )
    return allocated


@transaction.atomic
def create_purchase_draft(
    *,
    tenant,
    user,
    purchase_date,
    supplier,
    extra_cost,
    note,
    line_data,
    payment_type="cash",
):
    """Buat draft pembelian; stok baru berubah saat penerimaan dikonfirmasi."""
    if not line_data:
        raise ValueError("Tambahkan minimal satu baris bahan.")
    payment_type = str(payment_type or "")
    if payment_type not in MaterialPurchase.PaymentType.values:
        raise ValueError("Pilih jenis pembayaran tunai atau kredit.")
    extra_cost = _quantize(extra_cost, 4, "biaya tambahan")
    if extra_cost < 0:
        raise ValueError("Biaya tambahan tidak boleh negatif.")
    normalized_lines = []
    for line in line_data:
        quantity = _quantize(line["quantity"], 4, "jumlah bahan")
        unit_cost = _quantize(line["unit_cost"], 4, "harga satuan")
        if quantity <= 0 or unit_cost < 0:
            raise ValueError(
                "Jumlah bahan harus lebih dari nol dan harga tidak boleh negatif."
            )
        normalized_lines.append(
            {"material": line["material"], "quantity": quantity, "unit_cost": unit_cost}
        )
    if supplier is not None and (
        supplier.tenant_id != tenant.pk or not supplier.is_active
    ):
        raise ValueError("Pemasok tidak valid untuk tenant aktif.")

    material_ids = {line["material"].pk for line in normalized_lines}
    materials = {
        item.pk: item
        for item in Material.objects.filter(
            tenant=tenant, is_active=True, pk__in=material_ids
        ).select_related("unit")
    }
    if material_ids != set(materials):
        raise ValueError("Material tidak valid untuk tenant aktif.")

    try:
        purchase = MaterialPurchase.objects.create(
            tenant=tenant,
            created_by=user,
            purchase_date=purchase_date,
            supplier=supplier,
            payment_type=payment_type,
            extra_cost=extra_cost,
            note=(note or "").strip()[:240],
        )
        purchase.reference = f"PB-{purchase_date:%Y%m%d}-{purchase.pk:06d}"
        purchase.save(update_fields=["reference"])
        for line in normalized_lines:
            MaterialPurchaseLine.objects.create(
                purchase=purchase,
                material=materials[line["material"].pk],
                quantity=line["quantity"],
                unit_cost=line["unit_cost"],
                line_subtotal=line["quantity"] * line["unit_cost"],
            )
    except IntegrityError as error:
        raise ValueError(
            "Nomor referensi pembelian gagal dibuat. Coba simpan ulang draft."
        ) from error
    return purchase


@transaction.atomic
def delete_purchase_draft(*, tenant, purchase_id):
    purchase = (
        MaterialPurchase.objects.select_for_update(of=("self",))
        .filter(pk=purchase_id, tenant=tenant)
        .first()
    )
    if purchase is None:
        raise ValueError("Pembelian tidak ditemukan pada tenant aktif.")
    if purchase.status != MaterialPurchase.Status.DRAFT:
        raise ValueError("Hanya draft pembelian yang dapat dihapus.")
    purchase.delete()


@transaction.atomic
def receive_purchase(*, tenant, purchase_id, user):
    """Terima pembelian, tambah stok, dan posting jurnal dalam satu transaksi."""
    purchase = (
        MaterialPurchase.objects.select_for_update(of=("self",))
        .select_related("supplier")
        .filter(pk=purchase_id, tenant=tenant)
        .first()
    )
    if purchase is None:
        raise ValueError("Pembelian tidak ditemukan pada tenant aktif.")
    if purchase.status != MaterialPurchase.Status.DRAFT:
        raise ValueError("Pembelian ini sudah diterima atau tidak lagi berstatus draft.")
    lines = list(
        purchase.lines.select_for_update(of=("self",))
        .select_related("material")
        .order_by("material_id", "id")
    )
    if not lines:
        raise ValueError("Pembelian tidak memiliki baris bahan.")
    if purchase.supplier_id and (
        purchase.supplier.tenant_id != tenant.pk or not purchase.supplier.is_active
    ):
        raise ValueError("Pemasok pembelian tidak valid untuk tenant aktif.")

    allocations = allocate_extra_cost(
        [{"quantity": line.quantity, "unit_cost": line.unit_cost} for line in lines],
        purchase.extra_cost,
    )
    for line, allocation in zip(lines, allocations, strict=True):
        material = (
            Material.objects.select_for_update(of=("self",))
            .filter(pk=line.material_id, tenant=tenant, is_active=True)
            .first()
        )
        if material is None:
            raise ValueError(
                "Material pembelian tidak lagi aktif atau bukan milik tenant ini."
            )
        line.line_subtotal = allocation["subtotal"]
        line.allocated_extra_cost = allocation["extra_cost"]
        line.effective_unit_cost = allocation["effective_unit_cost"]
        line.save(
            update_fields=[
                "line_subtotal",
                "allocated_extra_cost",
                "effective_unit_cost",
            ]
        )
        post_material_movement(
            tenant=tenant,
            material_id=material.pk,
            kind=MaterialMovement.Kind.PURCHASE,
            quantity=line.quantity,
            unit_cost=line.effective_unit_cost,
            note=f"Pembelian {purchase.reference or '#' + str(purchase.pk)}",
            user=user,
            purchase_line=line,
        )
    received_at = timezone.now()
    updated = MaterialPurchase.objects.filter(
        pk=purchase.pk, tenant=tenant, status=MaterialPurchase.Status.DRAFT
    ).update(
        status=MaterialPurchase.Status.RECEIVED,
        received_date=timezone.localdate(received_at),
        received_by=user,
        received_at=received_at,
    )
    if not updated:
        raise ValueError("Pembelian ini sudah diproses.")
    purchase.status = MaterialPurchase.Status.RECEIVED
    purchase.received_date = timezone.localdate(received_at)
    purchase.received_by = user
    purchase.received_at = received_at

    from finance.posting import post_material_receipt

    total = sum(
        (line.line_subtotal + line.allocated_extra_cost for line in lines), Decimal("0")
    )
    journal = post_material_receipt(
        tenant=tenant,
        purchase_id=purchase.pk,
        reference=purchase.reference,
        date_value=purchase.received_date,
        total=total,
        payment_type=purchase.payment_type,
        supplier=purchase.supplier,
        user=user,
    )
    if journal is not None:
        purchase.finance_journal = journal
        purchase.save(update_fields=["finance_journal"])
        movement_ids = list(
            MaterialMovement.objects.filter(
                tenant=tenant, purchase_line__purchase=purchase
            ).values_list("pk", flat=True)
        )
        MaterialMovement.objects.filter(
            tenant=tenant, purchase_line__purchase=purchase
        ).update(finance_journal=journal)
        from pricing.models import PriceSnapshot

        PriceSnapshot.objects.filter(
            tenant=tenant,
            content_type__app_label="inventory",
            content_type__model="material",
            source_type__in=["material_movement", "material_movement_auto"],
            source_id__in=[str(movement_id) for movement_id in movement_ids],
        ).update(finance_journal=journal)
    return purchase


def purchase_total(purchase):
    """Nilai pembelian yang sudah diterima, termasuk biaya tambahan."""
    if purchase.status == MaterialPurchase.Status.RECEIVED:
        return sum(
            (
                line.line_subtotal + line.allocated_extra_cost
                for line in purchase.lines.all()
            ),
            Decimal("0"),
        )
    return sum(
        (line.quantity * line.unit_cost for line in purchase.lines.all()), Decimal("0")
    ) + purchase.extra_cost


def purchase_paid(purchase):
    return sum((payment.amount for payment in purchase.payments.all()), Decimal("0"))


def purchase_remaining(purchase):
    total = purchase_total(purchase).quantize(MONEY, rounding=ROUND_HALF_UP)
    paid = purchase_paid(purchase).quantize(MONEY, rounding=ROUND_HALF_UP)
    return max(total - paid, Decimal("0.00"))


@transaction.atomic
def pay_purchase(
    *, tenant, purchase_id, user, payment_date, amount, reference="", note=""
):
    """Catat pelunasan utang pembelian kredit, sebagian atau penuh."""
    purchase = (
        MaterialPurchase.objects.select_for_update(of=("self",))
        .select_related("supplier")
        .filter(pk=purchase_id, tenant=tenant)
        .first()
    )
    if purchase is None:
        raise ValueError("Pembelian tidak ditemukan pada tenant aktif.")
    if purchase.status != MaterialPurchase.Status.RECEIVED:
        raise ValueError(
            "Pembayaran hanya dapat dicatat untuk pembelian yang sudah diterima."
        )
    if purchase.payment_type != MaterialPurchase.PaymentType.CREDIT:
        raise ValueError("Pembelian tunai tidak memiliki utang yang perlu dibayar.")
    if payment_date < purchase.received_date:
        raise ValueError(
            "Tanggal pembayaran tidak boleh sebelum tanggal penerimaan barang."
        )
    amount = _quantize(amount, 2, "jumlah pembayaran")
    if amount <= 0:
        raise ValueError("Jumlah pembayaran harus lebih dari nol.")
    remaining = purchase_remaining(purchase)
    if amount > remaining:
        from core.angka import format_rupiah

        raise ValueError(
            f"Pembayaran melebihi sisa utang pembelian (sisa {format_rupiah(remaining)})."
        )
    payment = MaterialPurchasePayment.objects.create(
        purchase=purchase,
        payment_date=payment_date,
        amount=amount,
        reference=(reference or "").strip()[:80],
        note=(note or "").strip()[:240],
        created_by=user,
    )
    from finance.posting import post_purchase_payment

    journal = post_purchase_payment(
        tenant=tenant,
        payment_id=payment.pk,
        purchase_id=purchase.pk,
        reference=purchase.reference,
        date_value=payment.payment_date,
        amount=payment.amount,
        supplier=purchase.supplier,
        user=user,
    )
    if journal is not None:
        payment.finance_journal = journal
        payment.save(update_fields=["finance_journal"])
    return payment
