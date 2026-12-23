from calendar import monthrange
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from finance.models import (
    Account,
    FinanceAuditLog,
    JournalEntry,
    OpeningBalanceBatch,
)
from finance.services import (
    approve_opening_batch,
    create_journal,
    create_opening_batch,
    ensure_ledger,
    lock_opening_batch,
    post_journal,
    post_opening_batch,
)
from tenancy.models import Membership, Subscription, Tenant

pytestmark = pytest.mark.django_db


def _month_end(day=None):
    day = day or timezone.localdate()
    return date(day.year, day.month, monthrange(day.year, day.month)[1])


def _account(tenant, code):
    return Account.objects.get(tenant=tenant, code=code)


def _opening_lines():
    return [
        {
            "account": "1100",
            "debit": Decimal("17000000"),
            "memo": "Kas",
            "support_reference": "BA-01",
        },
        {
            "account": "1300",
            "debit": Decimal("3000000"),
            "memo": "Persediaan",
            "support_reference": "BA-01",
        },
        {
            "account": "3100",
            "credit": Decimal("20000000"),
            "memo": "Modal",
            "support_reference": "BA-01",
        },
    ]


def _seed_locked_opening(tenant, owner):
    ensure_ledger(tenant, user=owner)
    batch = create_opening_batch(
        tenant, cutover_date=_month_end(), lines=_opening_lines(), user=owner
    )
    approve_opening_batch(batch, user=owner)
    post_opening_batch(batch, user=owner)
    lock_opening_batch(batch, user=owner)
    batch.refresh_from_db()
    return batch


def _seed_journal(tenant, owner, *, description="Penjualan jamur segar"):
    entry = create_journal(
        tenant=tenant,
        date_value=_month_end(),
        description=description,
        lines=[
            {"account": "1100", "debit": Decimal("5000000"), "memo": "Kas"},
            {"account": "4200", "credit": Decimal("5000000"), "memo": "Penjualan"},
        ],
        user=owner,
    )
    post_journal(entry, user=owner)
    entry.refresh_from_db()
    return entry


def test_halaman_keuangan_dan_auto_setup_buku_besar(client, tenant, owner):
    client.force_login(owner)
    assert not Account.objects.filter(tenant=tenant).exists()

    response = client.get(reverse("finance-dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Keuangan" in html
    assert "Kas &amp; bank" in html
    assert "Piutang usaha" in html
    assert "Utang usaha" in html
    assert "Laba periode berjalan" in html
    assert Account.objects.filter(tenant=tenant).count() == 40

    # Permintaan berulang tidak menggandakan COA/mapping/periode.
    assert client.get(reverse("finance-dashboard")).status_code == 200
    assert Account.objects.filter(tenant=tenant).count() == 40

    response = client.get(reverse("finance-accounts"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Bagan Akun (COA)" in html
    assert "filter-form" in html
    assert "Persediaan Bahan Baku" in html
    assert "Edit" in html

    response = client.get(reverse("finance-accounts"), {"q": "Kas"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "1100" in html
    assert "Persediaan Bahan Baku" not in html

    response = client.get(reverse("finance-journals"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Jurnal Umum" in html
    assert "filter-form" in html
    assert "Jurnal baru" in html

    response = client.get(reverse("finance-journal-create"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Jurnal Baru" in html
    assert 'data-open-on-load="true"' in html
    assert 'data-angka="uang"' in html
    assert 'name="account_8"' in html
    assert "Simpan draft" in html

    response = client.get(reverse("finance-opening"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Saldo Awal" in html
    assert 'data-open-on-load="true"' in html
    assert 'data-angka="uang"' in html
    assert "Penjualan Jamur Segar" not in html
    assert "Persediaan Bahan Baku" in html

    for name, marker in (
        ("finance-report-trial", "Neraca Saldo"),
        ("finance-report-income", "Laba Rugi"),
        ("finance-report-balance", "Neraca"),
        ("finance-report-ledger", "Buku Besar"),
    ):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert marker in html
        assert "filter-form" in html
    ledger_html = client.get(reverse("finance-report-ledger")).content.decode()
    assert "Mutasi akun 1100" in ledger_html
    assert "Saldo awal" in ledger_html


def test_laporan_dan_dashboard_menampilkan_angka_setelah_transaksi(
    client, tenant, owner
):
    batch = _seed_locked_opening(tenant, owner)
    revenue = _seed_journal(tenant, owner)
    cogs = create_journal(
        tenant=tenant,
        date_value=_month_end(),
        description="HPP jamur segar",
        lines=[
            {"account": "5200", "debit": Decimal("1000000")},
            {"account": "1300", "credit": Decimal("1000000")},
        ],
        user=owner,
    )
    post_journal(cogs, user=owner)
    expense = create_journal(
        tenant=tenant,
        date_value=_month_end(),
        description="Listrik kumbung",
        lines=[
            {"account": "6110", "debit": Decimal("500000")},
            {"account": "1100", "credit": Decimal("500000")},
        ],
        user=owner,
    )
    post_journal(expense, user=owner)
    client.force_login(owner)

    response = client.get(reverse("finance-dashboard"), {"as_of": _month_end().isoformat()})
    assert response.status_code == 200
    html = response.content.decode()
    assert "21.500.000" in html
    assert "3.500.000" in html
    assert revenue.number in client.get(reverse("finance-journal-detail", args=[revenue.pk])).content.decode()

    trial = client.get(reverse("finance-report-trial"), {"as_of": _month_end().isoformat()})
    assert trial.status_code == 200
    trial_html = trial.content.decode()
    assert "25.000.000" in trial_html
    assert "Seimbang" in trial_html

    income = client.get(
        reverse("finance-report-income"),
        {"start": date(_month_end().year, 1, 1).isoformat(), "end": _month_end().isoformat()},
    )
    assert income.status_code == 200
    income_html = income.content.decode()
    assert "5.000.000" in income_html
    assert "3.500.000" in income_html
    assert "Laba bersih" in income_html

    sheet = client.get(reverse("finance-report-balance"), {"as_of": _month_end().isoformat()})
    assert sheet.status_code == 200
    sheet_html = sheet.content.decode()
    assert "23.500.000" in sheet_html
    assert "Seimbang" in sheet_html

    ledger_response = client.get(
        reverse("finance-report-ledger"),
        {
            "account": _account(tenant, "1100").pk,
            "start": date(_month_end().year, 1, 1).isoformat(),
            "end": _month_end().isoformat(),
        },
    )
    assert ledger_response.status_code == 200
    ledger_html = ledger_response.content.decode()
    assert revenue.number in ledger_html
    assert "21.500.000" in ledger_html
    assert batch.journal.number in ledger_html


def test_fitur_keuangan_nonaktif_ditolak(client, tenant, owner, features):
    ensure_ledger(tenant, user=owner)
    client.force_login(owner)
    features["finance"].is_active = False
    features["finance"].save(update_fields=["is_active"])
    urls = [
        reverse("finance-dashboard"),
        reverse("finance-accounts"),
        reverse("finance-journals"),
        reverse("finance-journal-create"),
        reverse("finance-opening"),
        reverse("finance-report-trial"),
        reverse("finance-report-income"),
        reverse("finance-report-balance"),
        reverse("finance-report-ledger"),
    ]
    for url in urls:
        assert client.get(url).status_code == 403, url
    assert client.post(reverse("finance-opening-create"), {}).status_code == 403


def test_hak_akses_keuangan_operator_manajer_dan_owner(
    client, tenant, owner, make_member
):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    ensure_ledger(tenant, user=owner)

    client.force_login(operator)
    for name in (
        "finance-dashboard",
        "finance-accounts",
        "finance-journals",
        "finance-opening",
        "finance-report-trial",
        "finance-report-income",
        "finance-report-balance",
        "finance-report-ledger",
    ):
        assert client.get(reverse(name)).status_code == 200, name
    assert client.get(reverse("finance-journal-create")).status_code == 403
    assert client.post(reverse("finance-journal-create"), {}).status_code == 403
    account = _account(tenant, "1100")
    assert client.get(reverse("finance-account-edit", args=[account.pk])).status_code == 403
    assert client.post(
        reverse("finance-account-edit", args=[account.pk]),
        {"name": "Kas Ubah", "report_group": "current_asset", "is_active": "on"},
    ).status_code == 403
    assert client.post(reverse("finance-opening-create"), {}).status_code == 403

    client.force_login(manager)
    response = client.get(reverse("finance-journal-create"))
    assert response.status_code == 200
    response = client.post(
        reverse("finance-journal-create"),
        {
            "date": _month_end().isoformat(),
            "description": "Jurnal manajer",
            "account_1": _account(tenant, "1100").pk,
            "debit_1": "10.000",
            "account_2": _account(tenant, "4200").pk,
            "credit_2": "10.000",
        },
    )
    assert response.status_code == 302
    entry = JournalEntry.objects.get(tenant=tenant, description="Jurnal manajer")
    assert entry.status == JournalEntry.Status.DRAFT
    assert entry.total_debit == Decimal("10000")
    assert client.post(reverse("finance-journal-post", args=[entry.pk])).status_code == 403
    assert client.post(
        reverse("finance-journal-reverse", args=[entry.pk]),
        {"date": _month_end().isoformat(), "reason": "Coba"},
    ).status_code == 403
    assert client.get(reverse("finance-account-edit", args=[account.pk])).status_code == 403
    assert client.post(reverse("finance-opening-create"), {}).status_code == 403

    detail = client.get(reverse("finance-journal-detail", args=[entry.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert "hanya dapat diposting oleh owner tenant" in detail_html
    assert "Posting jurnal" not in detail_html

    client.force_login(owner)
    response = client.get(reverse("finance-account-edit", args=[account.pk]))
    assert response.status_code == 200
    assert "operational-form-modal" in response.content.decode()
    response = client.post(
        reverse("finance-account-edit", args=[account.pk]),
        {"name": "Kas Utama", "report_group": "current_asset", "is_active": "on"},
    )
    assert response.status_code == 302
    account.refresh_from_db()
    assert account.name == "Kas Utama"
    assert FinanceAuditLog.objects.filter(
        tenant=tenant, action=FinanceAuditLog.Action.UPDATE, object_id=str(account.pk)
    ).exists()

    header = _account(tenant, "1000")
    response = client.post(
        reverse("finance-account-edit", args=[header.pk]),
        {"name": "Aset Ubah", "report_group": "", "is_active": "on"},
    )
    assert response.status_code == 302
    header.refresh_from_db()
    assert header.name == "Aset"


def test_alur_jurnal_lewat_ui_dan_validasi_modal(client, tenant, owner):
    ensure_ledger(tenant, user=owner)
    client.force_login(owner)
    cash = _account(tenant, "1100")
    revenue = _account(tenant, "4200")

    # Tidak seimbang: modal dibuka kembali, nilai dipertahankan, error tampil sebagai toast.
    response = client.post(
        reverse("finance-journal-create"),
        {
            "date": _month_end().isoformat(),
            "description": "Jurnal tidak seimbang",
            "account_1": cash.pk,
            "debit_1": "10.000",
            "account_2": revenue.pk,
            "credit_2": "9.000",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-open-on-load="true"' in html
    assert "Jurnal tidak seimbang" in html
    assert "10.000" in html
    assert "Total debit dan kredit harus sama" in html
    assert 'data-toast-tone="danger"' in html
    assert not JournalEntry.objects.filter(tenant=tenant).exists()

    # Format angka tidak valid ditolak tanpa error 500.
    response = client.post(
        reverse("finance-journal-create"),
        {
            "date": _month_end().isoformat(),
            "description": "Angka salah",
            "account_1": cash.pk,
            "debit_1": "abc",
            "account_2": revenue.pk,
            "credit_2": "10.000",
        },
    )
    assert response.status_code == 200
    assert "format angka tidak valid" in response.content.decode()

    response = client.post(
        reverse("finance-journal-create"),
        {
            "date": _month_end().isoformat(),
            "description": "Penjualan via UI",
            "account_1": cash.pk,
            "debit_1": "15.000",
            "memo_1": "Kas masuk",
            "cost_center_1": "sales",
            "account_2": revenue.pk,
            "credit_2": "15.000",
            "memo_2": "Penjualan segar",
            "support_reference_1": "tidak-dipakai",
        },
    )
    assert response.status_code == 302
    entry = JournalEntry.objects.get(tenant=tenant, description="Penjualan via UI")
    assert entry.status == JournalEntry.Status.DRAFT
    assert entry.total_debit == Decimal("15000")
    assert entry.lines.get(debit__gt=0).cost_center == "sales"

    detail = client.get(reverse("finance-journal-detail", args=[entry.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert entry.number in detail_html
    assert "Posting jurnal" in detail_html
    assert "Penjualan segar" in detail_html

    response = client.post(reverse("finance-journal-post", args=[entry.pk]), follow=True)
    assert response.status_code == 200
    assert "diposting" in response.content.decode()
    entry.refresh_from_db()
    assert entry.status == JournalEntry.Status.POSTED
    detail_html = client.get(reverse("finance-journal-detail", args=[entry.pk])).content.decode()
    assert "Buat pembalik" in detail_html
    assert "Posting jurnal" not in detail_html

    response = client.post(
        reverse("finance-journal-reverse", args=[entry.pk]),
        {"date": "", "reason": ""},
    )
    assert response.status_code == 302
    entry.refresh_from_db()
    assert entry.status == JournalEntry.Status.POSTED
    assert entry.reversals.count() == 0

    response = client.post(
        reverse("finance-journal-reverse", args=[entry.pk]),
        {"date": _month_end().isoformat(), "reason": "Salah akun"},
        follow=True,
    )
    assert response.status_code == 200
    entry.refresh_from_db()
    assert entry.status == JournalEntry.Status.REVERSED
    reversal = entry.reversals.get()
    assert reversal.status == JournalEntry.Status.POSTED
    detail_html = client.get(reverse("finance-journal-detail", args=[entry.pk])).content.decode()
    assert reversal.number in detail_html
    assert "Dibalik" in detail_html


def test_alur_saldo_awal_lewat_ui(client, tenant, owner, make_member):
    manager = make_member("manajer-saldo@hifa", Membership.Role.MANAGER)
    ensure_ledger(tenant, user=owner)
    client.force_login(owner)
    cash = _account(tenant, "1100")
    inventory = _account(tenant, "1300")
    equity = _account(tenant, "3100")
    revenue = _account(tenant, "4200")

    # Tanggal belum akhir bulan ditolak dan modal dibuka kembali.
    response = client.post(
        reverse("finance-opening-create"),
        {
            "cutover_date": _month_end().replace(day=15).isoformat(),
            "notes": "Coba",
            "account_1": cash.pk,
            "debit_1": "17.000.000",
            "support_reference_1": "BA-01",
            "account_2": equity.pk,
            "credit_2": "17.000.000",
            "support_reference_2": "BA-01",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-open-on-load="true"' in html
    assert "Tanggal cutover harus akhir bulan" in html
    assert not OpeningBalanceBatch.objects.filter(tenant=tenant).exists()

    # Referensi pendukung wajib.
    response = client.post(
        reverse("finance-opening-create"),
        {
            "cutover_date": _month_end().isoformat(),
            "notes": "",
            "account_1": cash.pk,
            "debit_1": "17.000.000",
            "account_2": equity.pk,
            "credit_2": "17.000.000",
            "support_reference_2": "BA-01",
        },
    )
    assert response.status_code == 200
    assert "referensi pendukung wajib diisi" in response.content.decode()
    assert not OpeningBalanceBatch.objects.filter(tenant=tenant).exists()

    # Akun laba rugi ditolak untuk saldo awal.
    response = client.post(
        reverse("finance-opening-create"),
        {
            "cutover_date": _month_end().isoformat(),
            "notes": "",
            "account_1": cash.pk,
            "debit_1": "17.000.000",
            "support_reference_1": "BA-01",
            "account_2": revenue.pk,
            "credit_2": "17.000.000",
            "support_reference_2": "BA-01",
        },
    )
    assert response.status_code == 200
    assert "saldo awal hanya untuk akun neraca" in response.content.decode().lower()

    response = client.post(
        reverse("finance-opening-create"),
        {
            "cutover_date": _month_end().isoformat(),
            "notes": "Migrasi dari pembukuan lama",
            "account_1": cash.pk,
            "debit_1": "17.000.000",
            "support_reference_1": "BA-01",
            "memo_1": "Kas",
            "account_2": inventory.pk,
            "debit_2": "3.000.000",
            "support_reference_2": "BA-01",
            "memo_2": "Persediaan",
            "account_3": equity.pk,
            "credit_3": "20.000.000",
            "support_reference_3": "BA-01",
            "memo_3": "Modal",
        },
    )
    assert response.status_code == 302
    batch = OpeningBalanceBatch.objects.get(tenant=tenant)
    assert batch.status == OpeningBalanceBatch.Status.DRAFT
    assert batch.lines.count() == 3
    assert batch.total_debit == Decimal("20000000")

    detail = client.get(reverse("finance-opening"))
    assert detail.status_code == 200
    html = detail.content.decode()
    assert "Cutover" in html
    assert "Setujui saldo awal" in html
    assert "Hapus draft" in html
    assert "BA-01" in html
    assert "20.000.000" in html

    # Batch kedua ditolak.
    response = client.post(
        reverse("finance-opening-create"),
        {"cutover_date": _month_end().isoformat()},
        follow=True,
    )
    assert response.status_code == 200
    assert OpeningBalanceBatch.objects.filter(tenant=tenant).count() == 1

    client.force_login(manager)
    assert client.post(reverse("finance-opening-approve", args=[batch.pk])).status_code == 403
    client.force_login(owner)
    response = client.post(reverse("finance-opening-approve", args=[batch.pk]))
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.status == OpeningBalanceBatch.Status.APPROVED
    html = client.get(reverse("finance-opening")).content.decode()
    assert "Posting saldo awal" in html

    response = client.post(reverse("finance-opening-post", args=[batch.pk]))
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.status == OpeningBalanceBatch.Status.POSTED
    assert batch.journal is not None
    assert batch.journal.status == JournalEntry.Status.POSTED
    html = client.get(reverse("finance-opening")).content.decode()
    assert "Kunci saldo awal" in html
    assert batch.journal.number in html

    # Posting ulang bersifat idempoten.
    journal_id = batch.journal_id
    client.post(reverse("finance-opening-post", args=[batch.pk]))
    batch.refresh_from_db()
    assert batch.journal_id == journal_id
    assert JournalEntry.objects.filter(tenant=tenant, entry_type="opening").count() == 1

    response = client.post(reverse("finance-opening-lock", args=[batch.pk]))
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.status == OpeningBalanceBatch.Status.LOCKED
    assert batch.locked_at is not None
    html = client.get(reverse("finance-opening")).content.decode()
    assert "Kunci saldo awal" not in html
    assert "Setujui saldo awal" not in html

    client.post(reverse("finance-opening-delete", args=[batch.pk]))
    assert OpeningBalanceBatch.objects.filter(pk=batch.pk).exists()

    # Setelah terkunci, jurnal operasional lewat UI dapat dibuat.
    response = client.post(
        reverse("finance-journal-create"),
        {
            "date": _month_end().isoformat(),
            "description": "Setelah cutover",
            "account_1": cash.pk,
            "debit_1": "1.000",
            "account_2": revenue.pk,
            "credit_2": "1.000",
        },
    )
    assert response.status_code == 302
    assert JournalEntry.objects.filter(tenant=tenant, description="Setelah cutover").exists()


def test_isolasi_tenant_lewat_view_keuangan(client, tenant, owner, make_member, plan):
    ensure_ledger(tenant, user=owner)
    entry = create_journal(
        tenant=tenant,
        date_value=_month_end(),
        description="Jurnal rahasia tenant satu",
        lines=[
            {"account": "1100", "debit": Decimal("1000")},
            {"account": "4200", "credit": Decimal("1000")},
        ],
        user=owner,
    )
    post_journal(entry, user=owner)
    first_account = _account(tenant, "1100")
    batch = create_opening_batch(
        tenant, cutover_date=_month_end(), lines=_opening_lines(), user=owner
    )

    second = Tenant.objects.create(
        name="Tenant Kedua", slug="tenant-kedua", status=Tenant.Status.ACTIVE
    )
    second_owner = make_member("kedua@hifa", Membership.Role.OWNER, tenant=second)
    Subscription.objects.create(tenant=second, plan=plan, status=Subscription.Status.ACTIVE)
    client.force_login(second_owner)

    assert client.get(reverse("finance-dashboard")).status_code == 200
    assert Account.objects.filter(tenant=second).count() == 40
    assert Account.objects.filter(tenant=tenant).count() == 40
    assert client.get(reverse("finance-journal-detail", args=[entry.pk])).status_code == 404
    assert client.get(reverse("finance-account-edit", args=[first_account.pk])).status_code == 404
    list_html = client.get(reverse("finance-journals")).content.decode()
    assert "Jurnal rahasia tenant satu" not in list_html

    opening_html = client.get(reverse("finance-opening")).content.decode()
    assert "BA-01" not in opening_html
    assert "data-open-on-load" in opening_html

    response = client.post(
        reverse("finance-opening-create"),
        {
            "cutover_date": _month_end().isoformat(),
            "notes": "",
            "account_1": first_account.pk,
            "debit_1": "1.000",
            "support_reference_1": "BA-02",
            "account_2": _account(second, "3100").pk,
            "credit_2": "1.000",
            "support_reference_2": "BA-02",
        },
    )
    assert response.status_code == 200
    assert "akun tidak ditemukan" in response.content.decode().lower()
    assert not OpeningBalanceBatch.objects.filter(tenant=second).exists()

    response = client.post(reverse("finance-opening-approve", args=[batch.pk]))
    assert response.status_code == 404

    # Pastikan data tenant pertama tidak berubah dari aksi tenant kedua.
    batch.refresh_from_db()
    assert batch.status == OpeningBalanceBatch.Status.DRAFT


def test_konvensi_tab_aksi_filter_dan_danger_zone_keuangan(client, tenant, owner):
    client.force_login(owner)
    finance_tabs = ("Ringkasan", "Jurnal", "Bagan Akun", "Saldo Awal", "Laporan")

    dashboard = client.get(reverse("finance-dashboard"))
    assert dashboard.status_code == 200
    dashboard_html = dashboard.content.decode()
    assert 'class="page-header"' in dashboard_html
    assert "module-tabs" in dashboard_html
    for label in finance_tabs:
        assert label in dashboard_html
    assert 'class="filter-panel__intro mt-6"' in dashboard_html
    assert 'class="filter-panel"' in dashboard_html
    assert ">Terapkan</button>" in dashboard_html
    assert 'href="' + reverse("finance-report-income") in dashboard_html
    assert "Laporan utama" in dashboard_html

    journals = client.get(reverse("finance-journals"))
    assert journals.status_code == 200
    journals_html = journals.content.decode()
    assert "module-tabs" in journals_html
    assert 'class="page-actions"' in journals_html
    assert "Jurnal baru" in journals_html
    assert ">Terapkan</button>" in journals_html
    assert "empty-state" in journals_html

    accounts = client.get(reverse("finance-accounts"))
    assert accounts.status_code == 200
    accounts_html = accounts.content.decode()
    assert "module-tabs" in accounts_html
    assert 'class="filter-panel"' in accounts_html
    assert 'class="filter-panel__intro"' in accounts_html
    assert ">Terapkan</button>" in accounts_html

    for name, marker in (
        ("finance-report-trial", "Neraca Saldo"),
        ("finance-report-income", "Laba Rugi"),
        ("finance-report-balance", "Neraca"),
        ("finance-report-ledger", "Buku Besar"),
    ):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert marker in html
        assert "module-tabs--sub" in html
        for label in ("Neraca Saldo", "Laba Rugi", "Neraca", "Buku Besar"):
            assert label in html
        assert 'class="filter-panel"' in html
        assert 'class="filter-panel__intro"' in html
        assert ">Terapkan</button>" in html
        assert "Kembali" not in html

    ensure_ledger(tenant, user=owner)
    batch = create_opening_batch(
        tenant,
        cutover_date=_month_end(),
        lines=_opening_lines(),
        user=owner,
    )
    opening = client.get(reverse("finance-opening"))
    assert opening.status_code == 200
    opening_html = opening.content.decode()
    assert "danger-zone" in opening_html
    assert "Hapus draft" in opening_html
    assert "Setujui saldo awal" in opening_html
    assert opening_html.index("Setujui saldo awal") < opening_html.index("danger-zone")
    # detail batch hanya memiliki satu aksi primer halaman di luar modal
    before_dialogs = opening_html.split("<dialog", 1)[0]
    assert before_dialogs.count('class="btn-primary"') == 1
    assert batch.status == "draft"


def test_tampilan_ledger_keuangan_dan_laporan(client, tenant, owner):
    client.force_login(owner)
    ensure_ledger(tenant, user=owner)
    entry = _seed_journal(tenant, owner)

    for name in (
        "finance-dashboard",
        "finance-journals",
        "finance-accounts",
        "finance-report-trial",
        "finance-report-income",
        "finance-report-balance",
        "finance-report-ledger",
    ):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert 'class="metric-card' not in html, name
        assert 'class="ledger-panel' in html, name
        assert "rounded-2xl" not in html, name

    for name in (
        "finance-dashboard",
        "finance-report-trial",
        "finance-report-income",
        "finance-report-balance",
        "finance-report-ledger",
    ):
        html = client.get(reverse(name)).content.decode()
        assert 'class="signal-strip' in html, name

    journals_html = client.get(reverse("finance-journals")).content.decode()
    assert 'class="status-badge' in journals_html
    assert "ui-icon" in journals_html
    assert "font-mono" in journals_html

    detail = client.get(reverse("finance-journal-detail", args=[entry.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert 'class="signal-strip' in detail_html
    assert 'class="status-badge' in detail_html
    assert 'class="ledger-panel' in detail_html
    assert 'class="metric-card' not in detail_html


def test_tab_jurnal_antrean_posting_dan_cockpit_tutup_periode(
    client, tenant, owner, make_member
):
    from finance.models import AccountingPeriod

    ensure_ledger(tenant, user=owner)
    draft = create_journal(
        tenant=tenant,
        date_value=_month_end(),
        description="Draft untuk tab",
        lines=[
            {"account": "1100", "debit": Decimal("5000000"), "memo": "Kas"},
            {"account": "4200", "credit": Decimal("5000000"), "memo": "Penjualan"},
        ],
        user=owner,
    )
    today = timezone.localdate()
    period = AccountingPeriod.objects.get(
        tenant=tenant, period=date(today.year, today.month, 1)
    )

    client.force_login(owner)
    journals = client.get(reverse("finance-journals"))
    assert journals.status_code == 200
    html = journals.content.decode()
    assert "data-journal-tabs" in html
    for label in ("Draft", "Diposting", "Dibalik"):
        assert label in html, label
    assert 'data-tab-count="draft"' in html
    assert draft.number in html
    filtered = client.get(reverse("finance-journals"), {"status": "draft"}).content.decode()
    assert draft.number in filtered
    assert draft.number not in client.get(
        reverse("finance-journals"), {"status": "posted"}
    ).content.decode()

    dashboard = client.get(reverse("finance-dashboard"))
    assert dashboard.status_code == 200
    dashboard_html = dashboard.content.decode()
    assert "Antrean posting" in dashboard_html
    assert draft.number in dashboard_html
    assert reverse("finance-close-period") in dashboard_html

    management = client.get(reverse("finance-close-period"))
    assert management.status_code == 200
    management_html = management.content.decode()
    assert "Tutup Periode" in management_html
    assert "Alasan" in management_html
    assert "Dampak" in management_html
    assert f'value="{period.pk}"' in management_html

    manager = make_member("manajer-tutup@hifa", Membership.Role.MANAGER)
    client.force_login(manager)
    assert client.get(reverse("finance-close-period")).status_code == 403
    assert (
        client.post(
            reverse("finance-close-period"),
            {"period_id": period.pk, "reason": "Tutup buku"},
        ).status_code
        == 403
    )

    client.force_login(owner)
    no_reason = client.post(
        reverse("finance-close-period"), {"period_id": period.pk, "reason": "  "}
    )
    assert no_reason.status_code == 200
    assert "wajib diisi" in no_reason.content.decode().lower()
    period.refresh_from_db()
    assert period.status == AccountingPeriod.Status.OPEN

    blocked = client.post(
        reverse("finance-close-period"),
        {"period_id": period.pk, "reason": "Tutup buku akhir bulan"},
    )
    assert blocked.status_code == 200
    assert "jurnal draft" in blocked.content.decode().lower()
    period.refresh_from_db()
    assert period.status == AccountingPeriod.Status.OPEN

    draft.delete()
    closed = client.post(
        reverse("finance-close-period"),
        {"period_id": period.pk, "reason": "Tutup buku akhir bulan"},
    )
    assert closed.status_code == 302
    period.refresh_from_db()
    assert period.status == AccountingPeriod.Status.CLOSED
    log = FinanceAuditLog.objects.filter(
        tenant=tenant, action=FinanceAuditLog.Action.CLOSE
    ).first()
    assert log is not None
    assert log.reason == "Tutup buku akhir bulan"
