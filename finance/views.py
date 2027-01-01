"""View modul keuangan inti: COA, jurnal, saldo awal, dan laporan."""

from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from core.angka import format_rupiah, parse_angka
from tenancy.access import (
    is_tenant_manager,
    is_tenant_owner,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .forms import AccountForm, JournalForm, OpeningForm, ReverseForm
from .models import (
    Account,
    AccountingPeriod,
    FinanceAuditLog,
    JournalEntry,
    JournalLine,
    OpeningBalanceBatch,
)
from .reports import account_balances, balance_sheet, income_statement, ledger, trial_balance
from .services import (
    _log,
    approve_opening_batch,
    close_period,
    create_journal,
    create_opening_batch,
    delete_opening_batch,
    ensure_ledger,
    ledger_setup_status,
    lock_opening_batch,
    mapping_account,
    post_journal,
    post_opening_batch,
    reverse_journal,
)

DEFAULT_JOURNAL_ROWS = 8


def finance_required(view_func):
    """Wajib login, anggota tenant, fitur keuangan aktif, dan buku besar siap."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "finance"):
            return HttpResponseForbidden("Modul Keuangan belum aktif untuk tenant ini.")
        try:
            ensure_ledger(request.tenant, user=request.user)
        except (ValueError, ValidationError):
            # Halaman tetap dirender; komponen yang belum siap ditampilkan di UI.
            pass
        return view_func(request, *args, **kwargs)

    return wrapped


def _parse_date(value, default):
    return parse_date(value or "") or default


def _is_owner(request):
    return is_tenant_owner(request.user, request.tenant)


def _can_manage(request):
    return is_tenant_manager(request.user, request.tenant)


def _error_text(error):
    if hasattr(error, "messages"):
        return "; ".join(error.messages)
    return str(error)


def _display_rows(post=None, *, count=DEFAULT_JOURNAL_ROWS):
    rows = []
    for index in range(1, count + 1):
        rows.append(
            {
                "index": index,
                "account": (post or {}).get(f"account_{index}", ""),
                "debit": (post or {}).get(f"debit_{index}", ""),
                "credit": (post or {}).get(f"credit_{index}", ""),
                "memo": (post or {}).get(f"memo_{index}", ""),
                "cost_center": (post or {}).get(f"cost_center_{index}", ""),
                "support_reference": (post or {}).get(f"support_reference_{index}", ""),
            }
        )
    return rows


def _parse_lines(post, tenant, *, opening=False, count=DEFAULT_JOURNAL_ROWS):
    rows = []
    errors = []
    balance_types = {Account.Type.ASSET, Account.Type.LIABILITY, Account.Type.EQUITY}
    for index in range(1, count + 1):
        account_id = (post.get(f"account_{index}") or "").strip()
        debit_raw = (post.get(f"debit_{index}") or "").strip()
        credit_raw = (post.get(f"credit_{index}") or "").strip()
        support = (post.get(f"support_reference_{index}") or "").strip()
        if not account_id and not debit_raw and not credit_raw and not support:
            continue
        account = (
            Account.objects.filter(tenant=tenant, pk=account_id).first()
            if account_id.isdigit()
            else None
        )
        if account is None:
            errors.append(f"Baris {index}: akun tidak ditemukan.")
            continue
        if not account.is_postable or not account.is_active:
            errors.append(f"Baris {index}: akun harus aktif dan bukan header.")
            continue
        if opening and account.account_type not in balance_types:
            errors.append(f"Baris {index}: saldo awal hanya untuk akun neraca.")
            continue
        try:
            debit = parse_angka(debit_raw) if debit_raw else Decimal("0")
            credit = parse_angka(credit_raw) if credit_raw else Decimal("0")
        except ValueError:
            errors.append(f"Baris {index}: format angka tidak valid.")
            continue
        if debit < 0 or credit < 0:
            errors.append(f"Baris {index}: nilai tidak boleh negatif.")
            continue
        if (debit > 0) == (credit > 0):
            errors.append(f"Baris {index}: isi tepat satu sisi debit atau kredit.")
            continue
        row = {
            "account": account,
            "debit": debit,
            "credit": credit,
            "memo": (post.get(f"memo_{index}") or "").strip(),
        }
        if opening:
            if not support:
                errors.append(f"Baris {index}: referensi pendukung wajib diisi.")
                continue
            row["support_reference"] = support
        else:
            row["cost_center"] = (post.get(f"cost_center_{index}") or "").strip()
        rows.append(row)
    if len(rows) < 2:
        errors.append("Minimal isi dua baris jurnal.")
    return rows, errors


def _mapped_balance(tenant, rows, key, as_of):
    try:
        account = mapping_account(tenant, key, as_of)
    except ValidationError:
        return Decimal("0")
    row = next((item for item in rows if item.account.pk == account.pk), None)
    return row.closing if row else Decimal("0")


@finance_required
def dashboard(request):
    as_of = _parse_date(request.GET.get("as_of"), timezone.localdate())
    accounts = Account.objects.filter(tenant=request.tenant)
    setup_status = ledger_setup_status(request.tenant, on_date=as_of)
    batch = (
        OpeningBalanceBatch.objects.filter(tenant=request.tenant)
        .select_related("journal")
        .first()
    )
    context = {
        "page_title": "Keuangan",
        "as_of": as_of,
        "report_start": as_of.replace(day=1),
        "has_accounts": accounts.exists(),
        "setup_ready": setup_status["ready"],
        "setup_missing": setup_status["missing"],
        "batch": batch,
        "can_manage": _can_manage(request),
        "can_setup": _is_owner(request),
    }
    if not context["setup_ready"]:
        return render(request, "finance/dashboard.html", context)
    rows = account_balances(request.tenant, None, as_of)
    cash = sum((row.closing for row in rows if row.account.is_cash_account), Decimal("0"))
    ar = _mapped_balance(request.tenant, rows, "AR", as_of)
    ap = _mapped_balance(request.tenant, rows, "AP", as_of)
    income = income_statement(request.tenant, as_of.replace(day=1), as_of)
    context.update(
        {
            "cash_total": cash,
            "ar_total": ar,
            "ap_total": -ap,
            "income": income,
            "journal_count": JournalEntry.objects.filter(
                tenant=request.tenant,
                status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
            ).count(),
            "draft_count": JournalEntry.objects.filter(
                tenant=request.tenant, status=JournalEntry.Status.DRAFT
            ).count(),
            "draft_journals": list(
                JournalEntry.objects.filter(
                    tenant=request.tenant, status=JournalEntry.Status.DRAFT
                )
                .select_related("period")
                .order_by("-date", "-number")[:8]
            ),
        }
    )
    return render(request, "finance/dashboard.html", context)


@finance_required
def accounts(request):
    query = (request.GET.get("q") or "").strip()
    rows = (
        Account.objects.filter(tenant=request.tenant)
        .select_related("parent")
        .order_by("code")
    )
    if query:
        rows = rows.filter(Q(name__icontains=query) | Q(code__icontains=query))
    return render(
        request,
        "finance/accounts.html",
        {
            "page_title": "Bagan Akun",
            "accounts": rows,
            "query": query,
            "is_owner": _is_owner(request),
        },
    )


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
def account_edit(request, account_id):
    account = get_object_or_404(Account, tenant=request.tenant, pk=account_id)
    if not account.is_postable:
        messages.error(request, "Akun header tidak dapat diubah dari layar ini.")
        return redirect("finance-accounts")
    before = {
        "name": account.name,
        "report_group": account.report_group,
        "is_active": account.is_active,
    }
    form = AccountForm(request.POST or None, instance=account)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except ValidationError as error:
            form.add_error(None, _error_text(error))
        else:
            account.refresh_from_db()
            _log(
                request.tenant,
                request.user,
                FinanceAuditLog.Action.UPDATE,
                account,
                before=before,
                after={
                    "name": account.name,
                    "report_group": account.report_group,
                    "is_active": account.is_active,
                },
            )
            messages.success(request, f"Akun {account.code} diperbarui.")
            return redirect("finance-accounts")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": f"Ubah Akun {account.code}",
            "form": form,
            "submit_label": "Simpan akun",
            "cancel_url": "finance-accounts",
        },
    )


@finance_required
def journal_list(request):
    base_rows = JournalEntry.objects.filter(tenant=request.tenant)
    start = _parse_date(request.GET.get("start"), None)
    end = _parse_date(request.GET.get("end"), None)
    if start:
        base_rows = base_rows.filter(date__gte=start)
    if end:
        base_rows = base_rows.filter(date__lte=end)
    status = request.GET.get("status", "")
    if status not in JournalEntry.Status.values:
        status = ""
    tab_counts = {
        value: base_rows.filter(status=value).count()
        for value in JournalEntry.Status.values
    }
    rows = (
        base_rows.select_related("period")
        .prefetch_related("lines")
        .order_by("-date", "-number")
    )
    if status:
        rows = rows.filter(status=status)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(
        request,
        "finance/journal_list.html",
        {
            "page_title": "Jurnal Umum",
            "page_obj": page,
            "status_filter": status,
            "start": request.GET.get("start", ""),
            "end": request.GET.get("end", ""),
            "statuses": JournalEntry.Status.choices,
            "tab_counts": tab_counts,
            "can_manage": _can_manage(request),
        },
    )


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
def close_period_view(request):
    periods = list(
        AccountingPeriod.objects.filter(tenant=request.tenant)
        .select_related("fiscal_year", "closed_by")
        .order_by("-period")
    )
    draft_by_period = {}
    for entry in JournalEntry.objects.filter(
        tenant=request.tenant, status=JournalEntry.Status.DRAFT
    ).values("period_id"):
        draft_by_period[entry["period_id"]] = draft_by_period.get(entry["period_id"], 0) + 1
    period_rows = []
    for period in periods:
        period_rows.append(
            {
                "period": period,
                "draft_count": draft_by_period.get(period.pk, 0),
                "journal_count": period.journals.count(),
                "selectable": period.status != AccountingPeriod.Status.CLOSED,
            }
        )
    error = ""
    selected_period_id = (request.POST.get("period_id") or "").strip()
    if request.method != "POST" and not selected_period_id:
        # Default aman: pilih periode terbuka paling baru yang belum ditutup.
        for row in period_rows:
            if row["selectable"]:
                selected_period_id = str(row["period"].pk)
                break
    if request.method == "POST":
        reason = (request.POST.get("reason") or "").strip()
        period = AccountingPeriod.objects.filter(
            tenant=request.tenant, pk=selected_period_id
        ).first() if selected_period_id.isdigit() else None
        if period is None:
            error = "Periode yang dipilih tidak ditemukan."
        elif not reason:
            error = "Alasan penutupan wajib diisi."
        else:
            try:
                close_period(period, user=request.user, reason=reason)
            except ValidationError as exc:
                error = _error_text(exc)
            except PermissionError:
                error = "Hanya owner tenant yang dapat menutup periode."
            else:
                messages.success(
                    request,
                    f"Periode {period.period:%m/%Y} ditutup. Jurnal baru pada periode ini ditolak "
                    "dan tindakan tercatat di audit trail.",
                )
                return redirect("finance-close-period")
    return render(
        request,
        "finance/close_period.html",
        {
            "page_title": "Tutup Periode",
            "period_rows": period_rows,
            "selected_period_id": selected_period_id,
            "reason": request.POST.get("reason", "") if request.method == "POST" else "",
            "error": error,
            "can_manage": _can_manage(request),
            "has_open_periods": any(row["selectable"] for row in period_rows),
        },
    )


@finance_required
@tenant_roles_required(Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER)
def journal_create(request):
    form = JournalForm(request.POST or None)
    accounts = Account.objects.filter(
        tenant=request.tenant,
        is_postable=True,
        is_active=True,
    ).order_by("code")
    setup_status = ledger_setup_status(request.tenant)
    context = {
        "page_title": "Jurnal Baru",
        "form": form,
        "accounts": accounts,
        "has_accounts": accounts.exists(),
        "setup_ready": setup_status["ready"],
        "setup_missing": setup_status["missing"],
        "rows": _display_rows(request.POST if request.method == "POST" else None),
        "cost_centers": JournalLine.CostCenter.choices,
    }
    if request.method == "POST":
        if not setup_status["ready"]:
            messages.error(
                request, "Jurnal belum dapat dibuat karena buku besar tenant belum siap."
            )
            return render(request, "finance/journal_form.html", context)
        rows, errors = _parse_lines(request.POST, request.tenant)
        for error in errors:
            messages.error(request, error)
        if form.is_valid() and not errors:
            try:
                entry = create_journal(
                    tenant=request.tenant,
                    date_value=form.cleaned_data["date"],
                    description=form.cleaned_data["description"],
                    lines=rows,
                    user=request.user,
                    status=JournalEntry.Status.DRAFT,
                )
            except (ValidationError, PermissionError) as error:
                messages.error(request, _error_text(error))
            else:
                line_count = entry.lines.count()
                messages.success(
                    request,
                    f"Jurnal {entry.number} dibuat sebagai draft dengan {line_count} baris "
                    f"senilai {format_rupiah(entry.total_debit)}. "
                    "Tahap berikutnya: posting jurnal oleh owner dari halaman detail.",
                )
                return redirect("finance-journal-detail", entry_id=entry.pk)
    return render(request, "finance/journal_form.html", context)


@finance_required
def journal_detail(request, entry_id):
    entry = get_object_or_404(
        JournalEntry.objects.select_related("period", "posted_by", "reversal_of").prefetch_related(
            "lines__account", "reversals"
        ),
        tenant=request.tenant,
        pk=entry_id,
    )
    return render(
        request,
        "finance/journal_detail.html",
        {
            "page_title": f"Jurnal {entry.number}",
            "entry": entry,
            "reverse_form": ReverseForm(),
            "is_owner": _is_owner(request),
        },
    )


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def journal_post(request, entry_id):
    entry = get_object_or_404(JournalEntry, tenant=request.tenant, pk=entry_id)
    try:
        post_journal(entry, user=request.user)
    except (ValidationError, PermissionError) as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, f"Jurnal {entry.number} diposting.")
    return redirect("finance-journal-detail", entry_id=entry.pk)


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def journal_reverse(request, entry_id):
    entry = get_object_or_404(JournalEntry, tenant=request.tenant, pk=entry_id)
    form = ReverseForm(request.POST)
    if form.is_valid():
        try:
            reverse_journal(
                entry,
                user=request.user,
                reason=form.cleaned_data["reason"],
                date_value=form.cleaned_data["date"],
            )
        except (ValidationError, PermissionError) as error:
            messages.error(request, _error_text(error))
        else:
            messages.success(request, "Jurnal pembalik dibuat.")
    else:
        messages.error(request, "Tanggal dan alasan pembalik wajib diisi.")
    return redirect("finance-journal-detail", entry_id=entry.pk)


@finance_required
def opening(request):
    batch = (
        OpeningBalanceBatch.objects.filter(tenant=request.tenant)
        .select_related("prepared_by", "approved_by", "journal")
        .prefetch_related("lines__account")
        .first()
    )
    if batch is None:
        return render(request, "finance/opening_form.html", _opening_context(request))
    return render(
        request,
        "finance/opening_detail.html",
        {
            "page_title": "Saldo Awal",
            "batch": batch,
            "can_manage": _is_owner(request),
        },
    )


def _opening_context(request):
    accounts = Account.objects.filter(
        tenant=request.tenant,
        is_postable=True,
        is_active=True,
        account_type__in=[Account.Type.ASSET, Account.Type.LIABILITY, Account.Type.EQUITY],
    ).order_by("code")
    setup_status = ledger_setup_status(request.tenant)
    return {
        "page_title": "Saldo Awal",
        "form": OpeningForm(request.POST or None),
        "accounts": accounts,
        "has_accounts": accounts.exists(),
        "setup_ready": setup_status["ready"],
        "setup_missing": setup_status["missing"],
        "rows": _display_rows(request.POST if request.method == "POST" else None),
        "can_manage": _is_owner(request),
    }


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def opening_create(request):
    if not ledger_setup_status(request.tenant)["ready"]:
        messages.error(
            request, "Saldo awal belum dapat dibuat karena buku besar tenant belum siap."
        )
        return redirect("finance-opening")
    if OpeningBalanceBatch.objects.filter(tenant=request.tenant).exists():
        messages.error(request, "Batch saldo awal sudah ada.")
        return redirect("finance-opening")
    form = OpeningForm(request.POST)
    rows, errors = _parse_lines(request.POST, request.tenant, opening=True)
    for error in errors:
        messages.error(request, error)
    if form.is_valid() and not errors:
        try:
            create_opening_batch(
                request.tenant,
                cutover_date=form.cleaned_data["cutover_date"],
                lines=rows,
                notes=form.cleaned_data["notes"],
                user=request.user,
            )
        except (ValidationError, PermissionError) as error:
            messages.error(request, _error_text(error))
        else:
            total_rows = len(rows)
            messages.success(
                request,
                f"Draft saldo awal cutover {form.cleaned_data['cutover_date']:%d %b %Y} dibuat "
                f"dengan {total_rows} baris. Tahap berikutnya: setujui lalu posting dan kunci saldo awal.",
            )
            return redirect("finance-opening")
    context = _opening_context(request)
    context["form"] = form
    return render(request, "finance/opening_form.html", context)


def _opening_action(request, entry_id, action, success):
    batch = get_object_or_404(OpeningBalanceBatch, tenant=request.tenant, pk=entry_id)
    try:
        action(batch, user=request.user)
    except (ValidationError, PermissionError) as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, success)
    return redirect("finance-opening")


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def opening_approve(request, entry_id):
    return _opening_action(request, entry_id, approve_opening_batch, "Saldo awal disetujui.")


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def opening_post(request, entry_id):
    return _opening_action(
        request, entry_id, post_opening_batch, "Saldo awal diposting dan dikunci."
    )


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def opening_lock(request, entry_id):
    return _opening_action(request, entry_id, lock_opening_batch, "Saldo awal dikunci.")


@finance_required
@tenant_roles_required(Membership.Role.OWNER)
@require_POST
def opening_delete(request, entry_id):
    return _opening_action(request, entry_id, delete_opening_batch, "Draft saldo awal dihapus.")


@finance_required
def report_trial_balance(request):
    as_of = _parse_date(request.GET.get("as_of"), timezone.localdate())
    return render(
        request,
        "finance/reports/trial_balance.html",
        {
            "page_title": "Neraca Saldo",
            "report": trial_balance(request.tenant, as_of),
            "as_of": as_of,
        },
    )


@finance_required
def report_income(request):
    end = _parse_date(request.GET.get("end"), timezone.localdate())
    start = _parse_date(request.GET.get("start"), end.replace(day=1))
    if start > end:
        start, end = end, start
    return render(
        request,
        "finance/reports/income_statement.html",
        {
            "page_title": "Laba Rugi",
            "report": income_statement(request.tenant, start, end),
            "start": start,
            "end": end,
        },
    )


@finance_required
def report_balance_sheet(request):
    as_of = _parse_date(request.GET.get("as_of"), timezone.localdate())
    return render(
        request,
        "finance/reports/balance_sheet.html",
        {
            "page_title": "Neraca",
            "report": balance_sheet(request.tenant, as_of),
            "as_of": as_of,
        },
    )


@finance_required
def report_ledger(request):
    end = _parse_date(request.GET.get("end"), timezone.localdate())
    start = _parse_date(request.GET.get("start"), end.replace(day=1))
    if start > end:
        start, end = end, start
    accounts = Account.objects.filter(tenant=request.tenant, is_postable=True).order_by("code")
    account_id = request.GET.get("account", "")
    account = accounts.filter(pk=account_id).first() if account_id.isdigit() else None
    account = account or accounts.filter(is_cash_account=True).first() or accounts.first()
    report = ledger(request.tenant, account, start, end) if account else None
    return render(
        request,
        "finance/reports/ledger.html",
        {
            "page_title": "Buku Besar",
            "report": report,
            "accounts": accounts,
            "selected_account": account,
            "start": start,
            "end": end,
        },
    )
