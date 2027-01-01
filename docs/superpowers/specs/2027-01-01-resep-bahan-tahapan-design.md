# Resep Bahan per Tahapan Produksi Baglog — Logging & Inokulasi (Desain)

Tanggal: 2027-01-01
Modul: `production` (model/service/view) + `tenancy` (nav pengaturan)
Fitur terkait yang sudah ada: Resep Mixing (`MixingRecipe`/`MixingRecipeVersion`/`MixingRecipeLine`).

## Intent dan mengapa

Tujuan utama: **kecepatan pencatatan**. Saat ini Logging dan Inokulasi mencatat
bahan pendukung secara ad-hoc per catatan (`BaglogLoggingMaterial`,
`InoculationRunMaterial`) — petugas memilih dan menakar bahan berulang kali.
Fitur ini menambahkan **resep bahan per tahapan** (Logging, Inokulasi) bergaya
resep Mixing: user cukup menginput jumlah baglog; konsumsi bahan terhitung
otomatis dari resep dan **terskala proporsional** terhadap takaran standar
resep (resep standar 100 baglog → Plastik Baglog n; input 200 baglog → 2n).
Pengaturan semua resep tahapan (termasuk resep Mixing) dikumpulkan di submenu
**Pengaturan → Resep Bahan**.

## Keputusan yang disepakati di percakapan

1. **Opsi A (dipilih pengguna):** Logging dan Inokulasi berbagi satu set model
   resep ber-discriminator `stage`; model resep Mixing **tidak disentuh**.
2. **Baris hasil auto tetap bisa disunting per catatan.** Baris catatan
   (`BaglogLoggingMaterial`/`InoculationRunMaterial`) tetap sumber kebenaran
   biaya; resep hanya mengisi otomatis. Penyimpangan sesekali tidak memaksa
   edit resep.
3. **Versi mengikuti pola Mixing**: Resep → Versi (`standard_baglog_count`) →
   Baris. Catatan Logging/Inokulasi menyimpan referensi resep/versi (nullable)
   untuk jejakHistory.
4. **Resep tidak wajib.** Tanpa resep aktif, form tetap bisa input manual
   seperti sekarang (progresif; tenant yang belum menata tidak terblokir).
5. **Inokulasi: resep hanya bahan pendukung** (fase INOCULATION). Bibit induk
   (`seed_material` per alokasi varietas) tetap dipilih/diinput manual seperti
   sekarang.
6. **Menu di Pengaturan:** submenu baru "Resep Bahan" mengelola tiga tahapan;
   tab Mixing memakai model/URL existing. Tombol "Pengaturan Resep Mixing" di
   halaman Mixing diganti tautan ke halaman pengaturan baru.

## Goals

1. CRUD resep + versi untuk tahap LOGGING dan INOCULATION (model baru, migrasi).
2. Form Logging & Inokulasi: pilihan resep (opsional) + prefill baris bahan
   otomatis terskala jumlah baglog (JS meniru pola prefill resep Mixing), tetap
   bisa disunting; tanpa resep → form manual seperti sekarang.
3. Service menghitung konsumsi dari resep bila baris tidak dikirim dan resep
   dipilih (fallback tanpa JS): `kuota = takaran × (baglog / standard_baglog_count)`.
4. Halaman Pengaturan "Resep Bahan" (tab Mixing/Logging/Inokulasi) + item nav
   di grup "pengaturan".
5. Tes regresi: kalkulasi skala (fungsi murni), service (resep/baris/referensi),
   validasi model, akses halaman.

## Non-goals

- Migrasi resep Mixing ke model generik (Opsi C ditolak).
- Otomatisasi bibit induk Inokulasi per varietas.
- Penegakan ketat: resep tidak memblokir penyimpangan pencatatan.
- Perubahan kalkulasi biaya (rata-rata tertimbang tetap) dan jalur jurnal.
- Resep tahap Sterilisasi (di luar cakupan permintaan; model baru tetap bisa
  diperluas nanti lewat nilai `stage` baru tanpa perubahan skema).
- Perubahan aturan bisnis, URL existing, CSRF, validasi server yang ada, atau
  makna data transaksi.

## Constraints

- Perilaku existing tidak boleh berubah: tanpa resep, alur Logging/Inokulasi
  identik dengan sekarang; batch/referensi lama tidak wajib punya resep.
- Model baru mengikuti konvensi app `production` (verbose_name Indonesia,
  constraint unik per tenant, validasi bahan same-tenant + aktif di `save()`).
- Kuantitas Decimal(15,4); skala proporsional dikuantisasi 4 desimal
  ROUND_HALF_UP (stok mendukung 4 desimal).
- Kandidat bahan resep: `logging_materials(tenant)` untuk LOGGING dan
  `inoculation_support_materials(tenant)` untuk INOCULATION (sudah ada di
  `production/services.py`; filter fase + kind).
- Akses tulis resep mengikuti guard view resep Mixing yang ada (dipakai ulang,
  tidak dibuat peran baru).
- TDD; verifikasi penuh di akhir (pytest, build:css bila UI berubah, ruff).

## Approaches (dipilih di percakapan)

- **A — satu model bersama ber-`stage` untuk dua tahapan baru (dipilih):**
  Logging dan Inokulasi berperilaku identik; satu set model + satu halaman
  pengaturan bertab; Mixing tidak disentuh. Trade-off diterima: discriminator
  `stage` (sedikit "generik") vs duplikasi struktur tiga kali.
- **B — model terpisah per tahapan:** paling konsisten dengan pola existing,
  tapi menyalin struktur identik dua kali; UI terpadu tetap harus ditulis.
- **C — migrasi Mixing ke model generik:** akhir paling rapi, tapi merefactor
  kode Mixing mapan (FK batch, service, UI, tes) — risiko regresi besar untuk
  keuntungan kosmetik.

## Desain data (Opsi A)

Model baru di `production/models.py` (migrasi `production`):

```
StageMaterialRecipe
  tenant FK (CASCADE, related_name="stage_material_recipes")
  stage CharField choices: LOGGING / INOCULATION
  name CharField(120)
  is_active Boolean default True
  created_by FK user SET_NULL nullable; created_at
  UniqueConstraint(tenant, stage, name)  # nama unik per tahapan
  Index(tenant, stage, is_active)

StageMaterialRecipeVersion
  recipe FK (CASCADE, related_name="versions")
  version PositiveIntegerField
  standard_baglog_count PositiveIntegerField > 0   # basis skala
  created_by FK SET_NULL nullable; created_at
  UniqueConstraint(recipe, version); ordering ["-version", "-id"]
  TANPA reference_material (berbeda dari Mixing): basis skala Logging/Inokulasi
  adalah input jumlah baglog user, bukan bahan acuan.

StageMaterialRecipeLine
  version FK (CASCADE, related_name="lines")
  material FK Material PROTECT
  quantity Decimal(15,4) > 0
  UniqueConstraint(version, material); ordering ["id"]
  save(): validasi material same-tenant + aktif (pola MixingRecipeLine)
```

FK baru nullable (traceability, `SET_NULL`):
- `BaglogLogging.recipe_version` → `StageMaterialRecipeVersion`,
  related_name `stage_loggings`.
- `InoculationRun.recipe_version` → `StageMaterialRecipeVersion`,
  related_name `stage_runs`.

Validasi stage di service: resep yang dipakai catatan Logging harus
`stage=LOGGING`, Inokulasi `stage=INOCULATION`; recipe belongs to tenant.

## Aturan skala

```
factor = baglog_count / version.standard_baglog_count
konsumsi_baris = kuantisasi_4(line.quantity * factor)   # ROUND_HALF_UP
```

- Logging: `baglog_count` = parameter `baglog_count` (input user, tetap
  divalidasi terhadap sisa batch Mixing seperti sekarang).
- Inokulasi: `baglog_count` = jumlah `baglog_count` seluruh alokasi varietas
  (setelah normalisasi/validasi alokasi yang ada).
- `factor` dihitung sebagai Fraction/Decimal dari rasio bilangan bulat —
  presisi, bukan float.
- **Baris hasil skala yang membulat ke 0,0000 ditolak dengan pesan jelas**
  (keputusan eksekutor atas temuan builder check): `compute_stage_material_lines`
  melempar `ValueError` menyebut nama bahan, jumlah baglog, dan takaran resep
  ("Takaran {bahan} membulat ke 0 untuk {baglog} baglog dengan resep standar
  {standard}; sesuaikan resep atau catat manual."). Alternatif "buang diam-diam"
  ditolak karena menyebabkan under-consumption tanpa sinyal. JS menandai baris
  bermasalah,
  tidak mengosongkannya diam-diam; user tetap punya fallback input manual.

## Perubahan service (`production/services.py`)

1. `compute_stage_material_lines(version, baglog_count) -> list[(material, qty)]`
   — fungsi murni (tanpa DB selain attribute version.lines), mudah diuji.
2. `create_baglog_logging(..., material_lines, recipe_version=None)`:
   - `recipe_version` divalidasi (tenant + stage LOGGING; aktif dicek form).
   - Bila `material_lines` kosong dan `recipe_version` ada → baris dihitung
     dengan skala di atas, lalu masuk jalur konsumsi yang SAMA dengan baris
     manual (lock bahan, validasi fase/kind, jurnal, snapshot biaya — tidak
     ada jalur baru yang melewati validasi).
   - Bila baris tetap dikirim (kasus prefill-disunting atau tanpa JS dengan
     input manual) → perilaku sekarang; `recipe_version` tetap disimpan sebagai
     referensi bila valid.
   - `BaglogLogging.recipe_version` diisi.
3. `create_inoculation_run(..., material_lines=(), recipe_version=None)`: sama;
   basis skala = total baglog alokasi; `InoculationRun.recipe_version` diisi.
4. Helper query: `latest_stage_recipe_versions(tenant, stage)` (versi terbaru
   per resep aktif, untuk pilihan form + data JSON prefill) dan
   `stage_material_candidates(tenant, stage)`.

## Form, view, dan JS

- **Logging form** (`logging_form.html` + view terkait): tambah select opsional
  `recipe_version` (label "Resep vN · standar X baglog", choices hanya versi
  terbaru yang aktif, stage LOGGING) + `stage_recipe_versions_data` JSON
  (`json_script`, pola `recipe_versions_data` Mixing). Repeater baris bahan
  tetap.
- **Inokulasi form**: sama; basis skala dihitung JS dari penjumlahan input
  baglog seluruh alokasi (hidup saat alokasi berubah).
- **JS prefill** (`static/js/app.js`, blok baru meniru `data-mixing-recipe-form`):
  `data-stage-recipe-form` — saat resep dipilih/berubah dan jumlah baglog
  berubah → isi/ perbarui kuantitas repeater baris (`kuota = takaran × factor`);
  baris tetap editable; tombol tambah/hapus baris tetap. Logika Mixing (estimasi
  baglog dari bahan acuan) TIDAK diubah.
- **Tanpa JS**: pilih resep + kosongkan baris → service menghitung (fallback 2).
- **Halaman Pengaturan "Resep Bahan"** (baru, app `production`, URL
  `/produksi/resep-bahan/`, name `production-stage-recipes`): tab
  Mixing / Logging / Inokulasi.
  - Tab Logging & Inokulasi: daftar resep (status aktif, tombol toggle + ubah,
    panel versi dengan `standard_baglog_count` + baris bahan) dan form buat
    resep (nama + versi + takaran + bahan, repeater bahan difilter kandidat
    stage). CRUD penuh di halaman ini (form page terpisah mengikuti pola
    `mixing_recipe_form.html` bila lebih sederhana bagi builder — keputusan
    builder, dengan syarat UX setara: buat, ubah takaran via versi baru,
    toggle aktif).
  - Tab Mixing: daftar resep Mixing existing + toggle + tautan ke form recipe
    existing (model/URL tidak berubah).
  - Guard akses (keputusan eksekutor atas temuan builder check): halaman
    dibatasi feature `production-baglog` + peran manager ke atas (baca dan
    tulis). Per tab: tab hanya tampil bila sub-feature tahapannya aktif
    (`logging` / `inoculation` / `mixing` — `feature_enabled` tidak berjenjang
    ke induk, jadi tenant dengan `logging` tanpa `mixing` sah); tulisan di
    dalam tab memakai decorator stage existing
    (`production_stage_manager_required(stage)`); tab dengan feature nonaktif
    disembunyikan (konsisten dengan module tabs produksi). Nav item digate
    `production-baglog` saja sehingga tidak ada nav mati.
- **Nav**: item "Resep Bahan" di grup `pengaturan`
  (`tenancy/context_processors.py:build_nav_groups`), tampil saat feature
  `production-baglog` aktif.
- **Halaman Mixing**: tombol "Pengaturan Resep Mixing" → tautan ke
  `production-stage-recipes` (tab Mixing); teks empty-state resep disesuaikan.
  URL form resep Mixing existing tidak berubah (bookmark tetap hidup).
- **Peran baca**: daftar resep terlihat sesuai guard view production yang ada;
  tanpa resep → empty state dengan CTA "Buat resep".

## Testing

- `production/tests/test_stage_recipes.py` (baru):
  - model: unik nama per stage, kuantitas > 0, bahan same-tenant/aktif,
    `standard_baglog_count > 0`;
  - `compute_stage_material_lines`: 100→n, 200→2n, 150→1.5n (kuantisasi 4),
    baris yang membulat ke 0,0000 → `ValueError` dengan pesan jelas,
    resep stage salah ditolak service;
  - service Logging: resep tanpa baris → konsumsi terkalkulasi + referensi
    tersimpan; resep + baris manual → baris dipakai, referensi tersimpan;
    tanpa resep → perilaku lama; batch Mixing lama (tanpa referensi resep)
    tetap normal;
  - service Inokulasi: basis = total alokasi; seed tetap manual;
  - view: form memuat select resep + data JSON; halaman pengaturan + guard
    peran (manager+; tenant tanpa sub-feature tahapannya tidak melihat tab
    tahap itu; write lintas stage ditolak decorator); tab Mixing merujuk URL
    existing.
- Regresi: seluruh `production/tests`, `inventory/tests` (jalur stok),
  `finance/tests` (jurnal konsumsi tidak berubah bentuknya).

## Risiko dan mitigasi

| Risiko | Mitigasi |
|---|---|
| Prefill JS salah skala (pembagian/rasio) | Kalkulasi skala jadi fungsi murni teruji; JS hanya menyalin hasil rumus yang sama; tes rasio 150/100. |
| Baris terkalkulasi melewati validasi fase/kind | Baris hasil kalkulasi masuk jalur konsumsi existing (lock + validasi), bukan jalur samping. |
| Referensi resep mengubah riwayat lama | FK nullable + SET_NULL; record lama tidak tersentuh; laporan tidak bergantung field baru. |
| Duplikasi logika Mixing vs stage recipe | Sengaja dipisah (Mixing beku); nama/helper baru eksplisit `stage_*`. |
| Nav/pengaturan membingungkan | Tab per tahapan + judul eksplisit; empty state mengarahkan buat resep. |

## Yang ditinggalkan untuk builder

- Bentuk CRUD tab Logging/Inokulasi di halaman pengaturan (inline vs form
  page terpisah) — UX harus setara dengan pengelolaan resep Mixing.
- Detail selector/preloader JS (nama atribut data) selama kontrak
  "resep + jumlah baglog → baris terisi ter-skala, tetap editable" terpenuhi.
- Penamaan template/URL turunan selama name publik sesuai:
  `production-stage-recipes` (+ name turunan yang konvensial).
- Urutan implementasi internal (model → service → view/UI → nav) selama TDD.