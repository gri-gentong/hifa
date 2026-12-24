# Penjualan Order-to-Cash Multi-Produk (Tahap 1: Baglog) — Implementation Plan

**Design spec:** `docs/superpowers/specs/2026-12-24-penjualan-baglog-design.md` (approved)

**Goal:** Bangun inti order-to-cash generik (`SalesProduct` + adapter per jenis
produk) dan aktifkan penjualan baglog secara utuh: pelanggan, harga jual,
pesanan, reservasi FIFO lot Inokulasi, pemenuhan sebagian/penuh, tagihan,
snapshot HPP, late cost overhead, pembayaran/piutang, jurnal multi-produk,
laporan penjualan bulanan, navigasi, audit, dan UI.

**Architecture:** Django native views/templates. Dokumen penjualan generik
mengacu `SalesProduct.product_type`; seluruh perilaku stok/HPP/jurnal per jenis
produk diisolasi di `sales/products.py` (adapter registry). Tahap ini
`SUPPORTED_PRODUCT_TYPES = {baglog}`. Data master pelanggan/produk/harga dan
dokumen transaksi append-only dengan snapshot pelanggan, produk, harga, dan
HPP. Jurnal masuk ke `finance` lewat `post_sales_invoice` dan
`post_sales_payment`. Late cost dipicu dari `production.overhead.close_overhead_month`.

**Tech stack:** Python 3.12+/Django, PostgreSQL dev, pytest-django, Ruff,
Tailwind build (`npm run build:css`), Playwright local runner.

**Conventions:**
- Semua query tenant-scoped eksplisit `tenant=request.tenant`.
- Ikuti pola append-only yang ada: `save()` menolak edit/hapus, kecuali
  transisi status biaya dan penautan field tertentu yang dibatasi `update_fields`.
- Ikuti gaya template Ledger Hifa: `page_header`, `module_tabs`,
  `metric`/`signal-strip`, `status_badge`, `empty_state`, `data-table`,
  `font-mono`, `tabular`; tanpa `metric-card`, tanpa `rounded-2xl`, tanpa warna
  status hardcoded, tanpa teks <12px, maksimal satu `.btn-primary` di luar modal.
- Setiap task TDD: tulis test yang gagal → implementasi → test lulus → commit
  hanya file yang relevan. Jangan pernah stage `.env` atau
  `template-impor-bahan.xlsx`.
- Setelah perubahan CSS/template: `npm run build:css`, naikkan `STATIC_VERSION`
  di `config/settings.py` dan `.env` lokal (`.env` tidak di-commit), tambahkan
  `static/css/app.css` bila berubah.

---

## Task 0: Test scaffolding `sales/tests`

**Files:**
- Create: `sales/tests/conftest.py`
- Create: `sales/tests/helpers.py`
- Modify: `sales/tests/__init__.py` (kosongkan/tetap)

**Langkah:**

1. Buat `sales/tests/conftest.py` mengikuti `reporting/tests/conftest.py`
   tetapi fitur mencakup: `sales`, `customer`, `production-baglog`,
   `production-overhead`, `hpp-report`, `finance`, `reporting`,
   `stock-material`, `dashboard`, `settings`. Fixture: `features`, `plan`,
   `owner`, `tenant`, `make_member`, `other_tenant`, `clear_cache`.
   Pastikan `customer` dan `sales` dibuat sebagai feature `is_core=False`,
   `sort_order` sesuai katalog.
2. Buat `sales/tests/helpers.py` dengan `SalesFactory` yang memakai
   `reporting.tests.helpers.ChainFactory` untuk membuat lot baglog:

```python
class SalesFactory:
    def __init__(self, tenant, user):
        self.tenant = tenant
        self.user = user
        self.chains = ChainFactory(tenant, user)
        self.customer = Customer.objects.create(
            tenant=tenant, name="Pedagang Jamur", created_by=user
        )

    def allocation(self, **kwargs):
        return self.chains.chain(**kwargs)

    def baglog_product(self, variety=None, **kwargs):
        variety = variety or Variety.objects.create(
            tenant=self.tenant,
            name=f"Varietas {uuid4().hex[:6]}",
            code=f"v{uuid4().hex[:8]}",
            is_active=True,
        )
        return resolve_baglog_product(self.tenant, variety, user=self.user)

    def price(self, product, amount="10000", effective_from=date(2026, 12, 1), customer=None):
        return save_sale_price(
            tenant=self.tenant,
            user=self.user,
            product_id=product.pk,
            customer_id=customer.pk if customer else None,
            price_per_unit=Decimal(amount),
            effective_from=effective_from,
        )

    def order(self, product, quantity="10", **kwargs):
        return create_sales_order(
            tenant=self.tenant,
            customer_id=self.customer.pk,
            user=self.user,
            order_date=kwargs.pop("order_date", date(2026, 12, 15)),
            note="",
            lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
        )
```

3. **Verifikasi:** `pytest sales/tests -q` (belum ada test → collection ok).
4. **Commit:**

```bash
git add -- sales/tests/conftest.py sales/tests/helpers.py
git commit -m "test: siapkan fixture dan helper domain penjualan"
```

---

## Task 1: Mapping akun baru dan fungsi posting jurnal penjualan

**Files:**
- Modify: `finance/models.py`
- Modify: `finance/services.py`
- Modify: `finance/posting.py`
- Create: `finance/migrations/0004_alter_accountmapping_key.py` (via makemigrations)
- Create: `finance/tests/test_sales_posting.py`

**Langkah:**

1. Test dulu `finance/tests/test_sales_posting.py` (gunakan fixture finance
   yang ada / buat helper seperlunya):
   - `initialize_tenant` membuat akun `4300`, `4400`, `5300`, `5400` dan mapping
     `SALES_REVENUE_BIBIT`, `SALES_REVENUE_MATERIAL`, `COGS_BIBIT`,
     `COGS_MATERIAL`.
   - `post_sales_invoice` dengan dua jenis produk (baglog + bibit) membuat
     jurnal `SALES`, `source_key="sales_invoice:{id}"`, `source_module="sales"`,
     `source_type="sales_invoice"`, `source_id`, party customer, status
     `POSTED` untuk owner dan `DRAFT` untuk admin/manager; baris:
     Dr AR = total, Cr `SALES_REVENUE_BAGLOG`/`SALES_REVENUE_BIBIT` sesuai map,
     Dr `COGS_*` dan Cr `FINISHED_BAGLOG`/`RAW_MATERIAL_INVENTORY` sesuai map;
     debit == kredit; total COGS per jenis dibulatkan ke 2 desimal.
   - Idempoten: panggil ulang dengan payload sama mengembalikan entry yang sama.
   - `finance` nonaktif → `None`.
   - Mapping belum ada → `ValueError("Jurnal penjualan gagal dibuat: ...")`.
   - `post_sales_payment`: Dr CASH / Cr AR, `source_key="sales_payment:{id}"`,
     deskripsi `Pembayaran tagihan {invoice_number}`, rollback/error wrapping.
   - Tanggal sebelum `finance_start_date` di-floor + catatan
     ` (diakui saat mulai buku besar)`.

2. Implementasi kode:
   - `AccountMapping.Key` tambah:
     `SALES_REVENUE_BIBIT = "SALES_REVENUE_BIBIT", "Penjualan bibit"`,
     `COGS_BIBIT = "COGS_BIBIT", "HPP bibit"`,
     `SALES_REVENUE_MATERIAL = "SALES_REVENUE_MATERIAL", "Penjualan bahan baku"`,
     `COGS_MATERIAL = "COGS_MATERIAL", "HPP bahan baku"`.
   - `MAPPING_RULES` di `finance/models.py`: key baru revenue → `({Account.Type.REVENUE}, {Account.ReportGroup.REVENUE, Account.ReportGroup.OTHER_INCOME})`, cogs → `({Account.Type.COGS}, {Account.ReportGroup.COGS})` (ikuti format rule existing).
   - `finance/services.py`: tambah `COA_TEMPLATE` entries:
     - `4300` "Penjualan Bibit" revenue parent `4000` group `revenue`
     - `4400` "Penjualan Bahan Baku" revenue parent `4000` group `revenue`
     - `5300` "HPP Bibit" cogs parent `5000` group `cogs`
     - `5400` "HPP Bahan Baku" cogs parent `5000` group `cogs`
   - `MAPPING_TEMPLATE`: tambah `"SALES_REVENUE_BIBIT": "4300"`,
     `"COGS_BIBIT": "5300"`, `"SALES_REVENUE_MATERIAL": "4400"`,
     `"COGS_MATERIAL": "5400"`.
   - `finance/posting.py` tambah helper `_customer_party(party_type, party_id, party_name)` atau fungsi internal, dan:

```python
SALES_TYPE_LABELS = {
    "baglog": "baglog",
    "bibit": "bibit",
    "mushroom": "jamur segar",
    "material": "bahan baku",
}

def _rounded_by_type(values):
    return {
        product_type: _money(amount)
        for product_type, amount in values.items()
        if _money(amount) > 0
    }

def post_sales_invoice(
    *,
    tenant,
    invoice_id,
    invoice_number,
    invoice_date,
    total,
    revenue_by_type,
    cogs_by_type,
    memo=None,
    customer_id,
    customer_name,
    user=None,
):
    try:
        if not _ledger_gate(tenant, user):
            return None
        total = _money(total)
        revenue = _rounded_by_type(revenue_by_type)
        cogs = _rounded_by_type(cogs_by_type)
        revenue_total = sum(revenue.values(), Decimal("0"))
        if total <= 0:
            raise ValueError("Total tagihan harus lebih besar dari nol.")
        if revenue_total != total:
            raise ValueError("Rincian pendapatan tidak sama dengan total tagihan.")
        date_value, recognized_note = _ledger_date_with_note(tenant, invoice_date)
        accounts_receivable = mapping_account(tenant, "AR", date_value)
        lines = [
            {
                "account": accounts_receivable,
                "debit": total,
                "memo": "Piutang penjualan",
                "cost_center": "sales",
            }
        ]
        for product_type, amount in sorted(revenue.items()):
            key = f"SALES_REVENUE_{product_type.upper()}"
            lines.append(
                {
                    "account": mapping_account(tenant, key, date_value),
                    "credit": amount,
                    "memo": f"Pendapatan {SALES_TYPE_LABELS.get(product_type, product_type)}",
                    "cost_center": "sales",
                }
            )
        for product_type, amount in sorted(cogs.items()):
            cogs_key = f"COGS_{product_type.upper()}"
            inventory_key = {
                "baglog": "FINISHED_BAGLOG",
                "mushroom": "MUSHROOM_INVENTORY",
            }.get(product_type, "RAW_MATERIAL_INVENTORY")
            memo_label = SALES_TYPE_LABELS.get(product_type, product_type)
            lines.extend(
                [
                    {
                        "account": mapping_account(tenant, cogs_key, date_value),
                        "debit": amount,
                        "memo": f"HPP {memo_label}",
                        "cost_center": "sales",
                    },
                    {
                        "account": mapping_account(tenant, inventory_key, date_value),
                        "credit": amount,
                        "memo": f"Persediaan {memo_label}",
                        "cost_center": "sales",
                    },
                ]
            )
        type_label = ", ".join(
            SALES_TYPE_LABELS.get(product_type, product_type)
            for product_type in sorted(revenue)
        )
        description = (
            f"Penjualan {type_label} {invoice_number} · "
            f"{customer_name}{recognized_note}"
        )[:255]
        if memo:
            description = f"{description} — {memo}"[:255]
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=description,
            lines=lines,
            entry_type=JournalEntry.EntryType.SALES,
            source_module="sales",
            source_type="sales_invoice",
            source_id=str(invoice_id),
            source_key=f"sales_invoice:{invoice_id}",
            party_type="customer",
            party_id=str(customer_id),
            party_name=(customer_name or "")[:120],
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(
            f"Jurnal penjualan gagal dibuat: {_error_text(error)}"
        ) from error


def post_sales_payment(
    *,
    tenant,
    payment_id,
    invoice_number,
    payment_date,
    amount,
    customer_id=None,
    customer_name="",
    user=None,
):
    try:
        if not _ledger_gate(tenant, user):
            return None
        amount = _money(amount)
        if amount <= 0:
            return None
        date_value, recognized_note = _ledger_date_with_note(tenant, payment_date)
        cash = mapping_account(tenant, "CASH", date_value)
        receivable = mapping_account(tenant, "AR", date_value)
        return create_journal(
            tenant=tenant,
            date_value=date_value,
            description=f"Pembayaran tagihan {invoice_number}{recognized_note}"[:255],
            lines=[
                {"account": cash, "debit": amount, "memo": "Kas diterima", "cost_center": "sales"},
                {"account": receivable, "credit": amount, "memo": "Pelunasan piutang", "cost_center": "sales"},
            ],
            entry_type=JournalEntry.EntryType.SALES,
            source_module="sales",
            source_type="sales_payment",
            source_id=str(payment_id),
            source_key=f"sales_payment:{payment_id}",
            party_type="customer" if customer_id else "",
            party_id=str(customer_id) if customer_id else "",
            party_name=(customer_name or "")[:120],
            user=user,
            status=_journal_status(tenant, user),
        )
    except (ValidationError, ValueError) as error:
        raise ValueError(
            f"Jurnal pembayaran penjualan gagal dibuat: {_error_text(error)}"
        ) from error
```

3. Jalankan `python manage.py makemigrations finance --name alter_accountmapping_key`
   dan pastikan hanya perubahan choices yang masuk migrasi.
4. **Verifikasi:**

```bash
pytest finance/tests/test_sales_posting.py -q
ruff check finance
python manage.py makemigrations --check --dry-run
```

5. **Commit:**

```bash
git add -- finance/models.py finance/services.py finance/posting.py finance/migrations/0004_alter_accountmapping_key.py finance/tests/test_sales_posting.py
git commit -m "feat: tambah mapping akun dan posting jurnal penjualan multi-produk"
```

---

## Task 2: Helper publik snapshot HPP lot di `reporting/hpp.py`

**Files:**
- Modify: `reporting/hpp.py`
- Create: `reporting/tests/test_hpp_sales_helpers.py`

**Langkah:**

1. Test:
   - `overhead_rate_data(tenant)` mengembalikan `rates, final_months` sama
     dengan `_overhead_rate_data` (biarkan alias `_overhead_rate_data = overhead_rate_data`).
   - `allocation_source_loggings(allocation)` mengembalikan set/queryset logging
     unik dari `run.sources → sterilization_run.inputs → logging`.
   - `allocation_cost_snapshot(allocation)` tanpa overhead: `unit_cost =
     total_cost / good_count` kuantum 8 desimal (`100000 / 100 = 1000.00000000`),
     `cost_is_final=False` bila bulan belum final; bila periode bulan final dan
     overhead teralokasi, `unit_cost` memakai total cost + overhead dan
     `cost_is_final=True`; lot 3 baglog total 100.000 → `33333.33333333`,
     `cost_total` 4 desimal `quantize(unit_cost * 1, 0.0001)` = `33333.3333`.
   - `allocation_source_loggings` untuk lot dengan Logging di dua bulan; bila
     hanya satu bulan final dan satu draft → `cost_is_final=False`.
   - Fungsi lama `build_report`, `hpp_lots` tetap lulus semua test HPP existing.

2. Implementasi di `reporting/hpp.py`:

```python
RATE_PLACES = Decimal("0.00000001")

def overhead_rate_data(tenant):
    rows = ProductionOverheadPeriod.objects.filter(
        tenant=tenant, status=ProductionOverheadPeriod.Status.FINAL
    ).values_list("period", "rate_per_baglog")
    rates, final_months = {}, set()
    for month_start, rate in rows:
        rates[month_start] = rate
        final_months.add(month_start)
    return rates, final_months

_overhead_rate_data = overhead_rate_data

@dataclass(frozen=True)
class AllocationCostSnapshot:
    unit_cost: Decimal
    cost_total_lot: Decimal
    cost_is_final: bool

def allocation_source_loggings(allocation):
    return {
        item.logging
        for source in allocation.run.sources.all()
        for item in source.sterilization_run.inputs.all()
    }

def allocation_cost_snapshot(allocation, *, rates=None, final_months=None):
    if rates is None or final_months is None:
        rates, final_months = overhead_rate_data(allocation.run.tenant)
    overhead_cost = overhead_for_allocation(allocation, rates, final_months)
    total_cost = allocation.total_cost + overhead_cost
    if allocation.good_count:
        unit_cost = (total_cost / Decimal(allocation.good_count)).quantize(
            RATE_PLACES, rounding=ROUND_HALF_UP
        )
    else:
        unit_cost = ZERO.quantize(RATE_PLACES)
    loggings = allocation_source_loggings(allocation)
    cost_is_final = bool(loggings) and all(
        logging.process_date.replace(day=1) in final_months
        for logging in loggings
    )
    return AllocationCostSnapshot(
        unit_cost=unit_cost,
        cost_total_lot=total_cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP),
        cost_is_final=cost_is_final,
    )
```

3. **Verifikasi:**

```bash
pytest reporting/tests -q
ruff check reporting
```

4. **Commit:**

```bash
git add -- reporting/hpp.py reporting/tests/test_hpp_sales_helpers.py
git commit -m "feat: tambah helper snapshot HPP lot untuk penjualan"
```

---

## Task 3: Model `sales` generik dan migrasi awal

**Files:**
- Modify: `sales/models.py`
- Create: `sales/migrations/0001_initial.py` (via `makemigrations sales`)
- Create: `sales/tests/test_models.py`

**Langkah:**

1. Tulis test `sales/tests/test_models.py` sebelum implementasi:
   - `Customer` unik `(tenant, name)`, normalisasi nama, tolak nama kosong,
     `delete()` ditolak bila dirujuk `SalesOrder`/`SalesPrice`, boleh delete
     bila belum dipakai (test langsung via ORM).
   - `SalesProduct` tipe `baglog` wajib `variety` tenant sama dan menolak
     referensi tipe lain; tipe `bibit`/`material` validasi referensi serta
     tenant; unique parsial per varietas/bibit/product/material; index ada;
     `delete()` ditolak bila dirujuk dokumen.
   - Semua model append-only: `SalesPrice`, `SalesOrderLine`,
     `SalesReservation`, `SalesReservationMovement`, `SalesInvoiceLine`,
     `SalesLateCost`, `SalesPayment` menolak `save()` update dan `delete()`
     (kecuali `SalesOrder` hanya boleh update `status/confirmed_by/confirmed_at/
     updated_at`; `SalesInvoice` hanya insert; `SalesInvoiceLine` hanya transisi
     `cost_status provisional→final` + `cost_finalized_at` via `update_fields`).
   - Snapshot pelanggan `SalesOrder`/`SalesInvoice` terisi dari master saat
     insert, tidak dapat diubah saat update, dan `SalesInvoice` menyalin
     snapshot dari `SalesOrder` bukan master terkini.
   - Validasi tanggal: `SalesOrder.order_date > today` ditolak;
     `SalesInvoice.invoice_date < order.order_date` atau `> today` ditolak;
     `SalesPayment.payment_date < invoice.invoice_date` atau `> today` ditolak;
     `SalesInvoiceLine` baglog menolak `invoice_date < allocation.run.process_date`.
   - Nomor otomatis `SO-YYYYMMDD-001`, `INV-YYYYMMDD-0001` berurutan per tenant
     per tanggal, unik; tidak berubah saat update.
   - Constraint check: quantity > 0, price > 0, amount > 0, late cost amount != 0,
     reservation minimal satu sumber, `quantity_delta != 0`.
   - `SalesInvoice.total` dihitung service (test di task 7), model menolak update.
   - `SalesProduct` baglog auto-create idempoten (`resolve_baglog_product` di task 5).

2. Implementasi `sales/models.py` persis mengikuti §4 design:
   - `Customer`: field/constraint/index, `save()` normalisasi, `clean()`,
     `delete()` guard memakai relasi `sales_orders`/`sales_prices`.
   - `SalesProduct`: `ProductType` TextChoices `BAGLOG="baglog","Baglog"`,
     `BIBIT="bibit","Bibit"`, `MUSHROOM="mushroom","Jamur segar"`,
     `MATERIAL="material","Bahan baku"`; FK `variety`, `bibit_product`,
     `material` PROTECT null/blank; unique parsial dengan
     `condition=Q(variety__isnull=False)` dst.; `clean()`/`save()` validasi
     tenant & tipe; `delete()` guard.
   - `SalesPrice`: unique parsial dasar (`customer__isnull=True`) dan unique
     `(tenant, product, customer, effective_from)` (boleh pakai satu
     UniqueConstraint dengan nulls_distinct? PostgreSQL: gunakan dua constraint
     parsial agar jelas: `uniq_sales_price_customer` condition customer not null,
     `uniq_sales_price_base` condition customer isnull). `save()` hanya insert,
     validasi product/customer tenant, price > 0, `delete()` selalu `ValueError`.
   - `SalesOrder`: snapshot pelanggan field; `save()` insert/update guard;
     number generator memakai `Tenant.objects.select_for_update()` dan query
     `order_number__startswith=f"SO-{date:%Y%m%d}-"` urut id/nomor ambil yang
     terakhir (pola `_next_number` produksi); `delete()` guard.
   - `SalesOrderLine`: snapshot `product_type/name/unit_label`; insert only;
     validasi order/product tenant & snapshot; `delete()` guard.
   - `SalesReservation`: field `order_line`, `product`, `allocation`, `material`,
     `quantity`; save insert only dengan lock Tenant/order_line/sumber; validasi
     sumber sesuai product_type lewat adapter (`validate_reservation_source`)
     atau helper `sales.products`; jangan import service berat di model—boleh
     import fungsi adapter lazy di dalam method.
   - `SalesReservationMovement`: insert only; lock Tenant + reservation; hitung
     saldo mutasi dan total reservasi aktif baris + `SalesInvoiceLine` fulfilled
     untuk memastikan `0 <= saldo <= quantity` dan total aktif + fulfilled <=
     `order_line.quantity`; `delete()` guard.
   - `SalesInvoice`: snapshot pelanggan; insert only; nomor `INV-YYYYMMDD-0001`;
     validasi tanggal; `delete()` guard.
   - `SalesInvoiceLine`: field sesuai §4.9; `save()`:
     - insert: validasi snapshot, sumber, `invoice_date >= run.process_date`,
       `unit_price == order_line.unit_price`,
       `line_total == quantize(unit_price * quantity, 0.01)`,
       `cost_total == quantize(unit_cost * quantity, 0.0001)`.
     - update: hanya bila `cost_status` berubah provisional→final dan
       `update_fields` hanya `{"cost_status","cost_finalized_at"}`.
     - `delete()` guard.
   - `SalesLateCost`: insert only; validasi baglog/allocation untuk
     `overhead_period`; unique partial `(invoice_line, overhead_period)`
     condition not null; `delete()` guard.
   - `SalesPayment`: insert only; lock Tenant+invoice; validasi tanggal dan
     `amount <= remaining`; `delete()` guard.
   - Tambah helper `_quantize_money`/`_quantize_cost` di models atau util
     internal; jangan duplikasi rumus di service (boleh import helper dari model
     atau `sales/services.py`).

3. Buat migrasi: `python manage.py makemigrations sales --name initial`.
4. **Verifikasi:**

```bash
pytest sales/tests/test_models.py -q
ruff check sales
python manage.py makemigrations --check --dry-run
```

5. **Commit:**

```bash
git add -- sales/models.py sales/migrations/0001_initial.py sales/tests/test_models.py
git commit -m "feat: tambah model inti penjualan multi-produk"
```

---

## Task 4: Registry adapter produk dan adapter baglog

**Files:**
- Create: `sales/products.py`
- Create: `sales/tests/test_products.py`

**Langkah:**

1. Test:
   - `SUPPORTED_PRODUCT_TYPES == {SalesProduct.ProductType.BAGLOG}`.
   - `get_adapter(product)` untuk baglog mengembalikan `BaglogAdapter`;
     `get_adapter` untuk bibit/material/mushroom atau `product_type` tak dikenal
     menolak dengan `ValueError` pesan Indonesia yang jelas
     (mis. "Penjualan jenis bibit belum tersedia pada tahap ini.") untuk
     operasi yang membutuhkan adapter aktif.
   - `BaglogAdapter.validate_quantity`: `Decimal("10")` lolos, `10.5` ditolak
     ("Jumlah baglog harus bilangan bulat."), `0`/negatif ditolak.
   - `BaglogAdapter.is_source_active(product)` memeriksa
     `product.variety.is_active`; `supports_late_cost is True`.
   - `BaglogAdapter.journal_accounts()` mengembalikan key
     `SALES_REVENUE_BAGLOG`, `COGS_BAGLOG`, `FINISHED_BAGLOG`.
   - `BaglogAdapter.stock_rows(tenant, product)`:
     - menyertakan lot varietas sama, `good_count > 0`, menghitung
       `sold = sum(SalesInvoiceLine.quantity untuk allocation tsb)` dan
       `reserved = sum(saldo mutasi aktif semua SalesReservation allocation tsb)`
       → `available = good_count - sold - reserved`; hanya available > 0.
     - urut FIFO `run.process_date`, `id`.
     - tidak menyertakan allocation tenant lain/varietas lain.
     - stok lot yang sudah direservasi tidak muncul/hanya sisa; setelah
       reservasi dilepas muncul kembali.
   - `BaglogAdapter.make_reservation(product, order_line, quantity, stock_row, user)`
     membuat `SalesReservation(allocation=stock_row.source)` + movement positif
     (catatan nomor pesanan) di bawah lock dan memvalidasi ketersediaan.
   - `BaglogAdapter.cost_snapshot(stock_row, quantity)` memanggil
     `allocation_cost_snapshot`, mengembalikan
     `(unit_cost, cost_total, "final"|"provisional", finalized_at_or_None)`.
   - `BibitAdapter`, `MaterialAdapter`, `MushroomAdapter` tersedia sebagai kelas
     kontrak dengan `journal_accounts()` valid, `is_supported=False`,
     `supports_late_cost=False`, dan metode operasi melempar `ValueError`
     "belum tersedia pada tahap ini".

2. Implementasi `sales/products.py`:

```python
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from reporting.hpp import allocation_cost_snapshot

MONEY = Decimal("0.01")
COST_QUANTUM = Decimal("0.0001")
ZERO = Decimal("0")

@dataclass(frozen=True)
class StockRow:
    source: object
    available: Decimal
    lot_number: str = ""
    process_date: object = None

class BaseProductAdapter:
    product_type = None
    is_supported = False
    supports_late_cost = False
    revenue_key = ""
    cogs_key = ""
    inventory_key = ""

    def journal_accounts(self):
        return {
            "revenue_key": self.revenue_key,
            "cogs_key": self.cogs_key,
            "inventory_key": self.inventory_key,
        }

    def _unsupported(self):
        raise ValueError(
            f"Penjualan jenis {self.product_type} belum tersedia pada tahap ini."
        )

    def validate_quantity(self, product, quantity): self._unsupported()
    def is_source_active(self, product): self._unsupported()
    def stock_rows(self, tenant, product, on_date=None): self._unsupported()
    def make_reservation(self, *, tenant, product, order_line, quantity, stock_row, user): self._unsupported()
    def cost_snapshot(self, *, stock_row, quantity): self._unsupported()
    def after_fulfill(self, *, tenant, product, invoice_lines, user): return None


class BaglogAdapter(BaseProductAdapter):
    product_type = "baglog"
    is_supported = True
    supports_late_cost = True
    revenue_key = "SALES_REVENUE_BAGLOG"
    cogs_key = "COGS_BAGLOG"
    inventory_key = "FINISHED_BAGLOG"

    def validate_quantity(self, product, quantity):
        value = Decimal(quantity)
        if value <= 0:
            raise ValueError("Jumlah harus lebih besar dari nol.")
        if value != value.to_integral_value():
            raise ValueError("Jumlah baglog harus bilangan bulat.")
        return value.quantize(COST_QUANTUM)

    def is_source_active(self, product):
        return bool(product.variety_id and product.variety.is_active)

    def stock_rows(self, tenant, product, on_date=None):
        from production.models import InoculationAllocation
        from .models import SalesInvoiceLine, SalesReservation

        allocations = (
            InoculationAllocation.objects.filter(
                run__tenant=tenant,
                variety_id=product.variety_id,
            )
            .select_related("run", "variety")
            .order_by("run__process_date", "id")
        )
        if on_date is not None:
            allocations = allocations.filter(run__process_date__lte=on_date)
        allocations = list(allocations)
        allocation_ids = [item.pk for item in allocations]
        sold_map = dict(
            SalesInvoiceLine.objects.filter(
                invoice__tenant=tenant, allocation_id__in=allocation_ids
            )
            .values("allocation_id")
            .annotate(total=Sum("quantity"))
            .values_list("allocation_id", "total")
        )
        reserved_map = {}
        reservations = (
            SalesReservation.objects.filter(
                order_line__order__tenant=tenant,
                allocation_id__in=allocation_ids,
            )
            .prefetch_related("movements")
        )
        for reservation in reservations:
            balance = sum(
                (movement.quantity_delta for movement in reservation.movements.all()),
                ZERO,
            )
            if balance:
                reserved_map[reservation.allocation_id] = (
                    reserved_map.get(reservation.allocation_id, ZERO) + balance
                )
        rows = []
        for allocation in allocations:
            sold = sold_map.get(allocation.pk, ZERO) or ZERO
            reserved = reserved_map.get(allocation.pk, ZERO)
            available = Decimal(allocation.good_count) - sold - reserved
            if available > 0:
                rows.append(
                    StockRow(
                        source=allocation,
                        available=available.quantize(COST_QUANTUM),
                        lot_number=allocation.lot_number,
                        process_date=allocation.run.process_date,
                    )
                )
        return rows

    def make_reservation(self, *, tenant, product, order_line, quantity, stock_row, user):
        from .models import SalesReservation, SalesReservationMovement

        allocation = stock_row.source
        if allocation.variety_id != product.variety_id:
            raise ValueError("Lot baglog tidak sesuai varietas produk.")
        reservation = SalesReservation.objects.create(
            order_line=order_line,
            product=product,
            allocation=allocation,
            quantity=quantity,
            created_by=user,
        )
        SalesReservationMovement.objects.create(
            reservation=reservation,
            quantity_delta=quantity,
            note=f"Reservasi pesanan {order_line.order.order_number}",
            created_by=user,
        )
        return reservation

    def cost_snapshot(self, *, stock_row, quantity):
        snapshot = allocation_cost_snapshot(stock_row.source)
        cost_total = (snapshot.unit_cost * Decimal(quantity)).quantize(
            COST_QUANTUM, rounding=ROUND_HALF_UP
        )
        cost_status = (
            "final" if snapshot.cost_is_final else "provisional"
        )
        finalized_at = timezone.now() if snapshot.cost_is_final else None
        return {
            "allocation": stock_row.source,
            "material": None,
            "unit_cost": snapshot.unit_cost,
            "cost_total": cost_total,
            "cost_status": cost_status,
            "cost_finalized_at": finalized_at,
        }


class BibitAdapter(BaseProductAdapter):
    product_type = "bibit"
    revenue_key = "SALES_REVENUE_BIBIT"
    cogs_key = "COGS_BIBIT"
    inventory_key = "RAW_MATERIAL_INVENTORY"

class MaterialAdapter(BaseProductAdapter):
    product_type = "material"
    revenue_key = "SALES_REVENUE_MATERIAL"
    cogs_key = "COGS_MATERIAL"
    inventory_key = "RAW_MATERIAL_INVENTORY"

class MushroomAdapter(BaseProductAdapter):
    product_type = "mushroom"
    revenue_key = "SALES_REVENUE_MUSHROOM"
    cogs_key = "COGS_MUSHROOM"
    inventory_key = "MUSHROOM_INVENTORY"

PRODUCT_ADAPTERS = {
    "baglog": BaglogAdapter(),
    "bibit": BibitAdapter(),
    "material": MaterialAdapter(),
    "mushroom": MushroomAdapter(),
}
SUPPORTED_PRODUCT_TYPES = {SalesProduct.ProductType.BAGLOG}

def get_adapter(product):
    adapter = PRODUCT_ADAPTERS.get(getattr(product, "product_type", product))
    if adapter is None:
        raise ValueError("Jenis produk penjualan tidak dikenal.")
    return adapter

def require_supported_adapter(product):
    adapter = get_adapter(product)
    if not adapter.is_supported or product.product_type not in SUPPORTED_PRODUCT_TYPES:
        adapter._unsupported()
    return adapter
```

3. **Verifikasi:** `pytest sales/tests/test_products.py -q && ruff check sales`.
4. **Commit:**

```bash
git add -- sales/products.py sales/tests/test_products.py
git commit -m "feat: tambah registry adapter produk dan adapter baglog"
```

---

## Task 5: Layanan pelanggan, produk baglog, dan harga jual

**Files:**
- Create: `sales/services.py`
- Create: `sales/tests/test_customer_price_services.py`

**Langkah:**

1. Test:
   - `save_customer`: buat/edit, name strip, unik case-insensitive per tenant,
     validasi email/telepon opsional, edit tidak mengubah snapshot dokumen lama,
     tenant lain tidak bisa mengedit.
   - `resolve_baglog_product`: idempoten per tenant+variety, menyinkronkan
     `name=variety.name`, `unit_label="baglog"`, `is_active=variety.is_active`.
   - `save_sale_price` / `save_baglog_price`: validasi product & customer satu
     tenant, produk + master aktif, tipe didukung adapter, price > 0, effective
     date; tolak duplikat cakupan+tanggal; tolak varietas nonaktif walau form
     lama; tolak produk bibit (belum didukung); edit/hapus tidak tersedia.
   - `current_sales_price`: harga khusus pelanggan terbaru `<= on_date` menang
     atas harga dasar; fallback harga dasar; abaikan harga `effective_from >
     on_date`; pilih `effective_from` lalu `id` terbaru; error pesan
     `"Harga jual untuk {nama} belum diatur pada tanggal {tanggal}."`.
   - `sale_price_rows`: filter product_type, variety_id, customer_id, on_date;
     label status berlaku/akan datang; tenant isolation; urut terbaru.
   - `customer_queryset`: search nama/telepon/email, active_only.
   - `sales_metrics`: stok baglog, dicadangkan, tersedia, pesanan aktif,
     piutang, pendapatan bulan berjalan, jumlah tagihan; tenant isolation.

2. Implementasi di `sales/services.py` (bagian pelanggan/harga/metrik):
   - Helper `_decimal(value, places, label)` dengan quantize ROUND_HALF_UP.
   - `customer_queryset(tenant, *, search="", active_only=False)`.
   - `save_customer(...)` di `transaction.atomic()` lock Tenant; `Customer` baru
     atau ambil by id+tenant; cek duplikat `name__iexact` exclude self; simpan.
   - `resolve_baglog_product(tenant, variety, *, user=None)`:
     `SalesProduct.objects.get_or_create(tenant=tenant, product_type=BAGLOG,
     variety=variety, defaults={...})`, lock Tenant, update name/unit_label/
     is_active tiap panggil; validasi variety tenant.
   - `current_sales_price(*, tenant, customer, product, on_date)`:
     query `SalesPrice` tenant/product/effective_from<=on_date, order
     `-effective_from, -id`; utamakan `customer_id=customer.pk`; jika tidak ada
     cari `customer__isnull=True`; error sesuai spec.
   - `save_sale_price(*, tenant, user, product_id, customer_id,
     price_per_unit, effective_from)`:
     atomic lock Tenant; ambil product tenant; `require_supported_adapter`;
     cek `product.is_active` dan `adapter.is_source_active(product)`; ambil
     customer jika ada, wajib aktif milik tenant; reject duplicate tanggal
     (base/customer); buat `SalesPrice`.
   - `save_baglog_price(*, tenant, user, variety_id, customer_id, price_per_unit,
     effective_from)`: ambil Variety tenant; tolak nonaktif; panggil
     `resolve_baglog_product`; panggil `save_sale_price`.
   - `sale_price_rows(...)`: list dict `{price, label, is_future, ...}` atau
     queryset `select_related`, siap untuk template; hitung `current` per
     cakupan pada `on_date`.
   - `stock_rows(*, tenant, product, on_date=None)`: delegasi adapter.
   - `baglog_stock_rows(tenant, *, variety_id=None)`: untuk semua SalesProduct
     baglog aktif/terkait (atau varietas) kumpulkan StockRow + produk.
   - `sales_metrics(tenant, *, month_start=None)`: hitung metrik §5.3; bulan
     default bulan berjalan; gunakan `invoice_totals`/`sales_month_metrics`
     (lazy import dari `sales.costs` bila perlu) agar tidak duplikasi rumus;
     pastikan tidak ada `Sum` Decimal di DB.

3. **Verifikasi:** `pytest sales/tests/test_customer_price_services.py -q && ruff check sales`.
4. **Commit:**

```bash
git add -- sales/services.py sales/tests/test_customer_price_services.py
git commit -m "feat: tambah layanan pelanggan, produk baglog, dan harga jual"
```

---

## Task 6: Layanan pesanan, reservasi FIFO, dan pembatalan

**Files:**
- Modify: `sales/services.py`
- Create: `sales/tests/test_order_services.py`

**Langkah:**

1. Test:
   - `create_sales_order`: minimal satu baris, produk aktif + master aktif,
     tipe didukung, duplikat produk ditolak, qty > 0 & validasi adapter, harga
     diambil pada `order_date` (harga khusus pelanggan menang), snapshot field
     tersimpan, `order_date` masa depan ditolak, pelanggan nonaktif/tenant lain
     ditolak, pelanggan agama `sales` tanpa `customer` tetap bisa buat bila
     pelanggan ada, nomor SO berurutan.
   - `confirm_sales_order`: hanya submitted; reservasi FIFO otomatis sebagian
     penuh; stok kurang → status approved, sisa shortage benar; reservasi
     membuat movement positif; over-reserve ditolak; lot tenant/varietas salah
     ditolak; urut FIFO lintas lot.
   - `reserve_new_sales_stock`: hanya approved/partial; setelah lot baru ada,
     cadangkan sisa; tidak melebihi kebutuhan; tidak mengubah status.
   - `reject_or_cancel_sales_order`: reject hanya submitted → rejected;
     cancel approved/partial → cancelled dan melepas seluruh saldo reservasi
     dengan movement negatif; status lain ditolak; tidak ada movement pada
     pesanan rejected.
   - `order_line_progress`: ordered, fulfilled, reserved, shortage.
   - Pelanggan/produk dinonaktifkan setelah pesanan dibuat: confirm/reserve/
     fulfill/cancel tetap boleh (cek tidak memeriksa ulang active).
   - `order_queryset` filter status/pelanggan/search/pagination-ready, isolasi
     tenant.

2. Implementasi:
   - Helper `_require_tenant_row(...)`, `_reserve_available(order)`:
     iterate lines order by id; hitung `remaining = quantity - fulfilled -
     active_reserved`; panggil `stock_rows(tenant, product)`; ambil
     `take = min(remaining, row.available)`; panggil
     `adapter.make_reservation(...)`; update remaining; stop bila 0.
   - `create_sales_order(*, tenant, customer_id, user, order_date, note, lines)`:
     atomic + lock Tenant; validasi tanggal <= localdate; validasi customer
     aktif milik tenant; validasi minimal satu baris + produk unik; untuk tiap
     baris ambil product (select_related source), require_supported_adapter,
     cek product.is_active & adapter.is_source_active, validate_quantity, ambil
     `current_sales_price`; buat order lalu lines dengan snapshot.
   - `confirm_sales_order(*, tenant, order_id, user, on_date=None)`: atomic lock
     Tenant+order; only submitted; `_reserve_available(order)`; set approved,
     confirmed_by/at.
   - `reserve_new_sales_stock`: atomic lock; only approved/partial;
     `_reserve_available(order)`.
   - `reject_or_cancel_sales_order`: atomic; reject/cancel rules; release:
     iterate reservations of order lines dengan saldo > 0, buat
     `SalesReservationMovement` negatif sebesar saldo, note nomor pesanan.
   - `order_line_progress(line)`: hitung fulfilled via
     `line.invoice_lines.aggregate` atau Python sum; reserved via movements;
     return dict/dataclass.
   - `order_queryset(tenant, *, status="", customer_id=None, search="")`:
     `select_related("customer", "created_by")`, `prefetch_related` lines,
     filter tenant, status, customer, `Q(order_number__icontains=...) |
     Q(customer_name__icontains=...)`; urut `-order_date, -id`.

3. **Verifikasi:** `pytest sales/tests/test_order_services.py -q && ruff check sales`.
4. **Commit:**

```bash
git add -- sales/services.py sales/tests/test_order_services.py
git commit -m "feat: tambah layanan pesanan, reservasi FIFO, dan pembatalan"
```

---

## Task 7: Pemenuhan, tagihan, pembayaran, dan integrasi jurnal

**Files:**
- Modify: `sales/services.py`
- Create: `sales/costs.py` (fungsi total invoice dasar)
- Create: `sales/tests/test_fulfillment_payment_services.py`

**Langkah:**

1. Buat `sales/costs.py` dengan:

```python
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
MONEY = Decimal("0.01")

def invoice_snapshot_totals(invoice):
    lines = list(invoice.lines.all())
    revenue = sum((line.line_total for line in lines), ZERO)
    cost = sum((line.cost_total for line in lines), ZERO)
    return {"revenue": revenue, "cost": cost, "margin": revenue - cost}

def invoice_totals(invoice):
    snapshot = invoice_snapshot_totals(invoice)
    late_cost = sum(
        (cost.amount for line in invoice.lines.all() for cost in line.late_costs.all()),
        ZERO,
    )
    cost = snapshot["cost"] + late_cost
    statuses = {line.cost_status for line in invoice.lines.all()}
    cost_status = "provisional" if "provisional" in statuses else "final"
    return {
        "revenue": invoice.total,
        "snapshot_cost": snapshot["cost"],
        "late_cost": late_cost,
        "cogs": cost,
        "margin": invoice.total - cost,
        "cost_status": cost_status,
    }
```

2. Test `sales/tests/test_fulfillment_payment_services.py`:
   - `fulfill_sales_order`: hanya approved/partial; quantities map baris asing
     ditolak; melebihi sisa/reservasi aktif ditolak; total tagihan 0 ditolak;
     pemenuhan sebagian → status partial, penuh → fulfilled; invoice number
     unik; line snapshot harga/produk/sumber/HPP sesuai; konsumsi reservasi
     FIFO `created_at, id` dengan movement negatif; total invoice = sum line
     total.
   - Snapshot HPP baglog: `unit_cost` 8 desimal (bukan 4), `cost_total` 4
     desimal, status provisional/final sesuai overhead period; lot dengan
     sumber dua bulan satu draft → provisional; semua bulan final → final +
     `cost_finalized_at`.
   - Validasi backdate: `invoice_date < order_date`, `> today`, atau `<
     allocation.run.process_date` ditolak dan rollback penuh (reservasi utuh,
     tidak ada invoice/line).
   - `post_sales_invoice` dipanggil dalam transaksi: revenue_by_type total per
     tipe dari line total (2 desimal), cogs_by_type total snapshot HPP per tipe
     dibulatkan 2 desimal; error posting (mis. mapping dihapus/periode tutup)
     rollback invoice/line/movement/stok. `finance` nonaktif tidak membuat
     jurnal.
   - `record_sales_payment`: amount > 0, <= sisa; tanggal >= invoice_date &
     <= today; overpay/nominal 0/tanggal salah ditolak; payment membuat
     `post_sales_payment` dalam transaksi; error jurnal rollback payment;
     finance nonaktif tanpa jurnal; tenant lain invoice ditolak.
   - `invoice_balance`, `invoice_payment_status`: unpaid/partial/paid labels
     Indonesia; `invoice_queryset`, `receivable_queryset` filter status
     pembayaran/pelanggan/search dan tenant isolation.

3. Implementasi `fulfill_sales_order` di `sales/services.py`:
   - atomic lock Tenant + order; only approved/partial;
     `invoice_date = invoice_date or timezone.localdate()`; validasi tanggal
     order <= invoice_date <= today; validasi map quantities (id int/str
     konversi, baris milik order, quantity >= 0); hitung kebutuhan;
     validasi tiap baris: qty <= sisa dan <= active_reserved; total > 0;
     sebelum membuat invoice, hitung rencana konsumsi reservasi aktif per
     baris urut `created_at, id` dan validasi `invoice_date >=
     allocation.run.process_date` untuk setiap lot yang akan dikonsumsi
     (rollback bila ada yang gagal).
   - Buat `SalesInvoice` (total 0 sementara atau hitung total dulu dari line
     planned; sebaiknya hitung total di Python sebelum create, set total, lalu
     buat lines); untuk tiap baris & reserved slice:
     - movement negatif (`-take`) note nomor invoice;
     - `adapter.cost_snapshot(stock_row=StockRow(source=..., available=...), quantity=take)`;
     - `SalesInvoiceLine` dengan snapshot order line, `unit_price`,
       `line_total = quantize(unit_price*take, 2)`, cost fields;
     - invoice.total = total line (model insert; total dihitung sebelum create).
   - Panggil `adapter.after_fulfill(...)` untuk tiap produk terlibat.
   - Group revenue_by_type/cogs_by_type dari lines; panggil
     `post_sales_invoice(tenant=..., invoice_id=..., invoice_number=...,
     invoice_date=..., total=invoice.total, revenue_by_type=..., cogs_by_type=...,
     customer_id=order.customer_id, customer_name=order.customer_name,
     user=user)` dalam transaksi yang sama.
   - Update order status partial/fulfilled.
   - Implement `record_sales_payment` dengan lock dan `post_sales_payment`.
   - Implement balance/status/query helpers.

4. **Verifikasi:**
   `pytest sales/tests/test_fulfillment_payment_services.py finance/tests/test_sales_posting.py -q`
   `ruff check sales`
5. **Commit:**

```bash
git add -- sales/services.py sales/costs.py sales/tests/test_fulfillment_payment_services.py
git commit -m "feat: tambah pemenuhan, tagihan, pembayaran, dan posting jurnal penjualan"
```

---

## Task 8: Late cost overhead, hook tutup bulan, dan metrik laporan

**Files:**
- Modify: `sales/costs.py`
- Modify: `production/overhead.py`
- Create: `sales/tests/test_late_cost.py`
- Create: `sales/tests/test_report_metrics.py`

**Langkah:**

1. Test late cost:
   - `post_late_costs_for_overhead`: hanya periode final; invoice line
     provisional baglog dihitung ulang; delta positif/negatif membuat
     `SalesLateCost`; delta 0 tidak membuat baris; idempotensi panggilan ulang;
     unique `(invoice_line, overhead_period)`; `cost_status` menjadi final
     hanya bila semua Logging sumber final + `cost_finalized_at`; baris dengan
     sumber bulan tanpa periode tetap provisional tanpa error; lot lintas dua
     bulan: penutupan bulan pertama membukukan delta penuh sesuai HPP laporan
     saat itu, penutupan bulan kedua membukukan sisa hingga total
     `cost_total + late_costs` == total biaya lot final laporan HPP; tenant
     isolation; baris non-baglog/material tidak diproses.
   - Hook `close_overhead_month`: memanggil late cost dalam transaksi yang
     sama; jika hook error, penutupan overhead rollback (periode tetap draft).
   - Migration/fixture test: buat invoice lewat service lalu tutup overhead.
   - Test baris overhead tanpa periode final: provisional tetap, tidak ada
     late cost.

2. Implementasi di `sales/costs.py`:

```python
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from reporting.hpp import (
    COST_QUANTUM,
    RATE_PLACES,
    allocation_cost_snapshot,
    overhead_rate_data,
)
from tenancy.models import Tenant

ZERO = Decimal("0")


def _line_current_total(line):
    return line.cost_total + sum(
        (item.amount for item in line.late_costs.all()), ZERO
    )


def post_late_costs_for_overhead(*, period, user=None):
    from production.models import ProductionOverheadPeriod
    from .models import SalesInvoiceLine, SalesLateCost

    if period.status != ProductionOverheadPeriod.Status.FINAL:
        return 0
    with transaction.atomic():
        Tenant.objects.select_for_update(of=("self",)).get(pk=period.tenant_id)
        rates, final_months = overhead_rate_data(period.tenant)
        lines = (
            SalesInvoiceLine.objects.filter(
                invoice__tenant_id=period.tenant_id,
                product_type="baglog",
                allocation__isnull=False,
                cost_status="provisional",
            )
            .select_related(
                "allocation__run__tenant",
                "allocation__variety",
                "invoice",
            )
            .prefetch_related(
                "late_costs",
                "allocation__run__sources__sterilization_run__inputs__logging__overhead_allocation",
            )
            .order_by("id")
        )
        created = 0
        for line in lines:
            if line.late_costs.filter(overhead_period=period).exists():
                continue
            snapshot = allocation_cost_snapshot(
                line.allocation, rates=rates, final_months=final_months
            )
            target = (snapshot.unit_cost * line.quantity).quantize(
                COST_QUANTUM, rounding=ROUND_HALF_UP
            )
            current = _line_current_total(line)
            delta = target - current
            if delta != 0:
                before = (current / line.quantity).quantize(
                    RATE_PLACES, rounding=ROUND_HALF_UP
                )
                SalesLateCost.objects.create(
                    tenant=line.invoice.tenant,
                    invoice_line=line,
                    overhead_period=period,
                    amount=delta,
                    unit_cost_before=before,
                    unit_cost_after=snapshot.unit_cost,
                    note=(
                        f"Penyesuaian HPP periode overhead "
                        f"{period.period:%m/%Y}; mencakup perubahan tarif "
                        f"provisional bulan sumber yang masih draft."
                    ),
                    created_by=user,
                )
                created += 1
            if snapshot.cost_is_final:
                line.cost_status = "final"
                line.cost_finalized_at = timezone.now()
                line.save(update_fields=["cost_status", "cost_finalized_at"])
        return created
```

   Catatan: iterasi hanya baris `cost_status="provisional"` agar baris final
   tidak dihitung ulang; delta dihitung terhadap `cost_total + seluruh
   late_costs` yang sudah ada; cek `late_costs.filter(overhead_period=period)`
   menjaga idempotensi per periode. Unique constraint per
   `(invoice_line, overhead_period)` tetap wajib di model.

   - `sales_month_metrics(tenant, month_start)`:
     - definisikan helper tanggal awal/akhir bulan; ambil invoices
       `invoice_date` di bulan; lines + late costs; hitung di Python Decimal:
       `revenue`, `snapshot_cost`, `late_cost` (from `SalesLateCost` filter
       `overhead_period__period=month_start`), `cogs_total = snapshot_cost +
       late_cost`, `margin`, `invoice_count`, `payments_total` (payment_date di
       bulan), `receivable_end` = total invoices `invoice_date <= end` - sum
       payments `payment_date <= end`.
     - `period_late_costs(tenant, month_start)` queryset/dataclass untuk tabel
       late cost dengan snapshot produk/pelanggan.
     - breakdown builder `sales_month_breakdown(tenant, month_start)` untuk
       per product_type/product_name/customer_name: tiap baris {revenue, qty,
       snapshot_cost, late_cost, cogs_total, margin}; qty/revenue/snapshot dari
       lines invoice bulan M; late cost periode M dikelompokkan menurut snapshot
       line sumber; produk/pelanggan hanya late cost tetap muncul qty 0 revenue 0.

3. Ubah `production/overhead.py` `close_overhead_month` setelah loop alokasi
   selesai di dalam `with transaction.atomic()`:

```python
from sales.costs import post_late_costs_for_overhead  # lazy import di dalam fungsi

        from sales.costs import post_late_costs_for_overhead

        post_late_costs_for_overhead(period=period, user=user)
```

   Pastikan import lazy agar tidak siklus `production ↔ sales`.

4. Test report metrics:
   - `sales_month_metrics`: invoice bulan M, late cost periode M dari invoice
     bulan lain tetap dihitung di M; late cost `created_at` bulan lain tapi
     `overhead_period.period` M masuk M; breakdown total sama dengan signal;
     baris hanya-late-cost muncul; pembayaran & piutang akhir bulan; piutang
     tidak negatif; bulan kosong nol.
   - `sales_month_breakdown`: total per product_type/product/customer sama
     dengan metrics; snapshot customer_name dipakai (rename pelanggan tidak
     mengubah histori).

5. **Verifikasi:**

```bash
pytest sales/tests/test_late_cost.py sales/tests/test_report_metrics.py reporting/tests production/tests -q
ruff check sales production reporting
```

6. **Commit:**

```bash
git add -- sales/costs.py production/overhead.py sales/tests/test_late_cost.py sales/tests/test_report_metrics.py
git commit -m "feat: tambah late cost overhead dan metrik laporan penjualan"
```

---

## Task 9: Form pelanggan, harga, dan pesanan

**Files:**
- Create: `sales/forms.py`
- Create: `sales/tests/test_forms.py`

**Langkah:**

1. Test:
   - `CustomerForm`: field name/phone/email/address/note/is_active; validasi
     wajib nama, email valid, style_fields.
   - `SalePriceForm`: `price_per_unit` memakai `AngkaDecimalField`/`AngkaInput`
     (input Indonesia `1.500.000,50` → Decimal `1500000.50`), product/variety
     baglog aktif + customer aktif; validasi > 0; tanggal `effective_from`;
     `save_baglog_price` dipanggil di view/service test.
   - `SalesOrderForm`: customer aktif queryset tenant; `order_date` field date
     default localdate; note; fields.
   - `SalesOrderLineForm` / formset max 20:
     `product` queryset produk baglog aktif + master aktif tenant (label
     varietas/produk), `quantity` AngkaDecimalField (baglog integer validation),
     duplicate product validation across formset, minimal 1 baris terisi,
     reject if tenant product manipulated (queryset limits already).
   - `FulfillmentForm`: per baris `quantities`/`invoice_date`; default
     `min(remaining, reserved)`; validasi tanggal.
   - `PaymentForm`: `payment_date`, `amount` AngkaDecimalField, reference, note;
     default amount = sisa; validasi.

2. Implementasi mengikuti pola `production/forms.py` dan `tenancy/form_fields.py`:
   - Gunakan `forms.inlineformset_factory`? Lebih sederhana formset
     `formset_factory(SalesOrderLineForm, extra=1, max_num=20, can_delete=False)`
     dengan prefix `lines`; HTML repeater memakai partial baris mengikuti pola
     production `partials/material_lines.html`/`source_row.html`.
   - Semua `__init__(..., tenant=...)` membatasi queryset dan `style_fields`.
   - Jangan simpan langsung dari `ModelForm`; view memanggil service.

3. **Verifikasi:** `pytest sales/tests/test_forms.py -q && ruff check sales`.
4. **Commit:**

```bash
git add -- sales/forms.py sales/tests/test_forms.py
git commit -m "feat: tambah form pelanggan, harga, pesanan, dan pembayaran penjualan"
```

---

## Task 10: View, URL, dan template modul penjualan baglog

**Files:**
- Create/Modify: `sales/views.py` (buat baru)
- Create: `sales/urls.py`
- Modify: `config/urls.py` (tambah `path("penjualan/", include("sales.urls"))`)
- Create templates:
  - `sales/templates/sales/dashboard.html`
  - `sales/templates/sales/customers.html`
  - `sales/templates/sales/customer_form.html`
  - `sales/templates/sales/prices.html`
  - `sales/templates/sales/price_form.html`
  - `sales/templates/sales/orders.html`
  - `sales/templates/sales/order_form.html`
  - `sales/templates/sales/order_detail.html`
  - `sales/templates/sales/invoices.html`
  - `sales/templates/sales/invoice_detail.html`
  - `sales/templates/sales/receivables.html`
  - `sales/templates/sales/partials/order_line_row.html`
  - `sales/templates/sales/partials/fulfillment_row.html`
- Create: `sales/tests/test_views.py`

**URL names (wajib):**
- `sales-dashboard` `""` `/penjualan/`
- `sales-customer-list` `pelanggan/`
- `sales-customer-create` `pelanggan/baru/`
- `sales-customer-update` `pelanggan/<int:pk>/ubah/`
- `sales-price-list` `harga/`
- `sales-price-create` `harga/baru/`
- `sales-order-list` `pesanan/`
- `sales-order-create` `pesanan/baru/`
- `sales-order-detail` `pesanan/<int:pk>/`
- `sales-order-confirm` `pesanan/<int:pk>/konfirmasi/` POST
- `sales-order-reserve` `pesanan/<int:pk>/cadangkan/` POST
- `sales-order-reject` `pesanan/<int:pk>/tolak/` POST
- `sales-order-cancel` `pesanan/<int:pk>/batal/` POST
- `sales-order-fulfill` `pesanan/<int:pk>/penuhi/` POST
- `sales-invoice-list` `tagihan/`
- `sales-invoice-detail` `tagihan/<int:pk>/`
- `sales-payment-create` `tagihan/<int:pk>/bayar/` POST
- `sales-receivable-list` `piutang/`

**Test `sales/tests/test_views.py`:**
- Semua GET 200 untuk owner/admin/manager/operator/viewer dengan fitur
  `sales`; tanpa fitur → 403; tenant lain 404.
- `customer` pages: tanpa fitur `customer` → 403 walaupun `sales` aktif;
  halaman penjualan lain tetap 200 dan tidak menampilkan tombol tambah
  pelanggan; create order tanpa pelanggan aktif menampilkan empty state/pesan
  dan ditolak.
- POST aksi tulis hanya owner/admin/manager; operator/viewer 403 (customer
  save, price save, order create/confirm/reserve/reject/cancel/fulfill,
  payment create).
- Customer list search/status, price filter, order filter status/customer/
  search + pagination, invoice filter payment/cost/pelanggan/search, receivable
  filter; tenant isolation.
- Order create POST dengan data formset valid → redirect detail, snapshot
  benar; invalid (harga belum ada, stok/qty non-integer, produk duplikat) →
  200 dengan error, tidak membuat order.
- Order detail menampilkan progress, reservations, invoices, tombol kondisional
  sesuai status; confirm/reserve/cancel/fulfill POST transisi benar + redirect.
- Fulfillment POST valid → redirect invoice detail; error rollback dan pesan.
- Invoice detail menampilkan snapshot biaya, late cost, payment history, modal
  pembayaran; payment POST valid → redirect detail, terbayar benar.
- UI rules: `metric-card` tidak ada, `rounded-2xl` tidak ada, maksimal satu
  `.btn-primary` di luar `<dialog>` per halaman (helper `_without_modals`),
  status memakai `status_badge`, nomor record `font-mono`, `tabular`, tidak ada
  warna status hardcoded; tab aksesibel bila ada tab.
- `STATIC_VERSION` shell context tetap ada (tidak perlu test khusus).

**Implementasi view:**
- Decorator lokal:
  - `sales_required`: `tenant_access_required` + `feature_enabled(tenant,
    "sales")` → 403 `"Modul Penjualan belum aktif untuk tenant ini."`
  - `sales_manager_required`: sales + role OWNER/ADMIN/MANAGER.
  - `customer_required`: sales + `feature_enabled(tenant, "customer")` untuk
    halaman pelanggan.
- Semua view GET/POST sesuai HTTP method; gunakan `Paginator` (25/page),
  `select_related`/`prefetch_related`; `messages.success/error` + redirect.
- `sales_dashboard`: `sales_metrics`, `baglog_stock_rows`, pesanan/tagihan
  terbaru, quick links; `page_title="Penjualan"`, module tab `module='sales'`.
- Customer list/create/update: form halaman standar; update tetap tanpa hapus;
  `save_customer`.
- Price list/create: form hanya produk baglog; `save_baglog_price` (atau
  `save_sale_price` untuk action generik); filter; after save redirect list.
- Order list/create/detail/actions:
  - Formset POST: parse `lines-TOTAL_FORMS`/`lines-0-product`/`quantity`,
    gunakan cleaned_data; panggil `create_sales_order`.
  - Detail context progress per line (`order_line_progress`), reservations
    (lot, qty, remaining), invoices; actions sesuai status dan `can_manage`.
  - Fulfillment action: bangun form dinamis per line order; map quantities ke
    service; invoice_date; validasi error ditampilkan di halaman/modal.
- Invoice list/detail/payment: detail context `invoice_totals`,
  `invoice_balance`, `invoice_payment_status`, lines, late costs, payments;
  payment form POST panggil `record_sales_payment`.
- Receivables: `receivable_queryset`, hitung total piutang di Python/aggregate
  non-Decimal DB? Gunakan Python sum dari list (paginasi: total seluruh
  filtered list dihitung dari queryset values `total` + prefetch payments atau
  helper).
- Templates: pakai `page_header`, `module_tabs module='sales'`,
  `status_badge` dengan tone/icon/label map status (tanpa warna hardcoded),
  `empty_state`, `pagination`, `font-mono`, `tabular`, `rupiah`,
  `angka_ringkas`. Hanya satu `.btn-primary` di luar modal per halaman; aksi
  sekunder `btn-secondary`/`btn-ghost`/danger zone. Modal fulfillment/payment
  memakai `<dialog class="mp-form-dialog">` seperti overhead template.
- Halaman pelanggan tetap memakai `module='sales'` tabs dengan link Pelanggan
  hanya muncul bila `customer` aktif.

**Verifikasi:**

```bash
pytest sales/tests/test_views.py -q
ruff check sales config
python manage.py check
```

**Commit:**

```bash
git add -- sales/views.py sales/urls.py config/urls.py sales/templates sales/tests/test_views.py
git commit -m "feat: tambah halaman operasional penjualan baglog"
```

---

## Task 11: Halaman laporan bulanan penjualan

**Files:**
- Create: `reporting/sales.py`
- Modify: `reporting/views.py`
- Modify: `reporting/urls.py`
- Create: `reporting/templates/reporting/sales_report.html`
- Create: `reporting/tests/test_sales_report.py`
- Modify: `reporting/tests/conftest.py` (tambah feature `sales` agar test laporan bisa mengaktifkan; atau buat fixture lokal di test)

**Langkah:**

1. Test `reporting/tests/test_sales_report.py`:
   - `sales_month_metrics`/`build_sales_report` domain: breakdown per
     jenis/produk/pelanggan, total sama dengan signal, invoice detail memakai
     HPP snapshot (bukan late cost lifetime), late cost period table terpisah,
     late cost `overhead_period.period` filter, payments dan receivable.
   - View `/laporan/penjualan/`:
     - owner/admin/manager 200; operator/viewer 403; tanpa fitur `sales` 403;
       tenant isolation; filter `month=YYYY-MM` default bulan berjalan;
       previous/next month links.
     - signal strip berisi pendapatan, HPP total, margin, late cost periode,
       piutang akhir bulan.
     - tabs aksesibel `role="tablist"`, `aria-controls`, `role="tabpanel"`
       "Ringkasan" dan "Piutang & Pembayaran".
     - tabel ringkasan jenis produk, produk, pelanggan, detail tagihan, detail
       late cost, pembayaran, piutang; empty state bulan kosong.
     - cross-link `/laporan/hpp/`.
     - UI Ledger: tanpa `metric-card`/`rounded-2xl`, maksimal satu
       `.btn-primary` di luar modal (tombol cetak boleh `btn-secondary`), nomor
       mono, tabular.

2. Implementasi:
   - `reporting/sales.py`: `build_sales_report(tenant, month_start)` ->
     dataclass/objek dengan `metrics`, `by_product_type`, `by_product`,
     `by_customer`, `invoices`, `late_costs`, `payments`, `receivables`;
     gunakan `sales_month_metrics`, `sales_month_breakdown`,
     `period_late_costs`, `invoice_snapshot_totals`; jangan duplikasi rumus.
   - `reporting/views.py`: tambah `SALES_REPORT_ROLES = REPORT_ROLES`,
     `sales_report_required` (fitur `sales`), `sales_report(request)` GET
     memakai `parse_month`, `month_label`, `month_value`, `shift_month`,
     `timezone.localdate()`; render template dengan `module='reporting'`,
     `report_tabs`/`module_tabs`.
   - `reporting/urls.py`: `path("penjualan/", views.sales_report,
     name="sales-report")`.
   - Template `sales_report.html`: extends base, page_header, module_tabs
     `module='reporting'`, filter bulan GET, signal-strip, tabs, tables
     `data-table`, `status_badge`, `font-mono`, `tabular`, catatan late cost.

3. **Verifikasi:**

```bash
pytest reporting/tests -q
ruff check reporting
python manage.py check
```

4. **Commit:**

```bash
git add -- reporting/sales.py reporting/views.py reporting/urls.py reporting/templates/reporting/sales_report.html reporting/tests/test_sales_report.py
git commit -m "feat: tambah laporan penjualan bulanan multi-produk"
```

---

## Task 12: Fitur katalog, navigasi, tab modul, command palette, global search, audit

**Files:**
- Modify: `tenancy/management/commands/seed_catalog.py`
- Modify: `tenancy/context_processors.py`
- Modify: `tenancy/templates/tenancy/partials/module_tabs.html`
- Modify: `tenancy/views.py` (global search)
- Modify: `tenancy/audit_trail.py`
- Create/Modify: test di `tenancy/tests/` (ikuti file test existing untuk nav/feature/audit/search; jika belum ada buat `tenancy/tests/test_sales_integration.py`)

**Langkah:**

1. Test integrasi:
   - `seed_catalog`: `BASIC_FEATURES` memuat `sales` dan `customer`;
     `PRO_FEATURES` tidak menduplikasi; deskripsi Pro tidak menyebut pelanggan
     eksklusif; jalankan command dua kali idempoten; tenant Basic lama yang
     menjalankan ulang mendapat `customer`.
   - Nav: `NAV_ROUTE_MAP["sales"]="sales-dashboard"`,
     `NAV_ROUTE_MAP["customer"]="sales-customer-list"`;
     `NAV_ACTIVE_PREFIXES["sales"]=("sales-",)`, `"customer"=
     ("sales-customer-",)` dan urutan pengecekan memastikan halaman pelanggan
     aktif ke `customer`, halaman lain ke `sales`; sidebar grup "Penjualan &
     Distribusi" menampilkan Penjualan bila `sales`, Pelanggan bila `customer`.
   - Module tabs: `module='sales'` menampilkan Ringkasan, Pesanan, Tagihan,
     Piutang, Harga Jual, Pelanggan (bila customer), Laporan (link
     `sales-report`); `module='reporting'` menampilkan Laporan Penjualan bila
     fitur `sales` aktif. Tabs tidak error tanpa URL/feature.
   - Command palette: `build_command_actions` menambah "Buka penjualan",
     "Buat pesanan" (can_manage), "Tambah pelanggan" (can_manage + customer);
     operator tidak mendapat aksi tulis.
   - Global search: hasil pesanan (nomor/nama snapshot pelanggan), tagihan
     (nomor/nama snapshot pelanggan), pelanggan (nama/kontak) sesuai feature;
     isolasi tenant; URL benar.
   - Audit trail: `_eligible()` menerima app `sales`; `audited_model_labels()`
     memuat label model sales utama (`sales.Customer`, `sales.SalesOrder`,
     `sales.SalesInvoice`, dll); membuat/menghapus/mengubah objek sales menulis
     `TenantAuditLog` sesuai sinyal existing.

2. Implementasi:
   - `seed_catalog.py`: pindahkan `"customer"` ke `BASIC_FEATURES`; ubah
     deskripsi Pro menjadi mis. "Paket Basic ditambah SDM, produksi bibit, dan
     laporan analitik."
   - `context_processors.py`:
     - `NAV_ROUTE_MAP` tambah sales/customer;
     - `NAV_ACTIVE_PREFIXES` tambah; pastikan urutan dict/pengecekan
       `customer` sebelum `sales` (atau logika if url_name.startswith("sales-
       customer-") khusus) karena prefix `sales-` juga cocok
       `sales-customer-*`.
     - `build_nav_groups`: pada loop fitur, `sales`/`mushroom-sales` sudah ada;
       tambah item "Pelanggan" di grup penjualan bila feature `customer`
       (dengan `url_name` dari nav item) dan `active_code == "customer"`; jangan
       duplikasi. Bila `mushroom-sales` belum punya URL map, tetap aman
       (`if not url_name`), jangan crash.
   - `module_tabs.html`: tambah `{% elif module == 'sales' %}` dengan tab-tab
     dan kondisi active berdasarkan `request.resolver_match.url_name`; gunakan
     `{% if sales_features.customer %}` (pastikan context processor menyediakan
     `sales_features` atau gunakan `customer_enabled`) — tambahkan context
     variabel di `shell_context`/`sales` view jika perlu. Cabang reporting
     tambah link "Laporan Penjualan" bila fitur sales aktif (context
     `sales_report_available` atau cek feature via context processor).
   - `tenancy/views.py` global search: tambah blok `if
     feature_enabled(tenant, "sales")` untuk SalesOrder/SalesInvoice; blok
     `if feature_enabled(tenant, "customer")` untuk Customer; pakai
     `select_related`, `Q`, limit 5, URL detail/list.
   - `audit_trail.py`: `_eligible` app_label set tambah `"sales"`; periksa
     `audited_model_labels()` (baca fungsi sekitar baris 230) dan tambahkan
     model sales yang perlu.

3. **Verifikasi:**

```bash
pytest tenancy/tests -q
ruff check tenancy
python manage.py check
```

4. **Commit:**

```bash
git add -- tenancy/management/commands/seed_catalog.py tenancy/context_processors.py tenancy/templates/tenancy/partials/module_tabs.html tenancy/views.py tenancy/audit_trail.py tenancy/tests/test_sales_integration.py
git commit -m "feat: integrasikan penjualan ke fitur, navigasi, pencarian, dan audit"
```

---

## Task 13: Finalisasi CSS, dokumentasi, dan verifikasi UI/Playwright

**Files:**
- Modify: `config/settings.py` (`STATIC_VERSION` bump)
- Modify: `.env` lokal (TIDAK di-stage)
- Rebuild: `static/css/app.css` (via `npm run build:css`)
- Modify: `docs/STATUS.md`
- Modify: `docs/LAPORAN.md`

**Langkah:**

1. Jalankan `npm run build:css`; periksa diff CSS.
2. Naikkan `STATIC_VERSION` (mis. `0.1.27`) di `config/settings.py` dan `.env`
   lokal. Pastikan `.env` masuk `.gitignore` dan tidak di-stage.
3. Update `docs/STATUS.md`: section Penjualan Order-to-Cash (tahap baglog),
   migrasi `sales.0001`, `finance.0004`, perintah `manage.py seed_catalog` untuk
   tenant lama, dan batasan akuntansi dari §11 design. Update `docs/LAPORAN.md`
   dengan laporan penjualan bulanan.
4. **Verifikasi penuh:**

```bash
pytest -q
ruff check .
python manage.py check
python manage.py makemigrations --check --dry-run
git diff --check
npm run test:theme
npm run test:js
```

5. **Audit Playwright responsif** di dev server `127.0.0.1:8000` (session
   cookie `/tmp/hifa_session.txt`):
   - kunjungi `/penjualan/`, `/penjualan/pelanggan/`, `/penjualan/harga/`,
     `/penjualan/pesanan/`, detail pesanan, `/penjualan/tagihan/`, detail
     tagihan, `/penjualan/piutang/`, `/laporan/penjualan/` pada lebar
     1440/1280/820/390/320;
   - verifikasi tidak ada overflow horizontal, tidak ada `metric-card`/
     `rounded-2xl`, maksimal satu `.btn-primary` di luar modal, tab aksesibel,
     tidak ada teks <12px (cek computed style jika runner mendukung), tombol
     aksi sesuai peran.
   - Gunakan runner:
     `node .opencode/skills/playwright-skill/run.js /tmp/script.js`
6. **Commit** hanya file yang diinginkan (JANGAN `template-impor-bahan.xlsx`,
   `.env`):

```bash
git add -- config/settings.py static/css/app.css docs/STATUS.md docs/LAPORAN.md
git commit -m "chore: bangun ulang CSS dan dokumentasikan penjualan order-to-cash"
```

---

## Coverage Check terhadap Design Spec

- §4.1–4.11 model & append-only + snapshot: Task 3.
- §5.1 adapter & staged multi-product: Task 4.
- §5.2 pelanggan/harga: Task 5.
- §5.3 stok/metrik: Task 4–5.
- §5.4 pesanan/reservasi/pemenuhan/pembayaran: Task 6–7.
- §6 HPP snapshot, late cost, metrik bulanan: Task 2, 7, 8.
- §7 mapping akun & `post_sales_invoice`/`post_sales_payment`: Task 1.
- §8 laporan `/laporan/penjualan/` + `reporting/sales.py`: Task 11.
- §9 fitur/peran/nav/search/audit: Task 10, 12.
- §10 UI/komponen Ledger: Task 10, 11, 13.
- §11 batasan akuntansi terdokumentasi: Task 13.
- §12 migrasi/integrasi/hook/compat: Task 1–3, 8, 12–13.
- §13 keputusan terkonfirmasi: seluruh task.
- §14 strategi pengujian: test file di tiap task + verifikasi final Task 13.

## Catatan Implementasi Penting

- Jangan memakai `Sum` atas `DecimalField` uang di database untuk laporan
  penjualan/HPP; jumlahkan di Python dengan `Decimal` dan `ROUND_HALF_UP`.
- `SalesInvoiceLine.unit_cost` memakai kuantum 8 desimal dari rasio total biaya
  lot / `good_count`, bukan `cost_per_baglog` 4 desimal laporan HPP.
- `invoice_totals` (lifetime, termasuk semua late cost) dipakai untuk halaman
  detail tagihan; tabel laporan bulanan memakai snapshot (`invoice_snapshot_totals`)
  + late cost periode M. Jangan mencampur keduanya.
- Late cost dibukukan penuh atas perubahan HPP saat periode ditutup; delta
  lintas bulan disengaja dan harus diuji.
- `finance` nonaktif → tidak ada jurnal; bila aktif, kegagalan jurnal harus
  me-rollback pemenuhan/pembayaran.
- Semua perubahan template/CSS diakhiri `npm run build:css` dan bump
  `STATIC_VERSION`. Jangan pernah stage `.env` atau
  `template-impor-bahan.xlsx`.
