# Overhead Produksi dan Laporan HPP — Desain

Tanggal: 24 Desember 2026
Status: Disetujui untuk implementasi
Ruang lingkup: Hifa ERP tahap Overhead Produksi + Laporan HPP (baglog-only)

## 1. Latar Belakang dan Tujuan

Hifa sudah mencatat biaya bahan, bibit, dan tenaga proses langsung pada tiap
tahap Produksi Baglog. Biaya umum produksi (sewa, listrik/air, penyusutan,
tenaga kerja produksi, administrasi, lain-lain) belum memiliki wadah bulanan,
sehingga HPP per lot baru memuat biaya langsung. Tahap ini menambahkan:

1. Input biaya overhead produksi bulanan per item (draf) dan tutup bulan
   (final) yang mengunci periode serta membagi pool ke seluruh catatan
   Logging bulan tersebut.
2. Alokasi overhead final per Logging yang menjadi dasar penyerapan overhead
   ke lot Inokulasi.
3. Laporan HPP per lot Inokulasi dengan overhead final atau provisional,
   total, rata-rata tertimbang per baglog baik, dan rekap 12 bulan.
4. Ekspor laporan HPP: halaman cetak, PDF server-side (WeasyPrint), dan Excel
   (openpyxl) dengan isi dan rumus yang sama dengan tampilan layar.
5. Penjagaan Logging: catatan Logging baru pada bulan yang overhead-nya sudah
   final ditolak.

Referensi perilaku diambil dari `miselium` dan disesuaikan dengan Hifa:
Hifa belum memiliki alur panen/fruiting, sehingga **tidak ada pool fruiting,
true-up panen, atau overhead mesin**. Hifa juga tidak memiliki akun beban
sewa/utilitas yang terpetakan, sehingga integrasi jurnal/GL overhead ditunda
(di luar cakupan).

## 2. Cakupan dan Non-Cakupan

### Termasuk
- Model dan migrasi `ProductionOverheadPeriod`, `ProductionOverheadItem`,
  `ProductionOverheadAllocation` di app `production`.
- Layanan domain overhead di `production/overhead.py`.
- Form `ProductionOverheadItemForm` di `production/forms.py`.
- Halaman `/produksi/overhead/` (filter bulan, tambah/ubah/hapus item draf,
  pratinjau tutup bulan, tombol tutup bulan khusus owner).
- Endpoint `/produksi/overhead/tutup/` (POST, owner-only).
- Laporan `/laporan/hpp/`, `/laporan/hpp/pdf/`, `/laporan/hpp/excel/` di app
  `reporting`.
- Utilitas periode bulanan bersama di `core/periods.py`.
- Feature flag `production-overhead` dan `hpp-report`; peran
  owner/admin/manager untuk halaman dan data; tutup bulan khusus owner.
- Penyesuaian navigasi sidebar dan tab modul.
- Tes domain, view, ekspor, izin, feature gating, isolasi tenant, dan UI.

### Tidak termasuk
- Pool overhead fruiting / panen (Hifa belum punya modul panen).
- Overhead mesin (sudah tercakup dalam biaya run Sterilisasi).
- Jurnal/GL otomatis untuk overhead (menunggu pemetaan akun beban).
- Laporan rekap Jamur Segar/penjualan/produksi dan endpoint API laporan.
- Edit/hapus Logging setelah dibuat (Logging memang tidak dapat diubah).

## 3. Prinsip Domain

- **Tenant-scoped eksplisit**: semua query memfilter `tenant=request.tenant`.
- **Snapshot historis**: biaya lot diambil dari `InoculationAllocation` dan
  overhead Logging yang terserap; tidak menghitung ulang harga material.
- **Periode final tidak dapat dibuka kembali**: item, periode, dan alokasi
  final terkunci di level model dan service.
- **Pembulatan deterministik**: uang 4 desimal (`ROUND_HALF_UP`), tarif per
  baglog 8 desimal; sisa pembulatan alokasi pool ditempatkan pada Logging
  terakhir sehingga jumlah alokasi tepat sama dengan total pool.
- **Provisional sebelum final**: bulan yang belum final memakai tarif final
  terakhir sebelum bulan itu; HPP final memakai nominal alokasi aktual.
- **Satu sumber periode**: `core/periods.py` dipakai overhead dan laporan.

## 4. Model Data (`production`)

### 4.1 `ProductionOverheadPeriod`
Wadah pool overhead satu bulan untuk satu tenant. Periode dibuat otomatis saat
item pertama disimpan.

Field:
- `tenant` FK Tenant CASCADE, related_name `production_overhead_periods`.
- `period` DateField, selalu tanggal 1 bulan terkait (dinormalisasi di save).
- `status` CharField: `draft` ("Draf"), `final` ("Final").
- `baglog_count` PositiveIntegerField default 0 (total baglog Logging bulan itu).
- `total_cost` Decimal(19,4) default 0.
- `rate_per_baglog` Decimal(27,8) default 0.
- `provisional_rate_per_baglog` Decimal(27,8) default 0.
- `provisional_total` Decimal(19,4) default 0.
- `true_up_total` Decimal(19,4) default 0.
- `created_by`, `finalized_by` FK user SET_NULL null/blank dengan related_name
  berbeda; `finalized_at` DateTimeField null/blank.
- `created_at`, `updated_at`.

Aturan:
- Unique `(tenant, period)`.
- Index `(tenant, status, period)`.
- `save()` menormalkan `period` ke tanggal 1 dan menolak perubahan status dari
  `final` kembali ke selain `final` (`ValueError`).
- `delete()` menolak periode final.

### 4.2 `ProductionOverheadItem`
Satu baris biaya overhead pada periode.

Kategori: `rent` (Sewa), `utilities` (Listrik, air & internet),
`depreciation` (Penyusutan), `labor` (Tenaga kerja produksi),
`admin` (Administrasi), `other` (Lain-lain). Tidak ada `fruiting_material`.

Field: `tenant`, `period` FK CASCADE related_name `items`, `category`,
`description` CharField(180), `amount` Decimal(19,4) validasi minimal 0,01,
`created_by`, `created_at`, `updated_at`.

Aturan:
- Index `(tenant, period)`; check amount > 0 (`overhead_item_amount_positive`).
- `save()`/`delete()` menolak bila tenant tidak sama dengan periode atau
  periode berstatus final.
- Service menyediakan `description.strip()` dan validasi non-kosong di form.

### 4.3 `ProductionOverheadAllocation`
Snapshot alokasi pool ke satu catatan Logging, dibuat sekali saat tutup bulan.

Field: `tenant`, `period` FK PROTECT related_name `allocations`, `logging`
OneToOneField `BaglogLogging` PROTECT related_name `overhead_allocation`,
`baglog_count`, `rate_per_baglog` Decimal(27,8), `amount` Decimal(19,4),
`provisional_rate_per_baglog`, `provisional_amount`, `true_up_amount`,
`created_by`, `created_at`.

Aturan:
- Index `(tenant, period)`.
- Check `baglog_count > 0`, `rate_per_baglog >= 0`, `amount >= 0`
  (`overhead_allocation_baglogs_positive`,
  `overhead_allocation_rate_nonnegative`,
  `overhead_allocation_amount_nonnegative`).
- `save()`: hanya insert (tidak dapat diedit), tenant periode = tenant logging,
  periode harus final, dan bulan `logging.process_date` harus sama dengan
  `period.period`.
- `delete()` selalu ditolak.

## 5. Layanan Overhead (`production/overhead.py`)

- `overhead_items(tenant, month_start)`: item satu bulan, `select_related`.
- `overhead_summary(tenant, month_start)`: `total`, `count`, `labor_total`,
  `period`, `status` (label tampilan atau "Belum ada data").
- `category_totals(tenant, month_start)`: total per kategori urut sesuai pilihan,
  dijumlahkan dengan `Decimal` Python.
- `save_overhead_item(*, tenant, user, month_start, category, description,
  amount, item=None)`:
  - Normalisasi bulan ke tanggal 1; transaksi atomik; lock periode/tenant.
  - Buat/perbarui periode draf; tolak bila periode final.
  - Saat edit, lock item tenant; tolak bila periode lama final; simpan; bila
    pindah bulan dan periode lama kosong serta draf, hapus periode lama.
  - Nilai amount <= 0 tetap ditolak di form; service memakai `Decimal`.
- `delete_overhead_item(*, tenant, item_id)`: lock item tenant; tolak periode
  final; hapus item dan bersihkan periode lama bila kosong dan draf.
- `previous_final_period(tenant, month_start)`: periode final terakhir sebelum
  bulan terkait.
- `provisional_overhead_amount(logging, rate)`: `baglog_count × rate` 4 desimal.
- `overhead_close_preview(tenant, month_start)`:
  - Bila final: baca alokasi tersimpan, `can_close=False`, reason final.
  - Bila draf: hitung total pool, total baglog seluruh Logging bulan itu,
    tarif, baris pratinjau per Logging dengan provisional dan true-up.
  - `can_close` benar bila ada item, ada Logging, dan total > 0.
  - Reason memandu bila item/Logging belum ada.
- `close_overhead_month(*, tenant, user, month_start)`:
  - Transaksi atomik; lock tenant, periode, dan Logging bulan itu.
  - Tolak bila periode tidak ada, sudah final, total <= 0, atau tidak ada
    Logging.
  - Hitung tarif final, tarif provisional dari periode final sebelumnya, baris
    alokasi, total provisional, dan true-up.
  - Update periode menjadi final lengkap dengan snapshot biaya/tarif/pengguna/
    waktu; buat `ProductionOverheadAllocation` per Logging.
  - Tidak memposting jurnal GL (di luar cakupan).
- `_allocation_rows(loggings, total, provisional_rate)`:
  - Bagi proporsional kumulatif; baris terakhir menerima sisa
    `total - allocated` untuk menjamin jumlah tepat.
- **Penjagaan Logging**: `create_baglog_logging` menolak (`ValueError`) bila
  sudah ada `ProductionOverheadPeriod` final untuk `tenant` dan bulan
  `process_date`. Pesan menyebut overhead bulan tersebut sudah ditutup.

## 6. Laporan HPP (`reporting`)

### 6.1 Utilitas periode (`core/periods.py`)
- `parse_month(value, *, today=None)` → tanggal 1; default bulan berjalan bila
  kosong/invalid.
- `shift_month(month_start, offset)`.
- `month_value(month_start)` → `YYYY-MM`.
- `month_label(month_start)` → "Desember 2026".

### 6.2 Domain (`reporting/hpp.py`)
Dataclass:
- `HppLot`: `process_date`, `lot_number`, `variety_name`, `baglog_count`,
  `reject_count`, `good_count`, `source_cost`, `seed_cost`, `material_cost`,
  `overhead_cost`, `total_cost`, `cost_per_baglog`, `reject_memo`.
  `from_allocation(allocation, overhead_cost=0)` menambah `overhead_cost` ke
  `allocation.total_cost`; HPP/baglog = total / good_count (4 desimal) atau 0.
- `HppTotals`: jumlah seluruh komponen di atas; `cost_per_baglog` properti
  total / total good_count.
- `HppMonth(month_start, label, totals)`.
- `HppReport(month_start, month_label, rows, totals, months)`.

Perhitungan overhead:
- `_overhead_rate_data(tenant)`: peta bulan→tarif dan himpunan bulan final dari
  periode overhead final tenant.
- `_rate_before(rates, month_start)`: tarif final terakhir sebelum bulan.
- `_logging_overhead_amount(logging, rates, final_months)`:
  - bila `logging.overhead_allocation` ada → nominal alokasi final;
  - bila bulan Logging sudah final tetapi alokasi tidak ada → 0;
  - selain itu → provisional dari tarif final sebelumnya.
- `_sterilization_overhead_per_good(run, rates, final_months)`:
  jumlah `(overhead logging × loaded_count / logging.baglog_count)` dibagi
  `run.good_count` (4 desimal).
- `overhead_for_allocation(allocation, rates, final_months)`:
  jumlahkan per `InoculationRunSource`:
  `overhead_per_good(source.sterilization_run) × source.baglog_count`,
  lalu kalikan porsi `allocation.baglog_count / run.baglog_count`.
  Hifa selalu memakai `run.sources` (tidak ada fallback `source_run`).
- `hpp_lots(tenant, month_start, rates, final_months)`: alokasi Inokulasi pada
  bulan `run.process_date`, prefetch relasi sumber → sterilisasi → input →
  logging → alokasi overhead, urut tanggal, nomor lot, id.
- `summarize_lots(rows)`, `build_report(tenant, month_start, month_count=12)`:
  baris bulan terpilih + tren 12 bulan ke belakang (bulan terpilih paling awal
  dalam daftar), total bulanan rata-rata tertimbang baglog baik.

## 7. Akses, Fitur, dan Navigasi

- `production-overhead` (anak `production-baglog`): halaman overhead, simpan,
  hapus item, pratinjau. Peran owner/admin/manager (superuser selalu boleh).
  Tutup bulan hanya owner (superuser boleh). Operator/pembaca mendapat 403.
- `hpp-report` (anak `production-baglog`): seluruh halaman dan ekspor HPP.
  Peran owner/admin/manager. Operator mendapat 403.
- Feature gating diperiksa di setiap view/endpoint; tenant tanpa fitur 403.
- Sidebar:
  - Grup Produksi menambahkan "Overhead Produksi" bila `production-overhead`
    aktif (bukan submenu tahap Mixing/Logging/Sterilisasi/Inokulasi).
  - Grup Laporan menambahkan "Laporan HPP" bila `hpp-report` aktif; tetap
    mempertahankan "Laporan Keuangan" sesuai fitur lama.
- Tab modul Produksi menambahkan tautan Overhead bila fitur aktif.
- Tab modul Pelaporan (baru) menampilkan tautan Laporan HPP.
- `NAV_ROUTE_MAP` memetakan `production-overhead` dan `hpp-report`.

## 8. UI dan Ekspor

### 8.1 Halaman Overhead (`/produksi/overhead/`)
- Extends `base.html`; `page_header`, `module_tabs module='production'`.
- Panel filter bulan (GET `month`, tombol tampilkan, bulan ini).
- Signal strip: total overhead, jumlah item, tenaga kerja produksi, status
  periode.
- Status memakai `status_badge.html` (Draf tone warning/clock, Final tone
  success/lock/check); ikon + label.
- Aksi halaman: satu `.btn-primary` di luar modal ("Tambah overhead") bila
  periode belum final; tombol "Tutup bulan" (btn-secondary, hanya owner dan
  saat `can_close`) dengan `data-confirm-submit`.
- Komposisi kategori sebagai daftar chip/baris, tabel rincian item dengan
  nomor/format tabular, aksi ubah/hapus (modal) atau teks "Terkunci".
- Modal tambah/ubah memakai `mp-form-dialog`, partial form field bersama;
  input angka memakai `AngkaInput` rupiah; error `form-alert`.
- Bagian pratinjau tutup bulan: ringkasan pool, qty Logging, tarif, jumlah
  Logging, tarif provisional, overhead provisional, true-up; tabel alokasi
  per Logging (tanggal, nomor Logging monospace, qty, provisional, final,
  true-up). Tidak ada warna hardcoded (`text-emerald`, `text-rose`, dll.);
  gunakan token semantik (`text-danger`, `text-success` bila perlu).

### 8.2 Halaman HPP (`/laporan/hpp/`)
- Extends `base.html`; `page_header`, `module_tabs module='reporting'`.
- Filter bulan GET + navigasi bulan lalu/depan; aksi cetak (`window.print()`),
  PDF, Excel (satu `.btn-primary` di luar modal: Excel).
- Signal strip: total HPP bulan, HPP rata-rata/baglog, baglog baik, reject
  (memo reject).
- Tab aksesibel `role="tablist"` dengan tombol `role="tab"` dan
  `aria-controls="hpp-lot-panel"` / `aria-controls="hpp-months-panel"`, serta
  panel `role="tabpanel"`. Tab "HPP per lot" dan "Rekap 12 bulan".
- Tabel lot: Tanggal, Lot (monospace), Varietas, Baglog, Reject, Baik, Sumber,
  Bibit, Pendukung, Overhead, Total HPP, HPP/Baglog, Memo Reject; footer total.
- Catatan laporan `report_note` menjelaskan snapshot, overhead final/provisional,
  dan komponen yang tidak termasuk.
- Rekap 12 bulan: Bulan, Baglog baik, Reject, Total HPP, HPP/Baglog.

### 8.3 Ekspor
- PDF: `reporting/hpp_pdf.html` mandiri (tanpa shell), A4 landscape,
  WeasyPrint; header tenant/bulan, ringkasan, tabel lot, rekap 12 bulan,
  catatan. Respons `application/pdf`, `inline; filename="hpp-YYYY-MM.pdf"`.
- Excel: workbook dua sheet "HPP Lot" dan "Rekap Bulanan".
  - "HPP Lot": baris 1 judul, baris 2 tenant · bulan, baris 3 catatan, baris 4
    kosong, baris 5 header 13 kolom, data mulai baris 6, lalu baris total.
  - "Rekap Bulanan": baris 1 header 5 kolom, data mulai baris 2.
  - Teks pengguna disanitasi dengan `core.excel.sanitize_excel_text`; header
    memakai `append_styled_header`; lebar kolom diatur; freeze pane dan
    gridlines dimatikan.
  - Respons xlsx, `attachment; filename="hpp-YYYY-MM.xlsx"`.

## 9. Strategi Pengujian

- Utilitas periode: parse valid/invalid/default, geser bulan lintas tahun,
  label Indonesia.
- Model/service overhead: tambah item dengan angka Indonesia; edit pindah
  bulan menghapus periode lama kosong; hapus item/periode kosong; filter bulan;
  ringkasan/komposisi Decimal; blokir final; tutup bulan alokasi proporsional;
  provisional dari final terakhir; true-up positif/negatif; residual
  deterministik; validasi owner-only; isolasi tenant; gating fitur; tolak
  nominal nol; penjagaan Logging bulan final.
- Laporan HPP: snapshot bulan terpilih; overhead final ditambahkan; overhead
  provisional sebelum final; rata-rata tertimbang baglog baik; isolasi bulan
  dan tenant; operator ditolak; gating fitur; PDF content-type/header;
  Excel header/baris; sanitasi formula; 12 bulan.
- UI: halaman overhead/HPP merender komponen yang diwajibkan, tanpa token
  warna hardcoded/`rounded-2xl`, status badge, tab aksesibel, maksimal satu
  `.btn-primary` di luar modal, dan tautan navigasi sesuai feature flag.
- Verifikasi penuh: pytest, ruff, Django check, makemigrations check,
  `git diff --check`, build CSS, test theme/js, audit Playwright.
