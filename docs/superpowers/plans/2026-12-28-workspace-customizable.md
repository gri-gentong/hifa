# Sistem Visual FL Studio-Inspired dan Workspace Hifa

## Tujuan

Menerapkan bahasa visual FL Studio-inspired ke seluruh UI Hifa melalui token tema
global light/dark, lalu menyelesaikan dashboard workspace yang dapat diatur
pengguna. Gunakan graphite berlapis, orange untuk aksi/fokus, accent cyan, serta
warna status yang terpisah. Hasil tetap terasa sebagai ERP Hifa dan memakai
istilah, ikon, data, serta alur operasional budidaya jamur milik Hifa.

## Prinsip Desain

- Ambil prinsip visual, bukan menyalin layar atau aset FL Studio secara persis.
- Gunakan palet terpusat sebagai token Theme Engine; jangan menyebar nilai warna
  hardcoded ke template.
- Terapkan pada workspace, halaman publik, autentikasi, formulir, tabel, dialog,
  navigasi, dan laporan melalui token semantik, bukan override per halaman.
- Pasangan light/dark memakai palet yang sama: kanvas terang netral saat light,
  graphite/slate berlapis saat dark, garis netral yang terbaca, dan orange hangat
  sebagai primary.
- Gunakan warna pendamping secara fungsional: teal/cyan untuk informasi,
  hijau untuk kondisi baik, amber untuk perhatian, merah untuk exception.
  Warna tidak boleh menjadi satu-satunya pembawa makna; label dan ikon tetap ada.
- Jaga teks utama dan sekunder tetap terbaca dengan kontras WCAG AA. Hormati
  `prefers-reduced-motion`.
- Panel ERP tetap ringkas dan mudah dipindai; jangan meniru kepadatan knob,
  waveform, atau kontrol audio yang tidak relevan.
- Tata letak harus responsif dan tetap dapat digunakan dengan keyboard, mouse,
  dan layar sentuh.

## Tahapan Implementasi

### Tahap 1: Token dan sistem visual global

- Perbarui seed palet default `forest` di `static/js/theme/presets.js` menjadi
  Hifa Command graphite/orange untuk dark dan neutral/orange untuk light;
  pertahankan accent cyan dan seed semantik status.
- Sinkronkan fallback `static/css/theme/tokens.css` dari hasil Theme Engine,
  bump cache key boot tema, dan cache-bust asset CSS/JS.
- Perbarui brand utility, favicon, landing token bridge, serta dokumen desain agar
  semua halaman memakai sistem warna global yang sama. Pertahankan palet lain
  dan kemampuan memilih tema di Theme Studio.
- Verifikasi kontras WCAG AA pada kedua skema dan seluruh palet; tidak menambah
  warna hardcoded per template.

### Tahap 2: Dashboard sebagai workspace panel

- Pertahankan panel yang sudah tersedia: Sinyal, Perlu perhatian, Persetujuan,
  Alur produksi, dan Aksi cepat; panel hanya muncul bila data/fitur/peran
  mengizinkannya.
- Tampilkan panel di grid kerja dengan hierarki jelas: antrean penting lebih
  menonjol, panel pendamping memakai lebar yang sesuai, dan ukuran layar kecil
  kembali menjadi satu kolom.
- Beri setiap panel header yang konsisten, label yang ringkas, dan akses cepat ke
  halaman modul terkait.
- Pertahankan batas data tenant dan jangan menambah query atau mengubah aturan
  otorisasi hanya demi tampilan.

### Tahap 3: Kustomisasi layout

- Sediakan dialog pengaturan workspace untuk menampilkan/menyembunyikan panel,
  mengubah urutan, dan mengembalikan tata letak awal.
- Simpan preferensi di browser dengan key berversi dan scoped per user; validasi
  nilai tersimpan terhadap panel yang tersedia bagi role/fitur saat ini.
- Perubahan harus langsung tampak tanpa reload. Saat panel disembunyikan, panel
  lain mengisi ruang grid secara alami.
- Label kontrol, status checkbox, urutan, tombol reset, dan fokus dialog harus
  jelas untuk keyboard/screen reader.

### Tahap 4: Verifikasi visual dan regresi

- Periksa dashboard pada desktop, tablet, dan mobile: tidak ada panel terpotong,
  overlap, atau horizontal overflow.
- Uji visibility, urutan, reset, persistensi setelah reload, data state kosong,
  serta perubahan role/feature yang mengurangi jumlah panel.
- Pastikan global palette tampil konsisten pada landing, autentikasi, shell,
  workspace, dan halaman modul; pastikan palet alternatif Theme Studio tetap
  mengubah seluruh token semantik.
- Jalankan `.venv/bin/pytest -q`, `.venv/bin/ruff check .`,
  `.venv/bin/python manage.py check`,
  `.venv/bin/python manage.py makemigrations --check --dry-run`,
  `npm run test:theme`, dan `npm run test:js`.

## Cakupan Saat Ini

Dashboard panel dan kontrol layout pada branch ini sudah memiliki struktur awal:

- Panel attention, approvals, production, dan quick actions memiliki ID stabil.
- Dialog menyediakan visibility toggle, tombol urut naik/turun, dan reset.
- Preferensi disimpan per user di `localStorage`.

Palet global FL Studio-inspired sudah diterapkan lewat preset `forest`, fallback
token light/dark, cache theme boot baru, dan landing token bridge. Dashboard
panel tetap menjadi area pertama yang menerima layout workspace customizable.

## Batasan

- Tidak ada migrasi database, endpoint API, dependency UI baru, atau perubahan
  aturan gating/otorisasi.
- Naikkan cache key/version hanya saat asset atau hasil token theme berubah agar
  pengguna tidak memakai CSS/controller lama.
- Jangan mengubah `.env`, modul penjualan, atau data operasional.
- Jangan commit atau push sebagai bagian dari tahap desain kecuali diminta.
