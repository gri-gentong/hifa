"""Agregasi rekap operasional bulanan dari data produksi dan panen."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Count, F, Sum

from core.periods import month_label, shift_month
from production.models import (
    BaglogLogging,
    HarvestRecord,
    IncubationRackLot,
    InoculationRun,
    KumbungRackLot,
    MixingBatch,
    SterilizationRun,
)

ZERO = Decimal("0")


@dataclass(frozen=True)
class StageSummary:
    """Ringkasan dokumen satu tahap produksi pada periode bulanan."""

    key: str
    label: str
    document_label: str
    document_count: int
    input_count: int
    reject_count: int
    good_count: int
    total_cost: Decimal


@dataclass(frozen=True)
class RackStockRow:
    """Saldo baglog saat laporan dibuat untuk satu rak."""

    location: str
    rack_name: str
    capacity: int | None
    active_lots: int
    stock_count: int
    remaining_capacity: int | None


@dataclass(frozen=True)
class HarvestVarietyRow:
    """Total panen bulanan untuk satu varietas."""

    variety_name: str
    record_count: int
    quantity_kg: Decimal


@dataclass(frozen=True)
class HarvestDetailRow:
    """Satu catatan panen pada periode bulanan."""

    harvest_date: date
    variety_name: str
    grade: str
    rack_name: str
    quantity_kg: Decimal
    notes: str


@dataclass(frozen=True)
class OperationalReport:
    """Seluruh angka rekap operasional untuk satu bulan dan tenant."""

    month_start: date
    month_label: str
    stage_rows: list[StageSummary]
    stock_rows: list[RackStockRow]
    harvest_by_variety: list[HarvestVarietyRow]
    harvest_details: list[HarvestDetailRow]
    harvest_record_count: int
    harvest_kg: Decimal

    def _stage(self, key):
        return next(row for row in self.stage_rows if row.key == key)

    @property
    def mixing_batch_count(self):
        return self._stage("mixing").document_count

    @property
    def logging_baglog_count(self):
        return self._stage("logging").input_count

    @property
    def sterilization_good_count(self):
        return self._stage("sterilization").good_count

    @property
    def inoculation_good_count(self):
        return self._stage("inoculation").good_count

    def _stock_total(self, location):
        return sum(
            row.stock_count for row in self.stock_rows if row.location == location
        )

    @property
    def incubation_stock_count(self):
        return self._stock_total("Inkubasi")

    @property
    def kumbung_stock_count(self):
        return self._stock_total("Kumbung")

    @property
    def total_stock_count(self):
        return sum(row.stock_count for row in self.stock_rows)

    @property
    def stock_active_lot_count(self):
        return sum(row.active_lots for row in self.stock_rows)


def _number(value):
    return value or 0


def _decimal(value):
    return value if value is not None else ZERO


def _stage_summary(
    model,
    *,
    tenant,
    month_start,
    next_month,
    key,
    label,
    document_label,
    input_field,
    reject_field=None,
    good_field=None,
):
    queryset = model.objects.filter(
        tenant=tenant,
        process_date__gte=month_start,
        process_date__lt=next_month,
    )
    aggregates = {"document_count": Count("id")}
    sums = {"input_count": Sum(input_field)}
    if reject_field:
        sums["reject_count"] = Sum(reject_field)
    if good_field:
        sums["good_count"] = Sum(good_field)
    sums["total_cost"] = Sum("total_cost")
    values = queryset.aggregate(**aggregates, **sums)
    return StageSummary(
        key=key,
        label=label,
        document_label=document_label,
        document_count=_number(values["document_count"]),
        input_count=_number(values["input_count"]),
        reject_count=_number(values.get("reject_count")),
        good_count=_number(values.get("good_count")),
        total_cost=_decimal(values["total_cost"]),
    )


def _stage_rows(tenant, month_start):
    next_month = shift_month(month_start, 1)
    return [
        _stage_summary(
            MixingBatch,
            tenant=tenant,
            month_start=month_start,
            next_month=next_month,
            key="mixing",
            label="Mixing",
            document_label="Batch Mixing",
            input_field="estimated_baglog_count",
        ),
        _stage_summary(
            BaglogLogging,
            tenant=tenant,
            month_start=month_start,
            next_month=next_month,
            key="logging",
            label="Logging",
            document_label="Lot Logging",
            input_field="baglog_count",
        ),
        _stage_summary(
            SterilizationRun,
            tenant=tenant,
            month_start=month_start,
            next_month=next_month,
            key="sterilization",
            label="Sterilisasi",
            document_label="Run Sterilisasi",
            input_field="loaded_count",
            reject_field="reject_count",
            good_field="good_count",
        ),
        _stage_summary(
            InoculationRun,
            tenant=tenant,
            month_start=month_start,
            next_month=next_month,
            key="inoculation",
            label="Inokulasi",
            document_label="Run Inokulasi",
            input_field="baglog_count",
            reject_field="reject_count",
            good_field="good_count",
        ),
    ]


def _stock_rows(tenant):
    rows = []
    incubation_rows = (
        IncubationRackLot.objects.filter(
            tenant=tenant,
            quantity__gt=F("reject_count") + F("transferred_count"),
        )
        .values("rack_id", "rack__name", "rack__capacity")
        .annotate(
            active_lots=Count("id"),
            stock_count=Sum(
                F("quantity") - F("reject_count") - F("transferred_count")
            ),
        )
        .order_by("rack__name", "rack_id")
    )
    for row in incubation_rows:
        capacity = row["rack__capacity"]
        stock_count = int(row["stock_count"] or 0)
        rows.append(
            RackStockRow(
                location="Inkubasi",
                rack_name=row["rack__name"],
                capacity=capacity,
                active_lots=row["active_lots"],
                stock_count=stock_count,
                remaining_capacity=(
                    max(capacity - stock_count, 0) if capacity is not None else None
                ),
            )
        )

    kumbung_rows = (
        KumbungRackLot.objects.filter(tenant=tenant, remaining_count__gt=0)
        .values(
            "rack_id",
            "rack__name",
            "rack__capacity",
            "rack__kumbung__name",
        )
        .annotate(
            active_lots=Count("id"),
            stock_count=Sum("remaining_count"),
        )
        .order_by("rack__kumbung__name", "rack__name", "rack_id")
    )
    for row in kumbung_rows:
        capacity = row["rack__capacity"]
        stock_count = int(row["stock_count"] or 0)
        rows.append(
            RackStockRow(
                location="Kumbung",
                rack_name=f"{row['rack__kumbung__name']} · {row['rack__name']}",
                capacity=capacity,
                active_lots=row["active_lots"],
                stock_count=stock_count,
                remaining_capacity=(
                    max(capacity - stock_count, 0) if capacity is not None else None
                ),
            )
        )
    return rows


def _harvest_rows(tenant, month_start):
    next_month = shift_month(month_start, 1)
    harvests = HarvestRecord.objects.filter(
        tenant=tenant,
        harvest_date__gte=month_start,
        harvest_date__lt=next_month,
    )
    variety_rows = [
        HarvestVarietyRow(
            variety_name=row["variety__name"],
            record_count=row["record_count"],
            quantity_kg=_decimal(row["quantity_kg"]),
        )
        for row in harvests.values("variety__name")
        .annotate(
            record_count=Count("id"),
            quantity_kg=Sum("quantity_kg"),
        )
        .order_by("-quantity_kg", "variety__name")
    ]
    detail_rows = []
    for harvest in (
        harvests.select_related("variety", "kumbung_rack__kumbung")
        .order_by("-harvest_date", "-id")
    ):
        rack = harvest.kumbung_rack
        detail_rows.append(
            HarvestDetailRow(
                harvest_date=harvest.harvest_date,
                variety_name=harvest.variety.name,
                grade=harvest.grade,
                rack_name=(
                    f"{rack.kumbung.name} · {rack.name}" if rack is not None else "—"
                ),
                quantity_kg=harvest.quantity_kg,
                notes=harvest.notes,
            )
        )
    return variety_rows, detail_rows


def build_operational_report(tenant, month_start):
    """Bangun rekap operasional bulanan untuk satu tenant."""
    stage_rows = _stage_rows(tenant, month_start)
    stock_rows = _stock_rows(tenant)
    harvest_by_variety, harvest_details = _harvest_rows(tenant, month_start)
    return OperationalReport(
        month_start=month_start,
        month_label=month_label(month_start),
        stage_rows=stage_rows,
        stock_rows=stock_rows,
        harvest_by_variety=harvest_by_variety,
        harvest_details=harvest_details,
        harvest_record_count=sum(row.record_count for row in harvest_by_variety),
        harvest_kg=sum(
            (row.quantity_kg for row in harvest_by_variety), ZERO
        ),
    )
