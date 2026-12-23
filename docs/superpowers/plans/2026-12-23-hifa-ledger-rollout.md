# Hifa Ledger Rollout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Menerapkan pola Hifa Ledger pada modul inventori/pembelian, keuangan, dan pengaturan tanpa mengubah perilaku bisnis, izin, audit, atau fitur yang sudah ada.

**Architecture:** Ringkasan KPI berbasis `metric-card` diganti `SignalStrip` (`.signal-strip` + partial `metric.html` yang merender `.signal-item`). Tabel utama dibungkus `.ledger-panel` dengan header/deskripsi konsisten, angka rata kanan dan tabular, nomor record monospace, serta status memakai partial `.status-badge` dengan ikon + label. Warna status hanya memakai token semantik; tidak ada `rounded-2xl` atau warna Tailwind hardcoded di template yang dicakup.

**Tech Stack:** Django templates, pytest/Django test client, Tailwind CSS v4 CLI, tema Hifa Ledger.

**Spec:** `docs/DESIGN.md` (Hifa Ledger), `docs/KOMPONEN-UI.md`.

## Global Constraints

- Tidak mengubah perilaku bisnis, permission, audit trail, feature flag, filter, query pagination, atau kontrak POST.
- Maksimal satu `.btn-primary` di luar modal per halaman.
- Tidak ada `metric-card`, `rounded-2xl`, teks di bawah 12px, atau warna hardcoded (`rose-*`, `emerald-*`, `amber-*`, dan sejenisnya) pada template inventori, keuangan, pengaturan.
- Status selalu ikon + label melalui `tenancy/partials/status_badge.html`; ringkasan memakai `metric.html` di dalam `.signal-strip`.
- Nomor jurnal/referensi/kode akun memakai monospace; angka tabel memakai rata kanan + `.tabular`.
- Label, tombol, filter, empty state, danger zone, dan modal yang sudah diuji tetap dipertahankan.
- Setelah perubahan CSS/template final: `npm run build:css`, naikkan `STATIC_VERSION` di `config/settings.py` dan `.env`.
- Jangan pernah men-stage `template-impor-bahan.xlsx`.

## Review Focus

- `metric.html` tetap menjadi satu-satunya sumber item ringkasan; semua pemanggilnya berada di dalam `.signal-strip` yang valid.
- Perbandingan angka tetap rata kanan dan tabular; status tidak bergantung pada warna saja.
- Layout tabel dalam `.ledger-panel` tidak memunculkan border ganda.
- Semua filter dan modal lama tetap berfungsi; tidak ada modal di atas modal atau aksi utama ganda.
- Halaman laporan keuangan tetap bisa dibuka tanpa setup ledger yang lengkap.

---

### Task 1: Kontrak Uji Rollout dan Komponen Bersama

**Files:**
- Modify: `tenancy/tests/test_ui_components.py`
- Modify: `inventory/tests/test_inventory_views.py`
- Modify: `finance/tests/test_finance_views.py`
- Create: `tenancy/templates/tenancy/partials/status_badge.html`
- Modify: `tenancy/templates/tenancy/partials/metric.html`
- Modify: `static/css/input.css`

**Interfaces:**
- Produces: partial `status_badge.html` dengan konteks `tone`, `icon`, `label`; `metric.html` merender `.signal-item` dan mendukung `is_currency`, `is_text`, `status_label`, `unit`; `.ledger-panel > .table-wrap` bebas border ganda.

- [x] **Step 1: Tulis tes kontrak yang gagal**

Tambahkan tes rollout di `test_ui_components.py`, `test_inventory_views.py`, dan `test_finance_views.py`; jalankan dan pastikan gagal sebelum implementasi.

- [x] **Step 2: Implementasikan partial dan CSS bersama**

Buat `status_badge.html`; ubah `metric.html` menjadi `.signal-item`; tambahkan aturan `.ledger-panel > .table-wrap` di `static/css/input.css`.

### Task 2: Inventori dan Pembelian

**Files:**
- Modify: `inventory/templates/inventory/materials.html`
- Modify: `inventory/templates/inventory/purchases.html`
- Modify: `inventory/templates/inventory/purchase_detail.html`
- Modify: `inventory/templates/inventory/suppliers.html`
- Modify: `inventory/templates/inventory/material_import.html`
- Modify: `inventory/templates/inventory/partials/material_detail_modal.html`
- Test: `inventory/tests/test_inventory_views.py`

- [x] **Step 1: Ganti ringkasan menjadi SignalStrip**

Bungkus semua include `metric.html` dalam `<section class="signal-strip" aria-label="...">`; pertahankan data dan teks. Konversi nilai rupiah dengan `is_currency=True`.

- [x] **Step 2: Jadikan daftar sebagai Ledger Workbench**

Bungkus tabel daftar material, pembelian, pemasok, impor, dan riwayat mutasi dalam `.ledger-panel` dengan `.ledger-panel__header`; tambahkan kelas rata kanan + `tabular` pada kolom angka dan `font-mono` pada referensi.

- [x] **Step 3: Ganti badge status hardcoded**

Gunakan `status_badge.html` untuk kondisi stok, status pembelian, status pembayaran, status pemasok, status baris impor, dan status modal detail.

- [x] **Step 4: Verifikasi tes inventori**

Run: `.venv/bin/python -m pytest inventory/tests/test_inventory_views.py tenancy/tests/test_ui_components.py -q`

### Task 3: Keuangan

**Files:**
- Modify: `finance/templates/finance/dashboard.html`
- Modify: `finance/templates/finance/journal_list.html`
- Modify: `finance/templates/finance/journal_detail.html`
- Modify: `finance/templates/finance/journal_form.html`
- Modify: `finance/templates/finance/accounts.html`
- Modify: `finance/templates/finance/opening_detail.html`
- Modify: `finance/templates/finance/opening_form.html`
- Modify: `finance/templates/finance/reports/trial_balance.html`
- Modify: `finance/templates/finance/reports/income_statement.html`
- Modify: `finance/templates/finance/reports/balance_sheet.html`
- Modify: `finance/templates/finance/reports/ledger.html`
- Test: `finance/tests/test_finance_views.py`

- [x] **Step 1: Dashboard keuangan**

Ganti empat `metric-card` menjadi SignalStrip; ubah kartu laporan menjadi daftar aksi `.ledger-panel`/`.quick-action-list`; ubah panel status dan saldo awal menjadi `.ledger-panel` dengan `.stat-list`.

- [x] **Step 2: Jurnal, COA, dan saldo awal**

Ubah tabel menjadi `.ledger-panel`; ganti badge status menjadi `status_badge.html`; pakai `font-mono`/`tabular` untuk nomor dan angka; ubah ringkasan detail menjadi SignalStrip; ganti panel info menjadi `.ledger-panel`; ganti pembungkus form/empty setup dari `rounded-2xl` ke `.ledger-panel`.

- [x] **Step 3: Empat laporan keuangan**

Ganti `metric-card` laporan menjadi SignalStrip, status keseimbangan menjadi `status_badge` (ikon + label), panel akun/ringkasan menjadi `.ledger-panel`, dan angka tabel memakai `tabular`.

- [x] **Step 4: Verifikasi tes keuangan**

Run: `.venv/bin/python -m pytest finance/tests/test_finance_views.py -q`

### Task 4: Pengaturan dan Konsistensi Pemanggil Metric

**Files:**
- Modify: `tenancy/templates/tenancy/settings/members.html`
- Modify: `tenancy/templates/tenancy/settings/business.html`
- Modify: `tenancy/templates/tenancy/settings/theme.html`
- Modify: pemanggil `metric.html` di produksi/platform/audit yang masih memakai grid
- Test: `tenancy/tests/test_ui_components.py`

- [x] **Step 1: Pengguna dan pengaturan usaha**

Bungkus metrik dalam `.signal-strip`; ubah daftar anggota dan jenis jamur menjadi `.ledger-panel`; ganti status hardcoded dengan `status_badge.html`; tambahkan `.tabular` pada masa inkubasi/harga.

- [x] **Step 2: Theme Studio**

Ganti semua panel `rounded-2xl` menjadi `.ledger-panel`; pertahankan data attribute, kontrol, dan perilaku Theme Studio. Badge pratinjau memakai `status_badge.html` atau tetap ikon+label.

- [x] **Step 3: Selaraskan pemanggil metric lain**

Ubah pembungkus grid yang hanya berisi include `metric.html` di produksi, audit, dan platform menjadi `.signal-strip` agar komponen `.signal-item` valid di semua halaman. Jangan ubah logika tampilan lain di luar kebutuhan ini.

- [x] **Step 4: Verifikasi pengaturan dan UI**

Run: `.venv/bin/python -m pytest tenancy/tests/test_ui_components.py tenancy/tests/test_tenant_platform.py -q`

### Task 5: Dokumentasi, Build, dan Verifikasi Penuh

**Files:**
- Modify: `docs/KOMPONEN-UI.md`
- Modify: `docs/STATUS.md`
- Modify: `config/settings.py`
- Modify: `.env`
- Build: `static/css/app.css`

- [x] **Step 1: Perbarui dokumentasi**

Catat pemakaian `status_badge.html`, `.signal-strip` untuk semua ringkasan metrik, `.ledger-panel` untuk workbench, serta status rollout di `docs/STATUS.md`.

- [x] **Step 2: Build CSS dan naikkan versi statis**

Jalankan `npm run build:css`; naikkan `STATIC_VERSION` dari `0.1.21` ke `0.1.22` di `config/settings.py` dan `.env`.

- [x] **Step 3: Verifikasi penuh**

Run:
```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
npm run test:theme
npm run test:js
npm run build:css
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
```
Expected: semua lolos.
