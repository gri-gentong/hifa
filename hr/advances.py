"""Service kasbon (employee advances) dan alokasi potongan."""

from __future__ import annotations

from decimal import Decimal
from datetime import date
from django.utils import timezone

from django.db import transaction
from django.db.models import Q, F, Sum

from tenancy.models import Tenant
from .models import (
    Worker,
    HrSetting,
    EmployeeAdvance,
    AdvanceRepayment,
    PayrollRun,
    PayrollItem,
    PayPeriod,
)
from .errors import HRActionError
from .records import _quantize_money, _quantize_quantity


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
    """List kasbon tenant; select_related worker, urut terbaru."""
    return EmployeeAdvance.objects.filter(
        tenant=tenant
    ).select_related("worker").order_by("-approved_at", "-id")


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

    Buat AdvanceRepayment, kurangi remaining_balance, set status paid bila 0.
    advances_with_alloc: list of (advance, allocated_amount) dari allocate_advance_deductions.
    """
    created = []
    for advance, allocated in advances_with_alloc:
        with transaction.atomic():
            # kunci baris advance
            adv = EmployeeAdvance.objects.select_for_update().get(pk=advance.pk)
            # kurangi saldo
            adv.remaining_balance = max(
                Decimal("0"),
                adv.remaining_balance - allocated,
            )
            # buat repayment unik (advance, payroll_run)
            repayment, created_rep = AdvanceRepayment.objects.get_or_create(
                tenant=adv.tenant,
                advance=adv,
                payroll_run=payroll_run,
                defaults={"amount": allocated},
            )
            if not created_rep:
                # sudah ada repayment; tambahkan allocated ke amount yang ada
                adv.remaining_balance = max(
                    Decimal("0"),
                    adv.remaining_balance - allocated,
                )
                repayment.amount = repayment.amount + allocated
                repayment.save(
                    update_fields=["amount"]
                )
            # kurangi sisa
            adv.remaining_balance = max(
                Decimal("0"),
                adv.remaining_balance,
            )
            # set status paid bila 0
            if adv.remaining_balance == 0:
                adv.status = EmployeeAdvance.Status.PAID
            adv.save(
                update_fields=[
                    "remaining_balance", "status",
                ]
            )
            created.append(repayment)
    return created
