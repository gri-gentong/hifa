# Penjualan Multi-Produk Order-to-Cash — Desain (Tahap 1: Baglog)

Tanggal: 24 Desember 2026
Status: Draf untuk persetujuan
Ruang lingkup: inti order-to-cash generik untuk produk baglog, bibit, jamur
segar, dan bahan baku; implementasi tahap ini mengaktifkan penjualan **baglog**
terlebih dahulu. Mencakup pelanggan, harga jual, pesanan, reservasi stok,
pemenuhan sebagian, tagihan, pembayaran, piutang, HPP, late cost, jurnal, dan
laporan. Tahap berikutnya (bibit, bahan baku, jamur segar) memakai inti yang
sama tanpa merombak skema dokumen penjualan.

## 1. Latar Belakang dan Tujuan

Hifa sudah memiliki produksi baglog sampai Inokulasi dengan nomor lot dan
snapshot HPP per lot (`InoculationAllocation`), overhead produksi bulanan,
laporan HPP, stok bahan baku berbasis `MaterialBalance`, dan stok bibit sebagai
`Material` yang tertaut ke `BibitProduct`. Modul `sales/` baru berisi
placeholder, sehingga alur penjualan belum dapat dijalankan dari pesanan
pelanggan sampai penerimaan kas dan laporan margin.

Selain baglog, Hifa juga menjual/memperdagangkan bibit, jamur segar (kelak
setelah modul panen tersedia), dan kemungkinan bahan baku. Karena itu skema
dan layanan inti penjualan dirancang generik sejak awal, dengan adapter per
jenis produk untuk ketersediaan stok, reservasi, dan snapshot HPP.

Tahap 1 (didesain dan diimplementasikan sekarang) membangun inti generik
tersebut dan mengaktifkan alur penjualan baglog secara utuh:

1. Master pelanggan tenant-scoped dan daftar harga jual per produk/pelanggan
   yang berlaku menurut tanggal.
2. Katalog `SalesProduct` generik untuk identitas produk yang dijual
   (baglog via varietas, bibit via `BibitProduct`, bahan baku via `Material`,
   jamur segar disiapkan untuk adapter berikutnya).
3. Pesanan dengan snapshot harga, konfirmasi, reservasi stok FIFO, dan
   kekurangan stok yang dapat dicadangkan ulang saat stok baru tersedia.
4. Pemenuhan sebagian/penuh yang membuat tagihan beserta snapshot HPP per
   baris; untuk baglog stok berasal dari lot Inokulasi.
5. Pembayaran sebagian/penuh, piutang, dan penjagaan kelebihan bayar.
6. Penyesuaian HPP (late cost) saat periode overhead sumber lot baglog menjadi
   final.
7. Jurnal keuangan multi-produk: pendapatan dan HPP dipisah per jenis produk
   dengan mapping akun masing-masing.
8. Halaman operasional penjualan baglog dan laporan bulanan penjualan dengan
   rincian per jenis produk.

Referensi perilaku diambil dari `miselium` dan disesuaikan dengan Hifa:
Hifa tidak memiliki rak/kumbung, pemeriksaan kesiapan panen, atau alur
fruiting. Untuk baglog, stok jual berasal langsung dari lot hasil Inokulasi.

## 2. Cakupan dan Non-Cakupan

### Termasuk
- Model dan migrasi `sales`:
  `Customer`, `SalesProduct`, `SalesPrice`, `SalesOrder`, `SalesOrderLine`,
  `SalesReservation`, `SalesReservationMovement`, `SalesInvoice`,
  `SalesInvoiceLine`, `SalesLateCost`, `SalesPayment`.
- Registry adapter produk `sales/products.py` (antarmuka stok, reservasi,
  snapshot HPP, dan akun jurnal per jenis produk) dengan adapter baglog
  lengkap; adapter bibit/bahan baku/jamur disiapkan sebagai kontrak dan
  ditolak dengan pesan jelas sampai tahap implementasinya.
- Layanan domain di `sales/services.py` dan `sales/costs.py`.
- Form dan view native Django di `sales/` untuk ringkasan, pesanan, tagihan,
  piutang, harga jual, dan pelanggan (UI tahap ini menampilkan produk baglog).
- Halaman laporan bulanan `/laporan/penjualan/` di app `reporting`.
- Hook penutupan overhead produksi ke pencatatan late cost baglog.
- Fungsi posting jurnal `post_sales_invoice` (multi-jenis produk) dan
  `post_sales_payment` di `finance/posting.py`.
- Pemetaan akun baru untuk bibit dan bahan baku serta mapping per jenis produk
  di `finance/models.py` dan `finance/services.py`.
- Integrasi fitur `sales` dan `customer`, navigasi sidebar/tab modul,
  command palette/global search, dan audit trail untuk model `sales`.
- Tes domain, model, form, view, izin, feature gating, isolasi tenant, jurnal
  multi-produk, laporan, audit trail, dan UI.

### Tidak termasuk (tahap ini)
- Implementasi UI, adapter stok, dan reservasi penjualan **bibit**,
  **bahan baku**, dan **jamur segar**. Skema inti dan mapping akunnya sudah
  disiapkan, tetapi form/aksi penjualan tahap ini hanya menerima produk
  bertipe baglog. Penjualan jenis lain diaktifkan bertahap dengan menambah
  adapter dan tab/filter produk tanpa migrasi ulang tabel dokumen inti.
- Modul panen, stok jamur segar, fruiting, rak/kumbung, atau kesiapan panen.
- Alur pengurangan stok fisik bahan/bibit saat penjualan (mutasi
  `MaterialMovement` jenis penjualan) — dirancang sebagai bagian adapter
  material pada tahap penjualan bibit/bahan baku. Pada tahap ini hanya stok
  baglog yang dikonsumsi melalui baris tagihan.
- Portal pelanggan, faktur pajak, PPN, diskon bertingkat, termin pembayaran,
  atau aging piutang berbasis jatuh tempo.
- Uang muka/advance pelanggan, saldo kredit pelanggan, dan nota kredit.
- Pengiriman/logistik, surat jalan, dan retur penjualan.
- Ekspor PDF/Excel laporan penjualan (cukup halaman layar pada tahap ini;
  ekspor dapat ditambahkan setelah tampilan stabil).
- Jurnal kapitalisasi produksi `WIP_BAGLOG → FINISHED_BAGLOG`, jurnal beban
  overhead, dan jurnal terpisah untuk late cost (lihat §11).
- Perubahan data historis setelah pesanan, tagihan, pembayaran, atau mutasi
  reservasi dibuat; semua dokumen bisnis append-only.
- Integrasi `SalesPrice`/penjualan ke `pricing.PriceSnapshot` atau registry
  subjek harga `pricing` (lihat §12).

## 3. Prinsip Domain

- **Tenant-scoped eksplisit**: semua query memfilter `tenant=request.tenant`;
  relasi lintas tenant ditolak di model dan service.
- **Inti generik, adapter per produk**: dokumen penjualan (harga, pesanan,
  tagihan, pembayaran, jurnal) hanya mengenal `SalesProduct` dan
  `product_type`. Perbedaan stok/HPP (lot baglog vs saldo material, FIFO vs
  rata-rata tertimbang, late cost overhead) diisolasi di adapter produk.
- **Snapshot produk, pelanggan, dan harga**: nama/jenis/satuan produk, harga
  satuan, serta identitas pelanggan (nama, telepon, email, alamat) disalin ke
  pesanan dan tagihan saat dokumen dibuat; perubahan katalog, harga, atau
  master pelanggan berikutnya tidak mengubah dokumen dan laporan lama.
- **Snapshot HPP**: HPP per unit dan status finalitasnya disalin ke baris
  tagihan saat pemenuhan; late cost hanya menambah baris delta, tidak mengubah
  snapshot awal.
- **Append-only**: pesanan, baris pesanan, reservasi, mutasi reservasi,
  tagihan, baris tagihan, late cost, dan pembayaran tidak dapat diedit/dihapus;
  koreksi dilakukan dengan pembatalan/pelepasan reservasi atau dokumen baru.
- **Pembulatan deterministik**: nilai penjualan (harga satuan, total baris,
  total tagihan, pembayaran) memakai 2 desimal Rupiah (`ROUND_HALF_UP`) agar
  sama dengan presisi jurnal keuangan; kuantitas memakai 4 desimal; HPP per
  unit dan total HPP/late cost memakai 4 desimal dari laporan HPP.
- **Satu alur status**: status pesanan dan status pembayaran diturunkan dari
  aksi bisnis, bukan diisi manual.

### 3.1 Jenis produk

`SalesProduct.ProductType`:

| Kode | Label | Sumber stok/HPP (rencana) | Status tahap ini |
|---|---|---|---|
| `baglog` | Baglog | Lot `InoculationAllocation` per varietas, FIFO, HPP + overhead | Aktif |
| `bibit` | Bibit | `Material` milik `BibitProduct` (saldo `MaterialBalance`, biaya rata-rata) | Skema siap, adapter/UI menyusul |
| `mushroom` | Jamur segar | Menunggu desain panen/stok jamur segar | Skema siap, adapter/UI menyusul |
| `material` | Bahan baku | `Material` (saldo `MaterialBalance`, biaya rata-rata) | Skema siap, adapter/UI menyusul |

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
- Menonaktifkan pelanggan hanya memblokir pembuatan **pesanan dan harga baru**.
  Pesanan lama tetap sah dan dapat dikonfirmasi, dicadangkan ulang, dipenuhi,
  atau dibatalkan; reservasi yang masih aktif tidak dilepas otomatis dan
  dilepas hanya saat pesanan dibatalkan secara eksplisit. Nama pelanggan lama
  tetap tampil di dokumen historis.

### 4.2 `SalesProduct`
Identitas produk yang dapat dijual, menghubungkan dokumen penjualan generik
dengan sumber stok/HPP di modul produksi/inventori.

Field: `tenant` FK CASCADE related_name `sales_products`; `product_type`
CharField(16) pilihan `baglog`/`bibit`/`mushroom`/`material`; `name`
CharField(180); `unit_label` CharField(40); `variety` FK
`production.Variety` PROTECT null/blank related_name `sales_products`;
`bibit_product` FK `production.BibitProduct` PROTECT null/blank related_name
`sales_products`; `material` FK `inventory.Material` PROTECT null/blank
related_name `sales_products`; `is_active` Boolean default True;
`created_at`, `updated_at`.

Pemetaan referensi:
- `baglog` wajib mengisi `variety`; nama = nama varietas, satuan default
  `"baglog"`.
- `bibit` wajib mengisi `bibit_product`; nama = representasi `BibitProduct`
  (varietas + filial), satuan mengikuti satuan `material` bibit.
- `material` wajib mengisi `material`; nama dan satuan mengikuti material.
- `mushroom` disiapkan; sumber stoknya ditentukan oleh adapter tahap panen.

Aturan:
- Unique parsial:
  - `(tenant, product_type, variety)` bila `variety` terisi →
    `uniq_sales_product_variety`;
  - `(tenant, bibit_product)` bila `bibit_product` terisi →
    `uniq_sales_product_bibit`;
  - `(tenant, material)` bila `material` terisi →
    `uniq_sales_product_material`.
- Index `(tenant, product_type, is_active, name)`.
- `save()` menormalkan `name`/`unit_label`, memvalidasi referensi sesuai
  `product_type` dan tenant yang sama; referensi yang tidak sesuai jenis produk
  ditolak.
- `delete()` menolak bila sudah dirujuk harga, pesanan, reservasi, atau baris
  tagihan; produk dinonaktifkan lewat `is_active`.
- Menonaktifkan produk hanya memblokir pembuatan **harga dan pesanan baru**
  dengan produk tersebut. Pesanan lama tetap sah dan dapat dikonfirmasi,
  dicadangkan ulang, dipenuhi, atau dibatalkan; reservasi tidak dilepas
  otomatis dan dokumen lama tetap menampilkan snapshot nama/satuan produk.
- Produk baglog disediakan otomatis saat varietas aktif pertama kali dipakai di
  harga/pesanan (`resolve_baglog_product`), idempoten per tenant+varietas.
  Tidak ada halaman manajemen produk terpisah pada tahap ini: untuk baglog,
  status aktif produk mengikuti master sumbernya (`Variety.is_active`), dan
  `resolve_baglog_product` menyinkronkan `name`, `unit_label`, dan `is_active`
  dari varietas. Master sumber yang nonaktif membuat produk nonaktif; tidak
  ada penonaktifan produk independen yang terpisah dari varietas. Aturan yang
  sama berlaku untuk produk bibit/bahan baku saat adapter diaktifkan
  (`BibitProduct.is_active`/`Material.is_active`).
- Validasi harga/pesanan baru memeriksa **kedua** hal: `SalesProduct.is_active`
  dan status aktif master sumber (untuk baglog `variety.is_active`), sehingga
  form lama yang dikirim setelah varietas dinonaktifkan tetap ditolak.

### 4.3 `SalesPrice`
Riwayat harga jual append-only per tenant, produk, dan pelanggan opsional.

Field: `tenant` FK CASCADE related_name `sales_prices`; `product` FK
`SalesProduct` PROTECT related_name `sales_prices`; `customer` FK `Customer`
PROTECT null/blank related_name `sales_prices`; `price_per_unit` Decimal(19,2)
validasi > 0; `effective_from` DateField; `created_by` FK user SET_NULL;
`created_at`.

Aturan:
- `customer=None` berarti harga dasar tenant; `customer` terisi berarti harga
  khusus pelanggan aktif tenant yang sama.
- Unique `(tenant, product, customer, effective_from)` untuk harga khusus dan
  unique parsial untuk harga dasar (`customer IS NULL`) agar satu tanggal tidak
  punya dua harga untuk cakupan sama.
- Index `(tenant, product, customer, effective_from)`.
- `save()` hanya insert (`pk` sudah ada → `ValueError`), memvalidasi tenant
  produk/pelanggan, produk didukung adapter pada tahap aktif, `price_per_unit >
  0`, dan menormalkan tanggal.
- `delete()` selalu `ValueError`.
- Harga berlaku pada tanggal `D` = baris untuk produk tersebut dengan
  `effective_from <= D` terbaru (urut `effective_from` lalu `id`) untuk
  pelanggan itu; bila tidak ada, pakai harga dasar tenant pada tanggal yang
  sama; bila tetap tidak ada → error `"Harga jual untuk {nama produk} belum
  diatur pada tanggal {tanggal}."`.

### 4.4 `SalesOrder`
Pesanan pelanggan dengan nomor tenant-scoped.

Status: `submitted` ("Diajukan"), `approved` ("Disetujui"), `partial`
("Dipenuhi sebagian"), `fulfilled` ("Dipenuhi"), `rejected` ("Ditolak"),
`cancelled` ("Dibatalkan").

Field: `tenant` FK CASCADE related_name `sales_orders`; `customer` FK
`Customer` PROTECT related_name `sales_orders`; snapshot pelanggan
`customer_name` CharField(180), `customer_phone` CharField(40) blank,
`customer_email` EmailField blank, `customer_address` TextField blank;
`order_number` CharField(32) editable=False; `order_date` DateField default
localdate; `status` CharField(16) default submitted; `note` CharField(500)
blank; `created_by` FK user SET_NULL related_name `sales_orders_created`;
`confirmed_by` FK user SET_NULL related_name `sales_orders_confirmed`;
`confirmed_at` DateTimeField null/blank; `created_at`, `updated_at`.

Aturan:
- Unique `(tenant, order_number)`; index `(tenant, status, order_date)`.
- Snapshot pelanggan diisi dari master pelanggan saat insert dan tidak dapat
  diubah; pengelompokan/filter tetap memakai FK `customer`, sedangkan tampilan
  dan laporan historis memakai field snapshot.
- Nomor dibuat saat insert dengan pola `SO-YYYYMMDD-001` per tenant per tanggal
  pesanan, di bawah lock baris `Tenant` (`select_for_update`) dan dihitung dari
  nomor berurutan tertinggi, mirip `_next_number` produksi.
- `order_date` tidak boleh melebihi tanggal lokal hari ini (tidak ada pesanan
  bertanggal masa depan); tanggal lampau diperbolehkan. Validasi tanggal ada di
  service dan `save()` saat insert.
- `save()` saat insert memvalidasi pelanggan aktif dan satu tenant dengan
  pesanan serta mengisi snapshot pelanggan; saat update hanya boleh mengubah
  `status`, `confirmed_by`, `confirmed_at`, dan `updated_at` (transisi lewat
  service) tanpa memeriksa ulang status aktif pelanggan, dan
  `customer`/`order_number`/field snapshot pelanggan tidak boleh diubah.
- `delete()` selalu `ValueError`.

### 4.5 `SalesOrderLine`
Satu baris produk pada pesanan.

Field: `order` FK CASCADE related_name `lines`; `product` FK `SalesProduct`
PROTECT related_name `sales_order_lines`; `product_type` CharField(16) snapshot
jenis produk; `product_name` CharField(180) snapshot; `unit_label`
CharField(40) snapshot; `quantity` Decimal(15,4) validasi > 0; `unit_price`
Decimal(19,2) snapshot harga; `created_at`.

Aturan:
- Unique `(order, product)` → `uniq_sales_order_line_product`.
- Check `quantity > 0` dan `unit_price > 0`.
- `save()` hanya insert; validasi produk satu tenant dengan order, snapshot
  `product_type`/`product_name`/`unit_label` sesuai produk, dan kuantitas
  lolos validasi adapter (untuk baglog harus bilangan bulat). `delete()` selalu
  ditolak.
- Tidak ada edit baris; pesanan salah ditolak/dibatalkan lalu dibuat ulang.

### 4.6 `SalesReservation`
Cadangan kuantitas satu sumber stok untuk satu baris pesanan. Sumber stok
berupa FK nullable sesuai jenis produk; saldo reservasi diturunkan dari ledger
`SalesReservationMovement`.

Field: `order_line` FK PROTECT related_name `reservations`; `product` FK
`SalesProduct` PROTECT related_name `sales_reservations`; `allocation` FK
`production.InoculationAllocation` PROTECT null/blank related_name
`sales_reservations`; `material` FK `inventory.Material` PROTECT null/blank
related_name `sales_reservations`; `quantity` Decimal(15,4) validasi > 0;
`created_by` FK user SET_NULL; `created_at`.

Aturan:
- Check `quantity > 0` dan minimal satu sumber (`allocation` atau `material`)
  terisi; index `(allocation, created_at)`, `(material, created_at)`.
- `save()` hanya insert; di dalam transaksi mengunci baris `Tenant`,
  `order_line`, dan baris sumber stok; memvalidasi:
  - produk reservasi = produk baris pesanan;
  - sumber stok sesuai adapter jenis produk (tahap ini: `baglog` →
    `allocation`; `bibit`/`material` → `material` milik produk; `mushroom`
    belum didukung);
  - tenant sumber = tenant pesanan;
  - untuk baglog, varietas lot sama dengan varietas produk;
  - kuantitas tersedia cukup menurut adapter.
- `delete()` selalu ditolak.

### 4.7 `SalesReservationMovement`
Ledger append-only perubahan saldo reservasi.

Field: `reservation` FK PROTECT related_name `movements`; `quantity_delta`
Decimal(15,4) nonzero; `note` CharField(240) blank; `created_by` FK user
SET_NULL; `created_at`.

Aturan:
- Check `quantity_delta != 0`; index `(reservation, created_at)`.
- Mutasi positif saat reservasi dibuat; negatif saat pemenuhan atau pelepasan
  pembatalan.
- `save()` hanya insert dan memvalidasi di bawah lock:
  - saldo reservasi setelah mutasi berada di `[0, reservation.quantity]`;
  - total reservasi aktif + terpenuhi pada baris pesanan tidak melebihi
    `order_line.quantity`; total aktif dihitung dari seluruh mutasi reservasi
    baris tersebut, terpenuhi dari jumlah `SalesInvoiceLine.order_line`.
- `delete()` selalu ditolak.

### 4.8 `SalesInvoice`
Tagihan yang lahir dari pemenuhan pesanan.

Field: `tenant` FK CASCADE related_name `sales_invoices`; `order` FK
`SalesOrder` PROTECT related_name `invoices`; `customer` FK `Customer` PROTECT
related_name `sales_invoices`; snapshot pelanggan `customer_name`
CharField(180), `customer_phone` CharField(40) blank, `customer_email`
EmailField blank, `customer_address` TextField blank; `invoice_number`
CharField(36) editable=False; `invoice_date` DateField default localdate;
`total` Decimal(19,2) default 0; `created_by` FK user SET_NULL; `created_at`.

Aturan:
- Unique `(tenant, invoice_number)`; index `(tenant, invoice_date)`,
  `(tenant, order)`.
- Snapshot pelanggan disalin dari snapshot `SalesOrder` (bukan dari master
  pelanggan terkini) dan tidak dapat diubah; `customer_name` snapshot inilah
  yang dipakai untuk deskripsi jurnal, tampilan tagihan, dan laporan.
- Nomor `INV-YYYYMMDD-0001` per tenant per tanggal invoice di bawah lock
  tenant, dihitung dari nomor berurutan tertinggi.
- `save()` hanya insert; validasi order satu tenant, `invoice_date >=
  order.order_date`, dan `invoice_date <=` tanggal lokal hari ini; total
  dihitung service dari jumlah `line_total`; `delete()` selalu ditolak.
- Invoice boleh mundur (backdate) selama `order_date <= invoice_date <= hari
  ini` dan, untuk setiap baris baglog, `invoice_date >= run.process_date`
  alokasi lot yang dikonsumsi (sumber fisik harus sudah ada saat penjualan).
  Tanggal invoice tidak diwajibkan sama dengan tanggal sistem pemenuhan;
  tanggal sistem hanyalah waktu input. Backdate tetap tunduk pada validasi
  periode jurnal keuangan (lihat §12/§7): bila periode tanggal invoice tertutup
  dan fitur `finance` aktif, posting gagal dan pemenuhan rollback.
- Bila fitur `finance` aktif dan tanggal invoice jatuh di periode akuntansi
  tertutup atau posting jurnal gagal, seluruh transaksi pemenuhan rollback
  (tidak ada tagihan/stok terpakai tanpa jurnal).
- Satu tagihan dapat memuat beberapa jenis produk (mengikuti baris pesanan);
  jurnal memecah pendapatan dan HPP per jenis produk.
- Pembayaran dan sisa tagihan dihitung dari `SalesPayment` (bukan kolom saldo
  yang bisa drift).

### 4.9 `SalesInvoiceLine`
Baris tagihan yang mengikat snapshot produk/harga pesanan dan snapshot HPP dari
sumber stok.

Status biaya: `provisional` ("Provisional"), `final` ("Final"). Tahap ini
baglog selalu dapat dihitung dari alokasi Inokulasi (provisional atau final
menurut status periode overhead); adapter material kelak menetapkan `final`
dari biaya rata-rata saat pemenuhan.

Field: `invoice` FK PROTECT related_name `lines`; `order_line` FK
`SalesOrderLine` PROTECT related_name `invoice_lines`; `product` FK
`SalesProduct` PROTECT related_name `sales_invoice_lines`; `product_type`
CharField(16); `product_name` CharField(180); `unit_label` CharField(40);
`allocation` FK `production.InoculationAllocation` PROTECT null/blank
related_name `sales_invoice_lines`; `material` FK `inventory.Material` PROTECT
null/blank related_name `sales_invoice_lines`; `quantity` Decimal(15,4);
`unit_price` Decimal(19,2); `line_total` Decimal(19,2); `unit_cost`
Decimal(27,8) default 0; `cost_total` Decimal(19,4) default 0; `cost_status`
CharField(12) choices default provisional; `cost_finalized_at` DateTimeField
null/blank; `created_at`.

Aturan:
- Check `quantity > 0`, `unit_price > 0`, `cost_total >= 0`; index
  `(allocation, invoice)`, `(material, invoice)`, `(invoice, order_line)`,
  `(invoice, product)`.
- `save()` hanya insert dan snapshot tidak dapat diubah, kecuali satu kali
  transisi status biaya `provisional → final` yang hanya boleh memperbarui
  `cost_status` dan `cost_finalized_at` lewat `update_fields` di bawah lock
  (pola yang sama dengan penautan jurnal pada dokumen append-only lain).
- Validasi saat insert:
  - `order_line.order == invoice.order`, `product == order_line.product`, dan
    snapshot produk sama dengan baris pesanan;
  - sumber stok sesuai adapter (`baglog` → `allocation`, lot satu tenant dan
    varietas sama, serta `invoice.invoice_date >= allocation.run.process_date`;
    `bibit`/`material` → `material`);
  - `unit_price == order_line.unit_price`;
  - `line_total == unit_price * quantity` (kuantum 2 desimal);
  - `cost_total == unit_cost * quantity` (kuantum 4 desimal).
- `delete()` selalu ditolak.

### 4.10 `SalesLateCost`
Baris selisih HPP setelah tagihan terbit. Untuk baglog dipicu saat periode
overhead sumber lot menjadi final; model disiapkan generik untuk koreksi HPP
jenis lain di masa depan. Tidak mengubah snapshot awal baris tagihan.

Field: `tenant` FK CASCADE related_name `sales_late_costs`; `invoice_line` FK
`SalesInvoiceLine` PROTECT related_name `late_costs`; `overhead_period` FK
`production.ProductionOverheadPeriod` PROTECT null/blank related_name
`sales_late_costs`; `amount` Decimal(19,4); `unit_cost_before`
Decimal(27,8); `unit_cost_after` Decimal(27,8); `note` CharField(240) blank;
`created_by` FK user SET_NULL; `created_at`.

Aturan:
- Check `amount != 0`; index `(tenant, overhead_period)`.
- Unique `(invoice_line, overhead_period)` bila `overhead_period` terisi →
  `uniq_sales_late_cost_line_period`, untuk idempotensi per periode.
- `save()` hanya insert; validasi satu tenant dengan invoice line dan periode
  overhead; baris late cost overhead hanya untuk `invoice_line.product_type ==
  baglog` dengan sumber `allocation`; `delete()` selalu ditolak.

### 4.11 `SalesPayment`
Pembayaran atas tagihan.

Field: `invoice` FK `SalesInvoice` PROTECT related_name `payments`;
`payment_date` DateField default localdate; `amount` Decimal(19,2) > 0;
`reference` CharField(100) blank; `note` CharField(240) blank; `created_by` FK
user SET_NULL; `created_at`.

Aturan:
- Check `amount > 0`; index `(invoice, payment_date)`.
- `save()` hanya insert; validasi di bawah lock tenant + invoice:
  - `payment_date >= invoice.invoice_date` (tidak ada pembayaran sebelum
    tagihan terbit; uang muka tidak didukung) dan `payment_date <=` tanggal
    lokal hari ini;
  - nominal > 0 dan tidak melebihi sisa tagihan.
- Pembayaran tidak dapat mendahului tanggal tagihan sehingga rumus piutang
  akhir bulan tidak pernah negatif karena urutan tanggal. Bila fitur `finance`
  aktif dan periode tanggal pembayaran tertutup atau posting jurnal gagal,
  transaksi pembayaran rollback.
- `delete()` selalu ditolak.
- Tidak ada tabel kredit/nota; koreksi pembayaran belum tersedia pada tahap
  ini.

## 5. Adapter Produk dan Layanan Penjualan

### 5.1 Antarmuka adapter (`sales/products.py`)

Registry `PRODUCT_ADAPTERS` memetakan `SalesProduct.ProductType` ke adapter.
Kontrak adapter:

- `validate_quantity(product, quantity)` — validasi satuan/ketelitian
  kuantitas; baglog wajib bilangan bulat.
- `product_for_variety(tenant, variety)` / penyediaan `SalesProduct` untuk
  jenis yang didukung.
- `stock_rows(tenant, product, on_date=None)` — daftar sumber stok tersedia
  FIFO/berurutan beserta `available`.
- `make_reservation(...)` — menentukan field sumber (`allocation`/`material`)
  dan memvalidasi ketersediaan di bawah lock.
- `cost_snapshot(source, quantity)` — mengembalikan `(unit_cost, cost_total,
  cost_status, cost_finalized_at)` dan data sumber untuk baris tagihan.
- `after_fulfill(...)` — hook pasca-pemenuhan (tahap ini baglog tidak perlu
  mutasi tambahan karena stok terjual dihitung dari baris tagihan).
- `supports_late_cost` — hanya adapter baglog yang `True`.
- `journal_accounts()` — pasangan key akun pendapatan, HPP, dan persediaan.

Adapter tahap ini:
- **BaglogAdapter** (aktif): stok dari `InoculationAllocation.good_count`
  dikurangi terjual (`SalesInvoiceLine.quantity` per alokasi) dan reservasi
  aktif (saldo mutasi reservasi per alokasi); urut FIFO `run.process_date`,
  `id`; HPP dari `reporting/hpp.py`; late cost dari penutupan overhead.
- **BibitAdapter**, **MaterialAdapter**, **MushroomAdapter**: kontrak dan
  mapping akun tersedia, tetapi implementasi/slot UI belum diaktifkan; service
  menolak pembuatan harga/pesanan jenis ini dengan pesan bahwa penjualan jenis
  tersebut belum tersedia. Rencana adapter material: ketersediaan =
  `MaterialBalance.on_hand` dikurangi terjual dan reservasi aktif, HPP =
  `average_unit_cost` saat pemenuhan (`final`), dan pemenuhan mengurangi stok
  lewat mutasi keluar material pada tahap implementasinya.
- `SUPPORTED_PRODUCT_TYPES = {SalesProduct.ProductType.BAGLOG}` dipakai
  form/view untuk membatasi pilihan produk; penambahan tipe berikutnya cukup
  menambah adapter dan memperluas konstanta ini.

### 5.2 Pelanggan dan harga
- `customer_queryset(tenant, *, search="", active_only=False)` — daftar
  pelanggan tenant.
- `save_customer(*, tenant, user, name, phone, email, address, note,
  is_active=True, customer=None)` — transaksi atomik, validasi nama unik per
  tenant, normalisasi teks, simpan pelanggan. Edit tidak mengubah riwayat
  transaksi.
- `resolve_baglog_product(tenant, variety, *, user=None)` — get-or-create
  `SalesProduct` bertipe baglog untuk varietas tenant dan sinkronkan nama;
  idempoten.
- `current_sales_price(*, tenant, customer, product, on_date)` — resolusi harga
  khusus pelanggan lalu harga dasar; error jelas bila belum ada.
- `save_sale_price(*, tenant, user, product_id, customer_id, price_per_unit,
  effective_from)` — transaksi atomik, validasi produk aktif satu tenant dan
  jenisnya didukung adapter, pelanggan aktif satu tenant, tolak duplikat
  cakupan+tanggal, insert `SalesPrice`; tidak menyediakan edit/delete.
- `save_baglog_price(*, tenant, user, variety_id, customer_id, price_per_unit,
  effective_from)` — pembungkus tipis yang memanggil `resolve_baglog_product`
  lalu `save_sale_price` (dipakai form harga tahap ini); menolak varietas
  nonaktif walaupun form dikirim dengan data lama.
- `sale_price_rows(tenant, *, product_type=None, variety_id=None,
  customer_id=None, on_date=None)` — baris harga untuk daftar dengan label
  status berlaku/akan datang dan harga yang berlaku saat ini per cakupan.

### 5.3 Ketersediaan stok dan metrik
- `stock_rows(*, tenant, product, on_date=None)` — delegasi ke adapter;
  hanya baris dengan `available > 0`. Untuk baglog: `InoculationAllocation`
  tenant untuk varietas produk, `select_related("run", "variety")`, urut
  `run.process_date`, `id` (FIFO), `available = good_count - sold - reserved`;
  tidak ada pemeriksaan kesiapan/inkubasi.
- `baglog_stock_rows(tenant, *, variety_id=None)` — convenience untuk halaman
  stok/ringkasan tahap ini.
- `sales_metrics(tenant, *, month_start=None)` — total stok baglog baik,
  terjual, dicadangkan, tersedia, pesanan aktif, piutang, pendapatan bulan
  berjalan, dan jumlah tagihan; dipakai dashboard. Metrik stok mengikuti
  adapter yang aktif (`baglog_stock`).

### 5.4 Pesanan dan reservasi
- Status aktif pelanggan dan produk hanya diperiksa saat membuat pesanan/harga
  baru; transisi pesanan lama (`confirm`, `reserve_new`, `fulfill`, `reject`,
  `cancel`) dan pembayaran tidak memeriksa ulang status aktif pelanggan/produk.
- `create_sales_order(*, tenant, customer_id, user, order_date, note, lines)`:
  - transaksi atomik, lock tenant;
  - pelanggan harus aktif dan milik tenant;
  - `order_date <=` tanggal lokal hari ini (tanggal lampau boleh); tanggal
    masa depan ditolak sebelum menyentuh harga/stok;
  - minimal satu baris; setiap baris berisi `product_id` dan `quantity`;
    produk aktif milik tenant, master sumbernya aktif (untuk baglog
    `variety.is_active`), jenisnya didukung adapter, satu produk hanya sekali
    per pesanan, `quantity > 0` dan lolos `validate_quantity`;
  - setiap baris mengambil `current_sales_price` pada `order_date` dan
    menyimpan snapshot harga serta snapshot produk;
  - membuat `SalesOrder` berstatus `submitted` dan baris-barisnya.
- `confirm_sales_order(*, tenant, order_id, user, on_date=None)`:
  - hanya `submitted`; lock tenant dan order;
  - panggil `_reserve_available` untuk mencadangkan stok FIFO yang tersedia;
    kekurangan boleh menunggu (pesanan tetap `approved`);
  - isi `confirmed_by`, `confirmed_at`, status `approved`.
- `reserve_new_sales_stock(*, tenant, order_id, user, on_date=None)`:
  - hanya `approved`/`partial`; lock tenant dan order; jalankan reservasi FIFO
    untuk sisa kebutuhan yang belum tercadangkan; tidak mengubah status.
- `_reserve_available`:
  - per baris urut `id`, hitung sisa = `quantity - terpenuhi - reservasi aktif`;
  - iterasi `stock_rows(tenant, product)` sesuai urutan adapter; ambil
    `min(sisa, available)`;
  - buat `SalesReservation` (sumber sesuai adapter) dan
    `SalesReservationMovement(+take)` dengan catatan nomor pesanan.
- `reject_or_cancel_sales_order(*, tenant, order_id, user, cancel=False)`:
  - `reject` hanya dari `submitted` → `rejected`;
  - `cancel` hanya dari `approved`/`partial` → `cancelled`; lepaskan seluruh
    saldo reservasi aktif dengan mutasi negatif bernote nomor pesanan;
  - status lain ditolak.
- `fulfill_sales_order(*, tenant, order_id, user, quantities,
  invoice_date=None)`:
  - hanya `approved`/`partial`; lock tenant + order;
  - `invoice_date` default hari ini; wajib `>= order.order_date`, `<=` tanggal
    lokal hari ini, dan untuk setiap lot baglog yang dikonsumsi wajib
    `>= allocation.run.process_date` (validasi sebelum invoice/baris dibuat
    atau lewat validasi baris dalam transaksi yang sama sehingga overfulfill
    tanggal rollback); pesanan dengan pelanggan/produk nonaktif tetap dapat
    dipenuhi;
  - `quantities` memetakan id baris pesanan → jumlah ≥ 0; baris asing ditolak;
    jumlah tidak boleh melebihi sisa pesanan maupun reservasi aktif baris;
    total tagihan harus > 0;
  - buat `SalesInvoice` dan nomor di bawah lock tenant;
  - untuk tiap baris, konsumsi reservasi aktif urut `created_at`, `id`; tiap
    pengambilan membuat mutasi reservasi negatif dan `SalesInvoiceLine`
    dengan sumber stok, snapshot produk/harga, serta snapshot HPP dari adapter
    (`unit_cost`, `cost_total`, `cost_status`, `cost_finalized_at`);
  - untuk baglog, `cost_status = final` bila seluruh Logging sumber lot sudah
    berperiode overhead final, selain itu `provisional`; bila bulan sumber
    tidak memiliki `ProductionOverheadPeriod` (belum dibuat atau bulan
    berbiaya nol yang belum dapat ditutup oleh `close_overhead_month`), baris
    tetap `provisional` sampai periode bulan tersebut dibuat dan ditutup.
    Kondisi ini diterima dan ditampilkan eksplisit di UI/laporan sebagai
    menunggu penutupan overhead; tidak ada perubahan pada aturan penutupan
    overhead production di tahap ini;
  - panggil hook `after_fulfill` adapter sebelum commit;
  - total invoice = jumlah `line_total`; status order menjadi `fulfilled` bila
    seluruh baris terpenuhi, selain itu `partial`;
  - panggil `post_sales_invoice` di transaksi yang sama dengan rincian
    pendapatan dan HPP per jenis produk; error jurnal membatalkan seluruh
    pemenuhan.
- `record_sales_payment(*, tenant, invoice_id, user, payment_date, amount,
  reference="", note="")`:
  - transaksi atomik, lock tenant + invoice;
  - `payment_date` default hari ini; wajib `>= invoice.invoice_date` dan `<=`
    tanggal lokal hari ini (tanpa uang muka sebelum tagihan terbit);
  - `amount > 0` dan `amount <= total - jumlah pembayaran`;
  - buat `SalesPayment`, lalu panggil `post_sales_payment` di transaksi yang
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
    memakai `allocation.total_cost + overhead_for_allocation(...)` untuk
    menghitung `total_cost` lot lalu `unit_cost = quantize(total_cost /
    good_count, 8 desimal, ROUND_HALF_UP)`; mengembalikan `(unit_cost,
    cost_is_final)` (plus total biaya lot bila dibutuhkan). `unit_cost` yang
    dipakai snapshot penjualan adalah rasio **8 desimal belum dibulatkan ke 4
    desimal**, bukan `HppLot.cost_per_baglog` yang ditampilkan laporan HPP
    (4 desimal). `cost_is_final` benar bila semua logging sumber berada di
    bulan dengan `ProductionOverheadPeriod` final. `cost_total` baris tagihan =
    `quantize(unit_cost * quantity, 4 desimal)`; untuk penjualan satu lot penuh,
    total kumulatif `cost_total + late_costs` sama dengan total biaya lot
    laporan HPP pada kuantum 4 desimal.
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
  - iterasi seluruh `SalesInvoiceLine` tenant bertipe baglog berstatus
    `provisional` (select related/prefetch sumber) dan baris belum final;
  - target total = `quantize(unit_cost_baru_8dp * quantity, 4 desimal)` di mana
    `unit_cost_baru_8dp = quantize(total_cost_lot_baru / good_count, 8
    desimal)` (rumus yang sama dengan snapshot awal); delta = target −
    (line.cost_total + jumlah late cost yang sudah ada);
  - **semantik atribusi late cost**: delta yang dibukukan pada penutupan
    periode P adalah perubahan penuh HPP lot hasil evaluasi ulang HPP saat
    periode P ditutup (seluruh `rates`/`final_months` terbaru). Bila lot
    bersumber dari Logging beberapa bulan, penutupan P juga mengubah tarif
    provisional bulan sumber lain yang masih draft, sehingga delta tersebut
    ikut dibukukan ke P. Ini disengaja agar total HPP baris tagihan selalu
    sama dengan HPP lot pada `/laporan/hpp/` saat itu; catatan `SalesLateCost`
    menyebutkan bahwa delta dapat mencakup penyesuaian tarif provisional bulan
    draft. Penutupan bulan berikutnya membukukan sisa selisihnya, dan setelah
    semua bulan sumber final jumlah `cost_total + late_costs` sama dengan HPP
    final laporan HPP;
  - bila delta ≠ 0, buat `SalesLateCost` dengan `overhead_period`,
    `unit_cost_before = current_total / quantity` (8 desimal), `unit_cost_after`,
    catatan tanggal periode; unique per `(invoice_line, overhead_period)`
    menjaga idempotensi;
  - bila semua Logging sumber lot sudah final, update baris menjadi
    `cost_status=final` dan `cost_finalized_at`; baris dengan sumber belum
    final tetap provisional;
  - idempoten: pemanggilan ulang tidak membuat delta nol; periode final tidak
    dapat dibuka kembali sehingga late cost tidak berulang untuk periode sama.
  - adapter non-baglog tidak memiliki late cost overhead pada tahap ini.
  - **Bulan sumber tanpa periode final**: baris tidak pernah diproses late
    cost untuk bulan itu karena tidak ada event penutupan; baris tetap
    `provisional` (bukan error dan bukan `final`). Late cost baru dipicu bila
    periode bulan tersebut kelak dibuat dan ditutup.
- `sales_month_metrics(tenant, month_start)` — dasar tunggal seluruh angka
  laporan bulan M:
  - pendapatan dan qty penjualan = tagihan dengan `invoice_date` di bulan M;
  - HPP dasar = jumlah `SalesInvoiceLine.cost_total` dari tagihan bulan M
    (snapshot awal, tanpa late cost);
  - late cost periode M = jumlah `SalesLateCost.amount` dengan
    `overhead_period.period` di bulan M (bukan bulan `created_at`); tanggal
    pembuatan tetap ditampilkan pada rincian laporan;
  - HPP total bulan M = HPP dasar + late cost periode M;
  - margin bulan M = pendapatan bulan M − HPP total bulan M;
  - pembayaran diterima pada bulan M berdasarkan `payment_date`;
  - piutang akhir bulan M = total tagihan bertanggal ≤ akhir bulan M
    dikurangi pembayaran bertanggal ≤ akhir bulan M (aman dari nilai negatif
    karena `payment_date >= invoice_date`).
  - Aturan atribusi yang sama dipakai untuk seluruh tabel breakdown di §8:
    baris produk/pelanggan memuat qty & pendapatan dari tagihan bulan M, HPP
    dasar dari baris tagihan bulan M, ditambah late cost periode M yang
    dikelompokkan menurut snapshot produk/pelanggan pada baris tagihan
    sumbernya. Produk/pelanggan yang hanya menerima late cost di bulan M tetap
    tampil sebagai baris biaya dengan qty 0 dan pendapatan 0 sehingga total
    breakdown selalu sama dengan signal strip.

## 7. Integrasi Keuangan (`finance/`)

### 7.1 Mapping akun per jenis produk

Tambahkan key `AccountMapping.Key` baru (dan `MAPPING_RULES`, COA default,
serta `MAPPING_TEMPLATE` di `finance/services.py`):
- `SALES_REVENUE_BIBIT` — "Penjualan bibit" (akun default 4300, revenue)
- `COGS_BIBIT` — "HPP bibit" (5300, cogs)
- `SALES_REVENUE_MATERIAL` — "Penjualan bahan baku" (4400, revenue)
- `COGS_MATERIAL` — "HPP bahan baku" (5400, cogs)

Key yang sudah ada dipakai apa adanya: `SALES_REVENUE_BAGLOG`/`COGS_BAGLOG`
(4100/5100), `SALES_REVENUE_MUSHROOM`/`COGS_MUSHROOM` (4200/5200),
`FINISHED_BAGLOG` (1320), `MUSHROOM_INVENTORY` (1330), dan
`RAW_MATERIAL_INVENTORY` (1300).

Peta akun adapter:

| Jenis produk | Pendapatan | HPP | Persediaan (kredit saat COGS) |
|---|---|---|---|
| `baglog` | `SALES_REVENUE_BAGLOG` | `COGS_BAGLOG` | `FINISHED_BAGLOG` |
| `bibit` | `SALES_REVENUE_BIBIT` | `COGS_BIBIT` | `RAW_MATERIAL_INVENTORY` |
| `mushroom` | `SALES_REVENUE_MUSHROOM` | `COGS_MUSHROOM` | `MUSHROOM_INVENTORY` |
| `material` | `SALES_REVENUE_MATERIAL` | `COGS_MATERIAL` | `RAW_MATERIAL_INVENTORY` |

Catatan: stok bibit saat ini diposting ke `RAW_MATERIAL_INVENTORY` oleh
produksi bibit, sehingga penjualan bibit mengkredit akun yang sama sampai ada
pemisahan akun persediaan bibit. Migrasi katalog akun baru perlu diikuti
`initialize_tenant`/upgrade COA untuk tenant lama agar akun dan mapping baru
tersedia.

### 7.2 `post_sales_invoice`
- Parameter: `tenant`, `invoice_id`, `invoice_number`, `invoice_date`, `total`,
  `revenue_by_type` (map `product_type` → total pendapatan 2 desimal),
  `cogs_by_type` (map `product_type` → total snapshot HPP 2 desimal),
  `memo=None`, `customer_id`, `customer_name`, `user`.
- Bila `finance` nonaktif → `None`.
- Floor tanggal ke `finance_start_date` + catatan "diakui saat mulai buku
  besar", status `POSTED` untuk owner dan `DRAFT` untuk peran lain, serta
  `create_journal` idempoten lewat `source_key` (pola `post_material_*`).
- Baris jurnal:
  - `Dr AR` sebesar total tagihan;
  - untuk tiap jenis produk dengan pendapatan > 0: `Cr` akun pendapatan jenis
    tersebut sebesar nilai map (total pendapatan harus sama dengan total
    tagihan);
  - untuk tiap jenis produk dengan HPP > 0: `Dr` akun HPP jenis tersebut dan
    `Cr` akun persediaan jenis tersebut sebesar nilai map (snapshot HPP 4
    desimal dibulatkan ke 2 desimal per jenis produk untuk jurnal; laporan HPP
    tetap 4 desimal). Debit dan kredit COGS memakai angka bulat yang sama
    sehingga jurnal seimbang.
  - Jika mapping akun salah satu jenis produk belum diatur, posting gagal dan
    transaksi pemenuhan rollback.
- `entry_type=SALES`, `source_module="sales"`,
  `source_type="sales_invoice"`, `source_id=str(invoice_id)`,
  `source_key=f"sales_invoice:{invoice_id}"`, party customer (nama party dari
  snapshot `customer_name` tagihan).
- Deskripsi: `Penjualan {label jenis produk} {invoice_number} ·
  {customer_name}` + catatan pengakuan tanggal, maksimal 255 karakter.

### 7.3 `post_sales_payment`
- Parameter: `tenant`, `payment_id`, `invoice_number`, `payment_date`, `amount`,
  `user`.
- Bila `finance` nonaktif → `None`.
- `Dr CASH` / `Cr AR` sebesar pembayaran.
- `entry_type=SALES`, `source_module="sales"`,
  `source_type="sales_payment"`, `source_id=str(payment_id)`,
  `source_key=f"sales_payment:{payment_id}"`.
- Deskripsi: `Pembayaran tagihan {invoice_number}` + catatan pengakuan tanggal.
- Error validasi/posting dibungkus `ValueError("Jurnal ... gagal dibuat: ...")`
  sehingga transaksi sumber rollback.

## 8. Laporan (`reporting`)

### 8.1 Halaman `/laporan/penjualan/`
- Gating fitur `sales`; hanya owner/admin/manager (seperti laporan HPP).
- Filter bulan GET (`month=YYYY-MM`, default bulan berjalan), navigasi bulan
  lalu/depan, tombol cetak browser.
- Signal strip: pendapatan bulan, HPP total (HPP dasar + late cost periode
  berjalan), margin, late cost periode berjalan, piutang akhir bulan. Semua
  angka memakai definisi tunggal `sales_month_metrics` (§6).
- Tabs aksesibel: "Ringkasan" dan "Piutang & Pembayaran".
- Ringkasan:
  - tabel penjualan per jenis produk (`product_type`): qty, pendapatan, HPP
    dasar, late cost periode M, HPP total, margin (tahap ini berisi baglog;
    kolom siap untuk jenis lain);
  - tabel penjualan per produk (snapshot `product_name`; untuk baglog tampil
    per varietas): qty, pendapatan, HPP dasar, late cost periode M, HPP total,
    margin;
  - tabel penjualan per pelanggan (dikelompokkan berdasarkan snapshot
    `customer_name` tagihan agar rename pelanggan tidak mengubah laporan
    historis): jumlah tagihan, qty, pendapatan, HPP dasar, late cost periode
    M, HPP total, margin;
  - baris produk/pelanggan yang hanya punya late cost periode M ditampilkan
    dengan qty 0 dan pendapatan 0; total setiap tabel sama dengan signal strip;
  - rincian tagihan bulan terpilih: nomor (mono), tanggal, pelanggan,
    total, status biaya (badge), HPP snapshot = jumlah `line.cost_total`, dan
    margin snapshot = `invoice.total − HPP snapshot`. Kolom ini memakai
    **hanya snapshot awal** (bukan `invoice_totals` yang memasukkan seluruh
    late cost); late cost periode M tampil di tabel tersendiri sehingga bulan
    lain tidak tercampur dan total tetap rekonsiliasi dengan signal strip;
  - rincian late cost periode M (difilter `overhead_period.period`):
    tanggal pembuatan, nomor tagihan, produk, pelanggan, lot, periode
    overhead, nominal delta.
- Piutang & Pembayaran:
  - daftar pembayaran bulan terpilih: tanggal, nomor tagihan, pelanggan,
    nominal, referensi;
  - daftar tagihan dengan saldo > 0 per akhir bulan: nomor, tanggal,
    pelanggan, total, dibayar s.d. bulan, saldo.
- Fungsi domain di `reporting/sales.py` (dataclass/report builder) memakai
  `sales_month_metrics` sebagai dasar angka bulanan dan `invoice_totals` untuk
  halaman/detail tagihan (HPP kumulatif termasuk semua late cost). Untuk tabel
  bulanan, builder memakai helper snapshot `invoice_snapshot_totals` (jumlah
  `line.cost_total` dan margin snapshot) ditambah `period_late_costs`; tidak
  memakai `invoice_totals` lifetime di dalam tabel bulanan dan tidak
  menduplikasi rumus HPP. Pengelompokan produk memakai snapshot
  `product_type`/`product_name` pada baris tagihan, pelanggan memakai snapshot
  `customer_name`.
- Tautan silang ke `/laporan/hpp/` untuk detail HPP lot baglog.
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
  - Tahap penjualan bibit/bahan baku/jamur kelak dapat memakai gating fitur
    masing-masing (`production-bibit`, `stock-material`, `mushroom-invoice`)
    di atas fitur inti `sales`; tahap ini seluruh halaman penjualan memakai
    fitur `sales`.
  - **Tenant dengan `sales` tanpa `customer`** (mis. paket kustom/data belum
    di-seed): halaman penjualan tetap dapat diakses dan membaca/menampilkan
    dokumen lama; daftar/pesanan/tagihan/laporan tetap berfungsi. Halaman
    kelola pelanggan tetap 403 karena digate `customer`, tombol "Tambah
    pelanggan" disembunyikan, dan form pesanan tetap boleh memilih pelanggan
    aktif yang sudah ada. Bila belum ada pelanggan aktif, form pesanan
    menampilkan empty state bahwa master pelanggan perlu diaktifkan/di-seed
    (`manage.py seed_catalog` untuk tenant Basic) dan pembuatan pesanan
    ditolak dengan pesan jelas. Semua paket standar (Basic/Pro/Premium) setelah
    `seed_catalog` memiliki `sales` dan `customer` sekaligus.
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
    `tenancy/audit_trail.py`; `Customer`, `SalesProduct`, harga, pesanan,
    reservasi, mutasi, tagihan, late cost, dan pembayaran tercatat
    create/update/delete sesuai sinyal existing; dokumen append-only tetap
    teraudit saat dibuat.

## 10. UI dan Kontrak Tampilan

Semua halaman memperluas `base.html`, memakai `page_header`, `module_tabs`,
`metric`/`signal-strip`, `status_badge`, `empty_state`, `pagination`, dan
token desain Hifa. Aturan Ledger: tanpa warna status hardcoded, tanpa
`metric-card`, tanpa `rounded-2xl`, ikon + label, nomor record monospace,
angka tabular, teks minimal 12px, dan maksimal satu `.btn-primary` di luar
modal per halaman.

UI tahap ini hanya menampilkan produk baglog; elemen yang menunya generik
(misalnya jenis produk) dibangun siap untuk jenis lain.

### 10.1 Ringkasan `/penjualan/` (`sales-dashboard`)
- Signal strip: stok baglog tersedia, stok dicadangkan, pesanan aktif, piutang
  belum lunas, pendapatan bulan berjalan.
- Panel stok baglog siap jual per varietas/lot (FIFO): lot mono, varietas,
  tanggal inokulasi, baik, terjual, dicadangkan, tersedia.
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
  kembali ke daftar dengan toast. Tidak ada edit/hapus. Harga disimpan ke
  `SalesPrice` untuk `SalesProduct` baglog varietas terpilih.

### 10.4 Pesanan
- `/penjualan/pesanan/`: filter status, pelanggan, dan pencarian nomor/nama
  pelanggan; tabel nomor (mono), tanggal, pelanggan, status (badge), total
  nilai pesanan, jumlah baris, progres pemenuhan; paginasi.
- `/penjualan/pesanan/baru/`: form pelanggan aktif, tanggal pesanan, catatan,
  repeater maksimal 20 baris (varietas aktif + jumlah diisi angka Indonesia).
  Form menegaskan harga diambil dari daftar harga berlaku pada tanggal
  pesanan.
- `/penjualan/pesanan/<id>/`: ringkasan status/nomor/pelanggan (snapshot
  historis)/tanggal, progress
  per baris (produk, dipesan, terpenuhi, dicadangkan, kekurangan), rincian
  reservasi (lot mono, qty, sisa saldo), daftar tagihan terkait, dan aksi
  kondisional:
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
- `/penjualan/tagihan/<id>/`: identitas tagihan, pelanggan (snapshot
  historis), pesanan, total, dibayar, sisa (tabular), status pembayaran dan
  status biaya (badge provisional disertai catatan periode overhead yang belum
  final); tabel baris
  (produk, lot/sumber mono, qty, harga, line total, HPP/unit, HPP total, status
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
  overhead belum lengkap. Untuk bibit, hasil produksi sudah dikreditkan dari
  `WIP_BIBIT` ke `RAW_MATERIAL_INVENTORY` (belum ke akun persediaan bibit
  terpisah).
- **Keputusan ruang lingkup yang sudah dikonfirmasi**: tahap ini memposting
  jurnal penjualan lengkap (AR/pendapatan dan COGS/persediaan) untuk jenis
  produk yang dijual, dengan pemecahan akun per jenis produk seperti §7,
  sedangkan jurnal kapitalisasi produksi baglog, jurnal overhead, dan jurnal
  late cost ditunda ke tahap akuntansi tersendiri. Akibatnya,
  `FINISHED_BAGLOG` dapat bersaldo negatif sementara sampai tahap kapitalisasi
  diimplementasikan. Keterbatasan ini harus dicatat pada dokumentasi/status
  dan catatan jurnal.
- Late cost dicatat sebagai dokumen domain dan memengaruhi laporan HPP/margin,
  tetapi **belum dijurnal terpisah** pada tahap ini; penjurnalannya menunggu
  desain kapitalisasi produksi/overhead agar tidak menambah selisih akun
  persediaan.
- Penjualan bibit/bahan baku kelak mengkredit `RAW_MATERIAL_INVENTORY` (karena
  stoknya tercatat di sana) dan membutuhkan mutasi keluar fisik saat pemenuhan
  agar saldo material dan jurnal konsisten; keduanya bagian dari adapter tahap
  berikutnya, bukan tahap ini.

## 12. Migrasi, Integrasi, dan Kompatibilitas

- Migrasi baru `sales/migrations/0001_initial.py` untuk seluruh model generik
  (tahap ini hanya `SalesProduct` baglog yang dibuat otomatis dari varietas).
- Migrasi `finance` untuk menambah pilihan `AccountMapping.Key` baru
  (`SALES_REVENUE_BIBIT`, `COGS_BIBIT`, `SALES_REVENUE_MATERIAL`,
  `COGS_MATERIAL`) beserta `MAPPING_RULES` dan COA/mapping template default;
  `initialize_tenant`/seed COA idempoten menyiapkan akun dan mapping baru untuk
  tenant yang di-upgrade. Tidak ada perubahan pada model produksi/inventori
  yang sudah ada selain hook layanan.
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
- **Integrasi pricing**: `SalesPrice` adalah satu-satunya sumber kebenaran
  daftar harga jual dan riwayatnya; penjualan **tidak** menulis
  `pricing.PriceSnapshot` dan tidak mendaftarkan `SalesProduct` ke registry
  subjek harga `pricing` pada tahap ini. Halaman `/harga/` yang ada tetap
  menampilkan riwayat harga acuan/biaya material dan varietas; halaman
  `/penjualan/harga/` menampilkan harga jual. `PriceRole.SALE_PRICE` dan
  `EventType.SALE` yang sudah ada di pricing dibiarkan untuk integrasi
  opsional di tahap lain (dapat ditambahkan lewat adapter/subscriber tanpa
  mengubah skema dokumen penjualan).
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
   kuantitas 4 desimal; HPP/late cost tetap 4 desimal untuk laporan.
4. **Periode late cost di laporan**: difilter berdasarkan
   `overhead_period.period` (bulan periode overhead), bukan bulan pembuatan.
5. **Status biaya baris tagihan**: hanya `provisional` dan `final`; snapshot
   HPP baglog selalu tersedia saat pemenuhan sehingga status `unset` tidak
   dipakai.
6. **Cakupan multi-produk bertahap**: inti order-to-cash, harga, tagihan,
   pembayaran, dan jurnal dibuat generik untuk jenis produk baglog, bibit,
   jamur segar, dan bahan baku dengan adapter serta mapping akun per jenis.
   Implementasi tahap ini mengaktifkan alur baglog terlebih dahulu; adapter
   dan UI bibit/bahan baku/jamur menyusul memakai inti yang sama.
7. **Late cost saat penutupan overhead**: delta yang dibukukan pada penutupan
   periode P adalah perubahan penuh HPP lot dari evaluasi ulang saat P ditutup,
   termasuk dampak perubahan tarif provisional bulan sumber draft lain, agar
   HPP baris tagihan selalu sama dengan laporan HPP; penutupan berikutnya
   membukukan sisanya.
8. **Snapshot pelanggan historis**: pesanan dan tagihan menyimpan snapshot
   nama/telepon/email/alamat pelanggan; tampilan, jurnal, dan laporan memakai
   snapshot tersebut, bukan master pelanggan terkini.
9. **Integrasi pricing**: `SalesPrice` menjadi sumber tunggal harga jual;
   tahap ini tidak menulis `pricing.PriceSnapshot` atau mendaftarkan
   `SalesProduct` ke registry pricing.
10. **Snapshot biaya per unit**: `SalesInvoiceLine.unit_cost` memakai rasio
    total biaya lot / `good_count` berpresisi 8 desimal, bukan
    `cost_per_baglog` 4 desimal laporan; `cost_total` tetap 4 desimal.
11. **Rincian tagihan laporan bulanan**: memakai HPP snapshot dan margin
    snapshot (tanpa late cost); late cost ditampilkan per periode di tabel
    terpisah dan dimasukkan dalam breakdown bulanan. `invoice_totals` tetap
    dipakai untuk detail tagihan kumulatif.
12. **Tenant `sales` tanpa `customer`**: halaman penjualan tetap berfungsi
    dengan pelanggan yang sudah ada; kelola pelanggan tetap 403 dan pembuatan
    pesanan tanpa pelanggan aktif ditolak dengan pesan/empty state jelas.
13. **Status aktif produk baglog**: mengikuti `Variety.is_active` (disinkronkan
    oleh `resolve_baglog_product`), tanpa halaman manajemen produk terpisah;
    validasi harga/pesanan memeriksa produk dan master sumbernya.
14. **Bulan sumber tanpa periode overhead final**: baris tagihan tetap
    `provisional` dan ditampilkan menunggu penutupan overhead; tidak ada late
    cost sampai periode bulan itu dibuat dan ditutup. Aturan penutupan overhead
    production tidak diubah pada tahap ini.
15. **Backdate invoice**: diperbolehkan selama `order_date <= invoice_date <=
    hari ini` dan `invoice_date >= run.process_date` seluruh lot baglog yang
    dijual, serta periode jurnal terbuka bila finance aktif; tanggal sistem
    pemenuhan tidak membatasi backdate.

## 14. Strategi Pengujian

- **Model**: constraint unik tenant/nomor/produk, validasi referensi
  `SalesProduct` per jenis produk, validasi tenant, imutabilitas append-only,
  larangan delete, check nominal/kuantitas, nomor otomatis berurutan, snapshot
  produk/harga/HPP.
- **Adapter produk**: registry menolak jenis produk yang belum didukung untuk
  harga/pesanan/reservasi; adapter baglog memvalidasi kuantitas bulat dan
  ketersediaan; `sales_products` baglog dibuat idempoten dari varietas.
- **Layanan pelanggan & harga**: buat/edit pelanggan, unik nama, resolusi harga
  khusus > dasar per produk, filter `effective_from`, error harga belum diatur,
  tolak duplikat, tolak edit/hapus harga, tolak harga untuk produk/jenis belum
  didukung.
- **Stok & reservasi baglog**: FIFO lintas lot/varietas, stok kurang tetap
  approved dengan shortage, cadangkan ulang setelah ada lot baru, tolak
  over-reserve, tenant/varietas salah, pelepasan reservasi saat batal, saldo
  mutasi tidak negatif/melebihi batas.
- **Pemenuhan & tagihan**: pemenuhan sebagian dan penuh, snapshot harga/HPP,
  status biaya provisional/final, tolak overfulfill/overreserve/tanpa reservasi,
  update status partial/fulfilled, nomor invoice unik, total invoice tepat.
- **Pembayaran & piutang**: bayar sebagian/lunas, tolak overpay/nominal nol,
  saldo dan status pembayaran, laporan piutang, pembayaran tenant lain ditolak,
  tolak tanggal bayar sebelum tanggal tagihan/tanggal masa depan, tolak tanggal
  invoice sebelum tanggal pesanan/tanggal masa depan, rollback bila periode
  jurnal tertutup.
- **Pelanggan/produk nonaktif**: menolak pesanan/harga baru (dan harga produk
  nonaktif) tetapi pesanan lama tetap bisa dikonfirmasi/dipenuhi/dibatalkan
  tanpa melepas reservasi otomatis; snapshot nama produk/pelanggan tetap
  tampil.
- **Gating fitur silang**: tenant dengan `sales` tanpa `customer` tetap bisa
  melihat penjualan dan memakai pelanggan yang sudah ada, tetapi halaman
  pelanggan 403 dan pembuatan pesanan tanpa pelanggan aktif ditolak dengan
  empty state yang jelas.
- **Snapshot biaya 8 desimal**: uji `unit_cost` snapshot memakai rasio 8
  desimal dari total biaya lot, bukan `cost_per_baglog` 4 desimal laporan;
  penjualan lot penuh setelah semua overhead final menghasilkan total
  `cost_total + late_costs` sama dengan total biaya lot pada kuantum 4 desimal;
  penjualan sebagian memakai proporsi kuantitas yang sama.
- **Rekonsiliasi laporan bulanan**: rincian tagihan bulan M memakai HPP snapshot
  saja (bukan `invoice_totals` lifetime); tabel breakdown memasukkan late cost
  periode M; total semuanya sama dengan signal strip.
- **Sinkronisasi aktivasi produk**: menonaktifkan varietas membuat produk
  baglognya nonaktif lewat `resolve_baglog_product`; harga/pesanan baru
  ditolak termasuk dari form lama, sedangkan pesanan lama tetap dapat
  diproses. Uji produk nonaktif dan varietas nonaktif.
- **Bulan overhead tanpa periode final**: lot dengan Logging di bulan tanpa
  `ProductionOverheadPeriod` final tetap `provisional`, tidak ada late cost,
  dan tampil catatan menunggu penutupan di detail tagihan/laporan.
- **Backdate invoice**: tolak tanggal invoice sebelum `order_date`, sebelum
  `run.process_date` lot yang dikonsumsi (termasuk saat lot konsumsi berasal
  dari beberapa lot), atau setelah hari ini; izinkan backdate dalam batas sah
  selama periode jurnal terbuka, dan rollback penuh bila validasi/jurnal gagal.
- **Late cost**: tutup overhead memicu delta positif/negatif, status final
  hanya saat semua sumber lot final, tidak ada delta nol, idempotensi, unique
  per periode, tenant isolation, rollback bila error; uji lot bersumber dari
  dua bulan overhead untuk memastikan delta penutupan pertama sama dengan
  selisih HPP laporan HPP saat itu dan penutupan kedua menghabiskan sisa
  selisih hingga total `cost_total + late_costs` sama dengan HPP final.
- **Snapshot pelanggan**: rename/ubah kontak pelanggan tidak mengubah snapshot
  nama/kontak pada pesanan/tagihan lama, deskripsi jurnal, dan laporan
  historis; pesanan baru memakai data pelanggan terbaru saat dibuat.
- **Integrasi pricing**: membuat `SalesPrice` dan memenuhi pesanan tidak
  membuat baris `pricing.PriceSnapshot`; `/harga/` existing tidak berubah dan
  `/penjualan/harga/` membaca `SalesPrice`.
- **Snapshot produk/pelanggan**: validasi snapshot tidak dapat diubah saat
  update pesanan/tagihan.
- **Jurnal**: fitur finance nonaktif tidak membuat jurnal; owner posted, peran
  lain draft; mapping AR/pendapatan/COGS/persediaan/kas per jenis produk
  (termasuk uji unit `post_sales_invoice` multi-jenis produk untuk memastikan
  pemecahan akun dan keseimbangan jurnal); idempotensi source_key; error posting
  rollback pemenuhan/pembayaran; floor tanggal buku besar; mapping belum diatur
  menggagalkan posting.
- **Laporan**: metrik bulan terpilih, HPP total = HPP dasar tagihan bulan M +
  late cost periode M, margin, baris biaya tanpa penjualan bulan M, total
  breakdown sama dengan signal strip, rincian tagihan memakai HPP snapshot,
  pembayaran, piutang akhir bulan tidak negatif, filter bulan, isolasi tenant,
  gating fitur/peran.
- **View & UI**: semua halaman 200/403 sesuai fitur/peran, action POST menolak
  operator/viewer, form validasi, filter/pagination, tab aksesibel, badge status,
  maksimal satu `.btn-primary` di luar modal, tanpa warna hardcoded/`rounded-2xl`,
  tautan navigasi sesuai fitur, audit trail `sales` tercatat.
- **Verifikasi penuh**: `pytest`, `ruff check .`, `manage.py check`,
  `manage.py makemigrations --check --dry-run`, `git diff --check`,
  `npm run build:css`, `npm run test:theme`, `npm run test:js`, dan audit
  Playwright responsif 1440/1280/820/390/320 tanpa overflow horizontal.
