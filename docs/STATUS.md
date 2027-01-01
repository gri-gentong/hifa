# Status Proyek — Hifa

Diperbarui: 2027-01-01.

## Tahap saat ini

**Tahap 1 — UI modul identitas & tenant (selesai).**
**Tambahan — Theme engine UI (selesai).**
**Tahap 2 — UI inventori & keuangan inti (selesai).**
**Tambahan — Impor dan ekspor Excel persediaan bahan (selesai).**
**Tambahan — UI Produksi Baglog: Mixing, Logging, Sterilisasi, Inokulasi (selesai).**
**Tambahan — Modul Produksi Bibit dan Pengaturan Usaha (selesai).**
**Tambahan — Overhead Produksi dan Laporan HPP (selesai).**
**Tambahan — Penjualan Order-to-Cash Tahap 1: Baglog (selesai).**
**Tambahan — Portal Mitra dan Catatan Panen (selesai).**
**Tambahan — Penjualan Bibit dan Bahan Baku tahap 2 (selesai).**
**Tambahan — Modul HR Inti: pekerja, absensi BYOD, payroll (selesai).**
**Tambahan — Resep bahan per tahapan Produksi Baglog: Logging & Inokulasi (selesai).**

Fondasi Tahap 0 tetap tersedia:

- Struktur app terpisah: `tenancy`, `inventory`, `production`, `sales`,
  `finance`, `portal`, `hr`, `iot`, `reporting`, `api`, plus `core/` Python murni.
- Settings berbasis environment: PostgreSQL/SQLite, django-redis, Argon2,
  SimpleJWT + blacklist, drf-spectacular, django-filter, CORS, django-htmx,
  Celery + Redis, MAILERS Django 6.1, logging berotasi.
- Custom `tenancy.User` dengan login email (`CharField` + validator Hifa agar
  email bohongan development konsisten di form dan admin), migrasi bersih.
- Validator email development (`ALLOW_FAKE_EMAILS`), backend email konsol.
- Endpoint fondasi: `/health/`, `/api/v1/health/`, `/api/v1/auth/token/`
  (obtain/refresh/verify/revoke), `/api/v1/schema/`, `/api/v1/docs/`.
- Tailwind CSS v4 via npm + vendor HTMX/Alpine/cleave-zen.
- pytest-django + ruff; 146 tes Python + 13 tes Node engine tema; CI workflow; compose PostgreSQL + Redis.

Yang ditambahkan pada Tahap 1:

- Model tenant: `Tenant`, `Membership`, `Feature`, `Plan`, `PlanFeature`,
  `Subscription`, `TenantFeatureAddon`, `TenantAuditLog` (append-only), `AuthEvent`.
- Registrasi tenant mandiri dengan email bohongan di development, verifikasi email
  bertoken bertanda tangan (sekali pakai, kedaluwarsa), halaman status registrasi,
  kirim ulang verifikasi dengan throttle.
- Login email dengan throttle berlapis (IP+email, email, IP), logout, reset kata
  sandi dengan throttle + audit, ubah kata sandi yang mencabut token API (blacklist
  SimpleJWT), pencatatan `AuthEvent`.
- Konteks tenant aktif via middleware + session `tenant_id` yang selalu divalidasi
  keanggotaan, pemilih tenant, isolasi query per tenant.
- Dashboard workspace, pengelolaan anggota tenant (peran, aktif/nonaktif, batas
  `max_users` paket, proteksi pemilik terakhir), riwayat perubahan (feature-gated
  `audit-trail`, filter aksi/pencarian, nilai sebelum/sesudah).
- Administrasi platform khusus staf: daftar/filter/tinjau/edit tenant, halaman
  detail tenant (profil, ringkasan, riwayat langganan, add-on, anggota, audit
  terbaru), siklus langganan dengan tanggal kedaluwarsa dan perpanjangan otomatis,
  penandaan kedaluwarsa otomatis melalui service saat konsol diakses serta command
  `manage.py expire_subscriptions` (termasuk `--dry-run`), metrik tenant segera
  kedaluwarsa, add-on per tenant dengan tanggal mulai/berakhir dan harga,
  persetujuan dengan paket (membuat langganan `trialing`), CRUD katalog fitur dan
  paket dengan pengelompokan modul.
- Shell UI Hifa: sidebar + mode mini, tema terang/gelap dasar, menu pengguna,
  modal formulir global 900px, toast global, ikon SVG sprite, parser/formatter
  angka Indonesia (`core/angka.py` + filter `rupiah`/`angka_ringkas`).
- Command idempoten `manage.py seed_catalog` (fitur dan paket Basic/Pro/Premium).
- Session idle timeout (`SESSION_IDLE_TIMEOUT_SECONDS`) dengan event `idle-logout`.

Yang ditambahkan pada Theme engine UI (lihat `docs/TEMA-UI.md`):

- Engine tema murni JS (`static/js/theme/engine.js`) dengan konversi warna OKLCH,
  gamut-map sRGB, penurunan token semantik, dan penjagaan kontras WCAG AA otomatis.
- 7 palet bawaan (Hifa Forest default, Muted Earth, Aurora Mesh, Coastal Mist,
  Citrus Grove, Berry Bloom, Mono Editorial), masing-masing terang/gelap.
- 7 gaya bawaan (Hifa Soft Organic default, Liquid Glass, Aurora Dark, Bento
  Clean, Neobrutalist Accent, Editorial Swiss, Dark Technical).
- 10 knob pengaturan: palet, saturasi, kontras, radius, intensitas bayangan,
  transparansi permukaan, blur kaca, lebar border, kepadatan, gerak, dan latar.
- Mapping `@theme inline` Tailwind v4 untuk radius/spacing/shadow/warna status,
  fallback `:root`/`html.dark`, serta boot script anti-FOUC berbasis cache token.
- Theme Studio di `/settings/theme/`: pemilihan palet/gaya/skema/latar, slider
  modifier, pratinjau komponen, laporan kontras, reset, ekspor/impor JSON,
  toast global + `aria-live`.
- Persistensi `localStorage` (`hifa-theme:v1` + cache CSS `hifa-theme:css:v3`),
  sinkron antar-tab, dukungan skema `system`, dan preferensi reduced motion/contrast.
- Cakupan workspace terautentikasi; halaman publik/auth/PDF tetap tema default.
- Tes unit Node untuk engine (`npm run test:theme`) + tes Django halaman Theme
  Studio; langkah tes tema ditambahkan ke CI.

Yang ditambahkan pada Tahap 2:

- Shared: `core/material_costing.py` (perhitungan stok rata-rata tertimbang
  murni + tes), `tenancy/access.py` (guard peran/akses tenant), dan
  `tenancy/form_fields.py` (input angka Indonesia `AngkaDecimalField` /
  `AngkaInput` berbasis `core/angka.py`).
- Inventori (feature `stock-material`): model `UnitOfMeasure`, `Material`,
  `MaterialBalance`, `MaterialMovement` (append-only), `Supplier`,
  `MaterialPurchase`, `MaterialPurchaseLine`, `MaterialPurchasePayment`
  (append-only); layanan stok rata-rata tertimbang, draft pembelian, penerimaan
  barang, alokasi biaya tambahan, pembayaran utang tunai/kredit; UI daftar
  material + filter stok, form material/mutasi/pemasok/pembelian dalam modal,
  detail pembelian dengan aksi terima, bayar, dan hapus draft; hook jurnal
  keuangan opsional dan error posting yang rollback atomik.
- Keuangan inti (feature `finance`): model COA, `AccountMapping`,
  `FinanceSetting`, `AccountingPeriod`, `JournalEntry`/`JournalLine`
  (append-only saat posted), `OpeningBalanceBatch`/`OpeningBalanceLine`, dan
  `FinanceAuditLog`; `ensure_ledger` idempoten menyiapkan 38 akun default,
  23 mapping, dan 12 periode; alur jurnal manual draft → posting owner →
  pembalikan, periode tutup buku, workflow saldo awal
  draft → setujui → posting → kunci; laporan Neraca Saldo, Laba Rugi, Neraca,
  dan Buku Besar; pembatasan owner untuk edit COA, posting, pembalikan, dan
  saldo awal; peran manager/admin/owner dapat membuat jurnal.
- Integrasi inventori → keuangan: `finance/posting.py` membuat jurnal pembelian,
  pembayaran pembelian, dan pemakaian bahan secara otomatis saat fitur
  keuangan aktif, atau dilewati tanpa menggagalkan transaksi stok saat fitur
  nonaktif; jurnal otomatis memakai mapping akun tenant.
- Navigasi workspace menampilkan tautan cepat inventori/keuangan sesuai feature
  aktif, dashboard tenant menampilkan pintasan modul, dan helper querystring
  mempertahankan filter paginasi.
- UI mengikuti konvensi Hifa: panel `.filter-form`, tabel `.table-wrap` responsif,
  toast token-based, modal `mp-form-dialog`, input angka `data-angka` +
  `window.Angka`, repeater baris pembelian di `static/js/app.js`; halaman
  inventori/keuangan lolos audit Playwright 390px tanpa overflow horizontal.
- Penyederhanaan CTA dan komponen UI bersama (lihat `docs/KOMPONEN-UI.md`):
  partial `page_header.html`, `module_tabs.html`, `report_tabs.html`,
  `empty_state.html`, `danger_zone.html`; CSS `.page-header`, `.page-actions`,
  `.module-tabs`, `.filter-panel`, `.danger-zone`, `.empty-state`, `.btn-sm`;
  maksimal satu `.btn-primary` per halaman, tombol primary mobile lebar penuh,
  module tabs scroll horizontal internal, panel filter hanya berisi filter dengan
  tombol `Terapkan` (opsional `Reset`), aksi destruktif (`Hapus draft`) dipindah
  ke danger zone di bawah detail, empty state seragam, dan pintasan dashboard
  berupa kartu netral. Audit Playwright 390px untuk 26 halaman workspace/platform
  lolos tanpa overflow horizontal (tab modules tetap dalam viewport, primary
  selebar kontainer).

Yang ditambahkan pada fitur impor dan ekspor Excel persediaan bahan
(lihat `docs/IMPOR-EXCEL.md`):

- Utilitas bersama `core/excel.py` (sanitasi formula injection, header berwarna,
  freeze panes, lebar kolom, autofilter) dan domain `inventory/material_excel.py`.
- Template `.xlsx` dengan sheet `Bahan`, `Referensi` (dropdown kategori/satuan
  aktif/status aktif), dan `Petunjuk`, memakai defined name openpyxl 3.1.
- Pratinjau dua tahap berbasis token session bertanda tangan (tenant + pengguna +
  mode, 30 menit) tanpa menulis data bisnis; validasi header, nama unik
  tenant/file, kategori, satuan, angka format Indonesia, batas digit model, dan
  status aktif.
- Mode `Tambah bahan baru` dan `Perbarui yang sudah ada & tambah baru` (upsert)
  dengan konfirmasi atomik; stok awal melalui mutasi `OPENING` dan preflight
  buku besar tanpa efek samping; aturan perubahan satuan dan stok awal bahan
  lama.
- Ekspor `persediaan-bahan-YYYYMMDD.xlsx` yang menghormati filter `q`/`stock`,
  laporan error `.xlsx` dengan kolom `Error`, dan riwayat 10 impor terakhir
  (`MaterialImportBatch`, migrasi `inventory/0002_materialimportbatch.py`).
- Halaman `/inventory/material/impor/` mengikuti konvensi CTA Hifa: ringkasan
  metrik, badge status baris, filter baris error, dialog konfirmasi, tombol
  ekspor/impor di halaman bahan; ikon `upload`/`download`/`file-spreadsheet`
  ditambahkan; `STATIC_VERSION` dinaikkan ke `0.1.7`.
- Audit Playwright 390px untuk halaman bahan dan impor (kosong, error, valid,
  dialog konfirmasi, hasil impor, riwayat) lolos tanpa overflow horizontal.

Yang ditambahkan pada klasifikasi penggunaan dan fase produksi bahan:

- Field `Material.usage` (`Baglog`/`Bibit`/`Keduanya`, default `Baglog`) dan
  `Material.production_phase` (`Mixing`/`Logging`/`Sterilisasi`/`Inokulasi`/
  `Semua Fase`, default `Semua Fase`) dengan migrasi
  `inventory/0003_material_usage_phase.py`.
- Template impor Excel bertambah kolom `Penggunaan` dan `Fase Produksi`
  beserta dropdown di lembar Referensi; pratinjau, konfirmasi create/upsert,
  laporan error, dan ekspor ikut memuat kedua field.
- Form tambah/edit material menampilkan kedua field; daftar material
  menampilkan penggunaan/fase dan mendukung filter `penggunaan`/`fase` yang
  dipertahankan pada tautan ekspor.
- Kontrak filter untuk Produksi Baglog berikutnya: bahan aktif tenant dengan
  `usage` Baglog/Keduanya dan `production_phase` tahap terkait/Semua Fase.
- `STATIC_VERSION` dinaikkan ke `0.1.8`.

Yang ditambahkan pada modul Produksi Baglog:

- Model produksi (`production/migrations/0001_initial.py`): `Variety`,
  `MixingBatch`/`MixingBatchMaterial`, `BaglogLogging`/`BaglogLoggingMaterial`,
  `SterilizationRun`/`SterilizationInput`/`SterilizationRunMaterial`,
  `InoculationRun`/`InoculationRunSource`/`InoculationAllocation`/
  `InoculationRunMaterial`, dengan constraint saldo, nomor unik per tenant, dan
  snapshot biaya.
- Perhitungan murni `core/sterilization.py` (reject proporsional metode sisa
  terbesar, biaya input/bahan/memo reject/HPP baglog baik) dan
  `core/inoculation.py` (biaya rata-rata tertimbang lot sumber, pembagian bahan
  penunjang menurut baglog baik, sisa pembulatan).
- Layanan `production/services.py` dengan transaksi atomik, penguncian tenant,
  batch/lot, dan saldo bahan; konsumsi bahan tiap tahap memanggil
  `post_material_movement(CONSUMPTION)` sehingga stok rata-rata tertimbang dan
  jurnal WIP baglog (`WIP_BAGLOG`/akun `1310`) tercatat otomatis saat keuangan
  aktif. Filter bahan mengikuti kontrak penggunaan Baglog/Keduanya dan fase
  tahap/Semua Fase tanpa batasan kategori.
- UI `/produksi/` (ringkasan, Mixing, Logging, Sterilisasi, Inokulasi, Jenis
  Jamur) dengan feature gating `production-baglog` dan subfitur `mixing`,
  `logging`, `sterilization`, `inoculation`; pembatasan tulis untuk
  owner/admin/manager; modal `mp-form-dialog`, panel filter `.filter-panel`,
  input angka Indonesia, dan repeater baris `data-line-repeater`.
- Isolasi tenant dan validasi stok/lot/reject dialihkan ke pesan formulir;
  alur FIFO lot Logging/Sterilisasi, nomor lot `BGL-YYYYMMDD-00001`, serta tes
  perhitungan, layanan, view lintas tenant, dan gating fitur.
- `STATIC_VERSION` dinaikkan ke `0.1.9`.

Yang ditambahkan pada pembatasan satuan bahan:

- `DEFAULT_UNITS` dan `standard_units_queryset()` di `inventory/services.py`
  membatasi satuan baku menjadi delapan label: `Kg`, `Pcs`, `Pack`, `Liter`,
  `Sak`, `Paket`, `Tabung`, dan `Meter` (kode unik `kg`, `pcs`, `pack`,
  `liter`, `sak`, `paket`, `tabung`, `meter`).
- Seeding otomatis idempoten: sinyal pembuatan tenant menyiapkan delapan satuan
  baku, migrasi data `inventory/0004_standard_units.py` menormalkan tenant lama
  (termasuk `l` → `liter` dan membersihkan/menonaktifkan satuan lama), serta
  `post_migrate` memastikan tenant yang sudah ada ikut tersinkron saat
  `manage.py migrate`. `ensure_default_units()` mengembalikan nama/status baku
  dan menangani satuan lama yang masih direferensikan bahan.
- Form tambah/ubah material, template dan impor Excel, serta ekspor hanya
  memakai delapan satuan baku; tampilan satuan di UI, pesan produksi, dan
  ekspor memakai `unit.name` (label baku), bukan kode internal.
- Tes baru untuk seeding tenant baru, `post_migrate`, idempotensi/pembersihan,
  pilihan form lintas tenant, penolakan satuan lama pada impor, dan label
  ekspor; `STATIC_VERSION` dinaikkan ke `0.1.10`.

Yang ditambahkan pada Resep Mixing Produksi Baglog:

- Model berversi `MixingRecipe`, `MixingRecipeVersion`, dan `MixingRecipeLine`
  pada migrasi `production/0002_mixingrecipe_mixingrecipeversion_mixingrecipeline_and_more.py`
  beserta FK opsional `MixingBatch.recipe_version` (`PROTECT`), constraint unik
  nama/versi/bahan per tenant, validasi bahan acuan dan baris berasal dari
  tenant yang sama, serta bahan aktif fase Mixing.
- Layanan `create_mixing_recipe()` dan dukungan `recipe_version_id` pada
  `create_mixing_batch()`: batch mode resep menghitung estimasi baglog dari
  takaran bahan acuan (`standard_baglog_count × qty acuan dipakai ÷ qty acuan
  resep`, dibulatkan half-up minimal 1), tetap mengunci tenant/stok secara
  atomik, dan menolak resep tenant lain/nonaktif atau tanpa bahan acuan.
- UI Mixing menampilkan daftar resep, modal “Pengaturan Resep Mixing”, opsi
  pengaktifan/nonaktifkan resep, pilihan Resep pada modal Batch Mixing, prefill
  baris bahan, penguncian bahan selain acuan, penskalaan jumlah bahan saat
  takaran acuan diubah, pratinjau estimasi baglog, serta sumber resep pada
  riwayat batch. Mode manual tanpa resep tetap tersedia dan wajib estimasi.
- Penyempurnaan: tanpa JavaScript pun pemilihan resep mengisi bahan standar di
  server; form bahan memakai pesan validasi lintas tenant/tahap berbahasa
  Indonesia; resep nonaktif tidak muncul pada pilihan batch tetapi riwayat
  tetap tersimpan; pengelolaan resep dibatasi fitur `mixing` dan peran
  owner/admin/manager.
- Tes layanan dan view untuk penyimpanan resep, versi terbaru, isolasi tenant,
  validasi bahan acuan/tahap, perhitungan estimasi dan biaya batch resep,
  fallback server tanpa baris bahan, mode manual, toggle aktif, peran, dan
  gating fitur. `STATIC_VERSION` dinaikkan ke `0.1.11`.

Yang ditambahkan pada snapshot harga global dan koreksi harga persediaan:

- App `pricing` dengan model append-only `PriceSnapshot` generik
  (`GenericForeignKey` + isolasi tenant, kunci idempotensi `source_key`, dan
  constraint harga/jumlah nonnegatif) yang reusable untuk bahan baku, bibit
  (`Material.usage=BIBIT`), dan jamur (`production.Variety`). Registry adapter
  (`pricing/registry.py`, `pricing/adapters.py`) mendaftarkan `inventory.material`
  dan `production.variety`.
- Migrasi `pricing/0001_initial.py` dan `0002_backfill_price_snapshots.py`
  merekam snapshot aktual/rata-rata dari seluruh `MaterialMovement` lama beserta
  harga acuan fallback; migrasi `inventory/0005_backfill_adjustment_in_journals.py`
  melengkapi jurnal `ADJUSTMENT_IN` lama.
- Layanan `record_price_snapshot()`, `record_market_price_change()`,
  `price_history()`, dan `latest_price_snapshot()`; seluruh mutasi stok
  (`OPENING`, `PURCHASE`, `ADJUSTMENT_IN`, `CONSUMPTION`, `ADJUSTMENT_OUT`)
  mencatat snapshot aktual/rata-rata dan perubahan harga acuan otomatis.
- Aksi `Catat Perubahan Harga Pasar` via `/harga/<app>/<model>/<id>/ubah-harga/`
  dan halaman riwayat `/harga/<app>/<model>/<id>/` dengan filter peristiwa/peran;
  hanya memperbarui harga acuan dan snapshot, tidak mengubah nilai persediaan
  atau jurnal. Harga pasar jenis jamur diikat ke `production.Variety` dan
  snapshot pasar terbaru menjadi harga acuan.
- Koreksi harga bahan di `/inventory/material/<id>/koreksi-harga/` dengan
  pratinjau server-side: koreksi input/typo hanya untuk mutasi masuk yang belum
  memiliki mutasi keluar sesudahnya (menghitung ulang saldo rata-rata tertimbang
  dan `inventory_value` secara atomik), sedangkan stok yang sudah terpakai memakai
  revaluasi persediaan berjalan tanpa mengubah biaya batch produksi historis.
  Wajib alasan, membuat snapshot `input_correction`/`revaluation` dan jurnal
  penyesuaian baru tanpa mengubah/menghapus jurnal lama.
- Integrasi keuangan: akun `6190 Penyesuaian Persediaan`, mapping
  `INVENTORY_ADJUSTMENT`, entry type `JournalEntry.EntryType.ADJUSTMENT`, jurnal
  `ADJUSTMENT_IN`, dan lawan akun koreksi mengikuti sumber (`3290` saldo awal,
  `1100`/`2100` pembelian tunai/kredit, `6190` penyesuaian/revaluasi); jurnal
  non-owner draft, owner posted, dan periode tertutup ditolak.
- Format rupiah bulat tanpa desimal diterapkan di filter `rupiah`, notifikasi,
  serta template riwayat/form/koreksi. Tautan riwayat harga, koreksi, dan harga
  pasar ditambahkan di daftar bahan dan jenis jamur; tab modul ikut aktif.
- Migrasi `finance/0002_alter_accountmapping_key_and_more.py` menambah pilihan
  akun/mapping/jurnal baru; `ensure_ledger()`/`initialize_tenant()` idempoten
  menyiapkan akun dan mapping baru untuk tenant lama.
- Tes layanan/view pricing, koreksi harga, jurnal penyesuaian, backfill, isolasi
  tenant, peran, dan format rupiah; `STATIC_VERSION` dinaikkan ke `0.1.13`.

Yang ditambahkan pada penyeragaman grid modal dan tooltip validasi:

- Sistem grid modal 12 kolom semantik `.form-grid` dengan ukuran sel
  `.form-grid__cell--quarter` (3), `--third` (4), `--half` (6),
  `--two-thirds` (8), dan `--full` (12). Responsif: 1 kolom di ponsel, 2 kolom
  pada `640–767px`, dan 12 kolom pada `≥768px`. Ukuran field ditentukan
  parameter `span`, metadata `form.field_spans`, atau default tipe widget;
  filter `form_grid_cell` memvalidasi daftar span yang diizinkan.
- Varian lebar modal `.mp-form-dialog--compact` (±640px), default (±900px), dan
  `.mp-form-dialog--wide` (±1040px). Baris repeater pembelian dan produksi
  memakai `.form-row` varian material/source/allocation dengan gap dan alignment
  selaras grid utama.
- Peringatan validasi field diganti menjadi tooltip absolut
  `.field-error-tooltip` di dalam `.form-field-control`, dengan panah, flip
  otomatis ke atas/kanan, serta tampil saat hover/focus. Error non-field tetap
  memakai `.form-alert`. Semua form modal diberi `novalidate` agar validasi
  server-side tampil konsisten; JS menandai `aria-invalid`/`aria-describedby`,
  memfokuskan field invalid pertama, dan membuka kembali modal beserta toast
  saat submit gagal.
- Audit Playwright 96 kombinasi (24 halaman/modal × viewport 390, 700, 768,
  dan 1280px) lolos tanpa overflow grid/dialog, serta audit perilaku tooltip
  pada form login, registrasi, impor bahan, fitur, paket, pembelian, mixing,
  dan resep lolos (tooltip dalam viewport, `aria-describedby` valid, modal
  otomatis terbuka, dan toast tampil). `STATIC_VERSION` dinaikkan ke `0.1.14`.

Yang ditambahkan pada modul Produksi Bibit dan Pengaturan Usaha:

- Katalog `BibitProduct` per varietas × filial `F0/F1/F2` dengan material
  `Material` terhubung (`OneToOne`) bersatuan `Botol`; stok tetap di
  Persediaan Bahan. Sinyal pembuatan `Variety` membuat tiga katalog dan tiga
  material `Bibit {Nama} {Filial}` secara otomatis, dan migrasi
  `production/0003_bibitproduct_bibitbatch_bibitbatchmaterial_and_more.py`
  mem-backfill varietas lama.
- `BibitBatch` dan `BibitBatchMaterial` untuk satu batch Produksi Bibit yang
  menyelesaikan seluruh fase Mixing → Logging → Sterilisasi → Inokulasi →
  Inkubasi: Draft bebas diubah/dihapus, Mulai Berjalan mengonsumsi bahan dan
  bibit induk secara atomik ke `WIP_BIBIT`, Selesaikan Inkubasi menghitung
  reject per fase, HPP bibit baik, dan memposting output `PRODUCTION_IN` ke
  material F1/F2 satu kali. F0 tidak diproduksi modul; F1 dari F0 dan F2 dari
  F1 dengan varietas sama.
- Pembatalan hanya dari status Berjalan dengan alasan wajib: bahan tidak
  dikembalikan, seluruh WIP dibebankan ke beban write-off, dan batch terkunci
  sebagai Dibatalkan. Penyelesaian dengan bibit baik nol juga membebankan
  seluruh WIP ke write-off tanpa output stok.
- Integrasi keuangan: akun `1311 WIP Bibit`, mapping `WIP_BIBIT`, jurnal
  konsumsi ke WIP bibit, jurnal output `PRODUCTION_BIBIT` (debit Persediaan
  Bahan, kredit WIP Bibit), dan write-off ke `6180 Beban write-off / kerugian
  produksi` (debit beban, kredit WIP Bibit). Mutasi stok dan snapshot harga
  memakai jenis `PRODUCTION_IN`; migrasi terkait
  `finance/0003_alter_accountmapping_key_and_more.py`,
  `inventory/0006_alter_materialmovement_kind.py`,
  `inventory/0007_add_botol_unit.py`, dan
  `pricing/migrations/0003_alter_pricesnapshot_event_type.py`.
- Pengelolaan jenis jamur dipindahkan ke **Settings → Pengaturan Usaha**
  (`/settings/business/`, hanya Owner/Admin) dengan route lama
  `/produksi/jenis-jamur/...` diarahkan ulang. Satuan baku bertambah `Botol`
  (menjadi sembilan satuan); impor, ekspor, dan form material ikut mengenalnya.
- Daftar Persediaan Bahan memakai tabel ringkas empat kolom (Material, Stok,
  Kondisi, Aksi) dengan modal detail lengkap untuk varietas, filial, kategori,
  penggunaan/fase, stok tersedia, stok minimum, dan harga/unit; filter
  `jenis_bibit` tetap tersedia. Ringkasan bibit berupa tiga kartu F0/F1/F2
  yang masing-masing memuat semua jenis jamur aktif dari Pengaturan Usaha
  beserta stoknya (termasuk 0). Peringatan tampil di halaman Persediaan Bahan,
  Produksi Bibit, dan Inokulasi bila jenis jamur belum diatur atau stok F2
  masih nol.
- Inokulasi Baglog hanya menerima material Bibit F2 dari varietas yang sama;
  F0/F1 dan F2 varietas lain ditolak. Fitur baru `production-bibit` masuk
  katalog `seed_catalog` (paket Pro/Premium), menu terpisah, dan modul tabs.
- Audit trail memantau model app `production` sehingga perubahan status dan
  pembatalan `BibitBatch` tercatat otomatis lewat sinyal audit yang sudah ada.
- Utilitas JS global `static/js/repeater-options.js` menyaring opsi `select`
  bertanda `data-unique-select` di repeater agar bahan/pilihan yang sudah
  dipakai baris lain tidak muncul lagi; opsi pulih saat baris dihapus atau
  pilihan diubah. Dipakai pada modal resep dan fase produksi, lot sumber,
  alokasi jenis jamur, serta bahan Produksi Bibit, dengan tes Node
  `npm run test:js`.
- Tombol tambah baris semua repeater modal (pembelian, resep/fase baglog,
  produksi bibit, lot/alokasi inokulasi) dipindahkan ke bawah kiri daftar baris
  melalui partial bersama `tenancy/partials/repeater_add_button.html`.
- Tes layanan/view Produksi Bibit, Pengaturan Usaha, tampilan bibit di
  Persediaan Bahan, backfill migrasi, serta tes regresi terkait. Katalog bibit,
  peringatan, dan pengaturan usaha memakai `data-open-on-load`, `form-grid`,
  dan komponen UI yang ada. `STATIC_VERSION` dinaikkan ke `0.1.19`.

Semua halaman yang memakai filter panel—termasuk Bagan Akun (COA)—kini
menempatkan `.filter-panel__intro` di luar `.filter-panel`; panel hanya berisi
`.filter-form` yang rata kiri dan lebar penuh sehingga kontrol filter dapat
tampil sejajar dan tetap wrap di layar sempit. Filter `.filter-form` di luar
panel (mis. riwayat mutasi stok) tetap rata kanan. `STATIC_VERSION` dinaikkan
ke `0.1.20`.

Fondasi **Hifa Ledger** dan pilot Beranda/Produksi diterapkan (kontrak di
`docs/DESIGN.md`, komponen di `docs/KOMPONEN-UI.md`): font Plus Jakarta Sans
lokal, batas minimum teks 12px, kelas kepadatan, token default Hifa Ledger pada
theme engine, komponen SignalStrip/Pipeline Board/Jejak Batch/Ledger Workbench,
Beranda "Hari ini" dengan sinyal prioritas dan aksi cepat, serta Produksi Baglog
dengan pipeline tahap dan rel jejak lot lima tahap. `STATIC_VERSION` dinaikkan
ke `0.1.21`.

Rollout **Hifa Ledger** ke inventori/pembelian, keuangan, dan pengaturan selesai:
ringkasan memakai `.signal-strip` + partial `metric.html`, daftar/detail/laporan
dibungkus `.ledger-panel` dengan angka rata kanan dan `tabular`, nomor pembelian,
jurnal, dan kode akun memakai monospace, serta status memakai partial
`status_badge.html` (ikon + label). Warna status hardcoded, `metric-card`, dan
`rounded-2xl` dihapus dari template inventori, keuangan, dan pengaturan; Theme
Studio dipertahankan tanpa perubahan perilaku. Pemanggil `metric.html` di
produksi, audit, dan platform ikut diselaraskan ke `.signal-strip`, dan riwayat
harga memakai SignalStrip. `STATIC_VERSION` dinaikkan ke `0.1.22`.

Implementasi **Hifa Ledger Process ERP** selesai pada cabang `feat/process-erp`:

- Shell memakai sidebar bergrup alur kerja (`nav_groups`: Hari ini, Pengadaan,
  Persediaan, Produksi, Penjualan & Distribusi, Keuangan, Laporan, Pengaturan,
  Platform) dan context bar persisten berisi tenant aktif, tanggal, pencarian
  `Ctrl+K`, aksi cepat, notifikasi, serta pengguna.
- Command palette dan endpoint `GET /search/` mencari material, pembelian,
  batch/lot produksi, dan jurnal secara tenant-scoped serta mengikuti feature
  flag; hasil kosong tetap menampilkan aksi cepat sesuai peran.
- Beranda "Hari ini" kini per peran: sinyal, "Perlu perhatian", "Persetujuan"
  (hanya peran pengelola), "Alur produksi", dan aksi cepat. Informasi paket
  langganan dipindahkan ke Pengaturan Usaha dan Admin Tenant.
- Inventori/pembelian memakai filter lanjutan yang dapat dilipat, menu baris
  `…`, tabel responsif berkartu di mobile, jalur status dokumen, dan tautan
  dokumen terkait.
- Produksi memiliki mode operator (`?mode=operator`), penanda tahap terblokir,
  serta Jejak Batch berisi reject, konsumsi bahan, dan tautan audit trail.
- Keuangan memiliki tab status jurnal (Draft/Diposting/Dibalik), antrean posting
  di dashboard, dan cockpit Tutup Periode dengan alasan wajib serta audit trail.
- Template platform, auth, dan produksi dibersihkan dari warna hardcoded dan
  memakai `status_badge.html`/token tema.


Implementasi **Overhead Produksi dan Laporan HPP** selesai:

- Model `ProductionOverheadPeriod`, `ProductionOverheadItem`, dan
  `ProductionOverheadAllocation` (`production/0004`) dengan periode bulanan per
  tenant, kategori biaya (sewa, utilitas, penyusutan, tenaga kerja produksi,
  administrasi, lain-lain), status draf/final, serta constraint unik item dan
  alokasi per periode.
- Layanan `production/overhead.py`: tambah/ubah/hapus item draf, ringkasan dan
  total kategori, pratinjau tutup bulan, penutupan periode oleh owner dengan
  alokasi proporsional jumlah baglog Logging (pembulatan kumulatif; sisa pada
  Logging terakhir), dan guard penolakan Logging baru pada bulan yang sudah
  final.
- Halaman `/produksi/overhead/` dengan feature flag `production-overhead`,
  izin baca owner/admin/manager, tulis owner/admin/manager, tutup bulan khusus
  owner, modal item, ringkasan SignalStrip, pratinjau alokasi, dan badge status
  periode memakai `status_badge.html`.
- Laporan HPP `/laporan/hpp/` (`hpp-report`) dengan feature flag `hpp-report`,
  izin owner/admin/manager, snapshot komponen biaya lot Inokulasi (sumber,
  bibit, bahan pendukung, overhead, total HPP, HPP/baglog, memo reject) tanpa
  `shared_material_cost`/`machine_overhead`, overhead final atau provisional
  dari tarif final terakhir, serta rekap 12 bulan berbobot baglog baik.
- Ekspor PDF (`/laporan/hpp/pdf/`, WeasyPrint A4 landscape) dan Excel
  (`/laporan/hpp/excel/`, lembar `HPP Lot` dan `Rekap Bulanan`, sanitasi teks
  formula), tab aksesibel HPP per lot/Rekap 12 bulan, filter bulan, navigasi
  bulan lalu/berikutnya, dan gaya cetak.
- Navigasi sidebar, context processor, tab modul produksi/pelaporan, dan tes
  domain/view untuk perhitungan, provisional/final, isolasi tenant, peran,
  feature flag, serta ekspor. `STATIC_VERSION` dinaikkan ke `0.1.26`.

Implementasi **Penjualan Order-to-Cash Tahap 1 (Baglog)** selesai (lihat
`docs/superpowers/specs/2026-12-24-penjualan-baglog-design.md`):

- Model generik penjualan multi-produk (`sales/migrations/0001_initial.py`):
  `SalesProduct` (adapter per jenis produk, tahap ini `baglog`), `Customer`
  dengan snapshot pelanggan pada dokumen, `SalesPrice`, `SalesOrder`/
  `SalesOrderLine`/`SalesReservation`/`SalesReservationMovement`, `SalesInvoice`/
  `SalesInvoiceLine`/`SalesPayment`, dan `SalesLateCost`; dokumen transaksi
  append-only dengan snapshot pelanggan, produk, harga, dan HPP.
- Layanan order-to-cash: pelanggan, produk baglog otomatis dari varietas,
  harga jual (sumber tunggal harga penjualan), pesanan dengan reservasi FIFO lot
  Inokulasi, pemenuhan sebagian/penuh beserta pembatalan, tagihan dengan
  backdate terkendali, pembayaran/piutang, snapshot HPP per unit 8 desimal, dan
  late cost overhead yang dipicu dari penutupan periode overhead produksi.
- Integrasi keuangan: jurnal penjualan `post_sales_invoice` (AR/pendapatan dan
  COGS/persediaan) serta `post_sales_payment`, dengan pemecahan akun per jenis
  produk. Migrasi `finance/0004_alter_accountmapping_key.py` menambah pilihan
  mapping `SALES_REVENUE_BIBIT`, `COGS_BIBIT`,
  `SALES_REVENUE_MATERIAL`, dan `COGS_MATERIAL`. Untuk tenant lama, akun dan
  mapping baru disiapkan otomatis oleh `ensure_ledger()` (yang memanggil
  `initialize_tenant()` bila buku besar belum lengkap) saat fitur keuangan
  pertama kali dipakai; migrasi hanya memperbarui pilihan field.
- Fitur `sales` (paket Basic/Pro/Premium) dan `customer` yang kini masuk paket
  Basic melalui `seed_catalog`. **Tenant lama yang belum memiliki fitur
  `customer` perlu menjalankan `python manage.py seed_catalog`** agar paket
  Basic dan katalog fitur tersinkron.
- UI `/penjualan/` (dashboard), pelanggan, harga jual, pesanan (form, detail,
  aksi konfirmasi/reservasi/tolak/batal/penuhi), tagihan (daftar, detail,
  pembayaran), dan piutang, memakai komponen Hifa Ledger (`page_header`,
  `module_tabs`, `signal-strip`, `status_badge`, `empty_state`, `data-table`,
  `font-mono`, `tabular`) serta pembatasan peran owner/admin/manager dan
  gating fitur.
- Laporan bulanan `/laporan/penjualan/` (fitur `sales`, peran
  owner/admin/manager): pendapatan, HPP snapshot, late cost periode overhead,
  margin, pembayaran, dan piutang akhir bulan; rincian per jenis produk,
  produk, dan pelanggan, tab aksesibel, filter bulan, tautan ke Laporan HPP,
  serta mode cetak.
- Navigasi kelompok Penjualan & Distribusi, tab modul penjualan/pelaporan,
  pencarian global untuk pesanan/tagihan/pelanggan, dan audit trail untuk app
  `sales`.
- **Batasan akuntansi yang diketahui (§11 design):** sejak tahap Produksi
  Baglog, konsumsi bahan didebit ke `WIP_BAGLOG`, tetapi belum ada jurnal
  kapitalisasi `WIP_BAGLOG` → `FINISHED_BAGLOG` saat lot Inokulasi selesai dan
  belum ada jurnal beban overhead karena mapping beban overhead belum lengkap;
  `FINISHED_BAGLOG` dapat bersaldo negatif sementara. Jurnal kapitalisasi
  produksi, jurnal overhead, dan jurnal late cost ditunda ke tahap akuntansi
  tersendiri; late cost dicatat sebagai dokumen domain dan memengaruhi laporan
  HPP/margin tetapi belum dijurnal terpisah. Penjualan bibit/bahan baku kelak
  mengkredit `RAW_MATERIAL_INVENTORY` dan membutuhkan mutasi keluar fisik saat
  pemenuhan (adapter tahap berikutnya).
- Tes domain/view untuk model, adapter, layanan pesanan/reservasi/pemenuhan/
  pembayaran, late cost, jurnal, laporan, gating fitur, isolasi tenant, dan
  peran. `STATIC_VERSION` dinaikkan ke `0.1.27`.

Yang ditambahkan pada Portal Mitra dan Catatan Panen (lihat
`docs/superpowers/specs/2026-12-25-portal-mitra-design.md`):

- Catatan panen minimal (`production`): model `HarvestRecord` (varietas tenant,
  tanggal, kuantitas desimal 15,4, grade, catatan) dengan fitur
  `mushroom-harvest` di bawah `mushroom-sales`; UI daftar/form tambah/ubah
  `/produksi/panen/` (`production-harvest-list/create/update`), pembatasan tulis
  owner/admin/manager, isolasi tenant, kunci field inti saat penawaran terbuka,
  dan tanpa mutasi stok/jurnal/pesanan.
- Portal Mitra (`portal`): akun mitra `PortalAccount`, tautan `PartnerLink`
  peran buyer/supplier ke pelanggan/pemasok tenant, undangan email
  `PartnerInvitation` (token UUID, TTL 7 hari, kirim ulang/batal/terima akun baru
  maupun lama), pengelolaan mitra tenant di `/portal/kelola/mitra/`
  (`portal-manage-*`) dengan fitur `portal-customer` dan peran tulis
  owner/admin/manager.
- Ruang mitra terpisah `/portal/` (tanpa sidebar workspace): beranda tautan
  aktif, kotak notifikasi in-app (`PortalNotification` penawaran terbit dan
  status permintaan, tandai dibaca), daftar/detail penawaran `PortalOffer`
  (`draft/open/closed`) dan pengajuan permintaan buyer `PortalRequest`
  (`new/accepted/declined/completed/cancelled`) termasuk pembatalan oleh pemilik
  tautan; akses mengikuti tautan buyer aktif sehingga tautan dicabut langsung
  memblokir detail.
- Pengelolaan penawaran dan antrean permintaan tenant di
  `/portal/kelola/penawaran/` dan `/portal/kelola/permintaan/`:
  buat/ubah/terbitkan/tutup penawaran dari panen, notifikasi satu kali per akun
  buyer untuk penawaran terbit/berubah, terima/tolak/selesaikan permintaan;
  seluruh aksi tervalidasi peran, fitur, dan isolasi tenant.
- Alur penuh diuji end-to-end (`portal/tests/test_portal_flow.py`) dari catat
  panen, undang dan terima buyer, terbitkan penawaran, notifikasi buyer, ajukan
  permintaan, terima tenant, hingga notifikasi status diterima; tanpa efek
  samping ke `SalesOrder`, tagihan, pembayaran, mutasi stok, atau jurnal. Tidak
  ada kelas CSS/template baru yang memerlukan rebuild aset atau kenaikan
  `STATIC_VERSION`.

Implementasi **Penjualan Bibit dan Bahan Baku (tahap 2)** selesai (lihat
`docs/superpowers/specs/2026-12-28-penjualan-bibit-bahan-baku-design.md`):

- Adapter produk `bibit` dan `material` berbasis stok `Material` (saldo
  tersedia = `on_hand` dikurangi reservasi aktif tanpa mengurangi `sold`), dengan
  produk bibit diturunkan dari `BibitProduct` dan produk bahan baku dari
  `Material`. Satu `Material` boleh dipakai bersama oleh produk bibit dan bahan
  baku; pemenuhan membuat satu mutasi keluar `MaterialMovement.Kind.SALE`
  (`sale`, "Penjualan") per produk per tagihan tanpa jurnal sendiri dan
  mengikuti tanggal tagihan. HPP tagihan berstatus `final` dari
  `average_unit_cost` saat pemenuhan (biaya rata-rata 0 sah).
- Gating fitur: `bibit` membutuhkan `sales` + `production-bibit`; `material`
  membutuhkan `sales` + `stock-material`; `baglog` membutuhkan `sales`. Gating
  hanya berlaku saat membuat harga/pesanan baru dan pilihan produk baru;
  riwayat harga/tagihan dan transisi pesanan lama tetap berjalan. Jamur segar
  (`mushroom`) masih ditolak dan menunggu desain stok/HPP panen.
- Presisi kuantitas: bibit selalu `botol` dan bahan baku bersatuan diskret
  (`pcs`, `pack`, `sak`, `paket`, `tabung`, `botol`) wajib bilangan bulat;
  satuan bahan baku lain maksimal 4 angka desimal.
- UI `/penjualan/` (dashboard stok multi-produk, harga jual, pesanan, detail
  reservasi) dan laporan `/laporan/penjualan/` menampilkan jenis produk baglog,
  bibit, dan bahan baku; tanpa perubahan skema dokumen penjualan, tanpa kelas CSS
  baru/kenaikan `STATIC_VERSION`.
- Tes adapter, layanan/gating, form/view, alur penuh pemenuhan bibit+bahan baku
  (jurnal penjualan tunggal, mutasi `sale`, rollback stok kurang, riwayat saat
  fitur/nonaktif), dan laporan penjualan multi-jenis.

Implementasi **Modul `reporting` (rekap operasional, ekspor laporan, kartu
Hasil kumbung)** selesai (lihat
`docs/superpowers/specs/2026-12-29-modul-reporting-operasional-design.md`):

- Domain `reporting/operational.py` (`build_operational_report`) menghitung
  ringkasan tahap produksi bulanan (mixing, logging, sterilisasi, inokulasi),
  snapshot stok baglog per rak Inkubasi/Kumbung, panen bulanan per varietas, dan
  rincian panen dengan query eksplisit `tenant=tenant` serta total `Decimal`.
- Halaman `/laporan/operasional/` (fitur `reporting`, peran
  owner/admin/manager) dengan filter bulan, navigasi bulan lalu/berikutnya,
  signal strip, tabel tahap, stok rak, panen per varietas, rincian panen,
  empty state, dan mode cetak. Navigasi sidebar dan tab modul pelaporan memuat
  "Rekap Operasional".
- Ekspor PDF `/laporan/operasional/pdf/` dan Excel
  `/laporan/operasional/excel/` (lembar `Rekap Produksi`, `Stok Rak`,
  `Panen per Varietas`, `Rincian Panen`; sanitasi formula Excel). Ekspor
  Laporan Penjualan `/laporan/penjualan/pdf/` dan
  `/laporan/penjualan/excel/` (8 lembar: `Ringkasan`, `Per Jenis Produk`,
  `Per Produk`, `Per Pelanggan`, `Tagihan`, `Late Cost`, `Pembayaran`,
  `Piutang`) memakai `build_sales_report()` yang sama dengan halaman HTML dan
  gating fitur `sales`; tautan PDF/Excel ditambahkan di halaman penjualan.
- Kartu dashboard "Hasil kumbung" (`reporting/kumbung.py`) menampilkan satu
  kartu per Kumbung aktif berisi baglog aktif per varietas, total panen
  kumulatif, rata-rata kg/baglog dengan pembagi total baglog yang pernah masuk,
  baris Total, dan tautan `Buka kumbung`. Panel hanya tampil bila fitur
  `production-baglog` dan `reporting` aktif; isolasi tenant dan empty state
  (Kumbung kosong/tanpa Kumbung aktif) ikut diuji.
- Tes domain/view untuk agregasi, isolasi tenant dan bulan, peran/gating
  (HTML, PDF, Excel), bulan kosong, sanitasi formula Excel, kartu Kumbung, dan
  gating panel dashboard. Tidak ada migrasi, kelas CSS baru, warna hardcoded,
  atau kenaikan `STATIC_VERSION`.

Yang ditambahkan pada Modul HR Inti (lihat
`docs/superpowers/specs/2026-12-30-modul-hr-inti-design.md`):

- Model HR lengkap (`hr`): `HrSetting` (flag komponen opsional), `PaySchedule`
  (mingguan/dua mingguan/bulanan + tanggal acuan), `PayPeriod` (terkunci/terbuka
  per jadwal), `Worker` (harian/borongan), `AttendanceDevice` + token ter-hash,
  `WorkerDeviceIdentity`, `AttendanceEvent`, `AttendanceCorrection`,
  `PieceWorkRecord`, `PayrollComponentEntry`, `PayrollAdjustment`,
  `EmployeeAdvance`, `AdvanceRepayment`, `PayrollRun`, `PayrollItem` (snapshot).
- Absensi BYOD: registry perangkat dengan token SHA-256 (mentah sekali tampil),
  endpoint ingest `/api/v1/hr/attendance-events/` idempoten (duplikat dihitung,
  batch ≤500, datetime wajib aware), pemetaan identitas perangkat ke pekerja
  dengan backfill event lama (event periode terkunci ditandai terlambat),
  rekap harian dari event `is_late=False` yang ditimpa koreksi `approved`
  terbaru, dan koreksi kehadiran (owner/admin langsung disetujui, manager
  pending; tanggal periode terkunci ditolak).
- Master data & operasional via UI `/hr/`: dashboard (metrik upah khusus
  owner/admin), jadwal gaji, pekerja (field komponen mengikuti flag tenant),
  perangkat (rotasi token, toggle, pemetaan identitas), pengaturan komponen
  gaji, kehadiran + kunci/buka periode, borongan, entri komponen, dan kasbon
  (pengajuan manager pending; persetujuan owner/admin).
- Payroll: kunci periode per jadwal (tolak koreksi pending), draft/final per
  periode, perhitungan snapshot `PayrollItem` (upah dasar hari hadir × tarif
  atau jumlah borongan, lembur/bonus dari entri, uang makan & tunjangan hadir
  per-hari-hadir/per-periode, tunjangan jabatan, penyesuaian, PPh 21/BPJS
  manual), potongan kasbon berurutan dibatasi `net_wage >= 0`, finalisasi
  berurutan per jadwal dengan repayment atomik (saldo lunas → status paid),
  slip gaji PDF (WeasyPrint, A4 portrait) dan ekspor Excel 4 lembar
  (Rekap Payroll, Kehadiran, Borongan, Kasbon) dengan sanitasi formula.
- Gating & audit: fitur `hr` nonaktif 403, peran owner/admin/manager
  (`HR_MANAGER_ROLES`/`HR_WAGE_ROLES`), manager hanya dashboard/kehadiran/pengajuan
  kasbon, pembacaan data upah owner/admin menulis `TenantAuditLog` READ web,
  navigasi sidebar grup SDM + tab modul HR.
- 400 tes Python HR (model, periode, preferensi, akses, audit, attendance,
  rekap, records, advances, payroll, exports, API, forms, views, navigasi);
  seluruh suite 985 tes lulus, `ruff check .` bersih, `manage.py check` dan
  `makemigrations --check` bersih, tanpa perubahan skema app lain dan tanpa
  kelas CSS baru.

Yang ditambahkan pada Modul IoT (lihat
`docs/superpowers/specs/2026-12-30-modul-iot-design.md` dan `docs/IOT.md`):

- Arsitektur hybrid: cloud menjadi sumber konfigurasi, override manual, dan
  pengawas; perangkat (ESP-32/keluarga Arduino) mengambil & cache jadwal,
  mengeksekusi penyiraman secara lokal, lalu melaporkan eksekusi idempoten.
  Tidak ada endpoint cloud yang memicu slot jadwal terjadwal.
- Model (`iot/migrations/0001_initial.py`): `IoTDevice` (kode unik `IOT-...`,
  token SHA-256 + `token_last4`, maksimal satu controller aktif per Kumbung),
  `IoTReading`, `IoTThreshold`, `IoTAlert` (9 jenis), `WateringSchedule`,
  `IrrigationCommand` (override manual), dan `IrrigationExecution`.
- API perangkat `/api/v1/iot/`: autentikasi `X-Device-Code`/`X-Device-Token`
  (constant-time, 401/403 generik tanpa bocor hash, `last_seen_at` heartbeat),
  6 endpoint (readings, schedules, executions, commands, claim, result), batch
  ≤500, `device_log_id` idempoten, timestamp wajib aware, isolasi tenant/Kumbung
  (command tenant lain 404 tanpa bocor keberadaan).
- Alert & otomasi: histeresis 0,5 °C / 2 %, dedup alert `(kumbung, kind)` belum
  ack, re-alert maksimal 1×/60 menit, auto-resolve `schedule_missed` saat
  laporan eksekusi telat tiba; Celery beat `iot.tasks.run_watchdog` (timeout
  command >5 mnt + durasi+5 mnt, slot terlewat grace 2 jam, `controller_missing`,
  `device_offline` >15 mnt dengan `last_seen_at` non-NULL) dan
  `iot.tasks.cleanup_readings` (retensi 90 hari pukul 03:00 Asia/Jakarta).
  Compose menambah service `worker` dan `beat` (Redis + PostgreSQL).
- UI `/iot/` (add-on `iot`, grup sidebar "Monitor IoT", tab modul, panel
  "Perlu perhatian" + badge notifikasi, audit otomatis): dashboard kartu
  Kumbung (pembacaan+status ambang, status controller, jadwal hari ini,
  eksekusi terakhir, alert terbuka, kontrol cepat 5/15/30 mnt + bebas),
  halaman perangkat (token mentah tampil sekali saat create/rotasi), panel
  Kumbung (ambang, CRUD jadwal, kontrol manual, riwayat eksekusi), dan riwayat
  perintah (filter Kumbung/status/tanggal, catatan hasil expandable).
- Peran: owner/admin/manager untuk operasional; owner/admin saja untuk registry
  perangkat (create, rotasi token, toggle aktif). Fitur mati → 403 verbatim
  `"Fitur Monitor IoT belum aktif untuk tenant ini."`
- Kontrak perangkat dan tanggung jawab firmware (NTP + free-running clock,
  cache jadwal flash, katup default tertutup, jeda 30 mnt, antrean+retry,
  prioritas override cloud, tombol fisik) didokumentasikan di `docs/IOT.md`.
- ~172 tes IoT (model, auth, alert, ingest, jadwal/eksekusi, command, API,
  watchdog/retensi, form, view, navigasi); seluruh suite 1166 tes lulus,
  `ruff check .` bersih, `manage.py check` dan `makemigrations --check` bersih,
  tanpa kelas CSS baru/kenaikan `STATIC_VERSION`.

Yang ditambahkan pada Resep bahan per tahapan Produksi Baglog:

- Model `StageMaterialRecipe` → `StageMaterialRecipeVersion`
  (`standard_baglog_count`) → `StageMaterialRecipeLine` dengan discriminator
  `stage` (LOGGING/INOCULATION); FK referensi nullable di `BaglogLogging` dan
  `InoculationRun` untuk jejakHistory (migrasi `production/0009`).
- Konsumsi bahan otomatis: `create_baglog_logging`/`create_inoculation_run`
  menerima `recipe_version`; bila baris bahan kosong, konsumsi dihitung
  `takaran × baglog / standard_baglog_count` (kuantisasi 4 desimal; baris yang
  membulat ke 0 ditolak dengan pesan jelas). Baris manual tetap mendahului
  resep; tanpa resep perilaku lama tidak berubah.
- Form Logging/Inokulasi: select resep (versi terbaru aktif) + prefill JS
  (`initializeStageRecipePickers`; basis = input baglog Logging / total baglog
  alokasi Inokulasi); baris tetap editable; fallback server tanpa JS.
- Halaman **Pengaturan → Resep Bahan** (`/produksi/resep-bahan/`): tab Mixing
  (model/URL existing), Logging, Inokulasi (CRUD resep + versi baru + toggle);
  tab hanya tampil saat sub-feature tahapannya aktif; item nav grup
  "Pengaturan". Tombol di halaman Mixing kini menaut ke halaman tersebut.
- 34 tes regresi (`production/tests/test_stage_recipes.py`): model, skala
  (termasuk pecahan dan skala-nol), service, form/view, gating peran/feature,
  nav, dan penautan halaman Mixing.

## Tahap berikutnya

Urutan yang disepakati: **UI per modul dulu, kemudian backend/API**.

1. ~~Modul identitas & tenant melalui UI~~ (selesai).
2. ~~Theme engine UI~~ (selesai — rincian di `docs/TEMA-UI.md`).
3. ~~Modul inventori & keuangan inti~~ (selesai).
4. ~~UI Produksi Baglog (Mixing, Logging, Sterilisasi, Inokulasi)~~ (selesai).
5. ~~Overhead Produksi dan Laporan HPP~~ (selesai); ~~Penjualan Order-to-Cash tahap baglog~~ (selesai); ~~Penjualan bibit dan bahan baku tahap 2~~ (selesai); ~~Portal Mitra dan Catatan Panen~~ (selesai); ~~Platform admin lanjutan (siklus langganan, add-on bertanggal/harga, detail tenant)~~ (selesai); jamur segar menunggu desain stok/HPP panen; lanjut ke Modul `reporting` (tahap 6).
6. Modul `reporting`: ~~rekap operasional produksi/stok/panen + ekspor PDF/Excel, ekspor Laporan Penjualan PDF/Excel, kartu Hasil kumbung di dashboard~~ (selesai); sisa: ekspor PDF/Excel laporan keuangan dan rekap Jamur Segar setelah desain stok/HPP panen.
7. ~~Modul `hr`: pekerja, absensi BYOD, koreksi, kasbon, payroll (PPh 21/BPJS opsional).~~ (selesai — rincian di bawah).
8. ~~Modul `iot`: perangkat kumbung, ingest sensor, alert, jadwal penyiraman + override~~ (selesai — rincian di bawah dan `docs/IOT.md`).
9. Backend/API per modul di `/api/v1/`.
10. ~~Tindak lanjut UI/UX Fase 0–1 (Fase 2)~~ (selesai — lihat
    `docs/superpowers/plans/2027-01-01-fase-2-ui-ux.md`): konsolidasi duplikasi
    CSS, pesan sukses konkret HR/IoT/inventori/produksi, auto-submit filter +
    urutan prioritas kasbon/pesanan, aksi per baris + CTA empty state, modul
    metrik UX teruji (`window.HifaUxMetrics.summary()`), dan audit browser
    responsif 60 pemeriksaan tanpa overflow. Sisa: backend DRY/API dan
    reporting (ekspor PDF/Excel laporan keuangan; rekap Jamur Segar menunggu
    desain stok/HPP panen).

## Backlog lanjutan Theme engine

- Sinkronisasi tema ke profil pengguna/tenant di database melalui API (saat ini
  `localStorage` per browser).
- Tema khusus cetak/PDF (saat ini PDF memakai tema default).
- Pratinjau tema untuk halaman publik/auth bila diperlukan.
