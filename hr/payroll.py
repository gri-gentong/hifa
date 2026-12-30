"""Engine perhitungan payroll: kunci periode, draft, finalisasi, snapshot item."""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from tenancy.models import Tenant

from .advances import (
    allocate_advance_deductions,
    apply_advance_repayments,
    deductible_advances,
)
from .attendance import daily_recap
from .errors import HRActionError
from .models import (
    AttendanceCorrection,
    AttendanceEvent,
    PayPeriod,
    PayrollAdjustment,
    PayrollComponentEntry,
    PayrollItem,
    PayrollRun,
    PieceWorkRecord,
    Worker,
)
from .periods import ensure_period, local_day_bounds
from .preferences import get_hr_setting, is_component_enabled
from .records import _quantize_money

ZERO = Decimal("0")

PERIOD_NOT_LOCKED_MESSAGE = (
    "Kunci rekap periode terlebih dahulu sebelum menjalankan payroll."
)
UNLOCK_HAS_RUN_MESSAGE = (
    "Hapus draf payroll terlebih dahulu sebelum membuka kunci periode."
)
PENDING_CORRECTION_LOCK_MESSAGE = (
    "Tidak dapat mengunci periode: masih ada koreksi pending "
    "untuk pekerja dalam rentang periode ini."
)
FINALIZE_ORDER_MESSAGE = (
    "Finalisasi payroll harus berurutan. "
    "Selesaikan payroll periode sebelumnya terlebih dahulu."
)
DELETE_FINAL_MESSAGE = "Payroll final tidak dapat dihapus."
RECALC_FINAL_MESSAGE = "Hanya payroll draft yang dapat dihitung ulang."
ALREADY_FINAL_MESSAGE = "Payroll ini sudah final."
PERIOD_HAS_RUN_MESSAGE = "Periode sudah memiliki payroll run."
WORKER_TENANT_MESSAGE = "Periode harus berasal dari tenant yang sama."
SCHEDULE_TENANT_MESSAGE = "Jadwal gaji harus berasal dari tenant yang sama."


def lock_period(
    tenant: Tenant, schedule, target_date, *, user
) -> PayPeriod:
    """Kunci periode gaji yang memuat ``target_date``.

    Idempotent: bila periode sudah terkunci, kembalikan periode tanpa perubahan.
    Menolak bila masih ada koreksi kehadiran ``pending`` milik pekerja jadwal
    tersebut dengan tanggal dalam rentang periode.
    """
    if schedule.tenant_id != tenant.pk:
        raise HRActionError(SCHEDULE_TENANT_MESSAGE)
    period = ensure_period(tenant, schedule, target_date)
    if period.status == PayPeriod.Status.LOCKED:
        return period
    with transaction.atomic():
        locked_period = PayPeriod.objects.select_for_update().get(pk=period.pk)
        if locked_period.status == PayPeriod.Status.LOCKED:
            return locked_period
        has_pending = AttendanceCorrection.objects.filter(
            tenant=tenant,
            worker__pay_schedule=schedule,
            status=AttendanceCorrection.Status.PENDING,
            date__gte=locked_period.start_date,
            date__lte=locked_period.end_date,
        ).exists()
        if has_pending:
            raise HRActionError(PENDING_CORRECTION_LOCK_MESSAGE)
        locked_period.status = PayPeriod.Status.LOCKED
        locked_period.locked_at = timezone.now()
        locked_period.locked_by = user
        locked_period.save(
            update_fields=["status", "locked_at", "locked_by", "updated_at"]
        )
    return locked_period


def unlock_period(period: PayPeriod, *, user) -> PayPeriod:
    """Buka kunci periode; tolak bila sudah ada payroll (draft/final).

    Reset penanda terlambat event pekerja jadwal periode pada rentang tanggal
    periode; event pekerja jadwal lain tidak disentuh.
    """
    with transaction.atomic():
        locked_period = PayPeriod.objects.select_for_update().get(pk=period.pk)
        if PayrollRun.objects.filter(period=locked_period).exists():
            raise HRActionError(UNLOCK_HAS_RUN_MESSAGE)
        start_dt, _ = local_day_bounds(locked_period.start_date)
        _, end_dt = local_day_bounds(locked_period.end_date)
        AttendanceEvent.objects.filter(
            tenant=locked_period.tenant,
            worker__pay_schedule=locked_period.schedule,
            is_late=True,
            occurred_at__gte=start_dt,
            occurred_at__lt=end_dt,
        ).update(is_late=False)
        locked_period.status = PayPeriod.Status.OPEN
        locked_period.locked_at = None
        locked_period.locked_by = None
        locked_period.save(
            update_fields=["status", "locked_at", "locked_by", "updated_at"]
        )
    return locked_period


def payroll_included_workers(
    tenant: Tenant, period: PayPeriod, attendance_rows
) -> list[Worker]:
    """Pekerja jadwal dengan jendela kerja beririsan periode.

    Ikut serta bila aktif, atau punya kehadiran hadir, atau catatan borongan
    pada rentang periode. Dievaluasi dari data in-memory tanpa N+1.
    """
    candidates = list(
        Worker.objects.filter(
            tenant=tenant,
            pay_schedule=period.schedule,
            start_date__lte=period.end_date,
        ).filter(Q(end_date__isnull=True) | Q(end_date__gte=period.start_date))
    )
    attended_ids = {
        row.worker_id for row in (attendance_rows or ()) if row.is_present
    }
    piece_ids = set(
        PieceWorkRecord.objects.filter(
            tenant=tenant,
            worker__pay_schedule=period.schedule,
            work_date__gte=period.start_date,
            work_date__lte=period.end_date,
        ).values_list("worker_id", flat=True)
    )
    included = [
        worker
        for worker in candidates
        if worker.is_active
        or worker.pk in attended_ids
        or worker.pk in piece_ids
    ]
    included.sort(key=lambda worker: (worker.full_name, worker.pk))
    return included


def _compute_payroll_items(
    period: PayPeriod, *, setting=None, lock_advances: bool = False
):
    """Hitung snapshot item dan alokasi kasbon per pekerja (belum disimpan).

    Mengembalikan tuple ``(items, allocations_by_worker)``. Dengan
    ``lock_advances=True`` baris kasbon dikunci (pakai di transaksi finalisasi).
    """
    tenant = period.tenant
    if setting is None:
        setting = get_hr_setting(tenant)

    attendance_rows = daily_recap(
        tenant, period.schedule, period.start_date, period.end_date
    )
    workers = payroll_included_workers(tenant, period, attendance_rows)

    days_by_worker: dict[int, int] = {}
    for row in attendance_rows:
        if row.is_present:
            days_by_worker[row.worker_id] = (
                days_by_worker.get(row.worker_id, 0) + 1
            )

    piece_totals = {
        row["worker_id"]: row["total"]
        for row in PieceWorkRecord.objects.filter(
            tenant=tenant,
            worker__in=workers,
            work_date__gte=period.start_date,
            work_date__lte=period.end_date,
        )
        .values("worker_id")
        .annotate(total=Sum("amount"))
    }

    entry_totals: dict[tuple[int, str], Decimal] = {}
    for row in (
        PayrollComponentEntry.objects.filter(
            tenant=tenant,
            period=period,
            worker__in=workers,
        )
        .values("worker_id", "component")
        .annotate(total=Sum("amount"))
    ):
        entry_totals[(row["worker_id"], row["component"])] = row["total"]

    adjustment_totals = {
        row["worker_id"]: row["total"]
        for row in PayrollAdjustment.objects.filter(
            tenant=tenant,
            period=period,
            worker__in=workers,
        )
        .values("worker_id")
        .annotate(total=Sum("amount"))
    }

    items: list[PayrollItem] = []
    allocations_by_worker: dict[int, list] = {}
    for worker in workers:
        days_present = days_by_worker.get(worker.pk, 0)

        if worker.pay_type == Worker.PayType.PIECE_RATE:
            piece_amount = _quantize_money(piece_totals.get(worker.pk, ZERO))
            base_wage = piece_amount
        else:
            piece_amount = ZERO
            base_wage = _quantize_money(
                Decimal(days_present) * (worker.daily_rate or ZERO)
            )

        overtime_amount = ZERO
        bonus_amount = ZERO
        if is_component_enabled(setting, "overtime"):
            overtime_amount = entry_totals.get((worker.pk, "overtime"), ZERO)
        if is_component_enabled(setting, "bonus"):
            bonus_amount = entry_totals.get((worker.pk, "bonus"), ZERO)

        meal_allowance_amount = ZERO
        if is_component_enabled(setting, "meal_allowance"):
            nominal = worker.meal_allowance_amount or ZERO
            if (
                worker.meal_allowance_basis
                == Worker.AllowanceBasis.PER_PRESENT_DAY
            ):
                meal_allowance_amount = nominal * days_present
            else:
                meal_allowance_amount = nominal

        position_allowance_amount = ZERO
        if is_component_enabled(setting, "position_allowance"):
            position_allowance_amount = worker.position_allowance_amount or ZERO

        attendance_allowance_amount = ZERO
        if is_component_enabled(setting, "attendance_allowance"):
            nominal = worker.attendance_allowance_amount or ZERO
            if (
                worker.attendance_allowance_basis
                == Worker.AllowanceBasis.PER_PRESENT_DAY
            ):
                attendance_allowance_amount = nominal * days_present
            else:
                attendance_allowance_amount = nominal

        adjustment_amount = adjustment_totals.get(worker.pk, ZERO)

        gross_wage = _quantize_money(
            base_wage
            + overtime_amount
            + bonus_amount
            + meal_allowance_amount
            + position_allowance_amount
            + attendance_allowance_amount
            + adjustment_amount
        )
        if gross_wage < 0:
            raise HRActionError(
                f"Upah bruto {worker.full_name} tidak boleh negatif."
            )

        pph21_deduction = ZERO
        bpjs_deduction = ZERO
        if is_component_enabled(setting, "pph21"):
            pph21_deduction = entry_totals.get((worker.pk, "pph21"), ZERO)
        if is_component_enabled(setting, "bpjs"):
            bpjs_deduction = entry_totals.get((worker.pk, "bpjs"), ZERO)

        fixed_deductions = _quantize_money(pph21_deduction + bpjs_deduction)
        if gross_wage - fixed_deductions < 0:
            raise HRActionError(
                f"Potongan PPh 21/BPJS {worker.full_name} melebihi upah bruto."
            )

        available = gross_wage - fixed_deductions
        advances = deductible_advances(
            worker, period.start_date, for_update=lock_advances
        )
        allocations = allocate_advance_deductions(advances, available)
        advance_deduction = _quantize_money(
            sum((amount for _, amount in allocations), ZERO)
        )
        if allocations:
            allocations_by_worker[worker.pk] = allocations

        total_deductions = _quantize_money(fixed_deductions + advance_deduction)
        net_wage = _quantize_money(gross_wage - total_deductions)

        items.append(
            PayrollItem(
                tenant=tenant,
                worker=worker,
                worker_name=worker.full_name,
                employee_code=worker.employee_code,
                pay_type=worker.pay_type,
                days_present=days_present,
                daily_rate=_quantize_money(worker.daily_rate or ZERO),
                piece_amount=piece_amount,
                base_wage=base_wage,
                overtime_amount=_quantize_money(overtime_amount),
                bonus_amount=_quantize_money(bonus_amount),
                meal_allowance_amount=_quantize_money(meal_allowance_amount),
                position_allowance_amount=_quantize_money(
                    position_allowance_amount
                ),
                attendance_allowance_amount=_quantize_money(
                    attendance_allowance_amount
                ),
                adjustment_amount=_quantize_money(adjustment_amount),
                gross_wage=gross_wage,
                pph21_deduction=_quantize_money(pph21_deduction),
                bpjs_deduction=_quantize_money(bpjs_deduction),
                advance_deduction=advance_deduction,
                total_deductions=total_deductions,
                net_wage=net_wage,
            )
        )

    items.sort(key=lambda item: (item.worker_name, item.worker_id))
    return items, allocations_by_worker


def calculate_payroll_items(
    period: PayPeriod, *, setting=None, lock_advances: bool = False
) -> list[PayrollItem]:
    """Snapshot ``PayrollItem`` per pekerja; belum disimpan.

    ``payroll_run`` diisi pemanggil. ``lock_advances=True`` mengunci baris
    kasbon sehingga hanya dipakai di dalam transaksi finalisasi.
    """
    items, _ = _compute_payroll_items(
        period, setting=setting, lock_advances=lock_advances
    )
    return items


def create_payroll_run(tenant: Tenant, period: PayPeriod, *, user) -> PayrollRun:
    """Buat payroll run draft; periode wajib terkunci dan belum punya run."""
    if period.tenant_id != tenant.pk:
        raise HRActionError(WORKER_TENANT_MESSAGE)
    if period.status != PayPeriod.Status.LOCKED:
        raise HRActionError(PERIOD_NOT_LOCKED_MESSAGE)
    with transaction.atomic():
        locked_period = PayPeriod.objects.select_for_update().get(pk=period.pk)
        if locked_period.status != PayPeriod.Status.LOCKED:
            raise HRActionError(PERIOD_NOT_LOCKED_MESSAGE)
        if PayrollRun.objects.filter(period=locked_period).exists():
            raise HRActionError(PERIOD_HAS_RUN_MESSAGE)
        run = PayrollRun.objects.create(
            tenant=tenant,
            period=locked_period,
            status=PayrollRun.Status.DRAFT,
            created_by=user,
        )
        items = calculate_payroll_items(locked_period)
        for item in items:
            item.payroll_run = run
        PayrollItem.objects.bulk_create(items)
    return run


def recalculate_payroll_run(run: PayrollRun, *, user=None) -> PayrollRun:
    """Hitung ulang item payroll draft; tidak mengubah saldo kasbon."""
    with transaction.atomic():
        locked_run = PayrollRun.objects.select_for_update().get(pk=run.pk)
        if locked_run.status == PayrollRun.Status.FINAL:
            raise HRActionError(RECALC_FINAL_MESSAGE)
        period = locked_run.period
        if period.status != PayPeriod.Status.LOCKED:
            raise HRActionError(PERIOD_NOT_LOCKED_MESSAGE)
        PayrollItem.objects.filter(payroll_run=locked_run).delete()
        items = calculate_payroll_items(period)
        for item in items:
            item.payroll_run = locked_run
        PayrollItem.objects.bulk_create(items)
    return locked_run


def delete_payroll_run(run: PayrollRun, *, user) -> None:
    """Hapus payroll draft beserta itemnya; final tidak dapat dihapus."""
    with transaction.atomic():
        locked_run = PayrollRun.objects.select_for_update().get(pk=run.pk)
        if locked_run.status == PayrollRun.Status.FINAL:
            raise HRActionError(DELETE_FINAL_MESSAGE)
        locked_run.delete()


def finalize_payroll_run(run: PayrollRun, *, user) -> PayrollRun:
    """Finalisasi payroll run: snapshot final, repayment kasbon, status final.

    Urutan kronologis per jadwal dijaga: periode lebih awal yang terkunci namun
    belum final memblokir finalisasi. Saldo kasbon baru diubah setelah seluruh
    validasi lulus.
    """
    with transaction.atomic():
        locked_run = (
            PayrollRun.objects.select_for_update()
            .select_related("period")
            .get(pk=run.pk)
        )
        if locked_run.status == PayrollRun.Status.FINAL:
            raise HRActionError(ALREADY_FINAL_MESSAGE)
        period = locked_run.period
        if period.status != PayPeriod.Status.LOCKED:
            raise HRActionError(PERIOD_NOT_LOCKED_MESSAGE)

        blocked = PayPeriod.objects.filter(
            tenant=period.tenant,
            schedule=period.schedule,
            start_date__lt=period.start_date,
            status=PayPeriod.Status.LOCKED,
        ).filter(
            Q(payroll_run__isnull=True)
            | Q(payroll_run__status=PayrollRun.Status.DRAFT)
        ).exists()
        if blocked:
            raise HRActionError(FINALIZE_ORDER_MESSAGE)

        items, allocations_by_worker = _compute_payroll_items(
            period, lock_advances=True
        )
        PayrollItem.objects.filter(payroll_run=locked_run).delete()
        for item in items:
            item.payroll_run = locked_run
        PayrollItem.objects.bulk_create(items)

        allocations = [
            allocation
            for worker_id in sorted(allocations_by_worker)
            for allocation in allocations_by_worker[worker_id]
        ]
        if allocations:
            apply_advance_repayments(allocations, locked_run, user=user)

        locked_run.status = PayrollRun.Status.FINAL
        locked_run.finalized_by = user
        locked_run.finalized_at = timezone.now()
        locked_run.save(
            update_fields=[
                "status",
                "finalized_by",
                "finalized_at",
                "updated_at",
            ]
        )
    return locked_run


def payroll_items_queryset(run: PayrollRun):
    """Item payroll per run dengan worker ter-select."""
    return run.items.select_related("worker")


def payroll_run_for_period(tenant: Tenant, period: PayPeriod):
    """Payroll run milik periode pada tenant, atau ``None``."""
    return (
        PayrollRun.objects.filter(tenant=tenant, period=period)
        .select_related("period")
        .first()
    )


def payroll_summary(run: PayrollRun) -> dict:
    """Total bruto, potongan, bersih, dan kasbon untuk tampilan."""
    totals = run.items.aggregate(
        total_gross=Sum("gross_wage"),
        total_deductions=Sum("total_deductions"),
        total_net=Sum("net_wage"),
        total_advance=Sum("advance_deduction"),
    )
    return {
        "total_gross": totals["total_gross"] or ZERO,
        "total_deductions": totals["total_deductions"] or ZERO,
        "total_net": totals["total_net"] or ZERO,
        "total_advance": totals["total_advance"] or ZERO,
        "item_count": run.items.count(),
    }