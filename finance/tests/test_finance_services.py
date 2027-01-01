from calendar import monthrange
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from finance.models import (
    Account,
    AccountingPeriod,
    AccountMapping,
    FinanceAuditLog,
    FinanceSetting,
    JournalEntry,
    OpeningBalanceBatch,
)
from finance.reports import balance_sheet, income_statement, ledger, trial_balance
from finance.services import (
    approve_opening_batch,
    close_period,
    create_journal,
    create_opening_batch,
    delete_opening_batch,
    ensure_ledger,
    initialize_tenant,
    ledger_setup_status,
    lock_opening_batch,
    post_journal,
    post_opening_batch,
    reverse_journal,
)
from tenancy.models import Membership, Subscription, Tenant

pytestmark = pytest.mark.django_db


def _month_end(day=None):
    day = day or timezone.localdate()
    return date(day.year, day.month, monthrange(day.year, day.month)[1])


def _account(tenant, code):
    return Account.objects.get(tenant=tenant, code=code)


def _journal(tenant, *, date_value=None, description="Uji jurnal", lines=None, user=None, **kwargs):
    date_value = date_value or _month_end()
    if lines is None:
        lines = [
            {"account": "1100", "debit": Decimal("1000"), "memo": "Kas masuk"},
            {"account": "4200", "credit": Decimal("1000"), "memo": "Penjualan"},
        ]
    return create_journal(
        tenant=tenant,
        date_value=date_value,
        description=description,
        lines=lines,
        user=user,
        **kwargs,
    )


def _opening_lines():
    return [
        {
            "account": "1100",
            "debit": Decimal("17000000"),
            "memo": "Kas",
            "support_reference": "BA-CUTOVER-01",
        },
        {
            "account": "1300",
            "debit": Decimal("3000000"),
            "memo": "Persediaan bahan",
            "support_reference": "BA-CUTOVER-01",
        },
        {
            "account": "3100",
            "credit": Decimal("20000000"),
            "memo": "Modal",
            "support_reference": "BA-CUTOVER-01",
        },
    ]


def test_ensure_ledger_menyiapkan_coa_mapping_periode_dan_isolasi_tenant(
    tenant, owner, plan
):
    status = ensure_ledger(tenant, user=owner)
    assert status["ready"] is True
    assert status["missing"] == []
    assert Account.objects.filter(tenant=tenant).count() == 44
    assert AccountMapping.objects.filter(tenant=tenant).count() == 29
    assert AccountingPeriod.objects.filter(tenant=tenant).count() == 12
    header = _account(tenant, "1000")
    assert header.is_postable is False
    assert _account(tenant, "1100").is_cash_account is True
    assert _account(tenant, "1100").parent_id == header.pk

    first_account = _account(tenant, "1100")
    ensure_ledger(tenant, user=owner)
    assert Account.objects.filter(tenant=tenant).count() == 44
    assert _account(tenant, "1100").pk == first_account.pk
    assert ledger_setup_status(tenant)["ready"] is True

    other = Tenant.objects.create(
        name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE
    )
    Membership.objects.create(user=owner, tenant=other, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=other, plan=plan, status=Subscription.Status.ACTIVE)
    ensure_ledger(other, user=owner)
    assert Account.objects.filter(tenant=other).count() == 44
    assert Account.objects.filter(tenant=tenant).count() == 44
    assert _account(other, "1100").pk != first_account.pk
    assert not AccountMapping.objects.filter(
        tenant=other, account=first_account
    ).exists()

    # Inisialisasi manual tetap hanya untuk owner.
    third = Tenant.objects.create(
        name="Tenant Ketiga", slug="tenant-ketiga", status=Tenant.Status.ACTIVE
    )
    with pytest.raises(PermissionError):
        initialize_tenant(third, user=owner)
    assert not Account.objects.filter(tenant=third).exists()


def test_pembuatan_posting_dan_pembalik_jurnal_serta_hak_owner(
    tenant, owner, make_member
):
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    ensure_ledger(tenant, user=owner)

    entry = _journal(
        tenant,
        description="Penjualan jamur",
        user=manager,
        status=JournalEntry.Status.DRAFT,
    )
    assert entry.status == JournalEntry.Status.DRAFT
    assert entry.number.startswith(f"JU-{_month_end().year}-")
    assert entry.total_debit == Decimal("1000")
    assert entry.total_credit == Decimal("1000")
    assert entry.lines.count() == 2

    with pytest.raises(PermissionError):
        post_journal(entry, user=manager)
    entry.refresh_from_db()
    assert entry.status == JournalEntry.Status.DRAFT

    posted = post_journal(entry, user=owner)
    assert posted.status == JournalEntry.Status.POSTED
    assert posted.posted_by == owner
    assert posted.posted_at is not None
    assert FinanceAuditLog.objects.filter(
        tenant=tenant, action=FinanceAuditLog.Action.POST, object_id=str(entry.pk)
    ).exists()

    with pytest.raises(ValidationError, match="tidak boleh dihapus"):
        entry.delete()

    with pytest.raises(PermissionError):
        reverse_journal(entry, user=manager, reason="Salah catat")
    rotation_date = _month_end()
    reversal = reverse_journal(
        entry, user=owner, reason="Salah catat", date_value=rotation_date
    )
    entry.refresh_from_db()
    assert entry.status == JournalEntry.Status.REVERSED
    assert reversal.status == JournalEntry.Status.POSTED
    assert reversal.reversal_of_id == entry.pk
    assert reversal.entry_type == JournalEntry.EntryType.REVERSAL
    assert "Pembalik" in reversal.description
    assert reversal.total_debit == Decimal("1000")
    assert reversal.lines.get(debit__gt=0).account.code == "4200"
    assert reversal.lines.get(credit__gt=0).account.code == "1100"
    assert entry.reversals.count() == 1
    assert FinanceAuditLog.objects.filter(
        tenant=tenant, action=FinanceAuditLog.Action.REVERSE, object_id=str(entry.pk)
    ).exists()

    again = reverse_journal(
        entry, user=owner, reason="Salah catat", date_value=rotation_date
    )
    assert again.pk == reversal.pk
    assert JournalEntry.objects.filter(tenant=tenant, reversal_of=entry).count() == 1

    draft = _journal(tenant, description="Draft tidak bisa dibalik", user=owner)
    with pytest.raises(ValidationError, match="posted"):
        reverse_journal(draft, user=owner, reason="Belum diposting", date_value=rotation_date)


def test_validasi_jurnal_dan_periode_tertutup(tenant, owner, make_member):
    manager = make_member("manajer2@hifa", Membership.Role.MANAGER)
    ensure_ledger(tenant, user=owner)

    with pytest.raises(ValidationError, match="harus sama"):
        _journal(
            tenant,
            lines=[
                {"account": "1100", "debit": Decimal("1000")},
                {"account": "4200", "credit": Decimal("900")},
            ],
        )
    with pytest.raises(ValidationError, match="header"):
        _journal(
            tenant,
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4200", "credit": Decimal("1000")},
            ],
        )
    with pytest.raises(ValidationError, match="tepat satu sisi"):
        _journal(
            tenant,
            lines=[
                {"account": "1100", "debit": Decimal("1000"), "credit": Decimal("1000")},
                {"account": "4200", "credit": Decimal("1000")},
            ],
        )
    with pytest.raises(ValidationError, match="minimal"):
        _journal(
            tenant,
            lines=[{"account": "1100", "debit": Decimal("1000")}],
        )

    period = AccountingPeriod.objects.get(
        tenant=tenant, period=_month_end().replace(day=1)
    )
    draft = _journal(tenant, description="Draft yang menghalangi tutup buku", user=owner)
    with pytest.raises(ValidationError, match="Masih ada jurnal draft"):
        close_period(period, user=owner)
    draft.delete()

    posted = _journal(tenant, description="Jurnal sah", user=owner)
    post_journal(posted, user=owner)
    with pytest.raises(PermissionError):
        close_period(period, user=manager)
    close_period(period, user=owner)
    period.refresh_from_db()
    assert period.status == AccountingPeriod.Status.CLOSED

    with pytest.raises(ValidationError, match="sudah ditutup"):
        _journal(tenant, description="Setelah tutup buku", user=owner)

    # Simulasikan draft yang tertinggal saat periode kemudian ditutup.
    AccountingPeriod.objects.filter(pk=period.pk).update(
        status=AccountingPeriod.Status.OPEN
    )
    stuck = _journal(tenant, description="Draft tertinggal", user=owner)
    AccountingPeriod.objects.filter(pk=period.pk).update(
        status=AccountingPeriod.Status.CLOSED
    )
    stuck.refresh_from_db()
    with pytest.raises(ValidationError, match="sudah ditutup"):
        post_journal(stuck, user=owner)


def test_workflow_saldo_awal_draft_setujui_posting_kunci(tenant, owner, make_member):
    manager = make_member("manajer3@hifa", Membership.Role.MANAGER)
    ensure_ledger(tenant, user=owner)
    cutover = _month_end()

    with pytest.raises(PermissionError):
        create_opening_batch(
            tenant, cutover_date=cutover, lines=_opening_lines(), user=manager
        )
    with pytest.raises(ValidationError, match="akhir bulan"):
        create_opening_batch(
            tenant,
            cutover_date=cutover.replace(day=cutover.day - 1),
            lines=_opening_lines(),
            user=owner,
        )
    bad_lines = _opening_lines()
    bad_lines[2]["account"] = "4200"
    with pytest.raises(ValidationError, match="neraca"):
        create_opening_batch(
            tenant, cutover_date=cutover, lines=bad_lines, user=owner
        )
    missing_support = _opening_lines()
    missing_support[0]["support_reference"] = ""
    with pytest.raises(ValidationError, match="referensi"):
        create_opening_batch(
            tenant, cutover_date=cutover, lines=missing_support, user=owner
        )
    unbalanced = _opening_lines()
    unbalanced[0]["debit"] = Decimal("1000000")
    with pytest.raises(ValidationError, match="seimbang|sama"):
        create_opening_batch(
            tenant, cutover_date=cutover, lines=unbalanced, user=owner
        )

    batch = create_opening_batch(
        tenant,
        cutover_date=cutover,
        lines=_opening_lines(),
        notes="Migrasi pembukuan",
        user=owner,
    )
    assert batch.status == OpeningBalanceBatch.Status.DRAFT
    assert batch.total_debit == Decimal("20000000")
    assert batch.is_balanced is True
    with pytest.raises(ValidationError, match="sudah memiliki batch"):
        create_opening_batch(
            tenant, cutover_date=cutover, lines=_opening_lines(), user=owner
        )

    # Jurnal operasional belum boleh dibuat sebelum saldo awal terkunci.
    with pytest.raises(ValidationError, match="disetujui, diposting, dan dikunci"):
        _journal(tenant, description="Belum boleh", user=owner)

    with pytest.raises(PermissionError):
        approve_opening_batch(batch, user=manager)
    approved = approve_opening_batch(batch, user=owner)
    assert approved.status == OpeningBalanceBatch.Status.APPROVED
    assert approved.approved_by == owner
    assert approved.approved_at is not None

    with pytest.raises(PermissionError):
        post_opening_batch(batch, user=manager)
    posted = post_opening_batch(batch, user=owner)
    assert posted.status == OpeningBalanceBatch.Status.POSTED
    assert posted.journal is not None
    assert posted.journal.status == JournalEntry.Status.POSTED
    assert posted.journal.entry_type == JournalEntry.EntryType.OPENING
    assert posted.journal.total_debit == Decimal("20000000")
    assert posted.journal.total_credit == Decimal("20000000")

    with pytest.raises(ValidationError, match="disetujui, diposting, dan dikunci"):
        _journal(tenant, description="Masih terkunci", user=owner)
    with pytest.raises(PermissionError):
        lock_opening_batch(batch, user=manager)
    locked = lock_opening_batch(batch, user=owner)
    assert locked.status == OpeningBalanceBatch.Status.LOCKED
    assert locked.locked_at is not None

    operational = _journal(tenant, description="Setelah saldo awal", user=owner)
    assert operational.status == JournalEntry.Status.DRAFT
    post_journal(operational, user=owner)
    operational.refresh_from_db()
    assert operational.status == JournalEntry.Status.POSTED

    with pytest.raises(ValidationError, match="draft"):
        delete_opening_batch(locked, user=owner)
    with pytest.raises(ValidationError, match="tidak bisa dibalik"):
        reverse_journal(
            posted.journal, user=owner, reason="Coba balik", date_value=cutover
        )

    # Draft yang belum disetujui boleh dihapus lalu dibuat ulang.
    other = Tenant.objects.create(
        name="Tenant Draft", slug="tenant-draft", status=Tenant.Status.ACTIVE
    )
    Membership.objects.create(user=owner, tenant=other, role=Membership.Role.OWNER)
    Subscription.objects.create(
        tenant=other, plan=tenant.current_subscription.plan, status=Subscription.Status.ACTIVE
    )
    ensure_ledger(other, user=owner)
    draft_batch = create_opening_batch(
        other, cutover_date=cutover, lines=_opening_lines(), user=owner
    )
    delete_opening_batch(draft_batch, user=owner)
    assert not OpeningBalanceBatch.objects.filter(tenant=other).exists()


def test_laporan_trial_balance_laba_rugi_neraca_dan_buku_besar(tenant, owner):
    ensure_ledger(tenant, user=owner)
    cutover = _month_end()
    batch = create_opening_batch(
        tenant, cutover_date=cutover, lines=_opening_lines(), user=owner
    )
    approve_opening_batch(batch, user=owner)
    post_opening_batch(batch, user=owner)
    lock_opening_batch(batch, user=owner)

    revenue = _journal(
        tenant,
        description="Penjualan jamur segar",
        user=owner,
        lines=[
            {"account": "1100", "debit": Decimal("5000000")},
            {"account": "4200", "credit": Decimal("5000000")},
        ],
    )
    post_journal(revenue, user=owner)
    cogs = _journal(
        tenant,
        description="HPP jamur segar",
        user=owner,
        lines=[
            {"account": "5200", "debit": Decimal("1000000")},
            {"account": "1300", "credit": Decimal("1000000")},
        ],
    )
    post_journal(cogs, user=owner)
    expense = _journal(
        tenant,
        description="Listrik kumbung",
        user=owner,
        lines=[
            {"account": "6110", "debit": Decimal("500000")},
            {"account": "1100", "credit": Decimal("500000")},
        ],
    )
    post_journal(expense, user=owner)

    trial = trial_balance(tenant, cutover)
    assert trial["is_balanced"] is True
    assert trial["total_debit"] == trial["total_credit"] == Decimal("25000000")
    rows = {row.account.code: row for row in trial["rows"]}
    assert rows["1100"].debit_balance == Decimal("21500000")
    assert rows["1300"].debit_balance == Decimal("2000000")
    assert rows["4200"].credit_balance == Decimal("5000000")
    assert rows["3100"].credit_balance == Decimal("20000000")

    start = date(cutover.year, 1, 1)
    income = income_statement(tenant, start, cutover)
    assert income["revenue_total"] == Decimal("5000000")
    assert income["cogs_total"] == Decimal("1000000")
    assert income["expense_total"] == Decimal("500000")
    assert income["gross_profit"] == Decimal("4000000")
    assert income["net_profit"] == Decimal("3500000")
    labels = [group["label"] for group in income["groups"]]
    assert labels == ["Pendapatan", "Harga pokok penjualan", "Beban usaha"]

    sheet = balance_sheet(tenant, cutover)
    assert sheet["is_balanced"] is True
    assert sheet["total_assets"] == Decimal("23500000")
    assert sheet["total_liabilities"] == Decimal("0")
    assert sheet["current_profit"] == Decimal("3500000")
    assert sheet["total_equity"] == Decimal("23500000")
    assert sheet["total_liabilities_equity"] == Decimal("23500000")

    cash_ledger = ledger(tenant, _account(tenant, "1100"), start, cutover)
    assert cash_ledger["opening"] == Decimal("0")
    assert cash_ledger["closing"] == Decimal("21500000")
    assert len(cash_ledger["rows"]) == 3
    balances = [row["balance"] for row in cash_ledger["rows"]]
    assert balances == [
        Decimal("17000000"),
        Decimal("22000000"),
        Decimal("21500000"),
    ]

    zero_ledger = ledger(tenant, _account(tenant, "1110"), start, cutover)
    assert zero_ledger["rows"] == []
    assert zero_ledger["closing"] == Decimal("0")

def test_ensure_ledger_memperbaiki_tanpa_mapping_tumpang_tindih(tenant, owner):
    """Ledger yang di-seed tahun sebelumnya boleh diperbaiki otomatis.

    Regresi: initialize_tenant ulang di tahun baru dulu mencoba membuat mapping
    effective_from tahun berjalan yang menumpang tindih dengan mapping
    open-ended tahun sebelumnya, sehingga ensure_ledger gagal dengan
    "Rentang mapping tumpang tindih dengan mapping lain."
    """
    initialize_tenant(tenant, user=owner, start_date=date(2026, 6, 1))
    setting = FinanceSetting.objects.get(tenant=tenant)
    setting.finance_start_date = None
    setting.save(update_fields=["finance_start_date"])

    status = ensure_ledger(tenant, user=owner)

    assert status["ready"] is True
    mappings = AccountMapping.objects.filter(tenant=tenant)
    keys = list(mappings.values_list("key", flat=True))
    assert len(keys) == len(set(keys))
    assert all(mapping.effective_from == date(2026, 1, 1) for mapping in mappings)
