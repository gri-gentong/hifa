# Penjualan Multi-Produk — Tahap 2: Bibit dan Bahan Baku

Tanggal: 28 Desember 2026
Status: Draf untuk persetujuan
Ruang lingkup: mengaktifkan penjualan **bibit** dan **bahan baku** memakai inti
order-to-cash generik yang sudah ada (`sales/`). Penjualan **jamur segar**
ditunda sampai desain stok dan HPP panen tersedia.

## 1. Latar Belakang dan Tujuan

Tahap 1 sudah membangun inti penjualan multi-produk lengkap untuk baglog:
pelanggan, harga jual, pesanan, reservasi, pemenuhan, tagihan, pembayaran,
HPP snapshot, late cost, jurnal multi-produk, dan laporan bulanan. Model
`SalesProduct`, `SalesReservation`, `SalesInvoiceLine`, mapping akun
`SALES_REVENUE_BIBIT`/`COGS_BIBIT`/`SALES_REVENUE_MATERIAL`/`COGS_MATERIAL`,
serta akun `RAW_MATERIAL_INVENTORY` sudah tersedia, tetapi adapter bibit dan
bahan baku masih stub sehingga harga, pesanan, dan pemenuhan kedua jenis produk
itu ditolak.

Tahap 2 mengaktifkan alur penuh bibit dan bahan baku:

1. Produk bibit dan bahan baku disediakan otomatis dari master
   (`BibitProduct` dan `Material`) seperti baglog dari `Variety`.
2. Adapter bibit dan bahan baku memakai sumber stok `MaterialBalance`
   (biaya rata-rata tertimbang), kuantitas mengikuti satuan, dan HPP `final`
   dari biaya rata-rata saat pemenuhan.
3. Pemenuhan membuat mutasi keluar fisik `MaterialMovement` jenis `sale`
   sehingga saldo stok dan jurnal penjualan (`RAW_MATERIAL_INVENTORY`) tetap
   konsisten.
4. UI harga jual, pesanan, pemenuhan, dan ringkasan menampilkan produk bibit
   dan bahan baku sesuai fitur tenant tanpa merombak halaman baglog.

## 2. Cakupan dan Non-Cakupan

### Termasuk

- Implementasi penuh `BibitAdapter` dan `MaterialAdapter` di
  `sales/products.py`; `SUPPORTED_PRODUCT_TYPES` diperluas ke `baglog`,
  `bibit`, dan `material`.
- Jenis mutasi baru `MaterialMovement.Kind.SALE` (`sale`, label "Penjualan")
  beserta migrasi pilihan field, validasi outbound, snapshot harga
  `PriceSnapshot.EventType.SALE`, dan penyaringan/tampilan riwayat mutasi.
- Perhitungan ketersediaan material yang tidak terpotong ganda:
  `on_hand - saldo reservasi aktif`.
- Resolver produk `resolve_bibit_product` dan `resolve_material_product`,
  validasi kuantitas per satuan, validasi HPP rata-rata, dan hook
  `after_fulfill` mutasi keluar.
- Pembatasan fitur produk: bibit memerlukan `sales` + `production-bibit`;
  bahan baku memerlukan `sales` + `stock-material`; baglog tetap `sales`.
- Pembaruan form, view, template, dan tes untuk harga jual, pesanan,
  pemenuhan, detail pesanan, dan ringkasan penjualan.
- Pembaruan `docs/STATUS.md`.

### Tidak Termasuk

- Adapter, stok, HPP, atau UI penjualan **jamur segar** (`mushroom`); tetap
  ditolak dengan pesan belum tersedia.
- Perubahan skema tabel dokumen penjualan atau model `MaterialBalance`.
- Mutasi keluar fisik saat konfirmasi/reservasi; reservasi tetap logis
  (tidak mengurangi `on_hand`), mutasi fisik baru dibuat saat pemenuhan.
- Late cost untuk bibit/bahan baku (`supports_late_cost = False`).
- Perubahan jurnal kapitalisasi produksi, overhead, atau akuntansi persediaan
  bibit terpisah.
- HPP panen, stok jamur segar, atau alur pengadaan bahan baku.
- Fitur baru di luar katalog yang sudah ada.

## 3. Keputusan yang Sudah Dikonfirmasi

1. **Pendekatan A**: melengkapi adapter di arsitektur yang ada
   (`sales/products.py`), bukan bercabang per tipe di layanan/view dan bukan
   tanpa mutasi keluar fisik.
2. **Jamur segar ditunda**; tahap ini hanya bibit dan bahan baku.
3. **Presisi kuantitas mengikuti satuan**:
   - bibit selalu bersatuan `botol` → wajib bilangan bulat;
   - bahan baku bersatuan takaran (`kg`, `liter`, `meter`) → maksimal 4
     desimal (mengikuti saldo stok `15,4`);
   - bahan baku bersatuan diskret (`pcs`, `pack`, `sak`, `paket`, `tabung`,
     `botol`) → wajib bilangan bulat.
4. **Visibilitas produk mengikuti fitur sumber**: produk bibit muncul bila
   `production-bibit` aktif; produk bahan baku muncul bila `stock-material`
   aktif; keduanya tetap memerlukan fitur `sales`. Aturan ini ditegakkan di
   layanan, bukan hanya di form/view.
5. **Mutasi keluar fisik saat pemenuhan** memakai jenis baru
   `MaterialMovement.Kind.SALE`, tanpa jurnal sendiri karena jurnal penjualan
   sudah mendebit `COGS_*` dan mengkredit `RAW_MATERIAL_INVENTORY`.

## 4. Rancangan Teknis

### 4.1 Adapter bibit dan bahan baku (`sales/products.py`)

Kedua adapter berbagi perilaku berbasis material. Kontrak yang sudah ada
dipertahankan (`validate_quantity`, `is_source_active`, `stock_rows`,
`make_reservation`, `cost_snapshot`, `after_fulfill`, `journal_accounts`).

- **Sumber material**:
  - `BibitAdapter`: `product.bibit_product.material`;
  - `MaterialAdapter`: `product.material`.
- **`validate_quantity(product, quantity)`**:
  - nilai harus `> 0` dan maksimal 4 angka desimal;
  - bibit: wajib bilangan bulat;
  - bahan baku: bila kode satuan material termasuk
    `{"pcs", "pack", "sak", "paket", "tabung", "botol"}` wajib bilangan bulat;
    selain itu maksimal 4 desimal;
  - hasil di-quantize ke `0.0001` seperti adapter baglog.
- **`is_source_active(product)`**:
  - bibit: `bibit_product.is_active` dan `bibit_product.material.is_active`
    (serta `bibit_product.variety.is_active`);
  - bahan baku: `material.is_active`.
  - Seperti baglog, status aktif master dan fitur sumber hanya diperiksa
    saat membuat harga/pesanan baru atau menambah produk; transisi pesanan
    lama (konfirmasi, reservasi ulang, pemenuhan, penolakan, pembatalan)
    tetap berjalan walaupun master dinonaktifkan atau fitur sumber dimatikan.
- **`stock_rows(tenant, product, on_date=None)`**:
  - satu baris `StockRow(source=material, available=...)` bila
    `available > 0`;
  - `available = MaterialBalance.on_hand - saldo mutasi reservasi aktif`
    untuk material tersebut. Baris tagihan terpenuhi tidak dikurangkan lagi
    karena mutasi `sale` sudah mengurangi `on_hand`;
  - `on_date` diabaikan (saldo material adalah saldo berjalan, belum ada
    kartu stok per tanggal); `lot_number` kosong, `process_date` `None`.
- **`make_reservation(...)`**:
  - memvalidasi tenant, kecocokan material dengan produk, dan ketersediaan
    dari `material_available(material)`;
  - membuat `SalesReservation(material=material, allocation=None)` dan
    `SalesReservationMovement(+quantity)` dalam transaksi yang sama, mengikuti
    pola baglog.
  - Helper `material_available(material)` di `sales/models.py` menjadi satu
    sumber perhitungan untuk validasi reservasi dan adapter; rumusnya diubah
    menjadi `on_hand - saldo reservasi aktif` (tidak lagi mengurangi
    `SalesInvoiceLine.quantity`).
- **`cost_snapshot(stock_row, quantity)`**:
  - mengambil `MaterialBalance` material terkait; `unit_cost` =
    `average_unit_cost` (8 desimal), `cost_total` = `unit_cost * quantity`
    dibulatkan 4 desimal `ROUND_HALF_UP`;
  - `cost_status = "final"`, `cost_finalized_at = now`;
  - `allocation = None`, `material = material`.
  - Biaya rata-rata `0` sah (HPP nol); tidak ada batas HPP minimum.
    Ketersediaan tetap dijaga oleh saldo `on_hand` dan validasi mutasi
    keluar, sehingga pemenuhan gagal atomik bila stok fisik tidak cukup.
- **`after_fulfill(tenant, product, invoice_lines, user)`**:
  - satu produk selalu memetakan ke satu `Material`, sehingga adapter
    menjumlahkan kuantitas baris tagihan produk itu dan memanggil
    `post_material_movement(kind=MaterialMovement.Kind.SALE, ...)` satu kali
    per produk per tagihan;
  - satu `Material` boleh dipakai bersama oleh produk bibit (sebagai material
    bibit) dan produk bahan baku; ketersediaan dan reservasi keduanya dihitung
    dari `Material` yang sama sehingga tidak ada stok ganda, dan bila keduanya
    ada dalam satu tagihan masing-masing membuat mutasi `sale` sebesar
    kuantitas barisnya sendiri;
  - `recorded_at` mengikuti tanggal tagihan: waktu sekarang bila tagihan
    bertanggal hari ini; pukul 12.00 waktu lokal pada tanggal tagihan bila
    tanggal lampau;
  - catatan mutasi memuat nomor tagihan;
  - mutasi berada di transaksi pemenuhan yang sama sehingga kegagalan mutasi
    (misalnya stok fisik tidak cukup) membatalkan tagihan dan jurnal.
- **Jurnal**: `SALES_REVENUE_BIBIT`/`COGS_BIBIT` dan
  `SALES_REVENUE_MATERIAL`/`COGS_MATERIAL` mengkredit
  `RAW_MATERIAL_INVENTORY`, sudah didukung `post_sales_invoice`; tidak ada
  perubahan pemetaan akun.

### 4.2 Mutasi keluar `MaterialMovement.Kind.SALE` (`inventory/`)

- Tambah pilihan `SALE = "sale", "Penjualan"` pada
  `MaterialMovement.Kind`; migrasi `AlterField` untuk pilihan field.
- `SALE` masuk ke `OUTBOUND_KINDS`; `post_material_movement` menerima jenis
  ini dan mengurangi `on_hand`/`inventory_value` dengan biaya rata-rata
  berjalan (`post_stock_change` sudah menangani mutasi keluar).
- `SALE` diizinkan untuk material nonaktif (sama seperti `ADJUSTMENT_OUT`),
  agar pesanan lama tetap dapat dipenuhi setelah master dinonaktifkan.
- `_post_movement_journal` mengembalikan `None` untuk `SALE` — tidak membuat
  jurnal kedua; jurnal penjualan adalah satu-satunya jurnal transaksi ini.
- `_record_movement_snapshots` memetakan `SALE` ke
  `PriceSnapshot.EventType.SALE` dengan peran biaya rata-rata.
- Filter/riwayat mutasi stok menampilkan label "Penjualan" dan tetap
  memperlakukan `sale` sebagai mutasi keluar; tidak ada perubahan UI stok
  lain di luar label/filter.

### 4.3 Produk otomatis dan pembatasan fitur (`sales/services.py`)

- `resolve_bibit_product(tenant, bibit_product, *, user=None)` dan
  `resolve_material_product(tenant, material, *, user=None)`:
  - transaksi atomik, lock tenant, idempoten per tenant + master (unique
    parsial yang sudah ada);
  - menyinkronkan `name`, `unit_label`, dan `is_active` dari master setiap
    kali dipanggil;
  - nama bibit = representasi `BibitProduct` (varietas + filial); nama bahan
    baku = nama `Material`; `unit_label` = nama satuan material;
  - menolak referensi dari tenant lain.
- `enabled_sales_product_types(tenant)` mengembalikan tipe produk yang boleh
  dijual berdasarkan fitur aktif (`baglog`, `bibit` bila `production-bibit`,
  `material` bila `stock-material`); `mushroom` tidak pernah disertakan.
- Validasi fitur ditegakkan di layanan: `save_sale_price` dan
  `create_sales_order` menolak produk bertipe yang fiturnya tidak aktif dengan
  `ValueError` berbahasa Indonesia; `require_supported_adapter` tetap menolak
  `mushroom`. Pembatasan fitur tidak berlaku pada transisi pesanan lama,
  daftar riwayat, maupun laporan (lihat §4.4).
- `sale_price_rows` tetap menerima `product_type`, `variety_id`, dan
  `customer_id`; ditambah filter `product_id` dan `product_type=""` untuk
  semua tipe. `save_baglog_price` dipertahankan agar pemanggil dan tes lama
  tidak berubah.
- Fungsi bantu daftar produk untuk form: kueri `SalesProduct` aktif milik
  tenant dengan master sumber aktif dan tipe yang fiturnya aktif, diurutkan
  per tipe lalu nama.

### 4.4 UI penjualan

Memakai komponen Hifa Ledger yang sudah ada; tanpa kelas CSS baru dan tanpa
kenaikan `STATIC_VERSION` kecuali ternyata diperlukan.

- **Daftar harga (`/penjualan/harga/`)**: filter jenis produk (Semua, Baglog,
  Bibit, Bahan baku), filter produk (bila dipilih), dan filter pelanggan.
  Filter jenis menampilkan semua tipe yang didukung agar riwayat tetap dapat
  disaring walaupun fitur sumber dimatikan; daftar dengan filter "Semua" dan
  laporan tetap menampilkan seluruh riwayat tanpa memandang status fitur.
  Kolom tabel menampilkan jenis produk dan nama produk beserta satuan; label
  "baglog" pada judul/deskripsi diganti menjadi "produk".
- **Form harga (`/penjualan/harga/tambah/`)**: satu field "Produk" berisi
  pilihan master aktif dari tipe yang diizinkan, dikelompokkan dengan optgroup
  (Baglog / Bibit / Bahan baku). Saat disimpan, master di-resolve menjadi
  `SalesProduct` lalu `save_sale_price` dipanggil. Duplikat cakupan+tanggal
  diperiksa terhadap produk hasil resolve. Validasi produk nonaktif/tenant
  lain tetap ditolak meski form dikirim dengan data lama.
- **Form pesanan**: field produk tiap baris memuat produk aktif dari tipe
  yang diizinkan dengan label berjenis (Baglog/Bibit/Bahan baku); validasi
  kuantitas memakai adapter masing-masing produk. Teks bantuan menyebut
  aturan kuantitas: baglog dan bibit bilangan bulat; bahan baku mengikuti
  satuan.
- **Detail pesanan, pemenuhan, dan baris pemenuhan**: sumber reservasi
  menampilkan nomor lot untuk baglog dan nama material + satuan untuk
  bibit/bahan baku; teks "lot baglog FIFO" disesuaikan menjadi sumber stok
  produk.
- **Ringkasan penjualan**: tabel stok tersedia menampilkan baris semua produk
  yang didukung (kolom Jenis, Produk, Sumber, Tersedia, Satuan); kartu metrik
  baglog tetap dipertahankan. Navigasi dan pintasan tidak berubah selain teks
  deskripsi.
- **Laporan penjualan (`/laporan/penjualan/`)**: tidak berubah strukturnya;
  rincian per jenis produk sudah generik dan akan memuat bibit/bahan baku.

### 4.5 Batasan yang Diketahui

- Reservasi penjualan bersifat logis dan tidak mengurangi `on_hand`, sehingga
  pemakaian material oleh modul lain (produksi) dapat membuat stok fisik
  turun di bawah kuantitas yang sudah direservasi. Pemenuhan akan gagal
  atomik dengan pesan stok tidak cukup; pengguna dapat menambah stok atau
  membatalkan pesanan. Tidak ada perubahan pada alur pemakaian produksi.
- Harga rata-rata dapat berubah antara reservasi dan pemenuhan; HPP diambil
  saat pemenuhan sehingga selalu sama dengan biaya mutasi keluar pada saat
  yang sama.
- Jurnal penjualan memakai pembulatan Rupiah 2 desimal, sedangkan nilai
  persediaan memakai presisi 8 desimal; selisih pembulatan mengikuti pola
  tahap baglog.

## 5. Rencana Pengujian

- **Adapter**: validasi kuantitas bibit bulat, bahan baku takaran 4 desimal,
  bahan baku diskret bulat; `stock_rows` mengurangi reservasi aktif dan tidak
  mengurangi baris tagihan lagi; reservasi material membuat
  `SalesReservation` + mutasi; snapshot HPP `final` dari biaya rata-rata
  (8/4 desimal); `after_fulfill` membuat mutasi `sale` yang mengurangi
  `on_hand` dan `PriceSnapshot` `SALE` tanpa jurnal tambahan.
- **Layanan**: resolver produk idempoten, sinkron status aktif, dan menolak
  tenant lain; harga/pesanan bibit dan bahan baku; gating fitur
  `production-bibit` dan `stock-material`; isolasi tenant; pemenuhan sebagian
  dan penuh; pembatalan pelepasan reservasi; kegagalan stok fisik rendah
  membatalkan tagihan dan jurnal; jurnal mengkredit `RAW_MATERIAL_INVENTORY`
  dengan akun pendapatan/HPP per jenis; laporan bulanan memuat kedua jenis.
- **Form/view**: pilihan produk mengikuti fitur dan status aktif master;
  validasi kuantitas per satuan; filter daftar harga; alur buat pesanan,
  konfirmasi, pemenuhan, dan detail reservasi untuk material; teks/tabel UI
  memuat jenis produk.
- **Regresi**: seluruh tes baglog, inventori, dan keuangan tetap lulus;
  `makemigrations --check` hanya melihat migrasi pilihan `MaterialMovement`
  yang disengaja.

## 6. Dokumentasi

- `docs/STATUS.md` menambahkan ringkasan tahap 2 dan memperbarui daftar
  tahap berikutnya (jamur segar menunggu desain panen, lalu platform admin
  lanjutan/reporting).
