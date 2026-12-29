"""Services for incubation racks, Kumbung transfers, harvest and permanent culling."""

from django.db import transaction
from django.utils import timezone

from tenancy.models import Tenant

from .models import (
    AfkirRecord,
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    IncubationRejectEntry,
    InoculationAllocation,
    KumbungRack,
    KumbungRackLot,
    RackTransferReadyNotification,
    Variety,
)


def _tenant_lock(tenant):
    Tenant.objects.select_for_update(of=("self",)).get(pk=tenant.pk)


def incubation_rack_readiness(rack):
    """Return readiness, active lots and date spread for a whole incubation rack."""
    lots = list(
        rack.lots.select_related("inoculation_allocation__run", "inoculation_allocation__variety")
        .filter(quantity__gt=0)
        .order_by("id")
    )
    active = [lot for lot in lots if lot.available_count > 0]
    if not active:
        return {
            "ready": False,
            "reason": "Rak belum memiliki saldo baglog.",
            "lots": lots,
            "spread_days": None,
        }
    if any(lot.incubation_end is None for lot in active):
        return {
            "ready": False,
            "reason": "Masih ada batch yang belum menyelesaikan inkubasi.",
            "lots": lots,
            "spread_days": None,
        }
    dates = [lot.inoculation_allocation.run.process_date for lot in active]
    spread = (max(dates) - min(dates)).days
    if spread > 7:
        return {
            "ready": False,
            "reason": f"Rentang tanggal inokulasi {spread} hari; batas maksimal 7 hari.",
            "lots": lots,
            "spread_days": spread,
        }
    return {
        "ready": True,
        "reason": "Seluruh batch selesai dan rentang inokulasi memenuhi batas 7 hari.",
        "lots": lots,
        "spread_days": spread,
    }


@transaction.atomic
def place_inoculation_on_incubation_rack(*, tenant, rack_id, allocation_id, quantity, start_date=None):
    _tenant_lock(tenant)
    rack = (
        IncubationRack.objects.select_for_update(of=("self",))
        .filter(pk=rack_id, tenant=tenant, is_active=True)
        .first()
    )
    if rack is None:
        raise ValueError("Rak inkubasi tidak ditemukan atau tidak aktif pada tenant ini.")
    allocation = (
        InoculationAllocation.objects.select_for_update(of=("self",))
        .select_related("run")
        .filter(pk=allocation_id, run__tenant=tenant)
        .first()
    )
    if allocation is None:
        raise ValueError("Lot Inokulasi tidak ditemukan pada tenant ini.")
    try:
        qty = int(quantity)
    except (TypeError, ValueError):
        raise ValueError("Jumlah baglog harus berupa bilangan bulat.") from None
    if qty <= 0:
        raise ValueError("Jumlah baglog harus lebih besar dari nol.")
    used = sum(
        item.quantity
        for item in IncubationRackLot.objects.select_for_update(of=("self",)).filter(
            tenant=tenant, inoculation_allocation=allocation
        )
    )
    remaining = allocation.good_count - used
    if qty > remaining:
        raise ValueError(f"Jumlah melebihi sisa lot Inokulasi ({remaining} baglog).")
    rack_total = sum(item.available_count for item in rack.lots.select_for_update(of=("self",)))
    if rack.capacity and rack_total + qty > rack.capacity:
        raise ValueError(f"Kapasitas rak terlampaui. Sisa kapasitas {rack.capacity - rack_total} baglog.")
    try:
        lot = IncubationRackLot.objects.create(
            tenant=tenant, rack=rack, inoculation_allocation=allocation, quantity=qty,
            incubation_start=start_date or timezone.localdate(),
        )
    except Exception as exc:
        if "uniq_prod_inc_rack_allocation" in str(exc):
            raise ValueError("Lot Inokulasi ini sudah ditempatkan pada rak tersebut.") from exc
        raise
    return lot


@transaction.atomic
def record_incubation_reject(*, tenant, rack_lot_id, quantity, user=None, reason=""):
    _tenant_lock(tenant)
    lot = (
        IncubationRackLot.objects.select_for_update(of=("self",))
        .filter(pk=rack_lot_id, tenant=tenant)
        .first()
    )
    if lot is None:
        raise ValueError("Lot inkubasi tidak ditemukan pada tenant ini.")
    qty = int(quantity)
    if qty <= 0 or qty > lot.available_count:
        raise ValueError(
            "Jumlah reject harus lebih dari nol dan tidak melebihi saldo tersedia "
            f"({lot.available_count})."
        )
    entry = IncubationRejectEntry.objects.create(
        tenant=tenant, rack_lot=lot, quantity=qty, recorded_by=user, reason=(reason or "").strip()[:240]
    )
    lot.reject_count += qty
    if lot.available_count == 0:
        lot.status = IncubationRackLot.Status.CLOSED
    lot.save(update_fields=["reject_count", "status"])
    return entry


@transaction.atomic
def complete_incubation_lot(*, tenant, rack_lot_id, end_date=None):
    _tenant_lock(tenant)
    lot = (
        IncubationRackLot.objects.select_for_update(of=("self",))
        .select_related("rack")
        .filter(pk=rack_lot_id, tenant=tenant)
        .first()
    )
    if lot is None:
        raise ValueError("Lot inkubasi tidak ditemukan pada tenant ini.")
    end_date = end_date or timezone.localdate()
    if end_date < lot.incubation_start:
        raise ValueError("Tanggal selesai inkubasi tidak boleh sebelum tanggal mulai.")
    if lot.incubation_end is not None:
        raise ValueError("Tanggal selesai inkubasi sudah dicatat dan tidak dapat diubah.")
    lot.incubation_end = end_date
    lot.status = (
        IncubationRackLot.Status.COMPLETED
        if lot.available_count
        else IncubationRackLot.Status.CLOSED
    )
    lot.save(update_fields=["incubation_end", "status"])
    readiness = incubation_rack_readiness(lot.rack)
    if readiness["ready"]:
        RackTransferReadyNotification.objects.get_or_create(
            tenant=tenant, rack=lot.rack, read_at__isnull=True
        )
    return lot, readiness


@transaction.atomic
def transfer_incubation_to_kumbung(*, tenant, rack_lot_id, destination_rack_id, quantity, transfer_date=None):
    _tenant_lock(tenant)
    lot = (
        IncubationRackLot.objects.select_for_update(of=("self",))
        .select_related("rack")
        .filter(pk=rack_lot_id, tenant=tenant)
        .first()
    )
    if lot is None:
        raise ValueError("Lot inkubasi tidak ditemukan pada tenant ini.")
    readiness = incubation_rack_readiness(lot.rack)
    if not readiness["ready"]:
        raise ValueError(f"Rak inkubasi belum siap ditransfer: {readiness['reason']}")
    destination = (
        KumbungRack.objects.select_for_update(of=("self",))
        .select_related("kumbung")
        .filter(
            pk=destination_rack_id,
            tenant=tenant,
            kumbung__tenant=tenant,
            is_active=True,
        )
        .first()
    )
    if destination is None:
        raise ValueError("Rak Kumbung tidak ditemukan atau tidak aktif pada tenant ini.")
    qty = int(quantity)
    if qty <= 0 or qty > lot.available_count:
        raise ValueError(
            "Jumlah transfer harus lebih dari nol dan tidak melebihi saldo rak "
            f"({lot.available_count})."
        )
    occupied = sum(
        item.remaining_count
        for item in KumbungRackLot.objects.select_for_update(of=("self",)).filter(
            rack=destination
        )
    )
    if occupied + qty > destination.capacity:
        raise ValueError(
            "Kapasitas rak Kumbung terlampaui. "
            f"Sisa kapasitas {destination.capacity - occupied} baglog."
        )
    placement = KumbungRackLot.objects.create(
        tenant=tenant, rack=destination, incubation_lot=lot, quantity=qty, remaining_count=qty,
    )
    lot.transferred_count += qty
    if lot.available_count == 0:
        lot.status = IncubationRackLot.Status.CLOSED
    lot.save(update_fields=["transferred_count", "status"])
    return placement


@transaction.atomic
def record_harvest_for_kumbung_rack(
    *, tenant, rack_id, variety_id, quantity_kg, harvest_date=None, user=None, notes=""
):
    _tenant_lock(tenant)
    rack = (
        KumbungRack.objects.select_for_update(of=("self",))
        .filter(pk=rack_id, tenant=tenant, kumbung__tenant=tenant, is_active=True)
        .first()
    )
    if rack is None:
        raise ValueError("Rak Kumbung tidak ditemukan atau tidak aktif pada tenant ini.")
    variety = Variety.objects.filter(pk=variety_id, tenant=tenant, is_active=True).first()
    if variety is None:
        raise ValueError("Varietas tidak aktif atau bukan milik tenant ini.")
    has_variety = KumbungRackLot.objects.filter(
        rack=rack, tenant=tenant, remaining_count__gt=0,
        incubation_lot__inoculation_allocation__variety=variety,
    ).exists()
    if not has_variety:
        raise ValueError("Tidak ada baglog aktif varietas tersebut pada rak Kumbung ini.")
    from decimal import Decimal, InvalidOperation
    try:
        weight = Decimal(str(quantity_kg))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Berat panen harus berupa angka kilogram.") from None
    if weight <= 0:
        raise ValueError("Berat panen harus lebih besar dari nol.")
    return HarvestRecord.objects.create(
        tenant=tenant, kumbung_rack=rack, variety=variety, quantity_kg=weight,
        harvest_date=harvest_date or timezone.localdate(), harvested_at=timezone.now(),
        recorded_by=user, notes=(notes or "").strip(),
    )


@transaction.atomic
def record_baglog_afkir(*, tenant, rack_lot_id, quantity, afkir_date=None, user=None, reason=""):
    _tenant_lock(tenant)
    lot = (
        KumbungRackLot.objects.select_for_update(of=("self",))
        .filter(pk=rack_lot_id, tenant=tenant, rack__tenant=tenant)
        .first()
    )
    if lot is None:
        raise ValueError("Saldo baglog pada rak Kumbung tidak ditemukan.")
    qty = int(quantity)
    if qty <= 0 or qty > lot.remaining_count:
        raise ValueError(
            "Jumlah afkir harus lebih dari nol dan tidak melebihi saldo aktif "
            f"({lot.remaining_count})."
        )
    record = AfkirRecord.objects.create(
        tenant=tenant, rack_lot=lot, quantity=qty, afkir_date=afkir_date or timezone.localdate(),
        recorded_by=user, reason=(reason or "").strip()[:240],
    )
    lot.remaining_count -= qty
    lot.save(update_fields=["remaining_count"])
    return record
