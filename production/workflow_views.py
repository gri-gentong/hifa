"""Tenant-facing views for incubation and Kumbung rack operations."""

from decimal import Decimal
from io import BytesIO

import qrcode
from django.contrib import messages
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST
from qrcode.image.svg import SvgPathImage

from tenancy.access import is_tenant_manager

from .models import (
    AfkirRecord,
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    InoculationAllocation,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
    RackTransferReadyNotification,
)
from .views import _base_context, production_manager_required, production_required
from .workflow_services import (
    complete_incubation_lot,
    incubation_rack_readiness,
    place_inoculation_on_incubation_rack,
    record_baglog_afkir,
    record_harvest_for_kumbung_rack,
    record_incubation_reject,
    transfer_incubation_to_kumbung,
)


def _optional_date(value, label):
    if not value:
        return None
    parsed = parse_date(value)
    if parsed is None:
        raise ValueError(f"{label} tidak valid.")
    return parsed


@production_required
def incubation_rack_list(request):
    racks = (
        IncubationRack.objects.filter(tenant=request.tenant, is_active=True)
        .prefetch_related("lots")
    )
    return render(
        request,
        "production/incubation_racks.html",
        {
            **_base_context(request),
            "page_title": "Rak Inkubasi",
            "racks": racks,
            "can_manage": is_tenant_manager(request.user, request.tenant),
        },
    )


@production_required
def incubation_rack_detail(request, qr_code):
    rack = get_object_or_404(IncubationRack, tenant=request.tenant, qr_code=qr_code)
    RackTransferReadyNotification.objects.filter(
        tenant=request.tenant, rack=rack, read_at__isnull=True
    ).update(read_at=timezone.now())
    readiness = incubation_rack_readiness(rack)
    lots = (
        rack.lots.select_related(
            "inoculation_allocation__run", "inoculation_allocation__variety"
        )
        .prefetch_related("reject_entries")
        .order_by("incubation_start", "id")
    )
    return render(request, "production/incubation_rack_detail.html", {
        **_base_context(request),
        "page_title": f"Rak Inkubasi {rack.name}",
        "rack": rack, "lots": lots, "readiness": readiness,
        "readiness_label": "Siap transfer" if readiness["ready"] else "Belum siap",
        "available_total": sum(lot.available_count for lot in lots),
        "can_manage": is_tenant_manager(request.user, request.tenant),
        "allocations": [
            {"allocation": allocation, "remaining": max(
                allocation.good_count - (allocation.placed_quantity or 0), 0
            )}
            for allocation in InoculationAllocation.objects.filter(run__tenant=request.tenant)
            .select_related("run", "variety").annotate(placed_quantity=Sum("incubation_placements__quantity"))
            .order_by("-run__process_date", "-id")
        ],
        "destination_racks": KumbungRack.objects.filter(tenant=request.tenant, is_active=True)
        .select_related("kumbung").order_by("kumbung__name", "name"),
    })


@production_required
def kumbung_list(request):
    kumbungs = (
        Kumbung.objects.filter(tenant=request.tenant, is_active=True)
        .prefetch_related("racks")
    )
    return render(
        request,
        "production/kumbung_list.html",
        {
            **_base_context(request),
            "page_title": "Kumbung dan Rak",
            "kumbungs": kumbungs,
            "can_manage": is_tenant_manager(request.user, request.tenant),
        },
    )


@production_required
def kumbung_rack_detail(request, qr_code):
    rack = get_object_or_404(
        KumbungRack.objects.select_related("kumbung"),
        tenant=request.tenant,
        qr_code=qr_code,
    )
    lots = rack.stock_lots.select_related(
        "incubation_lot__inoculation_allocation__run",
        "incubation_lot__inoculation_allocation__variety",
    ).prefetch_related("afkir_records")
    occupied = sum(item.remaining_count for item in lots)
    harvests = (
        HarvestRecord.objects.filter(tenant=request.tenant, kumbung_rack=rack)
        .select_related("variety")
        .order_by("-harvest_date", "-id")
    )
    afkir = AfkirRecord.objects.filter(
        tenant=request.tenant, rack_lot__rack=rack
    ).select_related("rack_lot")
    harvested_by_variety = harvests.values(
        "variety__id", "variety__name"
    ).annotate(total_kg=Sum("quantity_kg"))
    baglogs_by_variety = {
        row["incubation_lot__inoculation_allocation__variety_id"]: row["baglog_count"]
        for row in KumbungRackLot.objects.filter(rack=rack, tenant=request.tenant)
        .values("incubation_lot__inoculation_allocation__variety_id")
        .annotate(baglog_count=Sum("quantity"))
    }
    variety_totals = []
    for row in harvested_by_variety:
        baglog_count = baglogs_by_variety.get(row["variety__id"], 0)
        variety_totals.append({
            "variety_name": row["variety__name"],
            "total_kg": row["total_kg"],
            "baglog_count": baglog_count,
            "kg_per_baglog": (
                row["total_kg"] / Decimal(baglog_count) if baglog_count else Decimal("0")
            ),
        })
    return render(request, "production/kumbung_rack_detail.html", {
        **_base_context(request),
        "page_title": f"{rack.kumbung.name} · {rack.name}",
        "rack": rack, "lots": lots, "occupied": occupied,
        "remaining_capacity": max(rack.capacity - occupied, 0),
        "harvests": harvests, "afkir_records": afkir,
        "varieties": list(
            {
                item.incubation_lot.inoculation_allocation.variety_id:
                    item.incubation_lot.inoculation_allocation.variety
                for item in lots if item.remaining_count
            }.values()
        ),
        "variety_totals": variety_totals,
        "can_manage": is_tenant_manager(request.user, request.tenant),
    })


@production_manager_required
@require_POST
def incubation_rack_create(request):
    name = (request.POST.get("name") or "").strip()
    capacity_raw = (request.POST.get("capacity") or "").strip()
    if not name:
        messages.error(request, "Nama rak inkubasi wajib diisi.")
    else:
        try:
            capacity = int(capacity_raw) if capacity_raw else None
            if capacity is not None and capacity <= 0:
                raise ValueError
        except (TypeError, ValueError):
            messages.error(request, "Kapasitas harus berupa bilangan positif.")
            return redirect("production-incubation-racks")
        rack = IncubationRack.objects.create(tenant=request.tenant, name=name, capacity=capacity)
        messages.success(request, f"Rak inkubasi {rack.name} berhasil dibuat.")
    return redirect("production-incubation-racks")


@production_manager_required
@require_POST
def kumbung_create(request):
    name = (request.POST.get("name") or "").strip()
    if not name:
        messages.error(request, "Nama Kumbung wajib diisi.")
    else:
        Kumbung.objects.create(tenant=request.tenant, name=name)
        messages.success(request, f"Kumbung {name} berhasil dibuat.")
    return redirect("production-kumbung-list")


@production_manager_required
@require_POST
def kumbung_rack_create(request, kumbung_id):
    kumbung = get_object_or_404(Kumbung, pk=kumbung_id, tenant=request.tenant)
    name = (request.POST.get("name") or "").strip()
    try:
        capacity = int(request.POST.get("capacity") or 0)
    except (TypeError, ValueError):
        capacity = 0
    if not name or capacity <= 0:
        messages.error(request, "Nama rak dan kapasitas positif wajib diisi.")
    else:
        KumbungRack.objects.create(tenant=request.tenant, kumbung=kumbung, name=name, capacity=capacity)
        messages.success(request, f"Rak {name} berhasil ditambahkan ke {kumbung.name}.")
    return redirect("production-kumbung-list")


@production_manager_required
@require_POST
def incubation_place(request):
    try:
        lot = place_inoculation_on_incubation_rack(
            tenant=request.tenant, rack_id=request.POST.get("rack_id"),
            allocation_id=request.POST.get("allocation_id"),
            quantity=request.POST.get("quantity"),
            start_date=_optional_date(request.POST.get("start_date"), "Tanggal mulai inkubasi"),
        )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error))
        return redirect("production-incubation-racks")
    messages.success(request, f"{lot.quantity} baglog berhasil ditempatkan pada rak {lot.rack.name}.")
    return redirect("production-incubation-rack-detail", qr_code=lot.rack.qr_code)


@production_manager_required
@require_POST
def incubation_reject(request, lot_id):
    try:
        entry = record_incubation_reject(
            tenant=request.tenant, rack_lot_id=lot_id, quantity=request.POST.get("quantity"),
            user=request.user, reason=request.POST.get("reason", ""),
        )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{entry.quantity} baglog dicatat sebagai reject permanen.")
    lot = get_object_or_404(IncubationRackLot, pk=lot_id, tenant=request.tenant)
    return redirect("production-incubation-rack-detail", qr_code=lot.rack.qr_code)


@production_manager_required
@require_POST
def incubation_complete(request, lot_id):
    try:
        lot, readiness = complete_incubation_lot(
            tenant=request.tenant,
            rack_lot_id=lot_id,
            end_date=_optional_date(request.POST.get("end_date"), "Tanggal selesai inkubasi"),
        )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Tanggal selesai inkubasi berhasil dicatat.")
        if readiness["ready"]:
            messages.success(request, "Rak memenuhi syarat dan siap ditransfer ke Kumbung.")
    lot = get_object_or_404(IncubationRackLot, pk=lot_id, tenant=request.tenant)
    return redirect("production-incubation-rack-detail", qr_code=lot.rack.qr_code)


@production_manager_required
@require_POST
def incubation_transfer(request, lot_id):
    try:
        placement = transfer_incubation_to_kumbung(
            tenant=request.tenant, rack_lot_id=lot_id,
            destination_rack_id=request.POST.get("destination_rack_id"),
            quantity=request.POST.get("quantity"),
        )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error))
        lot = get_object_or_404(IncubationRackLot, pk=lot_id, tenant=request.tenant)
        return redirect("production-incubation-rack-detail", qr_code=lot.rack.qr_code)
    messages.success(request, f"{placement.quantity} baglog berhasil ditransfer ke {placement.rack}.")
    return redirect("production-kumbung-rack-detail", qr_code=placement.rack.qr_code)


@production_manager_required
@require_POST
def kumbung_harvest(request, qr_code):
    rack = get_object_or_404(KumbungRack, tenant=request.tenant, qr_code=qr_code)
    try:
        record = record_harvest_for_kumbung_rack(
            tenant=request.tenant, rack_id=rack.pk, variety_id=request.POST.get("variety_id"),
            quantity_kg=request.POST.get("quantity_kg"),
            harvest_date=_optional_date(request.POST.get("harvest_date"), "Tanggal panen"),
            user=request.user, notes=request.POST.get("notes", ""),
        )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Panen {record.quantity_kg} kg berhasil dicatat.")
    return redirect("production-kumbung-rack-detail", qr_code=rack.qr_code)


@production_manager_required
@require_POST
def kumbung_afkir(request, rack_lot_id):
    lot = get_object_or_404(
        KumbungRackLot, pk=rack_lot_id, tenant=request.tenant, rack__tenant=request.tenant
    )
    try:
        record = record_baglog_afkir(
            tenant=request.tenant, rack_lot_id=lot.pk, quantity=request.POST.get("quantity"),
            afkir_date=_optional_date(request.POST.get("afkir_date"), "Tanggal afkir"), user=request.user,
            reason=request.POST.get("reason", ""),
        )
    except (ValueError, TypeError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{record.quantity} baglog berhasil dicatat sebagai afkir permanen.")
    return redirect("production-kumbung-rack-detail", qr_code=lot.rack.qr_code)


def _qr_response(request, route_name, qr_code):
    url = request.build_absolute_uri(reverse(route_name, kwargs={"qr_code": qr_code}))
    image = qrcode.make(url, image_factory=SvgPathImage, box_size=6, border=2)
    output = BytesIO()
    image.save(output)
    return HttpResponse(output.getvalue(), content_type="image/svg+xml")


@production_required
def incubation_rack_qr(request, qr_code):
    get_object_or_404(IncubationRack, tenant=request.tenant, qr_code=qr_code)
    return _qr_response(request, "production-incubation-rack-detail", qr_code)


@production_required
def kumbung_rack_qr(request, qr_code):
    get_object_or_404(KumbungRack, tenant=request.tenant, qr_code=qr_code)
    return _qr_response(request, "production-kumbung-rack-detail", qr_code)
