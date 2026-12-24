from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

import finance.posting as posting
from finance.models import (
    Account,
    AccountingPeriod,
    AccountMapping,
    JournalEntry,
)
from finance.posting import post_sales_invoice, post_sales_payment
from finance.services import close_period, initialize_tenant
from tenancy.models import Membership

pytestmark = pytest.mark.django_db


def _date(month, day):
    return date(timezone.localdate().year, month, day)


def _setup(tenant, owner, *, start_date=None):
    initialize_tenant(
        tenant,
        user=owner,
        start_date=start_date or date(timezone.localdate().year, 1, 1),
    )


def _invoice(tenant, user, **overrides):
    payload = {
        "tenant": tenant,
        "invoice_id": 101,
        "invoice_number": "INV-001",
        "invoice_date": _date(6, 15),
        "total": Decimal("1000000.00"),
        "revenue_by_type": {
            "baglog": Decimal("600000.00"),
            "bibit": Decimal("400000.00"),
        },
        "cogs_by_type": {
            "baglog": Decimal("333.335"),
            "bibit": Decimal("123.455"),
        },
        "customer_id": 7,
        "customer_name": "Pelanggan A",
        "user": user,
    }
    payload.update(overrides)
    return post_sales_invoice(**payload)


def _lines_by_code(entry):
    return {line.account.code: line for line in entry.lines.select_related("account")}


def test_initialize_tenant_menyiapkan_akun_dan_mapping_penjualan_baru(tenant, owner):
    _setup(tenant, owner)

    expected_accounts = {
        "4300": (
            "Penjualan Bibit",
            Account.Type.REVENUE,
            Account.NormalBalance.CREDIT,
            "4000",
            Account.ReportGroup.REVENUE,
        ),
        "4400": (
            "Penjualan Bahan Baku",
            Account.Type.REVENUE,
            Account.NormalBalance.CREDIT,
            "4000",
            Account.ReportGroup.REVENUE,
        ),
        "5300": (
            "HPP Bibit",
            Account.Type.COGS,
            Account.NormalBalance.DEBIT,
            "5000",
            Account.ReportGroup.COGS,
        ),
        "5400": (
            "HPP Bahan Baku",
            Account.Type.COGS,
            Account.NormalBalance.DEBIT,
            "5000",
            Account.ReportGroup.COGS,
        ),
    }
    for code, (name, account_type, balance, parent_code, group) in expected_accounts.items():
        account = Account.objects.get(tenant=tenant, code=code)
        assert account.name == name
        assert account.account_type == account_type
        assert account.normal_balance == balance
        assert account.parent.code == parent_code
        assert account.report_group == group
        assert account.is_postable is True
        assert account.is_cash_account is False

    expected_mappings = {
        "SALES_REVENUE_BIBIT": "4300",
        "SALES_REVENUE_MATERIAL": "4400",
        "COGS_BIBIT": "5300",
        "COGS_MATERIAL": "5400",
    }
    for key, code in expected_mappings.items():
        mapping = AccountMapping.objects.get(tenant=tenant, key=key)
        assert mapping.account.code == code
        assert mapping.effective_from == date(timezone.localdate().year, 1, 1)


def test_post_sales_invoice_multi_produk_diposting_owner(tenant, owner):
    _setup(tenant, owner)

    entry = _invoice(tenant, owner)

    assert entry is not None
    assert entry.status == JournalEntry.Status.POSTED
    assert entry.entry_type == JournalEntry.EntryType.SALES
    assert entry.source_module == "sales"
    assert entry.source_type == "sales_invoice"
    assert entry.source_id == "101"
    assert entry.source_key == "sales_invoice:101"
    assert entry.party_type == "customer"
    assert entry.party_id == "7"
    assert entry.party_name == "Pelanggan A"
    assert entry.date == _date(6, 15)
    assert entry.description == "Penjualan baglog, bibit INV-001 · Pelanggan A"

    lines = _lines_by_code(entry)
    assert set(lines) == {"1200", "4100", "4300", "5100", "1320", "5300", "1300"}
    assert lines["1200"].debit == Decimal("1000000.00")
    assert lines["1200"].credit == Decimal("0")
    assert lines["1200"].memo == "Piutang penjualan"
    assert lines["1200"].cost_center == "sales"
    assert lines["4100"].credit == Decimal("600000.00")
    assert lines["4100"].memo == "Pendapatan baglog"
    assert lines["4300"].credit == Decimal("400000.00")
    assert lines["4300"].memo == "Pendapatan bibit"
    assert lines["5100"].debit == Decimal("333.34")
    assert lines["5100"].memo == "HPP baglog"
    assert lines["1320"].credit == Decimal("333.34")
    assert lines["1320"].memo == "Persediaan baglog"
    assert lines["5300"].debit == Decimal("123.46")
    assert lines["5300"].memo == "HPP bibit"
    assert lines["1300"].credit == Decimal("123.46")
    assert lines["1300"].memo == "Persediaan bibit"
    assert all(line.cost_center == "sales" for line in lines.values())
    assert entry.total_debit == entry.total_credit == Decimal("1000456.80")


def test_post_sales_invoice_mengikuti_mapping_akun_tenant(tenant, owner):
    _setup(tenant, owner)
    mapping = AccountMapping.objects.get(tenant=tenant, key="SALES_REVENUE_BIBIT")
    mapping.account = Account.objects.get(tenant=tenant, code="4400")
    mapping.full_clean()
    mapping.save()

    entry = _invoice(
        tenant,
        owner,
        invoice_id=105,
        invoice_number="INV-005",
        total=Decimal("400000.00"),
        revenue_by_type={"bibit": Decimal("400000.00")},
        cogs_by_type={},
    )

    lines = _lines_by_code(entry)
    assert set(lines) == {"1200", "4400"}
    assert lines["4400"].credit == Decimal("400000.00")


@pytest.mark.parametrize("role", [Membership.Role.ADMIN, Membership.Role.MANAGER])
def test_post_sales_invoice_dan_payment_peran_non_owner_draft(
    tenant, owner, make_member, role
):
    _setup(tenant, owner)
    user = make_member(f"{role}@hifa", role)

    invoice = _invoice(tenant, user, invoice_id=201, invoice_number="INV-201")
    assert invoice.status == JournalEntry.Status.DRAFT
    assert invoice.posted_by is None

    payment = post_sales_payment(
        tenant=tenant,
        payment_id=301,
        invoice_number="INV-201",
        payment_date=_date(6, 20),
        amount=Decimal("250000.00"),
        customer_id=7,
        customer_name="Pelanggan A",
        user=user,
    )
    assert payment.status == JournalEntry.Status.DRAFT
    assert payment.posted_by is None


def test_post_sales_invoice_idempoten(tenant, owner):
    _setup(tenant, owner)

    first = _invoice(tenant, owner)
    second = _invoice(tenant, owner)

    assert second.pk == first.pk
    assert (
        JournalEntry.objects.filter(
            tenant=tenant, source_key="sales_invoice:101"
        ).count()
        == 1
    )
    assert second.lines.count() == first.lines.count()


def test_posting_penjualan_mengembalikan_none_bila_finance_nonaktif(
    tenant, owner, features
):
    features["finance"].is_active = False
    features["finance"].save(update_fields=["is_active"])

    assert _invoice(tenant, owner) is None
    assert (
        post_sales_payment(
            tenant=tenant,
            payment_id=55,
            invoice_number="INV-001",
            payment_date=_date(6, 20),
            amount=Decimal("500000.00"),
            user=owner,
        )
        is None
    )
    assert not JournalEntry.objects.filter(tenant=tenant).exists()


def test_post_sales_invoice_mapping_hilang_menghasilkan_value_error(
    tenant, owner, monkeypatch
):
    _setup(tenant, owner)
    AccountMapping.objects.filter(tenant=tenant, key="SALES_REVENUE_BIBIT").delete()
    monkeypatch.setattr(
        posting, "ensure_ledger", lambda tenant, user=None: {"ready": True}
    )

    with pytest.raises(
        ValueError, match="Jurnal penjualan gagal dibuat:.*SALES_REVENUE_BIBIT"
    ):
        _invoice(tenant, owner, invoice_id=102, invoice_number="INV-002")

    assert not JournalEntry.objects.filter(tenant=tenant).exists()


def test_post_sales_invoice_validasi_total_dan_pendapatan(tenant, owner):
    _setup(tenant, owner)

    with pytest.raises(
        ValueError,
        match="Jurnal penjualan gagal dibuat: Rincian pendapatan tidak sama dengan total tagihan.",
    ):
        _invoice(
            tenant,
            owner,
            total=Decimal("1000000.00"),
            revenue_by_type={"baglog": Decimal("900000.00")},
            cogs_by_type={},
        )

    with pytest.raises(
        ValueError, match="Jurnal penjualan gagal dibuat: Total tagihan harus lebih besar dari nol."
    ):
        _invoice(
            tenant,
            owner,
            total=Decimal("0"),
            revenue_by_type={},
            cogs_by_type={},
        )

    assert not JournalEntry.objects.filter(tenant=tenant).exists()


def test_posting_tanggal_sebelum_finance_start_difloor_dengan_catatan(tenant, owner):
    start_date = _date(2, 1)
    _setup(tenant, owner, start_date=start_date)

    invoice = _invoice(
        tenant,
        owner,
        invoice_id=103,
        invoice_number="INV-FLOOR",
        invoice_date=_date(1, 15),
        total=Decimal("100000.00"),
        revenue_by_type={"baglog": Decimal("100000.00")},
        cogs_by_type={},
        memo="Pesanan SO-1",
    )
    assert invoice.date == start_date
    assert invoice.description == (
        "Penjualan baglog INV-FLOOR · Pelanggan A "
        "(diakui saat mulai buku besar) — Pesanan SO-1"
    )

    payment = post_sales_payment(
        tenant=tenant,
        payment_id=56,
        invoice_number="INV-FLOOR",
        payment_date=_date(1, 20),
        amount=Decimal("50000.00"),
        user=owner,
    )
    assert payment.date == start_date
    assert payment.description == (
        "Pembayaran tagihan INV-FLOOR (diakui saat mulai buku besar)"
    )
    assert payment.party_type == ""
    assert payment.party_id == ""
    assert payment.party_name == ""


def test_post_sales_payment_kas_dan_piutang_diposting_owner(tenant, owner):
    _setup(tenant, owner)

    payment = post_sales_payment(
        tenant=tenant,
        payment_id=55,
        invoice_number="INV-001",
        payment_date=_date(6, 20),
        amount=Decimal("500000.00"),
        customer_id=7,
        customer_name="Pelanggan A",
        user=owner,
    )

    assert payment.status == JournalEntry.Status.POSTED
    assert payment.entry_type == JournalEntry.EntryType.SALES
    assert payment.source_module == "sales"
    assert payment.source_type == "sales_payment"
    assert payment.source_id == "55"
    assert payment.source_key == "sales_payment:55"
    assert payment.party_type == "customer"
    assert payment.party_id == "7"
    assert payment.party_name == "Pelanggan A"
    assert payment.date == _date(6, 20)
    assert payment.description == "Pembayaran tagihan INV-001"

    lines = _lines_by_code(payment)
    assert set(lines) == {"1100", "1200"}
    assert lines["1100"].debit == Decimal("500000.00")
    assert lines["1100"].credit == Decimal("0")
    assert lines["1100"].memo == "Kas diterima"
    assert lines["1100"].cost_center == "sales"
    assert lines["1200"].credit == Decimal("500000.00")
    assert lines["1200"].debit == Decimal("0")
    assert lines["1200"].memo == "Pelunasan piutang"
    assert lines["1200"].cost_center == "sales"
    assert payment.total_debit == payment.total_credit == Decimal("500000.00")

    again = post_sales_payment(
        tenant=tenant,
        payment_id=55,
        invoice_number="INV-001",
        payment_date=_date(6, 20),
        amount=Decimal("500000.00"),
        customer_id=7,
        customer_name="Pelanggan A",
        user=owner,
    )
    assert again.pk == payment.pk
    assert (
        JournalEntry.objects.filter(
            tenant=tenant, source_key="sales_payment:55"
        ).count()
        == 1
    )


def test_post_sales_payment_error_dibungkus_dan_tanpa_jurnal(tenant, owner):
    _setup(tenant, owner)
    period = AccountingPeriod.objects.get(tenant=tenant, period=_date(6, 1))
    close_period(period, user=owner)

    with pytest.raises(
        ValueError, match="Jurnal pembayaran penjualan gagal dibuat:.*sudah ditutup"
    ):
        post_sales_payment(
            tenant=tenant,
            payment_id=57,
            invoice_number="INV-001",
            payment_date=_date(6, 20),
            amount=Decimal("500000.00"),
            user=owner,
        )

    assert not JournalEntry.objects.filter(tenant=tenant).exists()
