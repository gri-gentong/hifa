# Desain Ringkas: Filter Panel Tanpa Intro Di Dalam Panel

Tanggal: 2026-12-23
Status: Disetujui

## Intent dan alasan

Di 22 halaman, `.filter-panel__intro` berada di dalam `.filter-panel` bersama
`.filter-form`. Pada layar lebar `.filter-panel` membagi ruang antara intro dan
form, sehingga kontrol filter mudah turun baris. Memindahkan intro ke luar
panel memberi form lebar penuh agar seluruh kontrol filter dapat tampil
sejajar.

## Goals

- `.filter-panel__intro` berada di luar `<section class="filter-panel">` pada
  semua halaman yang memakainya, termasuk Bagan Akun (COA).
- Panel filter hanya berisi `.filter-form`.
- Kontrol di dalam `.filter-form` rata kiri dan memakai lebar penuh panel;
  tetap wrap otomatis di layar sempit tanpa overflow horizontal.
- Jarak vertikal antarbagian tetap konsisten: intro memakai margin bawah, dan
  margin atas `mt-6` yang semula di panel dipindah ke intro pada halaman yang
  memerlukannya.

## Non-goals

- Tidak mengubah teks judul/deskripsi filter, field filter, aksi Reset/Terapkan,
  perilaku query GET, atau alignment `.filter-form` di luar `.filter-panel`.
- Tidak membuat partial baru untuk intro filter; markup yang ada dipindahkan.
- Tidak mengubah tabel, kartu, navigasi, atau komponen UI lain.

## Pendekatan

- **Tetap di dalam panel**: tidak memenuhi permintaan karena form tetap berbagi
  ruang dengan intro.
- **Intro di luar panel, CSS panel disederhanakan (dipilih)**: perubahan
  minimal, memberi form lebar penuh, dan mempertahankan gaya visual panel.
- **Partial intro bersama**: mengurangi duplikasi markup, tetapi menambah
  lapisan abstraksi untuk perubahan mekanis dan memperbesar risiko regresi.

## Perubahan

- Pindahkan blok `<div class="filter-panel__intro">...</div>` ke tepat sebelum
  `<section class="filter-panel...">` di setiap template terkait.
- Pindahkan kelas `mt-6` dari section panel ke elemen intro pada halaman yang
  memakainya; section panel menjadi `class="filter-panel"`.
- CSS: `.filter-panel__intro` mendapat `margin-bottom: 0.75rem`; `.filter-panel`
  menjadi kontainer blok tanpa layout dua kolom; `.filter-panel .filter-form`
  pada breakpoint `≥640px` memakai `width: 100%` dan
  `justify-content: flex-start`. Filter `.filter-form` di luar panel (mis.
  filter riwayat mutasi di Persediaan Bahan) tetap rata kanan seperti semula.
- Tes kontrak markup memastikan setiap template yang memakai
  `.filter-panel__intro` menempatkannya di luar `.filter-panel`, dan tes
  halaman yang ada disesuaikan dengan kelas panel baru.
- Dokumentasi `docs/KOMPONEN-UI.md` diperbarui, CSS dibangun ulang, dan
  `STATIC_VERSION` dinaikkan.

## Verifikasi

Jalankan seluruh tes pytest, tes theme/JS, `ruff`, `manage.py check`,
`makemigrations --check --dry-run`, `npm run build:css`, dan `git diff --check`.
