"""Kartu hasil panen kumulatif per Kumbung untuk dashboard."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Sum

from production.models import HarvestRecord, Kumbung, KumbungRackLot

ZERO = Decimal("0")
KG_QUANTUM = Decimal("0.0001")


@dataclass(frozen=True)
class KumbungVarietyRow:
    """Ringkasan stok aktif, baglog masuk, dan panen satu varietas di Kumbung."""

    variety_name: str
    active_baglog_count: int
    total_baglog_count: int
    harvest_kg: Decimal
    kg_per_baglog: Decimal


@dataclass(frozen=True)
class KumbungYieldCard:
    """Kartu hasil satu Kumbung aktif berisi rincian per varietas."""

    kumbung_id: int
    kumbung_name: str
    varieties: list[KumbungVarietyRow]
    active_baglog_count: int
    total_baglog_count: int
    harvest_kg: Decimal
    kg_per_baglog: Decimal


def _yield_average(harvest_kg, total_baglog_count):
    if not total_baglog_count:
        return ZERO
    # Pembagian bisa tidak berakhir (mis. 22/140); bulatkan 4 desimal
    # mengikuti presisi kuantitas kg agar tampilan selalu terbaca.
    return (harvest_kg / total_baglog_count).quantize(
        KG_QUANTUM, rounding=ROUND_HALF_UP
    )


def build_kumbung_cards(tenant):
    """Bangun kartu hasil untuk seluruh Kumbung aktif milik tenant."""
    if tenant is None:
        return []
    kumbungs = list(
        Kumbung.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")
    )
    if not kumbungs:
        return []
    kumbung_ids = [kumbung.pk for kumbung in kumbungs]

    stock_by_kumbung = {}
    stock_rows = (
        KumbungRackLot.objects.filter(
            tenant=tenant,
            rack__kumbung_id__in=kumbung_ids,
            rack__kumbung__tenant=tenant,
        )
        .values(
            "rack__kumbung_id",
            "incubation_lot__inoculation_allocation__variety__name",
        )
        .annotate(
            active_baglog_count=Sum("remaining_count"),
            total_baglog_count=Sum("quantity"),
        )
    )
    for row in stock_rows:
        bucket = stock_by_kumbung.setdefault(row["rack__kumbung_id"], {})
        variety_name = (
            row["incubation_lot__inoculation_allocation__variety__name"]
        )
        data = bucket.setdefault(
            variety_name,
            {"active": 0, "total": 0, "harvest": ZERO},
        )
        data["active"] += int(row["active_baglog_count"] or 0)
        data["total"] += int(row["total_baglog_count"] or 0)

    harvest_by_kumbung = {}
    harvest_rows = (
        HarvestRecord.objects.filter(
            tenant=tenant,
            kumbung_rack__isnull=False,
            kumbung_rack__kumbung_id__in=kumbung_ids,
            kumbung_rack__kumbung__tenant=tenant,
        )
        .values("kumbung_rack__kumbung_id", "variety__name")
        .annotate(harvest_kg=Sum("quantity_kg"))
    )
    for row in harvest_rows:
        bucket = harvest_by_kumbung.setdefault(row["kumbung_rack__kumbung_id"], {})
        variety_name = row["variety__name"]
        data = bucket.setdefault(
            variety_name,
            {"active": 0, "total": 0, "harvest": ZERO},
        )
        data["harvest"] += row["harvest_kg"] or ZERO

    cards = []
    for kumbung in kumbungs:
        merged = {}
        for source in (
            stock_by_kumbung.get(kumbung.pk, {}),
            harvest_by_kumbung.get(kumbung.pk, {}),
        ):
            for variety_name, data in source.items():
                bucket = merged.setdefault(
                    variety_name,
                    {"active": 0, "total": 0, "harvest": ZERO},
                )
                bucket["active"] += data["active"]
                bucket["total"] += data["total"]
                bucket["harvest"] += data["harvest"]
        varieties = [
            KumbungVarietyRow(
                variety_name=variety_name,
                active_baglog_count=data["active"],
                total_baglog_count=data["total"],
                harvest_kg=data["harvest"],
                kg_per_baglog=_yield_average(data["harvest"], data["total"]),
            )
            for variety_name, data in sorted(merged.items())
        ]
        active_total = sum(row.active_baglog_count for row in varieties)
        baglog_total = sum(row.total_baglog_count for row in varieties)
        harvest_total = sum((row.harvest_kg for row in varieties), ZERO)
        cards.append(
            KumbungYieldCard(
                kumbung_id=kumbung.pk,
                kumbung_name=kumbung.name,
                varieties=varieties,
                active_baglog_count=active_total,
                total_baglog_count=baglog_total,
                harvest_kg=harvest_total,
                kg_per_baglog=_yield_average(harvest_total, baglog_total),
            )
        )
    return cards
