# Resep Bahan per Tahapan (Logging & Inokulasi) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** User mencatat Logging/Inokulasi cukup dengan jumlah baglog — konsumsi bahan terisi otomatis dari resep tahapan yang terskala proporsional — dan semua resep tahapan (termasuk Mixing) dikelola di submenu Pengaturan → Resep Bahan.

**Architecture:** Model resep baru ber-discriminator `stage` (LOGGING/INOCULATION) mengikuti pola `MixingRecipe` (Resep → Versi → Baris + `standard_baglog_count`), tanpa menyentuh model Mixing. Service menghitung skala di fungsi murni lalu masuk jalur konsumsi existing; baris prefill JS tetap editable; referensi resep/versi disimpan nullable di catatan. Halaman pengaturan baru di app `production` + item nav grup `pengaturan`.

**Tech Stack:** Django 6, pytest-django, Tailwind v4, vanilla JS (`static/js/app.js`, pola BigInt `initializeMixingRecipePickers`).

**Spec:** `docs/superpowers/specs/2027-01-01-resep-bahan-tahapan-design.md`

## Global Constraints

- Tanpa resep, perilaku Logging/Inokulasi identik dengan sekarang; record lama tidak wajib punya referensi resep (FK nullable + `SET_NULL`).
- Model baru mengikuti konvensi `production`: verbose_name Indonesia, constraint unik per tenant, validasi bahan same-tenant + aktif di `save()`.
- Kuantitas `Decimal(15,4)`; skala = `takaran × baglog / standard_baglog_count` (rasio Decimal bilangan bulat, bukan float), hasil dikuantisasi 4 desimal `ROUND_HALF_UP`.
- Baris hasil skala yang membulat ke `0.0000` → `ValueError` pesan jelas (bukan dibuang diam-diam).
- URL existing tidak berubah; `MixingRecipe*` tidak disentuh; bibit induk Inokulasi tetap manual per alokasi.
- Guard: halaman pengaturan = `@production_manager_required`; tulis per stage = `@production_stage_manager_required(stage)`; tab hanya tampil bila sub-feature tahapannya aktif.
- Baris kalkulasi wajib masuk `_prepare_material_lines` yang sama (tidak ada jalur samping validasi/lock/jurnal).
- TDD; commit per task; verifikasi akhir: pytest penuh, `npm run build:css` bila kelas utility baru, `node --check static/js/app.js`, ruff.

## Review Focus

1. **Skala pecahan salah** (150/100 → 1.5×; kuantisasi 4 desimal) — dipatok Task 2 tes fungsi murni `compute_stage_material_lines`.
2. **Baris skala-nol lolos tanpa sinyal** — dipatok Task 2 (ValueError pesan jelas) + Task 3 (rekaman gagal, stok tidak berkurang).
3. **Baris manual mendahului resep saat user menyunting prefill** — dipatok Task 3 (resep + baris → baris dipakai, referensi tetap tersimpan).
4. **Resep stage salah disontek** (form Logging menerima id versi resep Inokulasi) — dipatok Task 3 (ValueError, bukan terpakai diam-diam).
5. **Tenant/record lama tanpa resep berubah perilaku** — dipatok Task 3 (tanpa resep → jalur lama identik) + suite existing hijau di Task 6.
6. **Gating bocor** (non-manager CRUD; stage feature nonaktif masih bisa ditulis) — dipatok Task 5 (403 + tab tersembunyi).

---

### Task 1: Model resep tahapan + migrasi

**Files:**
- Modify: `production/models.py`
- Create: `production/migrations/0009_*.py` (via `makemigrations`)
- Test: `production/tests/test_stage_recipes.py`

**Interfaces:**
- Consumes: tidak ada.
- Produces: `StageMaterialRecipe` (tenant, stage[LOGGING|INOCULATION], name, is_active, created_by, created_at; `UniqueConstraint(tenant, stage, name)`; **`CheckConstraint` stage hanya LOGGING/INOCULATION** — choices Django tidak ditegakkan di DB, dan tes invalid-stage mengandalkannya), `StageMaterialRecipeVersion` (recipe, version, `standard_baglog_count>0`, created_by, created_at; `UniqueConstraint(recipe, version)`; ordering `["-version","-id"]`), `StageMaterialRecipeLine` (version, material PROTECT, quantity>0; `UniqueConstraint(version, material)`); FK nullable `BaglogLogging.recipe_version` + `InoculationRun.recipe_version` (`SET_NULL`, related_name `stage_loggings` / `stage_runs`).

- [ ] **Step 1: Tulis tes model yang gagal**

`production/tests/test_stage_recipes.py` (fixture `tenant`, `owner` mengikuti conftest production; bahan via helper `_material` yang sudah ada di `test_production_services.py` — impor dari sana atau buat lokal):

```python
def test_resep_hanya_bisa_dua_stage(tenant, owner):
    with pytest.raises(Exception):
        StageMaterialRecipe.objects.create(tenant=tenant, stage="sterilization", name="Salah")

def test_nama_unik_per_stage_per_tenant(tenant, owner):
    StageMaterialRecipe.objects.create(tenant=tenant, stage="logging", name="Resep A")
    StageMaterialRecipe.objects.create(tenant=tenant, stage="inoculation", name="Resep A")  # sah: stage beda
    with pytest.raises(IntegrityError):
        StageMaterialRecipe.objects.create(tenant=tenant, stage="logging", name="Resep A")

def test_baris_wajib_same_tenant_dan_aktif(tenant, owner):
    recipe = StageMaterialRecipe.objects.create(tenant=tenant, stage="logging", name="R")
    version = StageMaterialRecipeVersion.objects.create(recipe=recipe, version=1, standard_baglog_count=100)
    lain = Material.objects.create(tenant=<tenant lain>, name="X", unit=...)
    with pytest.raises(ValueError):
        StageMaterialRecipeLine.objects.create(version=version, material=lain, quantity=Decimal("1"))

def test_standard_baglog_wajib_positif(tenant, owner):
    ...  # standard_baglog_count=0 → ValidationError/ValueError via full_clean atau constraint
```

(Pakai `full_clean()`/`pytest.raises` sesuai pola validasi `MixingRecipe*` yang ada; `IntegrityError` butuh `transaction.atomic` untuk save kedua yang duplikat — ikuti pola tes existing.)

- [ ] **Step 2: Jalankan, pastikan gagal** (`ModuleNotFoundError`/`ImportError`).
- [ ] **Step 3: Implementasi model** di `production/models.py` (taruh setelah `MixingRecipeLine`, sebelum `MixingBatch`), lalu:

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python manage.py makemigrations production
```

- [ ] **Step 4: Jalankan tes sampai lulus** + `ruff check production/models.py production/tests/test_stage_recipes.py`.
- [ ] **Step 5: Commit** `feat(production): model resep bahan per tahapan Logging/Inokulasi`.

---

### Task 2: Kalkulasi skala + helper query (fungsi murni teruji)

**Files:**
- Modify: `production/services.py`
- Test: `production/tests/test_stage_recipes.py`

**Interfaces:**
- Consumes: Task 1 models.
- Produces:
  - `compute_stage_material_lines(version, baglog_count) -> list[tuple[Material, Decimal]]` — murni atas `version.lines` + atribut; rasio `Decimal(baglog_count) / Decimal(version.standard_baglog_count)`; hasil `quantize(Decimal("0.0001"), ROUND_HALF_UP)`; baris yang hasilku membulat ke 0 → `ValueError(f"Takaran {material.name} membulat ke 0 untuk {baglog_count} baglog dengan resep standar {version.standard_baglog_count}; sesuaikan resep atau catat manual.")`; `baglog_count <= 0` → `ValueError("Jumlah baglog harus lebih besar dari nol.")`; `version` bukan `StageMaterialRecipeVersion` → `TypeError`.
  - `latest_stage_recipe_versions(tenant, stage) -> list[StageMaterialRecipeVersion]` — versi terbaru per resep aktif (pola `latest_mixing_recipe_versions`), select_related recipe, prefetch lines.
  - `stage_material_candidates(tenant, stage) -> queryset` — `logging_materials(tenant)` untuk LOGGING, `inoculation_support_materials(tenant)` untuk INOCULATION; stage lain → `ValueError`.

- [ ] **Step 1: Tulis tes yang gagal**

```python
def _resep(tenant, stage="logging", standard=100, takaran=("Bahan A", "2")):
    # buat recipe+version+lines dengan bahan tenant (aktif, phase stage terkait)
    ...

def test_skala_dua_kali_lipat(tenant):
    version = _resep(tenant, standard=100)[0]  # takaran 2
    lines = compute_stage_material_lines(version, 200)
    assert lines == [(material_a, Decimal("4.0000"))]  # kuantisasi 4 desimal

def test_skala_pecahan(tenant):
    version = _resep(tenant, standard=100)[0]  # takaran 2
    lines = compute_stage_material_lines(version, 150)
    assert lines[0][1] == Decimal("3.0000")

def test_baris_membulat_ke_nol_ditolak(tenant):
    version = _resep(tenant, standard=1000, takaran=("Bahan A", "0.001"))[0]
    with pytest.raises(ValueError, match="membulat ke 0"):
        compute_stage_material_lines(version, 1)

def test_baglog_nonpositif_ditolak(tenant):
    version = _resep(tenant)[0]
    with pytest.raises(ValueError):
        compute_stage_material_lines(version, 0)

def test_latest_hanya_aktif_dan_terbaru(tenant):
    # resep nonaktif & versi lama tidak muncul; versi terbaru per resep muncul
    ...
```

- [ ] **Step 2: Jalankan, pastikan gagal.**
- [ ] **Step 3: Implementasi** tiga fungsi di `production/services.py` (dekat `latest_mixing_recipe_versions`).
- [ ] **Step 4: Jalankan sampai lulus** + ruff.
- [ ] **Step 5: Commit** `feat(production): kalkulasi skala resep tahapan + helper query`.

---

### Task 3: `create_baglog_logging` & `create_inoculation_run` menerima resep

**Files:**
- Modify: `production/services.py`
- Test: `production/tests/test_stage_recipes.py`

**Interfaces:**
- Consumes: `compute_stage_material_lines`, `latest_stage_recipe_versions` (Task 2); FK `recipe_version` (Task 1).
- Produces: `create_baglog_logging(*, tenant, user, process_date, mixing_batch_id, baglog_count, material_lines, note="", recipe_version=None)` dan `create_inoculation_run(*, tenant, user, process_date, source_lines, allocations, material_lines=(), note="", recipe_version=None)` —签名 lama backward-compatible (param baru default None).

Validasi resep (kedua service): `recipe_version` harus instance `StageMaterialRecipeVersion`, `recipe.tenant == tenant`, `recipe.stage == stage service`, `recipe.is_active` → jika tidak, `ValueError` ("Resep ... bukan resep {stage} tenant ini." / "... tidak aktif."). Bila `material_lines` kosong DAN `recipe_version` ada → `material_lines = compute_stage_material_lines(recipe_version, basis)` (Logging: `count`; Inokulasi: `total_allocated` setelah normalisasi alokasi) SEBELUM `_prepare_material_lines` yang ada. Referensi disimpan ke record (`BaglogLogging.recipe_version` / `InoculationRun.recipe_version`).

- [ ] **Step 1: Tulis tes yang gagal**

```python
def test_logging_dengan_resep_tanpa_baris_mengonsumsi_terkala(tenant, owner, ...):
    # batch mixing + stok bahan + resep stage LOGGING takaran n standar 100
    record = create_baglog_logging(..., baglog_count=200, material_lines=[], recipe_version=version)
    line = BaglogLoggingMaterial.objects.get(logging=record)
    assert line.quantity == Decimal(n * 2)
    assert record.recipe_version_id == version.pk
    # stok berkurang 2n

def test_logging_resep_dengan_baris_manual_baris_dipakai(tenant, owner, ...):
    record = create_baglog_logging(..., baglog_count=200, material_lines=[(bahan, Decimal("1"))], recipe_version=version)
    assert BaglogLoggingMaterial.objects.get(logging=record).quantity == Decimal("1")
    assert record.recipe_version_id == version.pk

def test_logging_tanpa_resep_perilaku_lama(tenant, owner, ...):
    record = create_baglog_logging(..., material_lines=[(bahan, Decimal("1"))])
    assert record.recipe_version_id is None  # + jalur lama tetap benar

def test_resep_stage_salah_ditolak(tenant, owner, ...):
    version_inoc = _resep(tenant, stage="inoculation")[0]
    with pytest.raises(ValueError, match="Inokulasi"):
        create_baglog_logging(..., recipe_version=version_inoc)

def test_inokulasi_basis_total_alokasi(tenant, owner, ...):
    # dua alokasi 100+150 baglog → basis 250; konsumsi = takaran × 250/standard
    run = create_inoculation_run(..., recipe_version=version)
    assert run.recipe_version_id == version.pk  # + baris terkalkulasi

def test_baris_skala_nol_membuat_rekaman_gagal(tenant, owner, ...):
    with pytest.raises(ValueError, match="membulat ke 0"):
        create_baglog_logging(..., baglog_count=1, material_lines=[], recipe_version=versi_kecil)
    assert not BaglogLogging.objects.filter(tenant=tenant).exists()  # tidak ada rekaman setengah jadi
```

(Fixture batch mixing/lot sterilisasi mengikuti helper yang ada di `test_production_services.py`.)

- [ ] **Step 2: Jalankan, pastikan gagal.**
- [ ] **Step 3: Implementasi** di kedua service (validasi resep → fallback kalkulasi → `objects.create(..., recipe_version=...)`).
- [ ] **Step 4: Suite app lulus** (`pytest production/tests inventory/tests -q`) + ruff.
- [ ] **Step 5: Commit** `feat(production): konsumsi bahan otomatis dari resep pada Logging/Inokulasi`.

---

### Task 4: Form + view + template + JS prefill Logging & Inokulasi

**Files:**
- Modify: `production/forms.py` (`LoggingForm`, `InoculationForm`), `production/views.py` (`_logging_context`, `logging_create`, `_inoculation_context`, `inoculation_create`), `production/templates/production/logging_form.html`, `production/templates/production/inoculation_form.html`, `static/js/app.js`
- Test: `production/tests/test_stage_recipes.py`

**Interfaces:**
- Consumes: Task 2/3 service + helper.
- Produces: field form opsional `recipe_version` (ModelChoiceField, queryset diisi view: versi terbaru aktif stage terkait; label `f"{recipe.name} v{version} · standar {standard} baglog"`); context `stage_recipes_data` (JSON via `json_script`: `[{id, name, version, standard_baglog_count, lines: [{material_id, quantity}]}]`); atribut form `data-stage-recipe-form` + `data-stage-recipe-data-id`; JS `initializeStageRecipePickers(root)` (dipanggil di titik yang sama dengan `initializeMixingRecipePickers`).

Kontrak JS (meniru helper BigInt `toScaled`/`scaledToDisplay` mixing):
- **Logging**: basis = input `name="baglog_count"`; saat resep dipilih atau baglog berubah → isi kuantitas baris repeater (`kuota = takaran × baglog/standard`, kuantisasi 4); baris tetap editable; tambah/hapus baris tetap.
- **Inokulasi**: basis = jumlah input baglog seluruh baris alokasi (hidup saat alokasi berubah).
- Baris yang harusnya `<= 0` setelah skala: TANDAI (kelas/`aria-invalid` + teks petunjuk "takaran membulat ke 0 — sesuaikan resep atau catat manual"), JANGAN dikosongkan diam-diam.
- Tanpa JS / baris kosong saat submit dengan resep terpilih → service menghitung (Task 3).

- [ ] **Step 1: Tulis tes view yang gagal**

```python
def test_form_logging_menawarkan_resep_stage_logging(client, tenant, owner):
    # resep logging aktif + resep inoculation aktif
    html = client.get(reverse("production-logging-create")).content.decode()
    assert 'id="stage-recipe-data"' in html  # json_script data (pola mixing-recipe-data)
    assert "data-stage-recipe-form" in html
    assert nama_resep_inoculation not in html  # stage lain tidak ditawarkan

def test_post_logging_dengan_resep_tanpa_baris(client, tenant, owner, ...):
    response = client.post(reverse("production-logging-create"), {..header.., "recipe_version": version.pk}, follow=True)
    record = BaglogLogging.objects.get(tenant=tenant)
    assert record.recipe_version_id == version.pk
    assert BaglogLoggingMaterial.objects.get(logging=record).quantity == Decimal(...)

def test_post_inokulasi_dengan_resep(client, tenant, owner, ...):
    # POST inoculation_create dengan recipe_version + alokasi valid tanpa baris bahan
    run = InoculationRun.objects.get(tenant=tenant)
    assert run.recipe_version_id == ...
```

- [ ] **Step 2: Jalankan, pastikan gagal.**
- [ ] **Step 3: Implementasi** forms → views → templates → JS (urutan itu; JS blok baru `initializeStageRecipePickers` + panggil di `DOMContentLoaded`/delegasi yang sama dengan mixing picker).
- [ ] **Step 4: `node --check static/js/app.js` + suite production lulus + ruff.**
- [ ] **Step 5: Commit** `feat(production): prefill resep bahan pada form Logging/Inokulasi`.

---

### Task 5: Halaman Pengaturan "Resep Bahan" + nav + tautan Mixing

**Files:**
- Modify: `production/views.py`, `production/urls.py`, `production/forms.py` (form resep stage meniru `MixingRecipeForm`), `production/services.py` (`create_stage_recipe`, `add_stage_recipe_version`, `toggle_stage_recipe`), `production/templates/production/stage_recipes.html` (baru), `production/templates/production/stage_recipe_form.html` (baru), `production/templates/production/mixing.html`, `tenancy/context_processors.py`
- Test: `production/tests/test_stage_recipes.py`

**Interfaces:**
- Produces: URL name `production-stage-recipes` (`/produksi/resep-bahan/`), `production-stage-recipe-create` (+ `?stage=logging|inoculation`), `production-stage-recipe-version` (+ `?stage=&recipe=`), `production-stage-recipe-toggle` (POST). Services: `create_stage_recipe(*, tenant, user, stage, name, standard_baglog_count, material_lines)` (pola `create_mixing_recipe`: nama unik per stage iexact, versi pertama v1), `add_stage_recipe_version(*, recipe, user, standard_baglog_count, material_lines)` (versi = max+1), `toggle_stage_recipe(*, recipe, user)`.

- [ ] **Step 1: Tulis tes yang gagal**

```python
def test_halaman_resep_bahan_manager_200_viewer_403(client, tenant, owner, make_member): ...
def test_tab_hanya_tampil_saat_fitur_stage_aktif(client, tenant, owner, make_member):
    # tenant tanpa fitur mixing → tab Mixing tidak ada di HTML; tanpa logging → tab Logging tidak ada
def test_crud_resep_stage_lulus(client, tenant, owner):
    # POST create (nama+standard+baris) → recipe+version v1+lines; toggle aktif/nonaktif;
    # tambah versi baru → v2; nama duplikat stage sama ditolak
def test_tulis_stage_salah_ditolak(client, tenant, owner):
    # POST create stage=logging memakai halaman/param inoculation → 403/ValueError sesuai guard
def test_nav_resep_bahan_di_grup_pengaturan(client, tenant, owner):
    html = client.get(reverse("dashboard")).content.decode()
    assert "Resep Bahan" in html and reverse("production-stage-recipes").strip("/") in html
def test_halaman_mixing_menaut_ke_pengaturan_baru(client, tenant, owner):
    html = client.get(reverse("production-mixing")).content.decode()
    assert reverse("production-stage-recipes").strip("/") in html
```

- [ ] **Step 2: Jalankan, pastikan gagal.**
- [ ] **Step 3: Implementasi** services → URLs/views → template halaman (3 tab; tab stage nonaktif disembunyikan; tab Mixing = daftar resep Mixing existing + toggle URL existing + tautan `production-mixing-recipe-create`; tab Logging/Inokulasi tanpa resep = empty state dengan CTA "Buat resep") → template form stage (nama + standard_baglog_count + repeater bahan kandidat `stage_material_candidates`) → nav item (`settings_children`: gate `feature_by_code.get("production-baglog")`, `_nav_item("Resep Bahan", "production-stage-recipes", <ikon sprite yang sudah ada — verifikasi id-nya>, active=_route_active(...))`) → update `mixing.html` (tombol → `production-stage-recipes?tab=mixing`; teks empty-state disesuaikan).
- [ ] **Step 4: Suite production + tenancy lulus + ruff.**
- [ ] **Step 5: Commit** `feat(production): halaman Pengaturan Resep Bahan tiga tahapan + nav`.

---

### Task 6: Verifikasi akhir + dokumentasi

**Files:**
- Modify: `config/settings.py` (`STATIC_VERSION` default `0.1.31` → `0.1.32` — app.js berubah), `docs/STATUS.md`

- [ ] **Step 1: Verifikasi penuh**

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest -q
npm run build:css && npm run test:js && npm run test:theme
node --check static/js/app.js
.venv/bin/ruff check production/ tenancy/context_processors.py config/settings.py
```

- [ ] **Step 2: Perbarui `docs/STATUS.md`** (entri fitur resep bahan per tahapan) + ledger rencana ini (checkbox task).
- [ ] **Step 3: Commit** `docs: verifikasi + status fitur resep bahan tahapan`.

---

## Status Ledger

- [x] Task 1 — model + migrasi
- [x] Task 2 — kalkulasi skala + helper
- [x] Task 3 — service create_* resep
- [x] Task 4 — form/view/template/JS prefill
- [x] Task 5 — halaman Pengaturan + nav
- [x] Task 6 — verifikasi + dokumentasi

## Catatan Verifikasi (2027-01-01)

- `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest -q` — seluruh suite lulus.
- `npm run build:css` — `static/css/app.css` sinkron (tidak ada kelas utility baru).
- `npm run test:js` — 10 lulus; `npm run test:theme` — 17 lulus.
- `node --check static/js/app.js` — valid.
- `ruff check` seluruh file Python berubah (migrasi di-exclude oleh pyproject) — bersih.
- `manage.py check` — tanpa isu.
- `STATIC_VERSION` default dinaikkan `0.1.31` → `0.1.32` (app.js berubah).

## Rulings Eksekusi

- Task 4: JS prefill TIDAK menerapkan resep pada load awal (hanya saat user
  mengubah resep/jumlah baglog) — baris yang sudah disubmit (kasus re-render
  setelah error validasi) tidak tertimpa. Baris skala-nol ditandai
  `field-invalid` + title; server menolak dengan pesan jelas.
  Biaya jika salah: user re-render setelah error harus menekan ulang recipe
  select untuk melihat prefill ulang.
- Task 5: nama URL turunan final `production-stage-recipes`,
  `production-stage-recipe-create`, `production-stage-recipe-version`,
  `production-stage-recipe-toggle` (spec menyerahkan penamaan konvensial).
  Flow versi baru mengabaikan nama resep (`validate_name=False`, field nama
  disembunyikan) — nama resep hanya divalidasi saat membuat resep.
- Task 5: `recipe_lines.html` diparameterisasi (`lines_phase`, `lines_hint`);
  default Mixing tidak berubah.
- Task 5: assertion tes existing `test_resep_mixing_lewat_view...` diperbarui
  (tombol "Pengaturan Resep Mixing" → tautan halaman baru) — perubahan
  disengaja sesuai rencana Task 5.
- Task 5: guard halaman `@production_manager_required` + cek feature stage di
  view (decorator stage bersifat statik per-import, stage dinamis dari URL).