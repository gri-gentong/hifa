# Filter Panel Intro Di Luar Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Memindahkan `.filter-panel__intro` ke luar `.filter-panel` di semua halaman yang memakainya, sehingga panel filter hanya berisi `.filter-form` yang rata kiri dan memenuhi lebar panel.

**Architecture:** Setiap template memindahkan blok `<div class="filter-panel__intro">...</div>` tepat sebelum `<section class="filter-panel">`. Pada 16 halaman yang sebelumnya memakai `filter-panel mt-6`, kelas `mt-6` dipindah ke intro. CSS menyederhanakan `.filter-panel` menjadi kontainer blok, memberi jarak bawah pada `.filter-panel__intro`, dan hanya membuat `.filter-panel .filter-form` lebar penuh/rata kiri sehingga `.filter-form` di luar panel tidak berubah.

**Tech Stack:** Django templates, Django test client/pytest, Tailwind CSS v4 CLI.

**Spec:** `docs/superpowers/specs/2026-12-23-filter-panel-intro-design.md`

## Global Constraints

- `.filter-panel__intro` harus berada di luar `<section class="filter-panel">` pada semua 22 template yang memakainya.
- Section panel setelah perubahan selalu `class="filter-panel"`; `mt-6` dipindah ke elemen intro pada halaman yang sebelumnya memakai `filter-panel mt-6`.
- `.filter-panel` tidak lagi memakai layout row/space-between pada `≥1024px`.
- `.filter-panel__intro` memakai `margin-bottom: 0.75rem`.
- Pada `≥640px`, aturan lebar penuh/rata kiri hanya berlaku untuk `.filter-panel .filter-form`; `.filter-form` di luar panel tetap memakai `justify-content: flex-end`.
- Teks, field, tombol Terapkan/Reset, dan perilaku query filter tidak berubah.
- Setelah mengubah CSS/template, jalankan `npm run build:css` dan naikkan `STATIC_VERSION` di `config/settings.py`.
- Jangan pernah men-stage `template-impor-bahan.xlsx`.

## Review Focus

- Filter `.filter-form` di luar `.filter-panel` (riwayat mutasi stok di Persediaan Bahan) tetap rata kanan di desktop dan tidak ikut melebar.
- Semua template yang memakai `.filter-panel__intro` menempatkannya sebelum panel dan tidak ada intro di dalam panel.
- Halaman ber-`mt-6` tetap memiliki jarak atas melalui intro; halaman tanpa `mt-6` tidak mendapat margin atas tambahan.
- Kontrol filter tetap menumpuk penuh di mobile dan wrap aman di desktop tanpa overflow horizontal.
- Teks/field filter dan tombol Terapkan/Reset tetap utuh pada halaman yang diuji.

---

### Task 1: Pindahkan Intro Filter, Sesuaikan CSS, dan Uji Kontrak Markup

**Files:**
- Modify (16 halaman ber-`mt-6`, section menjadi `filter-panel`, intro menjadi `filter-panel__intro mt-6`):
  - `finance/templates/finance/dashboard.html`
  - `inventory/templates/inventory/materials.html`
  - `inventory/templates/inventory/purchases.html`
  - `inventory/templates/inventory/suppliers.html`
  - `pricing/templates/pricing/history.html`
  - `production/templates/production/bibit.html`
  - `production/templates/production/inoculation.html`
  - `production/templates/production/logging.html`
  - `production/templates/production/mixing.html`
  - `production/templates/production/sterilization.html`
  - `tenancy/templates/tenancy/audit/list.html`
  - `tenancy/templates/tenancy/platform/features.html`
  - `tenancy/templates/tenancy/platform/plans.html`
  - `tenancy/templates/tenancy/platform/tenant_features.html`
  - `tenancy/templates/tenancy/platform/tenants.html`
  - `tenancy/templates/tenancy/settings/business.html`
- Modify (6 halaman tanpa `mt-6`, section menjadi `filter-panel`, intro tetap `filter-panel__intro`):
  - `finance/templates/finance/accounts.html`
  - `finance/templates/finance/journal_list.html`
  - `finance/templates/finance/reports/balance_sheet.html`
  - `finance/templates/finance/reports/income_statement.html`
  - `finance/templates/finance/reports/ledger.html`
  - `finance/templates/finance/reports/trial_balance.html`
- Modify: `static/css/input.css`
- Test: `tenancy/tests/test_ui_components.py`
- Test: `finance/tests/test_finance_views.py`
- Modify: `config/settings.py` (`STATIC_VERSION`)
- Build: `static/css/app.css`

**Interfaces:**
- Consumes: 22 template yang ada dan class `.filter-panel`, `.filter-panel__intro`, `.filter-form`.
- Produces: markup kontrak `<div class="filter-panel__intro[ mt-6]">...</div>` diikuti `<section class="filter-panel"><form class="filter-form">...</form></section>`.

- [ ] **Step 1: Perbarui tes halaman dan tambahkan tes kontrak template/CSS**

Di `tenancy/tests/test_ui_components.py`, tambahkan impor:
```python
from pathlib import Path
from django.conf import settings
```
(gabungkan dengan impor yang ada).

Tambahkan dua tes berikut:
```python
def test_filter_panel_intro_berada_di_luar_panel_di_semua_template():
    template_root = Path(settings.BASE_DIR)
    checked = 0
    for path in sorted(template_root.glob("*/templates/**/*.html")):
        content = path.read_text(encoding="utf-8")
        if "filter-panel__intro" not in content:
            continue
        checked += 1
        panels = re.findall(
            r'<section class="filter-panel[^"]*">(.*?)</section>', content, re.S
        )
        assert panels, f"panel filter tidak ditemukan di {path}"
        assert all("filter-panel__intro" not in panel for panel in panels), path
        assert '<section class="filter-panel mt-6">' not in content, path
        assert '<section class="filter-panel">' in content, path
        assert content.index("filter-panel__intro") < content.index(
            '<section class="filter-panel">'
        ), path
        intro_classes = re.findall(
            r'<div class="(filter-panel__intro(?: mt-6)?)">', content
        )
        assert intro_classes, path
    assert checked >= 22


def test_css_filter_panel_memisahkan_intro_dan_form():
    css = (Path(settings.BASE_DIR) / "static/css/input.css").read_text(
        encoding="utf-8"
    )
    assert ".filter-panel__intro {\n  min-width: 0;\n  margin-bottom: 0.75rem;\n}" in css
    assert (
        "  .filter-panel .filter-form {\n"
        "    width: 100%;\n"
        "    justify-content: flex-start;\n"
        "  }"
    ) in css
    assert (
        "  .filter-form {\n"
        "    width: auto;\n"
        "    flex-wrap: wrap;\n"
        "    justify-content: flex-end;\n"
        "  }"
    ) in css
    assert "@media (min-width: 1024px) {\n  .filter-panel {" not in css
```

Di `tenancy/tests/test_ui_components.py`, ganti assertion lama:
- `assert 'class="filter-panel mt-6"' in html` → tambahkan dua assertion:
  `assert 'class="filter-panel__intro mt-6"' in html` dan `assert 'class="filter-panel"' in html`
- Lakukan hal yang sama pada `purchase_html`, `audit_html`, dan `html` platform.

Di `finance/tests/test_finance_views.py`:
- ganti `assert 'class="filter-panel mt-6"' in dashboard_html` menjadi
  `assert 'class="filter-panel__intro mt-6"' in dashboard_html` dan
  `assert 'class="filter-panel"' in dashboard_html`.
- pertahankan `assert 'class="filter-panel"' in accounts_html` dan di loop laporan; tambahkan
  `assert 'class="filter-panel__intro"' in accounts_html` untuk accounts dan
  `assert 'class="filter-panel__intro"' in html` di loop laporan.

- [ ] **Step 2: Jalankan tes untuk memastikan gagal**

Run:
```bash
.venv/bin/pytest -q tenancy/tests/test_ui_components.py::test_filter_panel_intro_berada_di_luar_panel_di_semua_template tenancy/tests/test_ui_components.py::test_css_filter_panel_memisahkan_intro_dan_form tenancy/tests/test_ui_components.py::test_header_aksi_tab_dan_filter_pada_inventori finance/tests/test_finance_views.py::test_konvensi_tab_aksi_filter_dan_danger_zone_keuangan
```
Expected: FAIL karena intro masih di dalam panel, section masih `filter-panel mt-6`, dan CSS belum memiliki aturan baru.

- [ ] **Step 3: Pindahkan `.filter-panel__intro` ke luar panel di 22 template**

Untuk setiap file: pindahkan seluruh blok `<div class="filter-panel__intro">...</div>` ke tepat sebelum `<section class="filter-panel...">` (tanpa membungkus section baru). Pada 16 file ber-`mt-6`, ubah section menjadi `<section class="filter-panel">` dan div intro menjadi `<div class="filter-panel__intro mt-6">`. Pada 6 file finance tanpa `mt-6`, section menjadi `<section class="filter-panel">` dan div intro tetap `<div class="filter-panel__intro">`. Isi judul, deskripsi, dan form tidak boleh berubah.

- [ ] **Step 4: Sesuaikan CSS**

Di `static/css/input.css`:
1. Pada blok `@media (min-width: 640px) { .filter-form { ... } }`, tambahkan aturan setelah `.filter-form { ... }`:
```css
  .filter-panel .filter-form {
    width: 100%;
    justify-content: flex-start;
  }
```
2. Ubah `.filter-panel` menjadi kontainer blok:
```css
.filter-panel {
  border: var(--hifa-border-width) solid var(--primary-line);
  border-radius: calc(1rem * var(--hifa-radius-scale));
  background-color: color-mix(in oklab, var(--primary-soft) 70%, transparent);
  padding: 1rem;
}
```
3. Ubah `.filter-panel__intro` menjadi:
```css
.filter-panel__intro {
  min-width: 0;
  margin-bottom: 0.75rem;
}
```
4. Hapus blok `@media (min-width: 1024px) { .filter-panel { ... } }`.
5. Perbarui komentar di atas `.page-header` agar menyebut `.filter-panel` membungkus form filter dan intro berada di luar panel.

- [ ] **Step 5: Jalankan tes task, naikkan versi, dan build CSS**

Run:
```bash
.venv/bin/pytest -q tenancy/tests/test_ui_components.py finance/tests/test_finance_views.py
```
Expected: PASS.

Ubah `STATIC_VERSION` di `config/settings.py` dari `0.1.19` menjadi `0.1.20`, lalu:
```bash
npm run build:css
```
Pastikan `static/css/app.css` memuat `.filter-panel .filter-form` dan tidak lagi memuat aturan 1024px lama untuk `.filter-panel`.

- [ ] **Step 6: Commit**

```bash
git add static/css/input.css static/css/app.css config/settings.py tenancy/tests/test_ui_components.py finance/tests/test_finance_views.py finance/templates/finance/dashboard.html finance/templates/finance/accounts.html finance/templates/finance/journal_list.html finance/templates/finance/reports/balance_sheet.html finance/templates/finance/reports/income_statement.html finance/templates/finance/reports/ledger.html finance/templates/finance/reports/trial_balance.html inventory/templates/inventory/materials.html inventory/templates/inventory/purchases.html inventory/templates/inventory/suppliers.html pricing/templates/pricing/history.html production/templates/production/bibit.html production/templates/production/inoculation.html production/templates/production/logging.html production/templates/production/mixing.html production/templates/production/sterilization.html tenancy/templates/tenancy/audit/list.html tenancy/templates/tenancy/platform/features.html tenancy/templates/tenancy/platform/plans.html tenancy/templates/tenancy/platform/tenant_features.html tenancy/templates/tenancy/platform/tenants.html tenancy/templates/tenancy/settings/business.html
git commit -m "fix: pindahkan intro filter ke luar panel filter"
```

---

### Task 2: Dokumentasi dan Verifikasi Akhir

**Files:**
- Modify: `docs/KOMPONEN-UI.md`
- Modify: `docs/STATUS.md`

**Interfaces:**
- Consumes: hasil Task 1.
- Produces: dokumentasi kontrak filter panel terbaru dan catatan status.

- [ ] **Step 1: Perbarui `docs/KOMPONEN-UI.md`**

Pada bagian **Filter panel**, ganti poin pertama menjadi:
```markdown
- Tempatkan judul/deskripsi (`.filter-panel__intro`) di luar dan tepat di atas
  `.filter-panel`; pindahkan `mt-6` ke intro bila panel sebelumnya memakai
  `mt-6`. Panel hanya membungkus form `.filter-form`, dengan kontrol rata kiri
  dan lebar penuh panel agar dapat sejajar; form tetap wrap di layar sempit.
- `.filter-form` di luar `.filter-panel` (mis. filter riwayat mutasi) tetap
  rata kanan pada desktop.
```

- [ ] **Step 2: Perbarui `docs/STATUS.md`**

Tambahkan paragraf ringkas sebelum `## Tahap berikutnya` yang menjelaskan:
- Semua halaman (termasuk Bagan Akun/COA) menempatkan `.filter-panel__intro`
  di luar `.filter-panel`; panel hanya berisi `.filter-form` yang rata kiri dan
  lebar penuh; filter di luar panel tetap rata kanan.
- `STATIC_VERSION` dinaikkan ke `0.1.20`.

- [ ] **Step 3: Jalankan verifikasi lengkap**

Jalankan masing-masing perintah dari root repo:
```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
npm run test:theme
npm run test:js
npm run build:css
git diff --check
```
Expected: seluruh tes Python/JS lulus, ruff bersih, Django check tanpa isu, tidak ada migrasi baru, build CSS selesai tanpa error, dan `git diff --check` bersih.

- [ ] **Step 4: Commit**

```bash
git add docs/KOMPONEN-UI.md docs/STATUS.md
git commit -m "docs: perbarui kontrak filter panel"
```

Pastikan `git status --short` hanya menyisakan file untracked `template-impor-bahan.xlsx`.
