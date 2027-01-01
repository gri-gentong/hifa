"""Service kasbon (employee advances) dan alokasi potongan."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Case, F, When
from django.utils import timezone

from tenancy.models import Tenant

from .errors import HRActionError
from .models import (
    AdvanceRepayment,
    EmployeeAdvance,
    Worker,
)
from .records import _quantize_money

ZERO = Decimal("0")


def submit_advance_request(
    tenant: Tenant,
    *,
    worker: Worker,
    principal_amount: Decimal,
    installment_amount: Decimal,
    start_date: date,
    reason: str,
    user,
) -> EmployeeAdvance:
    """Pengajuan kasbon oleh manager (atau bisa dipakai owner/admin); status pending."""
    if worker.tenant_id != tenant.pk:
        raise HRActionError(
            "Pekerja harus berasal dari tenant yang sama.", status_code=400
        )
    if principal_amount <= 0:
        raise HRActionError("Pokok kasbon harus > 0.", status_code=400)
    if installment_amount <= 0 or installment_amount > principal_amount:
        raise HRActionError(
            "Cicilan harus > 0 dan <= pokok kasbon.", status_code=400,
        )
    if not reason.strip():
        raise HRActionError("Alasan wajib diisi.", status_code=400)

    with transaction.atomic():
        advance = EmployeeAdvance.objects.create(
            tenant=tenant,
            worker=worker,
            principal_amount=_quantize_money(principal_amount),
            remaining_balance=_quantize_money(principal_amount),
            installment_amount=_quantize_money(installment_amount),
            start_date=start_date,
            reason=reason,
            status=EmployeeAdvance.Status.PENDING,
            requested_by=user,
            requested_at=timezone.now(),
        )
    return advance


def create_advance(
    tenant: Tenant,
    *,
    worker: Worker,
    principal_amount: Decimal,
    installment_amount: Decimal,
    start_date: date,
    reason: str,
    user,
) -> EmployeeAdvance:
    """Owner/admin langsung membuat advance status active."""
    if worker.tenant_id != tenant.pk:
        raise HRActionError(
            "Pekerja harus berasal dari tenant yang sama.", status_code=400
        )
    if principal_amount <= 0:
        raise HRActionError("Pokok kasbon harus > 0.", status_code=400)
    if installment_amount <= 0 or installment_amount > principal_amount:
        raise HRActionError(
            "Cicilan harus > 0 dan <= pokok kasbon.", status_code=400,
        )
    if not reason.strip():
        raise HRActionError("Alasan wajib diisi.", status_code=400)

    with transaction.atomic():
        advance = EmployeeAdvance.objects.create(
            tenant=tenant,
            worker=worker,
            principal_amount=_quantize_money(principal_amount),
            remaining_balance=_quantize_money(principal_amount),
            installment_amount=_quantize_money(installment_amount),
            start_date=start_date,
            reason=reason,
            status=EmployeeAdvance.Status.ACTIVE,
            approved_by=user,
            approved_at=timezone.now(),
            requested_by=user,
            requested_at=timezone.now(),
        )
    return advance


def approve_advance(advance: EmployeeAdvance, *, user) -> EmployeeAdvance:
    """Hanya owner/admin; set status active dari pending."""
    if advance.status != EmployeeAdvance.Status.PENDING:
        raise HRActionError("Hanya koreksi pending yang dapat disetujui.", status_code=400)
    with transaction.atomic():
        advance.status = EmployeeAdvance.Status.ACTIVE
        advance.approved_by = user
        advance.approved_at = timezone.now()
        advance.save(
            update_fields=["status", "approved_by", "approved_at"]
        )
    return advance


def reject_advance(advance: EmployeeAdvance, *, user, rejection_reason: str) -> EmployeeAdvance:
    """Hanya pending; butuh alasan penolakan."""
    if advance.status != EmployeeAdvance.Status.PENDING:
        raise HRActionError("Hanya koreksi pending yang dapat ditolak.", status_code=400)
    if not rejection_reason.strip():
        raise HRActionError("Alasan penolakan wajib diisi.", status_code=400)
    with transaction.atomic():
        advance.status = EmployeeAdvance.Status.REJECTED
        advance.approved_by = user
        advance.approved_at = timezone.now()
        advance.rejection_reason = rejection_reason
        advance.save(
            update_fields=["status", "approved_by", "approved_at", "rejection_reason"]
        )
    return advance


def advance_queryset(tenant: Tenant):
    """List kasbon tenant; select_related worker.

    Urutan kerja: pengajuan pending (menunggu persetujuan) tampil lebih dulu,
    lalu sisanya urut terbaru.
    """
    return EmployeeAdvance.objects.filter(
        tenant=tenant
    ).select_related("worker").annotate(
        work_priority=Case(
            When(status=EmployeeAdvance.Status.PENDING, then=0),
            default=1,
        )
    ).order_by("work_priority", "-approved_at", "-id")


def deductible_advances(
    worker: Worker,
    period_start: date,
    *,
    for_update: bool = False,
) -> list:
    """Daftar advance aktif yang bisa dipotong untuk period ini.

    Filter: status=ACTIVE, remaining_balance > 0, start_date <= period_start.
    Urutan: (approved_at, id) terlama dulu (stable ordering).
    """
    qs = EmployeeAdvance.objects.filter(
        tenant=worker.tenant,
        worker=worker,
        status=EmployeeAdvance.Status.ACTIVE,
        remaining_balance__gt=0,
        start_date__lte=period_start,
    )
    if for_update:
        qs = qs.select_for_update()
    return qs.annotate(
        _ordering=F("approved_at")
    ).order_by("_ordering", "id")


def allocate_advance_deductions(
    advances: list,
    available: Decimal,
) -> list:
    """Alokasikan potongan kasbon berurutan dari available.

    Kembali list of (advance, allocated_amount) hanya amount > 0.
    Pure function agar mudah diuji.
    """
    result = []
    remaining = available
    for advance in advances:
        if remaining <= 0:
            break
        alloc = min(
            advance.installment_amount,
            advance.remaining_balance,
            remaining,
        )
        if alloc > 0:
            result.append((advance, alloc))
            remaining -= alloc
    return result


def apply_advance_repayments(
    advances_with_alloc: list,
    payroll_run,
    *,
    user,
) -> list:
    """Dipanggil finalisasi dalam transaksi.

    Buat AdvanceRepayment unik (advance, payroll_run), kurangi
    remaining_balance tepat sekali, dan set status paid bila saldo 0.
    Repayment duplikat untuk run yang sama ditolak tanpa mengubah saldo.
    advances_with_alloc: list of (advance, allocated_amount) dari allocate_advance_deductions.
    """
    created = []
    for advance, allocated in advances_with_alloc:
        if allocated <= 0:
            continue
        with transaction.atomic():
            # kunci baris advance
            adv = EmployeeAdvance.objects.select_for_update().get(pk=advance.pk)
            # tolak duplikat: repayment unik (advance, payroll_run)
            if AdvanceRepayment.objects.filter(
                advance=adv, payroll_run=payroll_run
            ).exists():
                raise HRActionError(
                    "Potongan kasbon untuk payroll ini sudah tercatat.",
                    status_code=400,
                )
            repayment = AdvanceRepayment.objects.create(
                tenant=adv.tenant,
                advance=adv,
                payroll_run=payroll_run,
                amount=allocated,
            )
            # kurangi saldo tepat sekali
            adv.remaining_balance = max(
                Decimal("0"),
                adv.remaining_balance - allocated,
            )
            # set status paid bila 0
            if adv.remaining_balance == 0:
                adv.status = EmployeeAdvance.Status.PAID
            adv.save(
                update_fields=["remaining_balance", "status", "updated_at"]
            )
            created.append(repayment)
    return created
