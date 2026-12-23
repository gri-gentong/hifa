# Hifa Ledger Process ERP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menjadikan Hifa sebagai ERP berbasis proses: sidebar alur kerja, context bar global, pencarian/command palette, beranda per peran, operator mode produksi, dan cockpit keuangan/pembelian yang konsisten.

**Architecture:** Shell memakai `nav_groups` dari `tenancy/context_processors.py` (grup alur kerja) dan `shell_context` untuk context bar, command palette, serta notifikasi. Endpoint JSON `global-search` mencari record tenant-scoped sesuai feature flag. Beranda `Hari ini` menyusun sinyal, perhatian, persetujuan, alur produksi, dan aksi cepat berdasarkan `Membership.Role`. Modul produksi/keuangan mempertahankan perilaku bisnis dan izin yang ada, dengan UI operator mode, tab status jurnal, dan cockpit tutup periode.

**Tech Stack:** Django 5, Django templates + Alpine.js, Tailwind CSS v4 CLI, pytest, Node test runner.

**Spec:** `docs/DESIGN.md`, `docs/KOMPONEN-UI.md`.

## Global Constraints

- Tidak mengubah perilaku bisnis, permission, audit trail, feature flag, filter, pagination, atau kontrak POST yang sudah ada.
- Maksimal satu `.btn-primary` di luar modal per halaman.
- Tidak ada `metric-card`, `rounded-2xl`, teks di bawah 12px, atau warna hardcoded pada inventori, keuangan, pengaturan, produksi, dan platform.
- Status selalu ikon + label (`status_badge.html`); angka tabular; nomor record monospace.
- Sidebar produksi tidak boleh memuat `class="nav-group"` atau tautan submenu Mixing/Logging/Sterilisasi/Inokulasi (kontrak tes lama).
- Pertahankan penanda tes lama: `Pintasan modul`, `Aksi cepat`, `data-home-quick-actions`, `Pengguna tenant`, `Riwayat perubahan`, `Laporan utama`, `Jurnal baru`, `Tambah pengguna`, `Terima barang`, `data-open-on-load="true"`.
- `members.html` tetap tepat 2 `btn-primary`.
- Setelah perubahan CSS/template final: `npm run build:css`, naikkan `STATIC_VERSION` di `config/settings.py` dan `.env`.
- Jangan pernah men-stage `template-impor-bahan.xlsx`.

## Review Focus

- Pengguna operator/tenant lain tidak boleh melihat record tenant lain atau modul yang feature-nya nonaktif di pencarian global.
- Peran operator tidak boleh melihat aksi pengelolaan (buat jurnal/pembelian/mixing) di command palette dan beranda.
- Jurnal draft harus memblokir tutup periode; alasan wajib diisi sebelum aksi berisiko.
- Sidebar tetap hanya menampilkan modul aktif dan mobile off-canvas tetap bisa ditutup/dibuka.
- Halaman tanpa JS tetap menampilkan content bar dan sidebar; command palette hanya progressive enhancement.

---

### Task 1: Workflow Navigation dan Context Bar

**Files:**
- Modify: `tenancy/context_processors.py`
- Modify: `templates/base.html`
- Modify: `static/css/input.css`
- Test: `tenancy/tests/test_ui_components.py`

**Interfaces:**
- Produces: `shell_context` menambah `nav_groups` (list `{key,label,items}`), `context_bar` (`tenant_name`, `today_label`, `notification_count`), `command_actions` (list action dict), `command_search_url`.
- Produces: `build_nav_groups(...)`, `build_command_actions(request, ...)`.
- `nav_features` tetap dikembalikan untuk kompatibilitas.

- [ ] **Step 1: Tulis tes gagal** untuk sidebar bergrup alur kerja, context bar (`[tenant]`, tanggal, `Ctrl+K`, aksi cepat, notifikasi, pengguna), dan tidak ada `nav-group`/submenu produksi.
- [ ] **Step 2: Jalankan tes** `pytest tenancy/tests/test_ui_components.py production/tests/test_production_views.py -q` dan pastikan gagal.
- [ ] **Step 3: Implementasi** `build_nav_groups` berbasis fitur aktif + `can_audit` + `user.is_staff`, pertahankan label/link lama; render sidebar dan context bar di `base.html`; tambah CSS `.nav-workflow-group`, `.context-bar`.
- [ ] **Step 4: Verifikasi tes** hijau.

### Task 2: Global Search dan Command Palette

**Files:**
- Modify: `tenancy/views.py`, `tenancy/urls.py`, `templates/base.html`, `static/js/app.js`, `static/css/input.css`
- Test: `tenancy/tests/test_ui_components.py`

**Interfaces:**
- `GET /search/?q=` → JSON `{results, actions}`; scope: Material, MaterialPurchase, MixingBatch, BaglogLogging, SterilizationRun, InoculationRun, InoculationAllocation, JournalEntry; feature-flag + tenant scoped.
- `global_search(request)`; `tenancy/services.py` tidak diubah.
- `appShell()` menambah `commandOpen`, `openCommand()`, `closeCommand()`, `searchCommand()`, `commandResults`, `commandActions`, `commandError`, `commandLoading`, `commandIndex`; shortcut `Ctrl/Cmd+K`.

- [ ] **Step 1: Tulis tes gagal** endpoint (hasil material/jurnal/lot, tenant lain tidak bocor, fitur nonaktif tidak muncul, query pendek kosong) dan markup palette (`data-command-search-url`, `command-palette`, `Ctrl+K`).
- [ ] **Step 2: Jalankan tes** pastikan 404/KeyError.
- [ ] **Step 3: Implementasi** view JSON, route, markup dialog accessible (`role="dialog"`, `aria-modal="true"`), JS fetch dengan debounce, empty/loading/error state, keyboard navigasi dan fokus kembali.
- [ ] **Step 4: Verifikasi tes**.

### Task 3: Beranda “Hari ini” per Peran

**Files:**
- Modify: `tenancy/views.py`, `tenancy/templates/tenancy/dashboard.html`, `tenancy/templates/tenancy/settings/business.html`
- Test: `tenancy/tests/test_ui_components.py`, `tenancy/tests/test_tenant_platform.py`

**Interfaces:**
- `dashboard` context: `role_key`, `role_label`, `signals`, `attention_items`, `approval_items`, `production_flow`, `quick_actions`, `inventory_available`, `production_available`, `finance_available`, `audit_trail_available`.
- Pindahkan langganan ke `business-settings` (`subscription` context) dan platform; hapus badge/status paket dari dashboard.
- `quick_actions`: list `{label, description, href, icon}`; operator tidak mendapat aksi pengelolaan.

- [ ] **Step 1: Tulis tes gagal** untuk Owner melihat `Perlu perhatian`/`Persetujuan`; operator melihat `Alur produksi` dan tidak melihat aksi keuangan; dashboard tidak menampilkan `Status singkat`/paket; settings menampilkan paket aktif; quick action markers lama tetap ada.
- [ ] **Step 2: Jalankan tes** pastikan gagal.
- [ ] **Step 3: Implementasi** helper `_dashboard_role_context`, `_dashboard_signals`, `_dashboard_approvals`, `_dashboard_production_flow`, `_dashboard_quick_actions`; template baru dengan panel SignalStrip/Perlu perhatian/Persetujuan/Alur produksi/Aksi cepat; panel langganan di pengaturan usaha.
- [ ] **Step 4: Verifikasi tes**.

### Task 4: Inventory Workbench Mobile dan Row Actions

**Files:**
- Modify: `inventory/templates/inventory/materials.html`, `inventory/templates/inventory/purchases.html`, `inventory/templates/inventory/purchase_detail.html`, `static/css/input.css`
- Test: `inventory/tests/test_inventory_views.py`

**Interfaces:**
- `filter-form__search` selalu tampil; filter lanjutan di `<details class="filter-details">` tanpa menghapus field.
- Aksi baris material/pembelian memakai `<details class="row-menu">` dengan `summary` aria-label; mobile `.record-table` menjadi kartu.
- `purchase_detail.html` menambah status path (`Draft → Diterima`) dan panel dokumen terkait (jurnal, pembayaran, riwayat).

- [ ] **Step 1: Tulis tes gagal** untuk pencarian selalu tampil, `filter-details`, `row-menu`, `record-table`, status path pembelian, dan mobile CSS.
- [ ] **Step 2: Jalankan tes**.
- [ ] **Step 3: Implementasi** template + CSS.
- [ ] **Step 4: Verifikasi tes**.

### Task 5: Produksi Operator Mode, Blocked Stage, dan Jejak Batch

**Files:**
- Modify: `production/views.py`, `production/templates/production/dashboard.html`, `production/templates/production/partials/operator_toggle.html` (baru), template daftar tahap (`mixing.html`, `logging.html`, `sterilization.html`, `inoculation.html`), `static/css/input.css`
- Test: `production/tests/test_production_views.py`

**Interfaces:**
- `_base_context` menambah `operator_mode` (`request.GET.get("mode") == "operator"`).
- Lane produksi menambah `blocked`, `next_action`, `blocked_reason`; class `pipeline-lane--blocked`, `data-blocked="true"`.
- Trace menambah `reject_total`, `material_consumption`, `audit_href`; operator mode `<div class="operator-mode density-field">` dan toggle `?mode=operator` / `?mode=standard`.

- [ ] **Step 1: Tulis tes gagal** operator mode marker, blocked lane untuk antrean, reject/consumption/audit di trace, toggle mode.
- [ ] **Step 2: Jalankan tes**.
- [ ] **Step 3: Implementasi** view + template + partial toggle + CSS target sentuh 44px/kartu mobile.
- [ ] **Step 4: Verifikasi tes**.

### Task 6: Keuangan — Tab Jurnal, Antrean Posting, Tutup Periode

**Files:**
- Modify: `finance/views.py`, `finance/urls.py`, `finance/templates/finance/journal_list.html`, `finance/templates/finance/dashboard.html`, `tenancy/templates/tenancy/partials/module_tabs.html`, `finance/templates/finance/close_period.html` (baru)
- Test: `finance/tests/test_finance_views.py`

**Interfaces:**
- `journal_list` context menambah `tab_counts`.
- `close_period` view name `finance-close-period` (`/finance/tutup-periode/`), owner-only POST, memanggil `close_period(period, user=request.user)`; wajib `reason` non-kosong; GET menampilkan periode, draft count, status, dampak.
- Dashboard keuangan menampilkan antrean posting draft (owner) dan jalan pintas tutup periode.

- [ ] **Step 1: Tulis tes gagal** tab Draft/Diposting/Dibalik, antrean posting, close period GET/POST validasi alasan/draft blocker/owner vs manager.
- [ ] **Step 2: Jalankan tes**.
- [ ] **Step 3: Implementasi** view, URL, template, tab navigasi, form alasan/impact, `close_period` service import.
- [ ] **Step 4: Verifikasi tes**.

### Task 7: Settings/Platform dan Pembersihan Token

**Files:**
- Modify: `tenancy/templates/tenancy/platform/tenants.html`, `plans.html`, `features.html`, `tenant_features.html`, `_plan_form_fields.html`, `tenancy/templates/tenancy/platform/../..` auth seperlunya, `production/templates/production/*.html` (`text-rose-500` → `text-danger`)
- Test: `tenancy/tests/test_ui_components.py`

**Interfaces:**
- Semua status platform memakai `status_badge.html`; tidak ada token warna hardcoded di template platform/produksi.
- Langganan tampil di Pengaturan Usaha dan Admin Tenant.

- [ ] **Step 1: Tulis/lebarkan tes gagal** pemindaian warna hardcoded platform/produksi dan status badge platform.
- [ ] **Step 2: Implementasi** penggantian token/badge.
- [ ] **Step 3: Verifikasi tes**.

### Task 8: Dokumentasi, Build, dan Verifikasi Penuh

**Files:**
- Modify: `docs/STATUS.md`, `docs/KOMPONEN-UI.md`, `config/settings.py`, `.env`
- Build: `static/css/app.css`

- [ ] **Step 1: Perbarui dokumentasi** status fase dan pola shell/search/operator/close-period.
- [ ] **Step 2: Build CSS dan naikkan `STATIC_VERSION` ke `0.1.23`**.
- [ ] **Step 3: Verifikasi penuh**:
```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
npm run test:theme
npm run test:js
npm run build:css
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
git diff --check
```
Expected: semua lolos.
