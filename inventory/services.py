"""Layanan domain inventori: stok rata-rata tertimbang, pembelian, pembayaran."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Case, IntegerField, Sum, Value, When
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

DEFAULT_UNITS = (
    ("kg", "Kg"),
    ("pcs", "Pcs"),
    ("pack", "Pack"),
    ("liter", "Liter"),
    ("sak", "Sak"),
    ("paket", "Paket"),
    ("tabung", "Tabung"),
    ("meter", "Meter"),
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
    """Siapkan delapan satuan baku secara idempoten untuk tenant.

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
    low_stock = sum(
        1
        for material in materials.select_related("balance")
        if material.current_stock <= material.minimum_stock
    )
    stock_value = balances.aggregate(total=Sum("inventory_value"))["total"] or Decimal("0")
    return {
        "material_count": materials.count(),
        "low_stock": low_stock,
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
):
    """Catat mutasi stok append-only dan perbarui saldo rata-rata tertimbang."""
    valid_kinds = {
        MaterialMovement.Kind.OPENING,
        MaterialMovement.Kind.PURCHASE,
        MaterialMovement.Kind.ADJUSTMENT_IN,
        MaterialMovement.Kind.CONSUMPTION,
        MaterialMovement.Kind.ADJUSTMENT_OUT,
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
    if not material.is_active and kind != MaterialMovement.Kind.ADJUSTMENT_OUT:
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
    if kind in {MaterialMovement.Kind.OPENING, MaterialMovement.Kind.PURCHASE}:
        if unit_cost in (None, ""):
            raise ValueError("Harga aktual wajib diisi untuk saldo awal atau pembelian.")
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
    if kind in {MaterialMovement.Kind.OPENING, MaterialMovement.Kind.PURCHASE}:
        material.unit_price = cost_snapshot.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        material.save(update_fields=["unit_price", "updated_at"])

    journal = _post_movement_journal(movement, user)
    if journal is not None:
        movement.finance_journal = journal
        movement.save(update_fields=["finance_journal"])
    return movement


def _post_movement_journal(movement, user):
    from finance.posting import post_material_consumption, post_material_opening

    if movement.kind == MaterialMovement.Kind.OPENING:
        return post_material_opening(
            tenant=movement.tenant,
            movement_id=movement.pk,
            material_name=movement.material.name,
            date_value=timezone.localdate(movement.recorded_at),
            total=abs(Decimal(movement.quantity_delta)) * movement.unit_cost,
            note=movement.note,
            user=user,
        )
    if movement.kind == MaterialMovement.Kind.CONSUMPTION:
        return post_material_consumption(
            tenant=movement.tenant,
            movement_id=movement.pk,
            date_value=timezone.localdate(movement.recorded_at),
            total=abs(Decimal(movement.quantity_delta)) * movement.unit_cost,
            note=movement.note,
            user=user,
        )
    return None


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
        MaterialMovement.objects.filter(
            tenant=tenant, purchase_line__purchase=purchase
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
        display_remaining = f"{remaining:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        raise ValueError(
            f"Pembayaran melebihi sisa utang pembelian (sisa Rp {display_remaining})."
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
