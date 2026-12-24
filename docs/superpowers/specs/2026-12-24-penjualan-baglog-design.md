# Penjualan Baglog Order-to-Cash — Desain

Tanggal: 24 Desember 2026
Status: Draf untuk persetujuan
Ruang lingkup: Hifa ERP tahap Penjualan Baglog order-to-cash (pelanggan,
harga jual, pesanan, reservasi lot, pemenuhan sebagian, tagihan, pembayaran,
piutang, HPP, late cost, jurnal, dan laporan) — baglog-only.

## 1. Latar Belakang dan Tujuan

Hifa sudah memiliki produksi baglog sampai Inokulasi dengan nomor lot dan
snapshot HPP per lot (`InoculationAllocation`), overhead produksi bulanan, dan
laporan HPP. Modul `sales/` baru berisi placeholder, sehingga alur penjualan
baglog belum dapat dijalankan dari pesanan pelanggan sampai penerimaan kas dan
laporan margin.

Tahap ini membangun alur order-to-cash baglog yang utuh:

1. Master pelanggan tenant-scoped dan daftar harga jual per varietas/pelanggan
   yang berlaku menurut tanggal.
2. Pesanan baglog dengan snapshot harga, konfirmasi, reservasi lot FIFO dari
   `InoculationAllocation.good_count`, dan kekurangan stok yang dapat
   dicadangkan ulang saat stok baru tersedia.
3. Pemenuhan sebagian/penuh yang mengurangi stok lot dan membuat tagihan
   beserta snapshot HPP per baris.
4. Pembayaran sebagian/penuh, piutang, dan penjagaan kelebihan bayar.
5. Penyesuaian HPP (late cost) saat periode overhead sumber lot menjadi final.
6. Jurnal keuangan untuk tagihan dan pembayaran bila fitur `finance` aktif.
7. Halaman operasional penjualan dan laporan bulanan ringkasan penjualan.

Referensi perilaku diambil dari `miselium` dan disesuaikan dengan Hifa:
Hifa tidak memiliki rak/kumbung, pemeriksaan kesiapan panen, atau alur
fruiting. Stok jual berasal langsung dari lot hasil Inokulasi.

## 2. Cakupan dan Non-Cakupan

### Termasuk
- Model dan migrasi `sales`: `Customer`, `BaglogSalePrice`, `BaglogOrder`,
  `BaglogOrderLine`, `BaglogReservation`, `BaglogReservationMovement`,
  `BaglogInvoice`, `BaglogInvoiceLine`, `BaglogLateCost`, `BaglogPayment`.
- Layanan domain di `sales/services.py` dan `sales/costs.py`.
- Form dan view native Django di `sales/` untuk ringkasan, pesanan, tagihan,
  piutang, harga jual, dan pelanggan.
- Halaman laporan bulanan `/laporan/penjualan/` di app `reporting`.
- Hook penutupan overhead produksi ke pencatatan late cost.
- Fungsi posting jurnal `post_baglog_invoice` dan `post_baglog_payment` di
  `finance/posting.py`.
- Integrasi fitur `sales` dan `customer`, navigasi sidebar/tab modul,
  command palette/global search, dan audit trail untuk model `sales`.
- Tes domain, model, form, view, izin, feature gating, isolasi tenant, jurnal,
  laporan, audit trail, dan UI.

### Tidak termasuk
- Alur panen, jamur segar, fruiting, rak/kumbung, atau kesiapan panen.
- Portal pelanggan, faktur pajak, PPN, diskon bertingkat, termin pembayaran,
  atau aging piutang berbasis jatuh tempo.
- Pengiriman/logistik, surat jalan, dan retur penjualan.
- Ekspor PDF/Excel laporan penjualan (cukup halaman layar pada tahap ini;
  ekspor dapat ditambahkan setelah tampilan stabil).
- Jurnal kapitalisasi produksi `WIP_BAGLOG → FINISHED_BAGLOG` dan jurnal beban
  overhead (lihat §11).
- Jurnal terpisah untuk late cost (lihat §11).
- Perubahan data historis setelah pesanan, tagihan, pembayaran, atau mutasi
  reservasi dibuat; semua dokumen bisnis append-only.

## 3. Prinsip Domain

- **Tenant-scoped eksplisit**: semua query memfilter `tenant=request.tenant`;
  relasi lintas tenant ditolak di model dan service.
- **Snapshot harga**: harga satuan pesanan disalin dari `BaglogSalePrice` saat
  pesanan dibuat; perubahan harga berikutnya tidak mengubah pesanan lama.
- **Snapshot HPP**: HPP per baglog dan status finalitasnya disalin ke baris
  tagihan saat pemenuhan; late cost hanya menambah baris delta, tidak mengubah
  snapshot awal.
- **Stok lot FIFO**: ketersediaan berasal dari
  `InoculationAllocation.good_count` dikurangi kuantitas terjual dan reservasi
  aktif; tidak ada tabel stok fisik terpisah.
- **Append-only**: pesanan, baris pesanan, reservasi, mutasi reservasi,
  tagihan, baris tagihan, late cost, dan pembayaran tidak dapat diedit/dihapus;
  koreksi dilakukan dengan pembatalan/pelepasan reservasi atau dokumen baru.
- **Pembulatan deterministik**: nilai penjualan (harga satuan, total baris,
  total tagihan, pembayaran) memakai 2 desimal Rupiah (`ROUND_HALF_UP`) agar
  sama dengan presisi jurnal keuangan; HPP per baglog dan total HPP/late cost
  tetap memakai 4 desimal dari laporan HPP.
- **Satu alur status**: status pesanan dan status pembayaran diturunkan dari
  aksi bisnis, bukan diisi manual.

## 4. Model Data (`sales`)

Semua model di app `sales` dengan `tenant` eksplisit kecuali model anak yang
menurunkan tenant dari induknya, serta validasi `save()`/`delete()` yang
menolak perubahan terlarang.

### 4.1 `Customer`
Pelanggan milik satu tenant.

Field: `tenant` FK CASCADE related_name `sales_customers`; `name`
CharField(180); `phone` CharField(40) blank; `email` EmailField blank;
`address` TextField blank; `note` CharField(240) blank; `is_active` Boolean
default True; `created_by` FK user SET_NULL null/blank; `created_at`,
`updated_at`.

Aturan:
- Unique `(tenant, name)` → `uniq_sales_customer_name`.
- Index `(tenant, is_active, name)`.
- `save()` menormalkan `name.strip()` dan menolak nama kosong.
- Tidak ada hard-delete dari UI; pelanggan dinonaktifkan lewat `is_active`.
  Model `delete()` menolak bila sudah dipakai pesanan/harga; pelanggan belum
  terpakai boleh dihapus hanya lewat admin/test.

### 4.2 `BaglogSalePrice`
Riwayat harga jual append-only per tenant, varietas, dan pelanggan opsional.

Field: `tenant` FK CASCADE related_name `baglog_sale_prices`; `variety` FK
`production.Variety` PROTECT related_name `baglog_sale_prices`; `customer` FK
`Customer` PROTECT null/blank related_name `baglog_sale_prices`; `price_per_baglog`
Decimal(19,2) validasi > 0; `effective_from` DateField; `created_by` FK user
SET_NULL; `created_at`.

Aturan:
- `customer=None` berarti harga dasar tenant; `customer` terisi berarti harga
  khusus pelanggan aktif tenant yang sama.
- Unique `(tenant, variety, customer, effective_from)` untuk harga khusus dan
  unique parsial untuk harga dasar (`customer IS NULL`) agar satu tanggal tidak
  punya dua harga untuk cakupan sama.
- Index `(tenant, variety, customer, effective_from)`.
- `save()` hanya insert (`pk` sudah ada → `ValueError`), memvalidasi tenant
  varietas/pelanggan, `price_per_baglog > 0`, dan menormalkan tanggal.
- `delete()` selalu `ValueError`.
- Harga berlaku pada tanggal `D` = baris dengan `effective_from <= D` terbaru
  (urut `effective_from` lalu `id`) untuk pelanggan itu; bila tidak ada, pakai
  harga dasar tenant pada tanggal yang sama; bila tetap tidak ada → error
  "Harga jual baglog untuk jenis ... belum diatur pada tanggal ...".

### 4.3 `BaglogOrder`
Pesanan pelanggan dengan nomor tenant-scoped.

Status: `submitted` ("Diajukan"), `approved` ("Disetujui"), `partial`
("Dipenuhi sebagian"), `fulfilled` ("Dipenuhi"), `rejected` ("Ditolak"),
`cancelled` ("Dibatalkan").

Field: `tenant` FK CASCADE related_name `baglog_orders`; `customer` FK
`Customer` PROTECT related_name `baglog_orders`; `order_number`
CharField(32) editable=False; `order_date` DateField default localdate; `status`
CharField(16) default submitted; `note` CharField(500) blank; `created_by` FK
user SET_NULL related_name `baglog_orders_created`; `confirmed_by` FK user
SET_NULL related_name `baglog_orders_confirmed`; `confirmed_at` DateTimeField
null/blank; `created_at`, `updated_at`.

Aturan:
- Unique `(tenant, order_number)`; index `(tenant, status, order_date)`.
- Nomor dibuat saat insert dengan pola `SO-YYYYMMDD-001` per tenant per tanggal
  pesanan, di bawah lock baris `Tenant` (`select_for_update`) dan dihitung dari
  nomor berurutan tertinggi, mirip `_next_number` produksi.
- `save()` memvalidasi pelanggan aktif dan satu tenant dengan pesanan; nomor
  tidak boleh diubah setelah tersimpan.
- `delete()` selalu `ValueError`.

### 4.4 `BaglogOrderLine`
Satu baris varietas pada pesanan.

Field: `order` FK CASCADE related_name `lines`; `variety` FK `Variety` PROTECT
related_name `baglog_order_lines`; `quantity` PositiveIntegerField validasi > 0;
`unit_price` Decimal(19,2) snapshot harga; `created_at`.

Aturan:
- Unique `(order, variety)` → `uniq_baglog_order_line_variety`.
- Check `quantity > 0` dan `unit_price > 0`.
- `save()` hanya insert; validasi varietas satu tenant dengan order; `delete()`
  selalu ditolak.
- Tidak ada edit baris; pesanan salah ditolak/dibatalkan lalu dibuat ulang.

### 4.5 `BaglogReservation`
Cadangan kuantitas satu lot untuk satu baris pesanan. Saldo reservasi
diturunkan dari ledger `BaglogReservationMovement`.

Field: `order_line` FK PROTECT related_name `reservations`; `allocation` FK
`production.InoculationAllocation` PROTECT related_name `sales_reservations`;
`quantity` PositiveIntegerField > 0; `created_by` FK user SET_NULL; `created_at`.

Aturan:
- Check `quantity > 0`; index `(allocation, created_at)`.
- `save()` hanya insert; di dalam transaksi mengunci baris `Tenant`,
  `allocation`, dan `order_line`; memvalidasi tenant sama, varietas lot sama
  dengan baris pesanan, dan kuantitas tersedia cukup:
  `good_count - terjual - reservasi aktif >= quantity`.
- `good_count` adalah stok fisik lot; `terjual` = jumlah `BaglogInvoiceLine`
  untuk alokasi itu; `reservasi aktif` = jumlah saldo mutasi seluruh reservasi
  alokasi itu (`sum(quantity_delta)`).
- `delete()` selalu ditolak.

### 4.6 `BaglogReservationMovement`
Ledger append-only perubahan saldo reservasi.

Field: `reservation` FK PROTECT related_name `movements`; `quantity_delta`
IntegerField nonzero; `note` CharField(240) blank; `created_by` FK user
SET_NULL; `created_at`.

Aturan:
- Check `quantity_delta != 0`; index `(reservation, created_at)`.
- Mutasi positif saat reservasi dibuat; negatif saat pemenuhan atau pelepasan
  pembatalan.
- `save()` hanya insert dan memvalidasi di bawah lock:
  - saldo reservasi setelah mutasi berada di `[0, reservation.quantity]`;
  - total reservasi aktif + terpenuhi pada baris pesanan tidak melebihi
    `order_line.quantity`; total aktif dihitung dari seluruh mutasi reservasi
    baris tersebut, terpenuhi dari jumlah `BaglogInvoiceLine.order_line`.
- `delete()` selalu ditolak.

### 4.7 `BaglogInvoice`
Tagihan yang lahir dari pemenuhan pesanan.

Field: `tenant` FK CASCADE related_name `baglog_invoices`; `order` FK
`BaglogOrder` PROTECT related_name `invoices`; `invoice_number`
CharField(36) editable=False; `invoice_date` DateField default localdate;
`total` Decimal(19,2) default 0; `created_by` FK user SET_NULL; `created_at`.

Aturan:
- Unique `(tenant, invoice_number)`; index `(tenant, invoice_date)`,
  `(tenant, order)`.
- Nomor `INV-BG-YYYYMMDD-0001` per tenant per tanggal invoice di bawah lock
  tenant, dihitung dari nomor berurutan tertinggi.
- `save()` hanya insert; validasi order satu tenant; total dihitung service
  dari jumlah `line_total`; `delete()` selalu ditolak.
- Pembayaran dan sisa tagihan dihitung dari `BaglogPayment` (bukan kolom saldo
  yang bisa drift).

### 4.8 `BaglogInvoiceLine`
Baris tagihan yang mengikat harga pesanan dan snapshot HPP lot.

Status biaya: `provisional` ("Provisional"), `final` ("Final"). Snapshot HPP
selalu dapat dihitung dari alokasi Inokulasi, sehingga status `unset` tidak
dipakai.

Field: `invoice` FK PROTECT related_name `lines`; `order_line` FK
`BaglogOrderLine` PROTECT related_name `invoice_lines`; `allocation` FK
`InoculationAllocation` PROTECT related_name `sales_invoice_lines`; `quantity`
PositiveIntegerField > 0; `unit_price` Decimal(19,2); `line_total`
Decimal(19,2); `unit_cost` Decimal(27,8) default 0; `cost_total`
Decimal(19,4) default 0; `cost_status` CharField(12) default provisional;
`cost_finalized_at` DateTimeField null/blank.

Aturan:
- Check `quantity > 0`, `unit_price > 0`, `cost_total >= 0`; index
  `(allocation, invoice)`, `(invoice, order_line)`.
- `save()` hanya insert; validasi:
  - `order_line.order == invoice.order`;
  - `allocation.variety == order_line.variety` dan tenant lot = tenant
    invoice;
  - `unit_price == order_line.unit_price`;
  - `line_total == unit_price * quantity` (kuantum 2 desimal);
  - `cost_total == unit_cost * quantity` (kuantum 4 desimal).
- `delete()` selalu ditolak.

### 4.9 `BaglogLateCost`
Baris selisih HPP setelah tagihan terbit karena overhead sumber lot menjadi
final. Tidak mengubah snapshot awal baris tagihan.

Field: `tenant` FK CASCADE related_name `baglog_late_costs`; `invoice_line` FK
`BaglogInvoiceLine` PROTECT related_name `late_costs`; `overhead_period` FK
`production.ProductionOverheadPeriod` PROTECT null/blank related_name
`baglog_late_costs`; `amount` Decimal(19,4); `unit_cost_before`
Decimal(27,8); `unit_cost_after` Decimal(27,8); `note` CharField(240) blank;
`created_by` FK user SET_NULL; `created_at`.

Aturan:
- Check `amount != 0`; index `(tenant, overhead_period)`.
- `save()` hanya insert; validasi satu tenant dengan invoice line dan periode
  overhead; `delete()` selalu ditolak.

### 4.10 `BaglogPayment`
Pembayaran atas tagihan.

Field: `invoice` FK `BaglogInvoice` PROTECT related_name `payments`;
`payment_date` DateField default localdate; `amount` Decimal(19,2) > 0;
`reference` CharField(100) blank; `note` CharField(240) blank; `created_by` FK
user SET_NULL; `created_at`.

Aturan:
- Check `amount > 0`; index `(invoice, payment_date)`.
- `save()` hanya insert; validasi nominal tidak melebihi sisa tagihan di bawah
  lock tenant + invoice; `delete()` selalu ditolak.
- Tidak ada tabel kredit/nota; koreksi pembayaran belum tersedia pada tahap
  ini.

## 5. Layanan Penjualan (`sales/services.py`)

### 5.1 Pelanggan dan harga
- `customer_queryset(tenant, *, search="", active_only=False)` — daftar
  pelanggan tenant.
- `save_customer(*, tenant, user, name, phone, email, address, note,
  is_active=True, customer=None)` — transaksi atomik, validasi nama unik per
  tenant, normalisasi teks, simpan pelanggan. Edit tidak mengubah riwayat
  transaksi.
- `current_baglog_price(*, tenant, customer, variety, on_date)` — resolusi harga
  khusus pelanggan lalu harga dasar; error jelas bila belum ada.
- `save_sale_price(*, tenant, user, variety_id, customer_id, price_per_baglog,
  effective_from)` — transaksi atomik, validasi varietas/pelanggan aktif satu
  tenant, tolak duplikat cakupan+tanggal, insert `BaglogSalePrice`; tidak
  menyediakan edit/delete.
- `sale_price_rows(tenant, *, variety_id=None, customer_id=None, on_date=None)`
  — baris harga untuk daftar dengan label status berlaku/akan datang dan harga
  yang berlaku saat ini per cakupan.

### 5.2 Ketersediaan stok lot
- `allocation_stock_row(allocation)` — `good_count`, `sold`, `reserved`,
  `available`; semua dihitung dengan Python Decimal/int dari query tenant.
- `stock_rows(*, tenant, variety, on_date=None)`:
  - ambil `InoculationAllocation` tenant untuk varietas tersebut,
    `select_related("run", "variety")`, urut `run.process_date`, `id` (FIFO);
  - `sold` = jumlah `BaglogInvoiceLine.quantity` per alokasi;
  - `reserved` = jumlah saldo mutasi reservasi aktif per alokasi;
  - `available = max(good_count - sold - reserved, 0)`;
  - hanya baris `available > 0` yang dikembalikan.
  - Tidak ada pemeriksaan kesiapan/inkubasi; seluruh `good_count` dianggap
    stok jual. Parameter `on_date` dipertahankan untuk kompatibilitas
    tanda tangan dan masa depan, tetapi tidak memfilter lot.
- `baglog_sales_metrics(tenant, *, month_start=None)` — total stok baik,
  terjual, dicadangkan, tersedia, pesanan aktif, piutang, pendapatan bulan
  berjalan, dan jumlah tagihan; dipakai dashboard.

### 5.3 Pesanan dan reservasi
- `create_baglog_order(*, tenant, customer_id, user, order_date, note, lines)`:
  - transaksi atomik, lock tenant;
  - pelanggan harus aktif dan milik tenant;
  - minimal satu baris; varietas aktif satu tenant; satu varietas hanya sekali
    per pesanan; `quantity` bilangan bulat > 0;
  - setiap baris mengambil `current_baglog_price` pada `order_date` dan
    disimpan sebagai snapshot `unit_price`;
  - membuat `BaglogOrder` berstatus `submitted` dan baris-barisnya.
- `confirm_baglog_order(*, tenant, order_id, user, on_date=None)`:
  - hanya `submitted`; lock tenant dan order;
  - panggil `_reserve_available` untuk mencadangkan stok FIFO yang tersedia;
    kekurangan boleh menunggu (pesanan tetap `approved`);
  - isi `confirmed_by`, `confirmed_at`, status `approved`.
- `reserve_new_baglog_stock(*, tenant, order_id, user, on_date=None)`:
  - hanya `approved`/`partial`; lock tenant dan order; jalankan reservasi FIFO
    untuk sisa kebutuhan yang belum tercadangkan; tidak mengubah status.
- `_reserve_available`:
  - per baris urut `id`, hitung sisa = `quantity - terpenuhi - reservasi aktif`;
  - iterasi `stock_rows(tenant, variety)` FIFO; ambil `min(sisa, available)`;
  - buat `BaglogReservation` dan `BaglogReservationMovement(+take)` dengan
    catatan nomor pesanan.
- `reject_or_cancel_baglog_order(*, tenant, order_id, user, cancel=False)`:
  - `reject` hanya dari `submitted` → `rejected`;
  - `cancel` hanya dari `approved`/`partial` → `cancelled`; lepaskan seluruh
    saldo reservasi aktif dengan mutasi negatif bernote nomor pesanan;
  - status lain ditolak.
- `fulfill_baglog_order(*, tenant, order_id, user, quantities, invoice_date=None)`:
  - hanya `approved`/`partial`; lock tenant + order;
  - `quantities` memetakan id baris pesanan → jumlah integer ≥ 0; baris asing
    ditolak; jumlah tidak boleh melebihi sisa pesanan maupun reservasi aktif
    baris; total tagihan harus > 0;
  - buat `BaglogInvoice` dan nomor di bawah lock tenant;
  - untuk tiap baris, konsumsi reservasi aktif urut `created_at`, `id`; tiap
    pengambilan membuat mutasi reservasi negatif dan `BaglogInvoiceLine`
    dengan lot, qty, harga snapshot, serta snapshot HPP (`unit_cost`,
    `cost_total`, `cost_status`, `cost_finalized_at`);
  - `cost_status` = `final` bila seluruh Logging sumber lot sudah berperiode
    overhead final, selain itu `provisional`;
  - total invoice = jumlah `line_total`; status order menjadi `fulfilled` bila
    seluruh baris terpenuhi, selain itu `partial`;
  - panggil `post_baglog_invoice` di transaksi yang sama; error jurnal
    membatalkan seluruh pemenuhan.
- `record_baglog_payment(*, tenant, invoice_id, user, payment_date, amount,
  reference="", note="")`:
  - transaksi atomik, lock tenant + invoice;
  - `amount > 0` dan `amount <= total - jumlah pembayaran`;
  - buat `BaglogPayment`, lalu panggil `post_baglog_payment` di transaksi yang
    sama; error jurnal membatalkan pembayaran.
- `invoice_balance(invoice)`, `invoice_payment_status(invoice)`:
  - saldo = `invoice.total - sum(payments.amount)`;
  - status: `unpaid` bila belum ada pembayaran, `partial` bila
    `0 < dibayar < total`, `paid` bila saldo 0. Label Indonesia: "Belum
    dibayar", "Dibayar sebagian", "Lunas".
- `order_line_progress(line)` — `ordered`, `fulfilled`, `reserved`,
  `shortage = max(ordered - fulfilled - reserved, 0)`.
- `invoice_queryset(tenant, ...)`, `receivable_queryset(tenant, ...)`,
  `order_queryset(tenant, ...)` — filter tenant + pencarian + status + pelanggan
  untuk view, tanpa agregasi Decimal di database.

## 6. HPP Snapshot dan Late Cost (`sales/costs.py` + `reporting/hpp.py`)

- Tambahkan helper publik di `reporting/hpp.py`:
  - `allocation_source_loggings(allocation)`: kumpulan `BaglogLogging` unik
    dari `allocation.run.sources → sterilization_run.inputs → logging`.
  - `allocation_cost_snapshot(allocation, *, rates=None, final_months=None)`:
    memakai `HppLot.from_allocation` + `overhead_for_allocation` untuk
    mendapatkan `(unit_cost, cost_is_final)`; `cost_is_final` benar bila semua
    logging sumber berada di bulan dengan `ProductionOverheadPeriod` final.
  - Ekspose `_overhead_rate_data` sebagai `overhead_rate_data` atau pertahankan
    alias privat untuk kompatibilitas laporan yang sudah ada.
- `invoice_totals(invoice)`:
  - `late_cost = sum(line.late_costs.amount)`;
  - `cogs = sum(line.cost_total) + late_cost`;
  - `margin = invoice.total - cogs`;
  - status biaya = `provisional` bila ada baris provisional, selain itu
    `final`; sertakan label tampilan.
- `post_late_costs_for_overhead(*, period, user)`:
  - hanya untuk periode `final`; dipanggil dari
    `production.overhead.close_overhead_month` di dalam transaksi yang sama
    setelah alokasi overhead dibuat (import lazy untuk menghindari siklus);
  - lock tenant; hitung ulang `overhead_rate_data` dan `final_months`;
  - iterasi seluruh `BaglogInvoiceLine` tenant berstatus `provisional`
    (select related/prefetch sumber) dan baris belum final;
  - target total = `unit_cost_baru * quantity` (kuantum 4 desimal); delta =
    target − (line.cost_total + jumlah late cost yang sudah ada);
  - bila delta ≠ 0, buat `BaglogLateCost` dengan `overhead_period`,
    `unit_cost_before = current_total / quantity` (8 desimal), `unit_cost_after`,
    catatan tanggal periode;
  - bila semua Logging sumber lot sudah final, update baris menjadi
    `cost_status=final` dan `cost_finalized_at`; baris dengan sumber belum
    final tetap provisional;
  - idempoten: pemanggilan ulang tidak membuat delta nol; periode final tidak
    dapat dibuka kembali sehingga late cost tidak berulang untuk periode sama.
- `sales_month_metrics(tenant, month_start)`:
  - tagihan pada bulan berjalan: pendapatan, HPP termasuk late cost, margin,
    jumlah tagihan;
  - late cost difilter berdasarkan `overhead_period.period` = bulan terpilih
    (bukan bulan `created_at`); tanggal pembuatan tetap ditampilkan pada
    rincian laporan;
  - pembayaran diterima pada bulan terpilih berdasarkan `payment_date`;
  - piutang akhir bulan = total tagihan bertanggal ≤ akhir bulan dikurangi
    pembayaran bertanggal ≤ akhir bulan.

## 7. Integrasi Keuangan (`finance/posting.py`)

Tambahkan dua fungsi mengikuti pola `post_material_*`: gate fitur `finance`,
`ensure_ledger`, floor tanggal ke `finance_start_date` + catatan
"diakui saat mulai buku besar", status `POSTED` untuk owner dan `DRAFT` untuk
peran lain, serta `create_journal` idempoten lewat `source_key`.

### 7.1 `post_baglog_invoice`
- Parameter: `tenant`, `invoice_id`, `invoice_number`, `invoice_date`, `total`,
  `cost_total`, `memo=None`, `customer_id`, `customer_name`, `user`.
- Bila `finance` nonaktif → `None`.
- Total tagihan > 0 (sudah 2 desimal, sama persis dengan `JournalLine`):
  - `Dr AR` / `Cr SALES_REVENUE_BAGLOG` sebesar total tagihan;
  - bila `cost_total > 0`: `Dr COGS_BAGLOG` / `Cr FINISHED_BAGLOG` sebesar
    `_money(cost_total)` (snapshot HPP 4 desimal dibulatkan ke 2 desimal untuk
    jurnal; laporan HPP tetap 4 desimal).
- `entry_type=SALES`, `source_module="sales"`,
  `source_type="baglog_invoice"`, `source_id=str(invoice_id)`,
  `source_key=f"baglog_invoice:{invoice_id}"`, party customer.
- Deskripsi: `Penjualan baglog {invoice_number} · {customer_name}` + catatan
  pengakuan tanggal, maksimal 255 karakter.

### 7.2 `post_baglog_payment`
- Parameter: `tenant`, `payment_id`, `invoice_number`, `payment_date`, `amount`,
  `user`.
- Bila `finance` nonaktif → `None`.
- `Dr CASH` / `Cr AR` sebesar pembayaran.
- `entry_type=SALES`, `source_module="sales"`,
  `source_type="baglog_payment"`, `source_id=str(payment_id)`,
  `source_key=f"baglog_payment:{payment_id}"`.
- Deskripsi: `Pembayaran tagihan {invoice_number}` + catatan pengakuan tanggal.
- Error validasi/posting dibungkus `ValueError("Jurnal ... gagal dibuat: ...")`
  sehingga transaksi sumber rollback.

## 8. Laporan (`reporting`)

### 8.1 Halaman `/laporan/penjualan/`
- Gating fitur `sales`; hanya owner/admin/manager (seperti laporan HPP).
- Filter bulan GET (`month=YYYY-MM`, default bulan berjalan), navigasi bulan
  lalu/depan, tombol cetak browser.
- Signal strip: pendapatan bulan, HPP terjual (termasuk late cost), margin,
  late cost diposting, piutang akhir bulan.
- Tabs aksesibel: "Ringkasan" dan "Piutang & Pembayaran".
- Ringkasan:
  - tabel penjualan per varietas: qty terjual, pendapatan, HPP, margin;
  - tabel penjualan per pelanggan: jumlah tagihan, pendapatan, HPP, margin;
  - rincian tagihan bulan terpilih: nomor (mono), tanggal, pelanggan,
    total, status biaya (badge), HPP termasuk late cost, margin;
  - rincian late cost bulan terpilih (difilter `overhead_period.period`):
    tanggal pembuatan, nomor tagihan, lot, periode overhead, nominal delta.
- Piutang & Pembayaran:
  - daftar pembayaran bulan terpilih: tanggal, nomor tagihan, pelanggan,
    nominal, referensi;
  - daftar tagihan dengan saldo > 0 per akhir bulan: nomor, tanggal,
    pelanggan, total, dibayar s.d. bulan, saldo.
- Fungsi domain di `reporting/sales.py` (dataclass/report builder) memakai
  ulang `invoice_totals` dan `sales_month_metrics`; tidak menduplikasi rumus
  HPP.
- Tautan silang ke `/laporan/hpp/` untuk detail HPP lot.
- Tidak ada PDF/Excel pada tahap ini (lihat non-cakupan).

## 9. Akses, Fitur, dan Navigasi

- **Fitur**:
  - `sales` menggerakkan dashboard/pesanan/tagihan/piutang/harga jual dan
    laporan penjualan;
  - `customer` menggerakkan halaman pelanggan.
  - Paket Basic sudah memuat `sales`, sehingga `customer` ditambahkan ke
    `BASIC_FEATURES` di `seed_catalog.py` (dan deskripsi paket Pro disesuaikan
    agar tidak menyebut pelanggan sebagai eksklusif Pro). Instalasi lama perlu
    menjalankan `manage.py seed_catalog` agar langganan Basic mendapat fitur
    `customer`.
- **Peran**:
  - semua anggota aktif boleh melihat daftar/detail pesanan, tagihan, piutang,
    harga jual, pelanggan, dan ringkasan; halaman laporan penjualan mengikuti
    aturan laporan: owner/admin/manager saja.
  - aksi tulis (pelanggan, harga, buat/konfirmasi/cadangkan ulang/tolak/batal
    pesanan, pemenuhan, pembayaran) hanya owner/admin/manager; viewer/operator
    melihat halaman tanpa tombol aksi.
- **Navigasi**:
  - `NAV_ROUTE_MAP`: `sales → sales-dashboard`,
    `customer → sales-customer-list`.
  - `NAV_ACTIVE_PREFIXES`: `sales → ("sales-",)`, `customer →
    ("sales-customer-",)` dengan urutan pengecekan yang memastikan halaman
    pelanggan mengaktifkan `customer` dan halaman penjualan lain mengaktifkan
    `sales`.
  - Sidebar grup "Penjualan & Distribusi" menampilkan "Penjualan" (jika fitur
    `sales`) dan "Pelanggan" (jika fitur `customer`).
  - `module_tabs.html` mendapat cabang `module='sales'` dengan tab Ringkasan,
    Pesanan, Tagihan, Piutang, Harga Jual, Pelanggan (bila `customer` aktif), dan
    Laporan; cabang `module='reporting'` mendapat tab "Laporan Penjualan" bila
    fitur `sales` aktif.
  - Command palette (`build_command_actions`) mendapat "Buka penjualan", "Buat
    pesanan" (can_manage), dan "Tambah pelanggan" (can_manage + fitur customer).
  - Global search menambahkan hasil pesanan (nomor/nama pelanggan), tagihan
    (nomor/nama pelanggan), dan pelanggan (nama/kontak) bila fitur aktif.
- **Audit trail**:
  - tambahkan `sales` ke `_eligible()` dan `audited_model_labels()` di
    `tenancy/audit_trail.py`; `Customer`, pesanan, reservasi, mutasi, tagihan,
    late cost, dan pembayaran tercatat create/update/delete sesuai sinyal
    existing; dokumen append-only tetap teraudit saat dibuat.

## 10. UI dan Kontrak Tampilan

Semua halaman memperluas `base.html`, memakai `page_header`, `module_tabs`,
`metric`/`signal-strip`, `status_badge`, `empty_state`, `pagination`, dan
token desain Hifa. Aturan Ledger: tanpa warna status hardcoded, tanpa
`metric-card`, tanpa `rounded-2xl`, ikon + label, nomor record monospace,
angka tabular, teks minimal 12px, dan maksimal satu `.btn-primary` di luar
modal per halaman.

### 10.1 Ringkasan `/penjualan/` (`sales-dashboard`)
- Signal strip: stok tersedia, stok dicadangkan, pesanan aktif, piutang
  belum lunas, pendapatan bulan berjalan.
- Panel stok siap jual per varietas/lot (FIFO): lot mono, varietas, tanggal
  inokulasi, baik, terjual, dicadangkan, tersedia.
- Daftar pesanan terbaru dan tagihan terbaru dengan badge status; tautan cepat
  sesuai peran.

### 10.2 Pelanggan
- `/penjualan/pelanggan/`: daftar dengan filter cari + status aktif, kolom nama,
  kontak, telepon/email, status (badge), aksi edit; tombol "Tambah pelanggan".
- `/penjualan/pelanggan/baru/` dan `/<id>/ubah/`: form halaman standar;
  `is_active` dapat diubah saat edit; tidak ada tombol hapus.

### 10.3 Harga Jual
- `/penjualan/harga/`: filter varietas/pelanggan, tabel riwayat harga
  (berlaku mulai, varietas, cakupan pelanggan/harga dasar, harga, status
  berlaku/akan datang), tombol "Tambah harga".
- `/penjualan/harga/baru/`: form harga dengan input angka Indonesia
  (`AngkaDecimalField`), validasi duplikat dan harga > 0; setelah simpan
  kembali ke daftar dengan toast. Tidak ada edit/hapus.

### 10.4 Pesanan
- `/penjualan/pesanan/`: filter status, pelanggan, dan pencarian nomor/nama
  pelanggan; tabel nomor (mono), tanggal, pelanggan, status (badge), total
  nilai pesanan, jumlah baris, progres pemenuhan; paginasi.
- `/penjualan/pesanan/baru/`: form pelanggan aktif, tanggal pesanan, catatan,
  repeater maksimal 20 baris (varietas aktif + jumlah diisi angka Indonesia).
  Form menegaskan harga diambil dari daftar harga berlaku pada tanggal
  pesanan.
- `/penjualan/pesanan/<id>/`: ringkasan status/nomor/pelanggan/tanggal, progress
  per baris (dipesan, terpenuhi, dicadangkan, kekurangan), rincian reservasi
  (lot mono, qty, sisa saldo), daftar tagihan terkait, dan aksi kondisional:
  - `submitted`: tombol Konfirmasi (btn-primary) dan Tolak (secondary/danger
    sesuai konvensi);
  - `approved`/`partial`: tombol Cadangkan Stok Baru bila ada kekurangan, dan
    Penuhi Pesanan (membuka modal pemenuhan);
  - `approved`/`partial`: Batalkan Pesanan di danger zone (bukan di header);
  - `fulfilled`/`rejected`/`cancelled`: hanya informasi.
- Modal pemenuhan: per baris pesanan menampilkan sisa pesanan dan reservasi
  aktif, input jumlah dipenuhi (default `min(sisa, reservasi)`), tanggal
  invoice; validasi server; setelah sukses redirect ke detail tagihan.
- Tidak ada edit/hapus pesanan.

### 10.5 Tagihan dan Piutang
- `/penjualan/tagihan/`: filter status pembayaran (belum/sebagian/lunas),
  pelanggan, pencarian nomor/pelanggan; tabel nomor (mono), tanggal, pelanggan,
  pesanan, total, dibayar, sisa, status pembayaran (badge), status biaya
  (badge); paginasi.
- `/penjualan/tagihan/<id>/`: identitas tagihan, pelanggan, pesanan, total,
  dibayar, sisa (tabular), status pembayaran dan status biaya; tabel baris
  (varietas, lot mono, qty, harga, line total, HPP/baglog, HPP total, status
  biaya); daftar late cost; ringkasan HPP/margin; riwayat pembayaran; modal
  pembayaran (tanggal, nominal default sisa, referensi, catatan) dengan tombol
  "Catat pembayaran" (satu-satunya btn-primary halaman).
- `/penjualan/piutang/`: daftar tagihan dengan saldo > 0, filter pelanggan dan
  pencarian, total piutang di signal strip, tautan ke detail tagihan.

### 10.6 Laporan `/laporan/penjualan/`
- Memakai `module_tabs module='reporting'`; filter bulan; signal strip;
  tab aksesibel "Ringkasan" dan "Piutang & Pembayaran"; tabel responsif dan
  catatan bahwa late cost mengoreksi HPP tanpa mengubah snapshot awal.

## 11. Batasan Akuntansi yang Diketahui (Penting)

- Sejak tahap Produksi Baglog, konsumsi bahan sudah didebit ke `WIP_BAGLOG`.
  Belum ada jurnal yang memindahkan `WIP_BAGLOG` ke `FINISHED_BAGLOG` saat lot
  Inokulasi selesai, dan belum ada jurnal beban overhead karena mapping beban
  overhead belum lengkap.
- **Keputusan ruang lingkup yang sudah dikonfirmasi**: tahap ini memposting
  jurnal penjualan lengkap (AR/pendapatan dan COGS/persediaan) seperti §7,
  sedangkan jurnal kapitalisasi produksi, jurnal overhead, dan jurnal late cost
  ditunda ke tahap akuntansi tersendiri. Akibatnya, `FINISHED_BAGLOG` dapat
  bersaldo negatif sementara sampai tahap kapitalisasi diimplementasikan.
  Keterbatasan ini harus dicatat pada dokumentasi/status dan catatan jurnal.
- Late cost dicatat sebagai dokumen domain dan memengaruhi laporan HPP/margin,
  tetapi **belum dijurnal terpisah** pada tahap ini; penjurnalannya menunggu
  desain kapitalisasi produksi/overhead agar tidak menambah selisih akun
  persediaan.

## 12. Migrasi, Integrasi, dan Kompatibilitas

- Migrasi baru `sales/migrations/0001_initial.py`; tidak mengubah model
  produksi/inventori/finance yang sudah ada selain hook layanan.
- `production/overhead.py`: setelah alokasi dibuat di
  `close_overhead_month`, panggil `post_late_costs_for_overhead(period=period,
  user=user)` secara lazy import di dalam transaksi yang sama.
- `reporting/hpp.py`: tambahkan helper publik snapshot biaya lot tanpa mengubah
  hasil laporan HPP yang ada; pertahankan kompatibilitas pemanggil lama.
- `finance/posting.py`: tambah fungsi tanpa mengubah fungsi yang ada.
- `tenancy/management/commands/seed_catalog.py`: `customer` masuk Basic;
  deskripsi Pro disesuaikan.
- `tenancy/context_processors.py`, `tenancy/templates/tenancy/partials/module_tabs.html`,
  `tenancy/views.py` (global search), `config/urls.py` (`penjualan/` dan
  `laporan/penjualan/`).
- `tenancy/audit_trail.py`: aktifkan audit untuk app `sales`.
- Dokumentasi `docs/STATUS.md` dan `docs/LAPORAN.md` diperbarui setelah
  implementasi; `STATIC_VERSION` dinaikkan dan aset CSS dibangun ulang.

## 13. Keputusan yang Sudah Dikonfirmasi

1. **Kemasan fitur pelanggan**: fitur `customer` ditambahkan ke paket Basic
   (via `seed_catalog`) agar tenant Basic dapat memakai master pelanggan untuk
   penjualan; deskripsi paket Pro disesuaikan. Halaman pelanggan tetap digate
   fitur `customer`; tenant Basic lama perlu menjalankan ulang
   `manage.py seed_catalog`.
2. **Jurnal penjualan vs kapitalisasi produksi**: memposting jurnal penjualan
   lengkap (AR/pendapatan dan COGS/persediaan) sekarang; kapitalisasi
   produksi, jurnal overhead, dan jurnal late cost ditunda ke tahap berikutnya
   dengan keterbatasan yang dicatat di §11.
3. **Presisi nilai penjualan**: nilai penjualan (harga, total tagihan,
   pembayaran) memakai 2 desimal agar sinkron persis dengan jurnal keuangan;
   HPP/late cost tetap 4 desimal untuk laporan.
4. **Periode late cost di laporan**: difilter berdasarkan
   `overhead_period.period` (bulan periode overhead), bukan bulan pembuatan.
5. **Status biaya baris tagihan**: hanya `provisional` dan `final`; snapshot
   HPP selalu tersedia saat pemenuhan sehingga status `unset` tidak dipakai.

## 14. Strategi Pengujian

- **Model**: constraint unik tenant/nomor, validasi tenant, imutabilitas
  append-only, larangan delete, check nominal/kuantitas, nomor otomatis
  berurutan, snapshot harga/HPP.
- **Layanan pelanggan & harga**: buat/edit pelanggan, unik nama, resolusi harga
  khusus > dasar, filter `effective_from`, error harga belum diatur, tolak
  duplikat, tolak edit/hapus harga.
- **Stok & reservasi**: FIFO lintas lot/varietas, stok kurang tetap approved
  dengan shortage, cadangkan ulang setelah ada lot baru, tolak over-reserve,
  tenant/varietas salah, pelepasan reservasi saat batal, saldo mutasi tidak
  negatif/melebihi batas.
- **Pemenuhan & tagihan**: pemenuhan sebagian dan penuh, snapshot harga/HPP,
  status biaya provisional/final, tolak overfulfill/overreserve/tanpa reservasi,
  update status partial/fulfilled, nomor invoice unik, total invoice tepat.
- **Pembayaran & piutang**: bayar sebagian/lunas, tolak overpay/nominal nol,
  saldo dan status pembayaran, laporan piutang, pembayaran tenant lain ditolak.
- **Late cost**: tutup overhead memicu delta positif/negatif, status final
  hanya saat semua sumber lot final, tidak ada delta nol, idempotensi, tenant
  isolation, rollback bila error.
- **Jurnal**: fitur finance nonaktif tidak membuat jurnal; owner posted, peran
  lain draft; mapping AR/pendapatan/COGS/persediaan/kas; idempotensi source_key;
  error posting rollback pemenuhan/pembayaran; floor tanggal buku besar.
- **Laporan**: metrik bulan terpilih, HPP termasuk late cost, margin,
  pembayaran, piutang akhir bulan, breakdown varietas/pelanggan, filter bulan,
  isolasi tenant, gating fitur/peran.
- **View & UI**: semua halaman 200/403 sesuai fitur/peran, action POST menolak
  operator/viewer, form validasi, filter/pagination, tab aksesibel, badge status,
  maksimal satu `.btn-primary` di luar modal, tanpa warna hardcoded/`rounded-2xl`,
  tautan navigasi sesuai fitur, audit trail `sales` tercatat.
- **Verifikasi penuh**: `pytest`, `ruff check .`, `manage.py check`,
  `manage.py makemigrations --check --dry-run`, `git diff --check`,
  `npm run build:css`, `npm run test:theme`, `npm run test:js`, dan audit
  Playwright responsif 1440/1280/820/390/320 tanpa overflow horizontal.
