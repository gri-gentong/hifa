# Konvensi Komponen UI Hifa

Dokumen ini merangkum kerangka CTA dan komponen bersama yang dipakai halaman
workspace Hifa (inventori, keuangan, pengaturan, dan admin platform). Token
warna/radius mengikuti theme engine (lihat `docs/TEMA-UI.md`); jangan memakai
warna hardcoded untuk status atau aksi.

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
4. **Konten** — kartu metrik, filter panel, tabel, atau detail.
5. **Danger zone** — aksi destruktif (mis. hapus draft) diletakkan di bagian
   bawah konten halaman detail memakai `.danger-zone`, bukan di header.
6. **Footer** (opsional).

## Aturan CTA

- Satu halaman = satu aksi utama (`.btn-primary`). Bila halaman detail memiliki
  aksi utama proses (mis. Terima barang, Posting jurnal), tombol kembali menjadi
  sekunder.
- Di mobile (< 640px), tombol primary pada `.page-actions` melebar penuh;
  tombol sekunder tetap membungkus baris (`flex-wrap`) tanpa overflow.
- Tombol aksi di dalam tabel atau modal memakai `.btn-sm` agar kepadatan visual
  konsisten.
- Tombol tambah baris (`data-add-line`) pada repeater modal diletakkan di bawah
  kiri daftar baris memakai partial `tenancy/partials/repeater_add_button.html`
  agar tetap dekat saat baris menumpuk.
- Aksi destruktif seperti `Hapus draft` hanya muncul di `.danger-zone` halaman
  detail dan tetap membuka modal konfirmasi.

## Module tabs

| Modul | Tab |
| --- | --- |
| Inventori | Persediaan · Mutasi · Pemasok · Pembelian |
| Keuangan | Ringkasan · Jurnal · Bagan Akun · Saldo Awal · Laporan |
| Laporan keuangan | Neraca Saldo · Laba Rugi · Neraca · Buku Besar |
| Pengaturan | Pengguna · Riwayat Perubahan · Tema Tampilan |
| Platform | Admin Tenant · Paket Langganan · Katalog Fitur |

`.module-tabs` memakai `overflow-x: auto` dan `max-width: 100%` sehingga dapat
digeser horizontal di layar 390px tanpa menimbulkan overflow pada `<body>`.
Tab aktif ditandai `aria-current="page"` dan kelas `.module-tabs__link--active`.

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

## Empty state & danger zone

- Keadaan kosong di dalam tabel atau kartu memakai partial
  `tenancy/partials/empty_state.html` dengan `title`, `description`, dan
  opsional satu CTA (`action_label`, `action_url_name`, `action_class`).
- Danger zone memakai partial `tenancy/partials/danger_zone.html` dengan
  `title`, `description`, `button_label`, dan `modal_id` yang sesuai dengan
  `<dialog>` konfirmasi di halaman tersebut.

## Lokasi CSS & partial

- CSS komponen: `static/css/input.css` (`.page-header`, `.page-actions`,
  `.module-tabs`, `.filter-panel`, `.danger-zone`, `.empty-state`, `.btn-sm`).
- Partial: `tenancy/templates/tenancy/partials/`:
  `page_header.html`, `module_tabs.html`, `report_tabs.html`,
  `empty_state.html`, `danger_zone.html`, `repeater_add_button.html`.

## Pengujian

- Kontrak markup diuji di `tenancy/tests/test_ui_components.py` dan
  `finance/tests/test_finance_views.py`.
- Setelah mengubah template atau CSS, jalankan `npm run build:css`, naikkan
  `STATIC_VERSION` di `config/settings.py` dan `.env`, lalu jalankan seluruh
  tes pytest serta audit Playwright 390px.
