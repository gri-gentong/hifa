# Desain Rekap Operasional dan Ekspor Laporan Penjualan

Tanggal: 2026-12-29
Status: disetujui

## Tujuan

Menuntaskan pendekatan A untuk modul `reporting`:

- Menambah halaman rekap operasional bulanan yang merangkum produksi baglog per
  tahap, stok baglog di rak Inkubasi/Kumbung, dan catatan panen.
- Menambah panel dashboard berisi kartu hasil per Kumbung: baglog aktif per
  varietas, total panen kumulatif per varietas, dan rata-rata kg/baglog.
- Menambah ekspor PDF dan Excel untuk rekap operasional.
- Menambah ekspor PDF dan Excel untuk Laporan Penjualan Bulanan yang sudah ada.

Kebutuhan pengguna: owner/admin/manager tenant dapat memilih bulan, melihat
ringkasan operasional, dan mengunduh laporan yang angkanya sama dengan tampilan
layar.

## Non-goals

- Tidak ada perubahan skema database atau migrasi.
- Tidak ada perhitungan HPP/stok/jurnal baru untuk jamur segar.
- Tidak ada laporan keuangan PDF/Excel pada tahap ini.
- Tidak ada API `/api/v1/`.
- Tidak ada kelas CSS baru, nilai warna hardcoded, atau kenaikan `STATIC_VERSION`.
- Tidak mengubah `.env`, `template-impor-bahan.xlsx`, stash pengguna, atau file
  yang sedang diubah pengguna di luar cakupan ini.

## Aturan Bisnis

### Periode

- Filter `month` memakai `YYYY-MM` dan helper `core.periods.parse_month()`.
- Bulan terpilih mencakup tanggal `>= awal bulan` dan `< awal bulan berikutnya`.
- Rekap produksi memakai `process_date`; panen memakai `harvest_date`.

### Rekap tahap produksi

Urutan tetap: Mixing, Logging, Sterilisasi, Inokulasi. Setiap baris memuat:

| Tahap | Dokumen | Qty masuk | Reject | Baik | Total biaya |
|---|---|---|---|---|---|
| Mixing | jumlah `MixingBatch` | jumlah `estimated_baglog_count` | 0 | 0 | jumlah `total_cost` |
| Logging | jumlah `BaglogLogging` | jumlah `baglog_count` | 0 | 0 | jumlah `total_cost` |
| Sterilisasi | jumlah `SterilizationRun` | jumlah `loaded_count` | jumlah `reject_count` | jumlah `good_count` | jumlah `total_cost` |
| Inokulasi | jumlah `InoculationRun` | jumlah `baglog_count` | jumlah `reject_count` | jumlah `good_count` | jumlah `total_cost` |

Semua query eksplisit `tenant=tenant`. Tidak ada pembagian yang bisa membagi
nol; laporan hanya membaca snapshot yang sudah tersimpan.

### Stok rak

- Stok adalah **posisi saat laporan dibuat**, bukan stok historis akhir bulan.
  Keterangan ini wajib tampil di halaman, PDF, dan catatan laporan.
- Rak Inkubasi: jumlah saldo `IncubationRackLot.available_count` untuk lot dengan
  saldo positif per rak (`quantity - reject_count - transferred_count`).
- Rak Kumbung: jumlah `KumbungRackLot.remaining_count` yang positif per rak.
- Baris rak memuat lokasi (`Inkubasi`/`Kumbung`), nama rak, kapasitas, jumlah
  lot aktif, stok baglog, dan sisa kapasitas (bila kapasitas diketahui).
- Rak tanpa saldo tidak ditampilkan. Rak nonaktif yang masih bersaldo tetap
  ditampilkan agar stok tidak hilang dari laporan.

### Panen

- Total kg, jumlah catatan, rekap per varietas (varietas, jumlah catatan, total
  kg), dan rincian per catatan (tanggal, varietas, grade, rak, kuantitas, catatan).
- Rekap per varietas diurutkan total kg menurun lalu nama varietas.
- Catatan panen tetap hanya bacaan laporan; tidak mengubah stok, HPP, atau jurnal.

### Kartu hasil Kumbung di dashboard

- Dashboard menampilkan satu panel workspace **“Hasil kumbung”** berisi kartu
  per Kumbung aktif tenant, diurutkan berdasarkan nama Kumbung.
- Setiap kartu memakai desain **A**: tabel per varietas dengan kolom
  **Varietas**, **Baglog aktif**, **Total panen s/d kini**, dan
  **Rata-rata kg/baglog**, ditambah baris **Total** serta tautan
  `Buka kumbung` ke halaman Kumbung dan Rak.
- **Baglog aktif** adalah jumlah `KumbungRackLot.remaining_count` seluruh rak
  pada Kumbung tersebut untuk varietas itu.
- **Total panen s/d kini** adalah jumlah `HarvestRecord.quantity_kg` seluruh
  tanggal untuk varietas di seluruh rak Kumbung tersebut, bukan filter bulan.
- **Rata-rata kg/baglog** = total panen kumulatif ÷ total
  `KumbungRackLot.quantity` yang pernah ditempatkan di Kumbung tersebut untuk
  varietas itu, bukan dibagi baglog aktif. Baris Total memakai pembagi total
  baglog seluruh varietas (bukan rata-rata dari rata-rata).
- Varietas yang pernah punya baglog atau panen di Kumbung tetap tampil meskipun
  baglog aktifnya sudah 0; varietas dengan panen tetapi tanpa data baglog
  memakai rata-rata 0.
- Kumbung tanpa baglog/panen tetap tampil dengan pesan
  `Belum ada baglog atau panen.` Panel menampilkan
  `Belum ada Kumbung aktif.` bila tenant belum punya Kumbung aktif.
- Kartu hanya membaca data; tidak mengubah stok, HPP, atau jurnal.

## Fitur dan Hak Akses

- Rekap operasional memakai fitur katalog `reporting` (`Laporan & Analitik`).
- Hanya owner/admin/manager tenant yang boleh mengakses HTML, PDF, dan Excel.
- Bila fitur nonaktif, kembalikan 403 dengan pesan
  `Fitur Rekap Operasional belum aktif untuk tenant ini.`
- Panel kartu hasil Kumbung hanya tampil bila fitur `production-baglog` dan
  `reporting` sama-sama aktif. Panel mengikuti akses dashboard: semua anggota
  tenant aktif dapat melihatnya dan tidak ada aksi tulis.
- Ekspor Laporan Penjualan memakai gating yang sama dengan halaman Laporan
  Penjualan: fitur `sales`, peran owner/admin/manager.

## Arsitektur

- `reporting/operational.py`: dataclass dan `build_operational_report(tenant,
  month_start)` untuk seluruh angka rekap. Satu sumber angka untuk HTML/PDF/Excel.
- `reporting/kumbung.py`: dataclass `KumbungVarietyRow`, `KumbungYieldCard`, dan
  `build_kumbung_cards(tenant)` untuk kartu dashboard. Query eksplisit
  `tenant=tenant`, tanpa filter tanggal panen.
- `tenancy/views.py`: dashboard menambahkan `kumbung_cards_available` dan
  `kumbung_cards`; panel dirender di `tenancy/templates/tenancy/dashboard.html`
  sebagai `data-workspace-panel` dengan `data-panel-id="kumbung-yield"` sehingga
  otomatis ikut “Atur workspace” tanpa perubahan JavaScript.
- `reporting/operational_views.py`: decorator gating, context bulanan, view HTML,
  PDF (WeasyPrint), dan Excel (openpyxl).
- `reporting/views.py`: tambah view ekspor PDF/Excel Laporan Penjualan memakai
  `_sales_report_context()` dan `build_sales_report()` yang sudah ada.
- Template HTML/PDF memakai token dan komponen UI yang ada; ekspor Excel memakai
  `core.excel` (`append_styled_header`, `sanitize_excel_text`, `set_column_widths`).

## Navigasi

- `NAV_ROUTE_MAP["reporting"] = "operational-report"`.
- Sidebar kelompok Laporan menampilkan `Rekap Operasional` bila fitur `reporting`
  aktif.
- Tab modul `reporting` menampilkan tautan `Rekap Operasional` bila
  `operational_report_available` benar, selain Laporan HPP dan Laporan Penjualan.
- `shell_context` menyediakan `operational_report_available`.

## Ekspor PDF dan Excel

### Rekap Operasional

- URL: `/laporan/operasional/`, `/laporan/operasional/pdf/`,
  `/laporan/operasional/excel/`.
- PDF: A4 landscape, judul, ringkasan, rekap tahap, stok rak, panen per varietas,
  rincian panen, dan catatan periode/stok.
- Excel `operasional-YYYY-MM.xlsx` dengan lembar:
  1. `Rekap Produksi`
  2. `Stok Rak`
  3. `Panen per Varietas`
  4. `Rincian Panen`

### Laporan Penjualan

- URL: `/laporan/penjualan/pdf/`, `/laporan/penjualan/excel/`.
- PDF: A4 landscape berisi ringkasan, tabel per jenis produk, per produk, per
  pelanggan, tagihan, late cost, pembayaran, dan piutang.
- Excel `penjualan-YYYY-MM.xlsx` dengan lembar:
  1. `Ringkasan`
  2. `Per Jenis Produk`
  3. `Per Produk`
  4. `Per Pelanggan`
  5. `Tagihan`
  6. `Late Cost`
  7. `Pembayaran`
  8. `Piutang`
- Semua sel teks dari data pengguna dinetralkan dengan `sanitize_excel_text()`
  untuk mencegah formula injection.

## Pengujian

- Domain: angka per tahap, filter bulan dan tenant, stok rak positif/nol,
  rincian dan rekap panen, bulan kosong, urutan varietas.
- View: default bulan berjalan, navigasi bulan, isolasi tenant, peran, feature
  gate, tampilan UI ledger, tab/nav, tautan ekspor.
- Ekspor: Content-Type, nama berkas, isi PDF `%PDF`, lembar dan sel Excel,
  sanitasi teks formula, serta gating untuk semua endpoint.
- Kartu Kumbung: agregasi seluruh rak, panen lintas bulan, pembagi total baglog
  pernah masuk, baris total berbobot, Kumbung nonaktif/tenant lain tidak muncul,
  empty state, panel workspace, dan gating `production-baglog` + `reporting`.
- Verifikasi akhir: `pytest -q`, `ruff check .`, `manage.py check`,
  `makemigrations --check --dry-run`, `npm run test:theme`, `npm run test:js`,
  dan cek drift `npm run build:css`.
