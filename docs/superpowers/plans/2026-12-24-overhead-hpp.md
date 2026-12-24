# Overhead Produksi dan Laporan HPP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menambahkan input overhead produksi bulanan dengan tutup bulan dan alokasi ke Logging, lalu Laporan HPP per lot dengan overhead final/provisional, rekap 12 bulan, serta ekspor cetak/PDF/Excel.

**Architecture:** Model dan layanan overhead berada di app `production` (`production/overhead.py`, `production/forms.py`, `production/views.py`, template `production/overhead.html`). Laporan HPP dan ekspornya berada di app `reporting` (`reporting/hpp.py`, `reporting/views.py`, `reporting/urls.py`, template `reporting/hpp_report.html`, `hpp_pdf.html`). Utilitas periode bulanan bersama berada di `core/periods.py`. Logging service menolak pencatatan baru pada bulan yang overhead-nya sudah final.

**Tech Stack:** Django 6.1, Django templates + Alpine.js, Tailwind CSS v4 CLI, openpyxl, WeasyPrint, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-overhead-hpp-design.md`

## Global Constraints

- Hifa baglog-only: tanpa pool fruiting, tanpa true-up panen, tanpa overhead mesin, tanpa `shared_material_cost`.
- Tidak ada jurnal/GL overhead pada tahap ini.
- Semua query tenant-scoped eksplisit; periode final tidak dapat dibuka/edit/hapus.
- Feature flag `production-overhead` dan `hpp-report` diperiksa di setiap view; peran owner/admin/manager untuk halaman/data, tutup bulan hanya owner.
- Hifa Ledger UI: tanpa `metric-card`, `rounded-2xl`, atau kelas warna hardcoded (`text-rose-`, `bg-emerald-`, `text-emerald-`, `text-amber-`, `bg-amber-`, dll.) di template produksi/reporting; status lewat `status_badge.html`; nomor lot/logging monospace; angka tabular; maksimal satu `.btn-primary` di luar modal per halaman.
- Format angka Indonesia (`AngkaDecimalField`, `AngkaInput`, filter `rupiah`/`angka_ringkas`).
- Sel teks Excel pengguna disanitasi dengan `core.excel.sanitize_excel_text`.
- Setelah perubahan CSS/template final: `npm run build:css`, naikkan `STATIC_VERSION` di `config/settings.py` dan `.env`.
- Jangan pernah men-stage `template-impor-bahan.xlsx` atau `.env`.
- Pertahankan kontrak tes lama: sidebar produksi tanpa tautan tahap Mixing/Logging/Sterilisasi/Inokulasi, komponen shell, dan jumlah `.btn-primary` yang ada.

## Review Focus

- Tenant lain tidak dapat membaca/mengubah/menghapus item atau menutup bulan tenant lain.
- Tutup bulan menolak periode tanpa item, tanpa Logging, total nol, atau sudah final; hanya owner/superuser.
- Alokasi pool selalu berjumlah tepat sama dengan total pool (residual di Logging terakhir) dan snapshot final tidak berubah.
- HPP bulan final memakai nominal alokasi, bulan belum final memakai tarif final terakhir, dan bulan tanpa tarif memakai 0.
- Ekspor PDF/Excel memakai angka yang sama dengan layar dan aman dari formula injection.
- Navigasi mengikuti feature flag dan tes lama tetap hijau.

---

### Task 1: Utilitas Periode Bulanan Bersama

**Files:**
- Create: `core/periods.py`
- Create: `core/tests/test_periods.py`

**Interfaces:**
- `parse_month(value, *, today=None) -> date` (tanggal 1; default bulan berjalan; input invalid/kosong fallback ke bulan berjalan).
- `shift_month(month_start, offset) -> date`.
- `month_value(month_start) -> str` (`YYYY-MM`).
- `month_label(month_start) -> str` (`Desember 2026`).

- [ ] **Step 1: Tulis tes gagal** untuk parse valid, input kosong/invalid, `shift_month` maju/mundur lintas tahun, `month_value`, dan `month_label`.
- [ ] **Step 2: Jalankan** `.venv/bin/python -m pytest core/tests/test_periods.py -q` dan pastikan gagal karena modul belum ada.
- [ ] **Step 3: Implementasi** `core/periods.py` sesuai interface.
- [ ] **Step 4: Verifikasi tes hijau.**

### Task 2: Model Overhead, Migrasi, dan Fixture Fitur

**Files:**
- Modify: `production/models.py`
- Create: `production/migrations/0004_productionoverheadperiod_productionoverheaditem_and_more.py` (via `makemigrations`)
- Modify: `production/tests/conftest.py`
- Create: `production/tests/test_overhead_models.py`

**Interfaces:**
- `ProductionOverheadPeriod` (`Status.DRAFT/FINAL`, field & aturan §4.1).
- `ProductionOverheadItem` (`Category` tanpa fruiting, field & aturan §4.2).
- `ProductionOverheadAllocation` (field & aturan §4.3).
- Fixture `features` menambah `production-overhead` dan `hpp-report` sebagai child `production-baglog` dan ikut PlanFeature.

- [ ] **Step 1: Tulis tes model gagal**: normalisasi tanggal 1, unique tenant+period, tolak buka kembali periode final, tolak edit/hapus item pada periode final, tolak alokasi sebelum final / beda tenant / bulan beda, alokasi immutable, delete alokasi ditolak, check amount > 0.
- [ ] **Step 2: Jalankan** tes model dan pastikan gagal.
- [ ] **Step 3: Implementasi model** dan generate migrasi dengan `.venv/bin/python manage.py makemigrations production`.
- [ ] **Step 4: Perbarui `production/tests/conftest.py`** dan jalankan tes model hijau.

### Task 3: Layanan Overhead, Tutup Bulan, dan Penjagaan Logging

**Files:**
- Create: `production/overhead.py`
- Modify: `production/services.py` (`create_baglog_logging` guard)
- Create: `production/tests/test_overhead_services.py`

**Interfaces:**
- `overhead_items`, `overhead_summary`, `category_totals`.
- `save_overhead_item`, `delete_overhead_item`.
- `previous_final_period`, `provisional_overhead_amount`, `overhead_close_preview`, `close_overhead_month`.
- Guard di `create_baglog_logging`.

- [ ] **Step 1: Tulis tes layanan gagal**: ringkasan/komposisi Decimal; simpan item membuat periode; edit pindah bulan menghapus periode lama kosong; hapus membersihkan periode; tolak ubah/hapus item final; pratinjau provisional memakai tarif final terakhir; close menyimpan tarif, baglog_count, provisional, true-up positif dan negatif; residual deterministik; close gagal tanpa Logging/item/total; close tidak final-kan periode tenant lain; Logging baru pada bulan final ditolak; tenant isolation.
- [ ] **Step 2: Jalankan** tes dan pastikan gagal.
- [ ] **Step 3: Implementasi** `production/overhead.py` dan guard Logging di `production/services.py`.
- [ ] **Step 4: Verifikasi tes layanan hijau.**

### Task 4: Form, View, URL, dan Template Overhead

**Files:**
- Modify: `production/forms.py`
- Modify: `production/views.py`
- Modify: `production/urls.py`
- Create: `production/templates/production/overhead.html`
- Create: `production/templates/production/partials/overhead_form_fields.html`
- Modify: `tenancy/context_processors.py` (overhead feature in production context)
- Modify: `tenancy/templates/tenancy/partials/module_tabs.html` (production Overhead tab)
- Create: `production/tests/test_overhead_views.py`

**Interfaces:**
- `ProductionOverheadItemForm(tenant=...)` memakai `AngkaDecimalField`/`AngkaInput` rupiah dan kategori Hifa.
- URL names: `production-overhead` (`/produksi/overhead/`), `production-overhead-close` (`/produksi/overhead/tutup/`).
- `production_overhead` GET/POST actions `save_overhead` dan `delete_overhead`; `production_overhead_close` POST.
- `_base_context`/context menyediakan `production_features.overhead`.

- [ ] **Step 1: Tulis tes view gagal**: owner tambah item dengan "1.500.000" redirect ke bulan; edit pindah bulan; hapus; filter bulan; blokir final; close owner berhasil dan alokasi tersimpan; close admin/manager 403; operator/manager page tetap boleh? (gunakan owner/admin/manager diizinkan, operator 403); tenant lain 404; gating fitur 403; nominal nol tidak membuat item; halaman menampilkan status badge, komponen tanpa warna hardcoded, satu `.btn-primary` di luar modal, pratinjau.
- [ ] **Step 2: Jalankan** dan pastikan gagal.
- [ ] **Step 3: Implementasi form, view, URL, template, dan partial.**
- [ ] **Step 4: Verifikasi tes hijau.**

### Task 5: Domain Laporan HPP

**Files:**
- Create: `reporting/hpp.py`
- Create: `reporting/tests/__init__.py` (sudah ada) / `reporting/tests/conftest.py`
- Create: `reporting/tests/test_hpp_domain.py`

**Interfaces:**
- Dataclass `HppLot`, `HppTotals`, `HppMonth`, `HppReport`.
- `build_report(tenant, month_start, *, month_count=12)`, `hpp_lots`, `summarize_lots`, `overhead_for_allocation`.

- [ ] **Step 1: Tulis tes domain gagal**: snapshot HPP per lot; overhead final ditambahkan lewat alokasi Logging → Sterilisasi → Inokulasi; overhead provisional memakai tarif final terakhir; setelah close memakai nominal final; rata-rata tertimbang baglog baik; rekap 12 bulan; isolasi bulan dan tenant; `cost_per_baglog` 0 saat good_count 0; semua komponen Hifa (tanpa shared material/machine overhead).
- [ ] **Step 2: Jalankan** dan pastikan gagal.
- [ ] **Step 3: Implementasi** `reporting/hpp.py`.
- [ ] **Step 4: Verifikasi tes domain hijau.**

### Task 6: View, URL, Template, dan Ekspor HPP

**Files:**
- Create: `reporting/views.py`
- Create: `reporting/urls.py`
- Modify: `config/urls.py` (`path("laporan/", include("reporting.urls"))`)
- Create: `reporting/templates/reporting/hpp_report.html`
- Create: `reporting/templates/reporting/hpp_pdf.html`
- Create: `reporting/templates/reporting/partials/_hpp_table.html`
- Modify: `tenancy/templates/tenancy/partials/module_tabs.html` (branch `reporting`)
- Modify: `tenancy/context_processors.py` (sidebar HPP)
- Create: `reporting/tests/test_hpp_views.py`

**Interfaces:**
- URL names: `hpp-report` (`/laporan/hpp/`), `hpp-report-pdf` (`/laporan/hpp/pdf/`), `hpp-report-excel` (`/laporan/hpp/excel/`).
- Respons PDF dan Excel sesuai §8.3.
- Halaman HPP: tab aksesibel, signal strip, filter bulan, tombol cetak/PDF/Excel.

- [ ] **Step 1: Tulis tes view gagal**: laporan bulan terpilih menampilkan lot dan angka; tablist/tabpanel/aria-controls; overhead final dan provisional; isolasi bulan/tenant; operator 403; gating fitur 403; PDF content-type/header `%PDF` dan filename; Excel content-type, sheet/header/baris/total; sanitasi teks formula; halaman tanpa warna hardcoded dan satu `.btn-primary` di luar modal.
- [ ] **Step 2: Jalankan** dan pastikan gagal.
- [ ] **Step 3: Implementasi view, URL, template, PDF, Excel, dan navigasi/tab.**
- [ ] **Step 4: Verifikasi tes view hijau.**

### Task 7: Dokumentasi, CSS, Build, dan Audit UI

**Files:**
- Modify: `docs/STATUS.md`, `docs/LAPORAN.md` bila perlu
- Modify: `config/settings.py` (`STATIC_VERSION`)
- Modify: `.env` (ignored, `STATIC_VERSION`)
- Build: `static/css/app.css`

- [ ] **Step 1: Perbarui `docs/STATUS.md`** dengan status tahap overhead/HPP, model/URL/fitur, dan urutan berikutnya.
- [ ] **Step 2: Build CSS** `npm run build:css` dan naikkan `STATIC_VERSION` (dari `0.1.25`) di `config/settings.py` dan `.env`.
- [ ] **Step 3: Audit Playwright** halaman `/produksi/overhead/` dan `/laporan/hpp/` di 1440/1280/820/390/320: tanpa overflow horizontal, modal/dropdown dalam viewport, tab berfungsi, tombol terlihat.
- [ ] **Step 4: Perbaiki temuan UI** bila ada lalu build ulang.

### Task 8: Verifikasi Penuh dan Commit

**Files:**
- Tidak ada file produksi baru selain perbaikan temuan.

- [ ] **Step 1: Verifikasi**:
```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
git diff --check
npm run build:css
npm run test:theme
npm run test:js
```
- [ ] **Step 2: Periksa `git status`** memastikan `.env` dan `template-impor-bahan.xlsx` tidak di-stage.
- [ ] **Step 3: Commit** perubahan terkait overhead/HPP (tanpa `.env` atau template impor).
