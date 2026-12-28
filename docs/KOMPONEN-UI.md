# Konvensi Komponen UI Hifa

Dokumen ini merangkum kerangka CTA, komponen bersama, dan pola **Hifa Ledger**
yang dipakai halaman workspace Hifa (beranda, inventori, produksi, keuangan,
pengaturan, dan admin platform). Kontrak desain lengkap ada di
[`docs/DESIGN.md`](DESIGN.md); token warna/radius mengikuti theme engine (lihat
[`docs/TEMA-UI.md`](TEMA-UI.md)). Jangan memakai warna hardcoded untuk status
atau aksi.

## Fondasi Hifa Ledger

- **Tipografi**: Plus Jakarta Sans di-host lokal dari `static/fonts/` dan
  dipasang lewat `@font-face` di `static/css/input.css`. Tidak boleh ada teks
  di bawah 12px (`text-xs` adalah batas minimum); ganti kelas `text-[9px]`,
  `text-[10px]`, `text-[11px]` dengan `text-xs`.
- **Angka & kode record**: angka memakai `font-variant-numeric: tabular-nums`
  (kelas `.tabular` atau `.data-table`); nomor batch/lot/jurnal memakai
  `.font-mono`/`.record-code` agar terbaca sebagai buku besar.
- **Kepadatan**: `<body>` memakai salah satu kelas `.density-compact`,
  `.density-standard` (default shell), atau `.density-field`. Kelas ini
  mengatur padding baris tabel dan tinggi kontrol lewat variabel
  `--ledger-row-padding-y` dan `--ledger-control-min-h`. Di tablet,
  `density-field` aktif otomatis lewat `@media (pointer: coarse)`.
- **Warna**: kanvas hangat-netral, hijau hutan primer, amber panen aksen,
  border tipis, dan bayangan minimal. Status selalu memakai ikon + label, bukan
  warna saja.
- **Tema**: Theme Studio (`/settings/theme/`) adalah kustomisasi lanjutan;
  identitas utama tetap Hifa Ledger. Palet, skema terang/gelap, dan kontras
  tinggi didukung tanpa mengganti pola kerja.

## Tier perangkat

Hifa Ledger hanya dikontrak untuk **desktop dan tablet** (rincian di
[`docs/DESIGN.md`](DESIGN.md) §4 dan §11):

| Tier | Lebar | Perlakuan |
| --- | ---: | --- |
| Desktop | ≥1024px | Referensi utama; sidebar 16rem atau rail 76px (`.sidebar-mini`). |
| Tablet | 640–1023px | Target kedua; sidebar rail ikon tetap, tabel tetap tabel, form 2 kolom, kontrol 44px. |
| di luar kontrak | <640px | Tidak diaudit; ponsel memakai aplikasi Android native. |

- Aturan `@media (max-width: 639px)` dan `(max-width: 767px)` yang masih ada
  di `static/css/input.css` adalah sisa tier ponsel; jangan menjadikannya
  rujukan audit.
- Audit lebar memakai 1440/1024 dan 820/744, bukan 390.

## Struktur halaman standar

Urutan elemen dari atas ke bawah:

1. **Page header** — konteks halaman: eyebrow, judul, deskripsi singkat, dan
   status opsional. Gunakan partial `tenancy/partials/page_header.html`.
2. **Module tabs** — navigasi antar-subhalaman modul. Gunakan partial
   `tenancy/partials/module_tabs.html` (`module='inventory'|'production'|'finance'|'settings'|'platform'`)
   atau `report_tabs.html` untuk sub-tab laporan keuangan.
3. **Action bar** — aksi halaman langsung di bawah tab, memakai `.page-actions`.
   Maksimal **satu** `.btn-primary` per halaman (footer modal dikecualikan).
   Aksi kembali/alternatif memakai `.btn-secondary` atau `.btn-ghost`.
   Beranda memakai blok **Aksi cepat** (`[data-home-quick-actions]`), bukan
   `.page-actions`.
4. **Konten** — pilih arketipe yang sesuai: Cockpit (SignalStrip + panel
   ringkasan), List Workbench (tabel ledger + filter), Object Page (detail +
   Jejak Batch), Pipeline Board (tahap + antrean), Form Page/Wizard, Report
   Explorer, atau Settings.
5. **Danger zone** — aksi destruktif (mis. hapus draft) diletakkan di bagian
   bawah konten halaman detail memakai `.danger-zone`, bukan di header.
6. **Footer** (opsional).

## SignalStrip

SignalStrip adalah strip 3–5 sinyal prioritas yang menggantikan deretan kartu
KPI. Markup ada di `tenancy/templates/tenancy/partials/signal_strip.html`
dengan kelas `.signal-strip`; setiap sinyal memakai `.signal-item` dan tone
`.signal-item--attention` (perlu tindakan), `.signal-item--ok`,
`.signal-item--info`, atau netral. Setiap item berisi ikon, label, nilai
tabular, detail singkat, dan tautan tindakan. Jangan memakai `metric-card` di
beranda.

Untuk ringkasan metrik halaman workspace, bungkus include
`tenancy/partials/metric.html` di dalam `<section class="signal-strip">`.
Partial tersebut merender satu `.signal-item` dan mendukung `is_currency=True`
untuk rupiah, `is_text=True` untuk nilai non-angka, serta `unit` dan
`status_label`. Jangan lagi membungkus include `metric.html` dengan grid kartu
atau `metric-card`.

## Jejak Batch

Jejak Batch adalah rel jejak lima tahap produksi: **Mixing → Logging →
Sterilisasi → Inokulasi → Lot**. Markup memakai `.trace-rail`, setiap tahap
`.trace-step` dengan `data-trace-stage` bernilai `mixing`, `logging`,
`sterilization`, `inoculation`, atau `lot`, serta status `.trace-step--done`,
`--active`, `--blocked`, atau `--upcoming`. Rel ini menampilkan nomor record
dari tiap tahap (monospace) agar asal-usul lot dapat ditelusuri.

## Pipeline Board

Pipeline Board menampilkan tahap produksi sebagai lane `.pipeline-lane` di
dalam `.pipeline-board`. Lane berisi judul tahap, nomor langkah monospace, dua
statistik ringkas (volume dan antrean), status, dan tautan buka. Lane dengan
antrean yang perlu ditangani memakai `.pipeline-lane--attention`. Hanya tahap
yang fiturnya aktif pada tenant yang dirender.

## Ledger Workbench

- Tabel data memakai `.table-wrap` dan `.data-table` di dalam panel
  `.ledger-panel`; header tabel sticky, padding mengikuti densitas, dan angka
  rata kanan dengan `tabular-nums`.
- Panel berjudul memakai `.ledger-panel__header` (eyebrow, judul, deskripsi)
  dan `.ledger-panel__body`; tautan aksi memakai `.ledger-panel__link`.
- Ringkasan pasangan label–nilai memakai `.stat-list`.
- Badge status memakai `.status-badge` beserta varian
  `.status-badge--success|warning|danger|info` dan selalu menyertakan ikon +
  label teks. Gunakan partial
  `tenancy/partials/status_badge.html` dengan konteks `tone`, `icon`, dan
  `label`; jangan menulis pill warna hardcoded seperti `bg-emerald-50` atau
  `text-rose-700`.
- `.table-wrap` di dalam `.ledger-panel` tidak menambah border ganda; panel
  menjadi bingkai tunggal untuk header dan tabel.

## Aturan CTA

- Satu halaman = satu aksi utama (`.btn-primary`). Bila halaman detail memiliki
  aksi utama proses (mis. Terima barang, Posting jurnal), tombol kembali menjadi
  sekunder.
- Tombol sekunder pada `.page-actions` membungkus baris (`flex-wrap`) tanpa
  overflow. Aturan tombol primary melebar penuh hanya berlaku di bawah 640px
  (di luar kontrak) dan tidak perlu ditiru halaman baru.
- Tombol aksi di dalam tabel atau modal memakai `.btn-sm` agar kepadatan visual
  konsisten.
- Tombol tambah baris (`data-add-line`) pada repeater modal diletakkan di bawah
  kiri daftar baris memakai partial `tenancy/partials/repeater_add_button.html`
  agar tetap dekat saat baris menumpuk.
- Aksi destruktif seperti `Hapus draft` hanya muncul di `.danger-zone` halaman
  detail dan tetap membuka modal konfirmasi.

## Proporsi formulir

Pilih wadah sesuai kompleksitas, jangan menjadikan semua formulir modal:

| Kompleksitas | Wadah |
| --- | --- |
| 1–4 field / konfirmasi | Modal 420–480px (`<dialog>`) |
| 5–12 field / edit kontekstual | Drawer kanan 480–640px |
| Dokumen multi-baris (repeater) / multi-tahap | Halaman penuh (Form Page/Wizard) |
| Edit cepat yang aman | Inline |
| Filter | Toolbar / panel filter |

- Wadah ditulis eksplisit di template. Jangan mengandalkan pembungkus modal
  otomatis berbasis JavaScript; `data-no-modal` hanya untuk pengecualian, bukan
  cara memilih halaman penuh.
- Varian yang tersedia: `.mp-form-dialog` (900px), `--compact` (640px),
  `--wide` (1040px). Varian 420–480px dan drawer belum ada; jangan mengklaim
  keduanya sebagai konvensi yang sudah berlaku.
- Form berisi baris bertambah (`data-line-repeater`, mis. pembelian bahan,
  bibit) wajib halaman penuh, bukan modal lebar.
- Satu halaman memakai satu `<dialog>` bersama per fungsi (isi via `data-*`
  atau HTMX); jangan merender dialog per baris tabel.
- Dialog memakai `aria-labelledby` dan `aria-describedby` (kalimat dampak),
  meringkas error di atas body sebagai tautan ke field, menampilkan state
  memproses pada tombol submit, dan mengonfirmasi perubahan belum tersimpan.
- Fokus kembali ke pemicu setelah dialog ditutup.

## Module tabs

| Modul | Tab |
| --- | --- |
| Inventori | Persediaan · Mutasi · Pemasok · Pembelian |
| Keuangan | Ringkasan · Jurnal · Bagan Akun · Saldo Awal · Laporan |
| Laporan keuangan | Neraca Saldo · Laba Rugi · Neraca · Buku Besar |
| Pengaturan | Pengguna · Riwayat Perubahan · Tema Tampilan |
| Platform | Admin Tenant · Paket Langganan · Katalog Fitur |

`.module-tabs` memakai `overflow-x: auto` dan `max-width: 100%` sehingga dapat
digeser horizontal pada lebar tablet tanpa menimbulkan overflow pada `<body>`.
Tab aktif ditandai `aria-current="page"` dan kelas `.module-tabs__link--active`.
Navigasi sidebar hanya menampilkan modul yang benar-benar tersedia pada paket
tenant.

## Filter panel

- Tempatkan judul/deskripsi (`.filter-panel__intro`) di luar dan tepat di atas
  `.filter-panel`; pindahkan `mt-6` ke intro bila panel sebelumnya memakai
  `mt-6`. Panel hanya membungkus form `.filter-form`, dengan kontrol rata kiri
  dan lebar penuh panel agar dapat sejajar; form tetap wrap di layar sempit.
- `.filter-form` di luar `.filter-panel` (mis. filter riwayat mutasi) tetap
  rata kanan pada desktop.
- Tombol submit filter distandarkan berlabel **Terapkan** (`.btn-secondary`);
  bila ada filter aktif, sediakan tautan **Reset** (`.btn-ghost`) ke path dasar.
- Jangan menaruh tombol aksi utama (tambah/catat/buat) di dalam filter panel;
  pindahkan ke `.page-actions`.
- Filter kedua di halaman yang sama (mis. filter jenis mutasi di halaman
  persediaan) tetap memakai `.filter-form` dan label **Terapkan**.

## Aksesibilitas

- Fokus terlihat memakai `focus-visible` ring/outline pada semua kontrol.
- Mode kontras tinggi (`prefers-contrast: more`) memperkuat border panel,
  tabel, dan lane yang perlu perhatian; `prefers-reduced-motion` mematikan
  transisi dekoratif.
- Status tidak boleh bergantung pada warna saja; sertakan ikon dan label.
- Jangan menurunkan ukuran teks di bawah 12px.

## Empty state & danger zone

- Keadaan kosong di dalam tabel atau kartu memakai partial
  `tenancy/partials/empty_state.html` dengan `title`, `description`, dan
  opsional satu CTA (`action_label`, `action_url_name`, `action_class`).
- Danger zone memakai partial `tenancy/partials/danger_zone.html` dengan
  `title`, `description`, `button_label`, dan `modal_id` yang sesuai dengan
  `<dialog>` konfirmasi di halaman tersebut.

## Pola shell, pencarian, dan alur proses

- **Sidebar alur kerja & context bar** dirender dari `nav_groups`, `context_bar`,
  dan `command_actions` (`tenancy/context_processors.py`). Sidebar memakai
  `.nav-workflow-group`, context bar memakai `.context-bar*`.
- **Command palette** (`[data-command-palette]`) adalah dialog accessible dengan
  pencarian `GET /search/?q=`, navigasi keyboard, state loading/empty/error, dan
  shortcut `Ctrl/Cmd+K`.
- **Beranda per peran** memakai SignalStrip, `.ledger-panel`, `status_badge.html`,
  serta bagian "Perlu perhatian", "Persetujuan", "Alur produksi", dan "Aksi cepat".
- **Dokumen & workbench** memakai `.status-path`, `.filter-details` untuk filter
  lanjutan, `.row-menu` untuk aksi baris `…`, dan `.record-table` yang berubah
  menjadi kartu berlabel hanya di bawah 744px (target: tablet tetap tabel).
- **Operator mode produksi** memakai `.operator-mode`, `.pipeline-lane--blocked`,
  `.pipeline-lane__blocked`, dan `.operator-toggle` untuk target sentuh lebih
  besar; Jejak Batch menampilkan reject, konsumsi bahan, dan tautan audit.
- **Keuangan** memakai `.journal-tabs` untuk Draft/Diposting/Dibalik, panel
  "Antrean posting", serta halaman Tutup Periode dengan form alasan wajib dan
  ringkasan dampak.

## Lokasi CSS & partial

- CSS dasar & komponen Hifa Ledger: `static/css/input.css` (`.page-header`,
  `.page-actions`, `.module-tabs`, `.filter-panel`, `.danger-zone`,
  `.empty-state`, `.btn-sm`, `.signal-strip`, `.pipeline-board`, `.trace-rail`,
  `.ledger-panel`, `.status-badge`, `.stat-list`, `.quick-action-list`,
  `.density-*`).
- Token tema: `static/css/theme/tokens.css` dan `static/css/theme/components.css`.
- Partial: `tenancy/templates/tenancy/partials/`:
  `page_header.html`, `module_tabs.html`, `report_tabs.html`,
  `signal_strip.html`, `metric.html`, `status_badge.html`, `empty_state.html`,
  `danger_zone.html`, `repeater_add_button.html`.

## Pengujian

- Kontrak markup dan fondasi Hifa Ledger diuji di
  `tenancy/tests/test_ui_components.py`, `production/tests/test_production_views.py`,
  `inventory/tests/test_inventory_views.py`, dan
  `finance/tests/test_finance_views.py`. Tes rollout menolak `metric-card`,
  `rounded-2xl`, dan warna status hardcoded pada template inventori, keuangan,
  pengaturan, platform, auth, serta produksi; status platform/produksi memakai
  `status_badge.html`.
- Setelah mengubah template atau CSS, jalankan `npm run build:css`, naikkan
  `STATIC_VERSION` di `config/settings.py` dan `.env`, lalu jalankan seluruh
  tes pytest serta audit Playwright pada 1440/1024 (desktop) dan 820/744
  (tablet). Lebar 390px tidak lagi menjadi kontrak web.
