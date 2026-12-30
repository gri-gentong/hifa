"""Service borongan, entri komponen gaji, penyesuaian, dan ubah jadwal pekerja."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Q, Sum, Count, Exists, OuterRef
from django.utils import timezone

from tenancy.models import Tenant
from .models import (
    HrSetting,
    PayPeriod,
    PieceWorkRecord,
    PayrollComponentEntry,
    PayrollAdjustment,
    PayrollRun,
    Worker,
    AttendanceEvent,
    AttendanceCorrection,
)
from .errors import HRActionError
from .periods import local_day_bounds
from .preferences import get_hr_setting


ZERO = Decimal("0")


def _quantize_money(value: Decimal) -> Decimal:
    if value is None:
        return ZERO
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _quantize_quantity(value: Decimal) -> Decimal:
    if value is None:
        return ZERO
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


# ---------- PieceWorkRecord ----------

def create_piecework_record(
    tenant: Tenant,
    *,
    worker: Worker,
    work_date: date,
    description: str,
    quantity: Decimal,
    unit_label: str,
    unit_rate: Decimal,
    user,
) -> PieceWorkRecord:
    """Buat entri borongan; tolak jika worker bukan piece_rate; locked period error."""
    if worker.pay_type != Worker.PayType.PIECE_RATE:
        raise HRActionError("Hanya pekerja tipe borongan yang dapat memiliki catatan borongan.", status_code=400)

    if not work_date:
        raise HRActionError("Tanggal kerja wajib diisi.", status_code=400)

    # cek periode terkunci
    period = PayPeriod.objects.filter(
        tenant=tenant,
        schedule=worker.pay_schedule,
    ).first()
    if period and period.status == PayPeriod.Status.LOCKED:
        from .attendance import is_date_in_locked_period
        if is_date_in_locked_period(tenant, worker, work_date):
            raise HRActionError(
                "Periode sudah dikunci. Catat penyesuaian di periode berikutnya.",
                status_code=400,
            )

    quantity = _quantize_quantity(quantity)
    unit_rate = _quantize_money(unit_rate)
    if quantity <= 0:
        raise HRActionError("Kuantitas borongan harus > 0.", status_code=400)
    if unit_rate <= 0:
        raise HRActionError("Tarif per satuan harus > 0.", status_code=400)
    if not description.strip():
        raise HRActionError("Deskripsi borongan wajib diisi.", status_code=400)

    amount = _quantize_money(quantity * unit_rate)

    with transaction.atomic():
        record = PieceWorkRecord.objects.create(
            tenant=tenant,
            worker=worker,
            work_date=work_date,
            description=description,
            quantity=quantity,
            unit_label=unit_label,
            unit_rate=unit_rate,
            amount=amount,
            created_by=user,
        )
    return record


def update_piecework_record(
    record: PieceWorkRecord,
    *,
    work_date: date | None = None,
    description: str | None = None,
    quantity: Decimal | None = None,
    unit_label: str | None = None,
    unit_rate: Decimal | None = None,
    user,
) -> PieceWorkRecord:
    """Update borongan; tolak jika tanggal lama ATAU tanggal baru berada di locked."""
    if work_date is not None:
        period = PayPeriod.objects.filter(
            tenant=record.tenant,
            schedule=record.worker.pay_schedule,
        ).first()
        if period and period.status == PayPeriod.Status.LOCKED:
            from .attendance import is_date_in_locked_period
            if is_date_in_locked_period(period.tenant_id, record.worker, work_date):
                raise HRActionError(
                    "Periode sudah dikunci. Catat penyesuaian di periode berikutnya.",
                    status_code=400,
                )
        record.work_date = work_date

    if description is not None:
        record.description = description
    if unit_label is not None:
        record.unit_label = unit_label

    if quantity is not None:
        quantity = _quantize_quantity(quantity)
        if quantity <= 0:
            raise HRActionError("Kuantitas borongan harus > 0.", status_code=400)
        record.quantity = quantity

    if unit_rate is not None:
        unit_rate = _quantize_money(unit_rate)
        if unit_rate <= 0:
            raise HRActionError("Tarif per satuan harus > 0.", status_code=400)
        record.unit_rate = unit_rate

    record.amount = _quantize_money(record.quantity * record.unit_rate)
    record.updated_at = timezone.now()
    record.save(update_fields=["description", "unit_label", "quantity", "unit_rate", "amount", "updated_at"])
    return record


def delete_piecework_record(record: PieceWorkRecord, *, user) -> None:
    """Hapus borongan; tolak jika tanggalnya di locked."""
    from .attendance import is_date_in_locked_period
    period = PayPeriod.objects.filter(
        tenant=record.tenant,
        schedule=record.worker.pay_schedule,
    ).first()
    if period and period.status == PayPeriod.Status.LOCKED:
        if is_date_in_locked_period(period.tenant_id, record.worker, record.work_date):
            raise HRActionError(
                "Periode sudah dikunci. Catat penyesuaian di periode berikutnya.",
                status_code=400,
            )
    record.delete()


def piecework_queryset(
    tenant: Tenant,
    *,
    schedule_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
):
    """Filter PieceWorkRecord per tenant & rentang/tempat jadwal."""
    qs = PieceWorkRecord.objects.filter(tenant=tenant).select_related("worker")
    if schedule_id is not None:
        qs = qs.filter(worker__pay_schedule_id=schedule_id)
    if start_date is not None and end_date is not None:
        qs = qs.filter(work_date__gte=start_date, work_date__lte=end_date)
    elif start_date is not None:
        qs = qs.filter(work_date__gte=start_date)
    elif end_date is not None:
        qs = qs.filter(work_date__lte=end_date)
    return qs


# ---------- PayrollComponentEntry ----------

COMPONENT_CHOICES = [
    ("overtime", "Lembur"),
    ("bonus", "Bonus"),
    ("pph21", "Potongan PPh 21"),
    ("bpjs", "Potongan BPJS"),
]


def create_component_entry(
    tenant: Tenant,
    *,
    worker: Worker,
    period: PayPeriod,
    component: str,
    entry_date: date | None,
    quantity: Decimal,
    rate: Decimal,
    description: str,
    user,
) -> PayrollComponentEntry:
    """Buat entri komponen gaji; tolak komponen nonaktif, locked period, entry_date mandatory untuk overtime & rentang."""
    # cek flag aktif
    setting = get_hr_setting(tenant)
    enabled = {
        "overtime": setting.enable_overtime,
        "bonus": setting.enable_bonus,
        "meal_allowance": setting.enable_meal_allowance,
        "position_allowance": setting.enable_position_allowance,
        "attendance_allowance": setting.enable_attendance_allowance,
        "pph21": setting.enable_pph21,
        "bpjs": setting.enable_bpjs,
    }
    if not enabled.get(component, False):
        raise HRActionError(
            "Komponen gaji ini belum diaktifkan untuk tenant.",
            status_code=400,
        )

    # cek locked period
    if period.status == PayPeriod.Status.LOCKED:
        raise HRActionError(
            "Periode sudah dikunci. Buat penyesuaian di periode berikutnya.",
            status_code=400,
        )

    # validasi component
    if component not in dict(COMPONENT_CHOICES).keys():
        raise HRActionError("Komponen tidak valid.", status_code=400)

    # entry_date wajib untuk overtime dan harus dalam rentang periode
    if component == "overtime":
        if not entry_date:
            raise HRActionError("Entry date wajib diisi untuk komponen lembur.", status_code=400)
        if entry_date < period.start_date or entry_date > period.end_date:
            raise HRActionError(
                "Entry date harus berada dalam rentang periode gaji.",
                status_code=400,
            )

    quantity = _quantize_quantity(quantity)
    rate = _quantize_money(rate)
    if quantity <= 0:
        raise HRActionError("Kuantitas harus > 0.", status_code=400)
    if rate <= 0:
        raise HRActionError("Tarif harus > 0.", status_code=400)
    if not description.strip():
        raise HRActionError("Deskripsi wajib diisi.", status_code=400)

    amount = _quantize_money(quantity * rate)

    with transaction.atomic():
        entry = PayrollComponentEntry.objects.create(
            tenant=tenant,
            worker=worker,
            period=period,
            component=component,
            entry_date=entry_date,
            quantity=quantity,
            rate=rate,
            amount=amount,
            description=description,
            created_by=user,
        )
    return entry


def update_component_entry(
    entry: PayrollComponentEntry,
    *,
    entry_date: date | None = None,
    quantity: Decimal | None = None,
    rate: Decimal | None = None,
    description: str | None = None,
    user,
) -> PayrollComponentEntry:
    """Update entri komponen; tolak jika period locked atau flag nonaktif."""
    # cek flag aktif setting
    setting = get_hr_setting(entry.tenant)
    enabled = {
        "overtime": setting.enable_overtime,
        "bonus": setting.enable_bonus,
        "meal_allowance": setting.enable_meal_allowance,
        "position_allowance": setting.enable_position_allowance,
        "attendance_allowance": setting.enable_attendance_allowance,
        "pph21": setting.enable_pph21,
        "bpjs": setting.enable_bpjs,
    }
    if not enabled.get(entry.component, False):
        raise HRActionError(
            "Komponen gaji ini belum diaktifkan untuk tenant.",
            status_code=400,
        )

    # cek locked
    if entry.period.status == PayPeriod.Status.LOCKED:
        raise HRActionError(
            "Periode sudah dikunci. Buat penyesuaian di periode berikutnya.",
            status_code=400,
        )

    if entry_date is not None:
        entry.entry_date = entry_date
    if quantity is not None:
        quantity = _quantize_quantity(quantity)
        if quantity <= 0:
            raise HRActionError("Kuantitas harus > 0.", status_code=400)
        entry.quantity = quantity
    if rate is not None:
        rate = _quantize_money(rate)
        if rate <= 0:
            raise HRActionError("Tarif harus > 0.", status_code=400)
        entry.rate = rate
    if description is not None:
        entry.description = description

    entry.amount = _quantize_money(entry.quantity * entry.rate)
    entry.save(
        update_fields=[
            "entry_date", "quantity", "rate", "amount", "description",
        ]
    )
    return entry


def component_entries_queryset(
    tenant: Tenant,
    *,
    schedule_id: int | None = None,
    period_id: int | None = None,
):
    """Filter PayrollComponentEntry per tenant, schedule, period."""
    qs = PayrollComponentEntry.objects.filter(tenant=tenant).select_related("worker", "period")
    if schedule_id is not None:
        qs = qs.filter(worker__pay_schedule_id=schedule_id)
    if period_id is not None:
        qs = qs.filter(period_id=period_id)
    return qs


# ---------- Adjustment ----------

def create_adjustment(
    tenant: Tenant,
    *,
    worker: Worker,
    period: PayPeriod,
    amount: Decimal,
    description: str,
    user,
) -> PayrollAdjustment:
    """Buat penyesuaian; tolak jika PayrollRun untuk period ini final."""
        # tolak jika period sudah final
    if PayrollRun.objects.filter(period=period, status=PayrollRun.Status.FINAL).exists():
        raise HRActionError(
            "Payroll periode ini sudah dikunci. Buat penyesuaian di periode berikutnya.",
            status_code=400,
        )

    amount = _quantize_money(amount)
    if amount == 0:
        raise HRActionError("Jumlah penyesuaian tidak boleh 0.", status_code=400)
    if not description.strip():
        raise HRActionError("Deskripsi wajib diisi.", status_code=400)

    with transaction.atomic():
        adj = PayrollAdjustment.objects.create(
            tenant=tenant,
            worker=worker,
            period=period,
            amount=amount,
            description=description,
            created_by=user,
        )
        adj.full_clean()
    return adj


def adjustments_queryset(
    tenant: Tenant,
    *,
    period_id: int | None = None,
):
    """Filter PayrollAdjustment."""
    qs = PayrollAdjustment.objects.filter(tenant=tenant)
    if period_id is not None:
        qs = qs.filter(period_id=period_id)
    return qs


# ---------- Schedule change validation ----------

def validate_worker_schedule_change(worker: Worker, new_schedule: int) -> None:
    """Tolak ubah jadwal pekerja bila sudah ada PayrollItem draft untuk jadwal lama."""
    from .models import PayrollItem, PayrollRun

    # cek apakah worker punya item draft di jadwal lama
    draft_items = PayrollItem.objects.filter(
        tenant=worker.tenant,
        worker=worker,
        payroll_run__status=PayrollRun.Status.DRAFT,
    )
    if draft_items.exists():
        raise HRActionError(
            "Jadwal gaji pekerja tidak dapat diubah selama ada payroll draft yang memuat pekerja ini.",
            status_code=400,
        )


def save_worker(worker: Worker, *, data: dict | None = None, user=None) -> Worker:
    """Helper opsional validasi ubah jadwal sebelum save."""
    if data:
        # cek jadwal baru
        new_schedule_id = data.get("pay_schedule")
        if new_schedule_id and new_schedule_id != worker.pay_schedule_id:
            validate_worker_schedule_change(worker, new_schedule_id)
    worker.save()
    return worker
