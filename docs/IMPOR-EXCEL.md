# Impor dan Ekspor Excel Persediaan Bahan

Fitur ini melengkapi modul inventori (`stock-material`) dengan alur Excel
end-to-end untuk bahan: unduh template, unggah pratinjau tervalidasi, konfirmasi
atomik, unduh laporan error, ekspor daftar bahan sesuai filter, dan riwayat impor.

## 1. Hak akses dan gating

- Modul mengikuti gating fitur `stock-material`.
- Unduh template dan ekspor Excel boleh dilakukan semua anggota tenant yang
  memiliki akses fitur persediaan.
- Halaman impor, unggah pratinjau, konfirmasi, dan laporan error hanya untuk
  peran owner/admin/manager (`inventory_manager_required`).
- Seluruh query dibatasi ke `request.tenant`.

## 2. Alur pengguna

1. Buka **Persediaan Bahan → Impor Excel** (tombol sekunder di samping
   `Ekspor Excel` dan `Tambah material`).
2. Unduh template `.xlsx` yang memuat kategori, satuan aktif tenant, dan dropdown
   validasi.
3. Unggah file `.xlsx` dan pilih mode impor. Server menampilkan pratinjau per
   baris tanpa menyimpan bahan, saldo, mutasi, akun, atau riwayat impor.
   Pratinjau disimpan sebagai token bertanda tangan di session (berlaku 30 menit,
   terikat tenant + pengguna + mode).
4. Bila ada baris error: tabel menampilkan badge `Error` beserta pesan, tombol
   **Unduh laporan error** tersedia, dan konfirmasi diblokir. Pengguna dapat
   mencentang filter “Hanya tampilkan baris bermasalah”.
5. Bila semua baris valid: tombol **Impor N bahan** membuka dialog konfirmasi.
   Setelah dikonfirmasi, semua baris disimpan dalam satu transaksi
   `transaction.atomic()`; bila satu baris gagal, seluruh impor dibatalkan.
   Token session dihapus setelah konfirmasi.
6. Riwayat 10 impor terakhir yang berhasil ditampilkan di bagian bawah halaman.

## 3. Template workbook

Sheet:

- **Bahan** — kolom wajib (nama harus sama persis):
  `Nama Material`, `Kategori`, `Penggunaan`, `Fase Produksi`, `Satuan`,
  `Stok Minimum`, `Harga per Unit`, `Stok Awal`, `Material Aktif`.
- **Referensi** — label kategori, penggunaan, fase produksi, delapan satuan
  baku tenant (`Kg`, `Pcs`, `Pack`, `Liter`, `Sak`, `Paket`, `Tabung`,
  `Meter`), dan nilai aktif (`Ya`/`Tidak`), dipakai sebagai sumber dropdown.
- **Petunjuk** — ringkasan aturan pengisian.

Workbook memakai header berwarna, freeze panes `A2`, autofilter, lebar kolom,
dan data validation dropdown (defined name API openpyxl 3.1).

## 4. Aturan validasi

- File harus `.xlsx`, maksimal 5 MB, maksimal 1.000 baris data (baris kosong
  dilewati).
- Header harus persis sesuai template; sheet `Bahan` dicari lebih dulu. Template
lama tanpa kolom Penggunaan/Fase Produksi ditolak dan perlu diunduh ulang.
- Nama wajib, maksimal 120 karakter, unik per tenant dan unik di dalam file
  (case-insensitive). Nama duplikat ditandai pada baris terkait.
- Kategori menerima label (`Bahan baku`, `Kemasan`, `Bahan pendukung`,
  `Energi/bahan bakar`, `Lainnya`) atau kodenya.
- Satuan hanya menerima delapan satuan baku tenant: `Kg`, `Pcs`, `Pack`,
  `Liter`, `Sak`, `Paket`, `Tabung`, atau `Meter` (label maupun kodenya,
  case-insensitive). Satuan lama di luar daftar tersebut dinonaktifkan atau
  dibersihkan otomatis; satuan baku disiapkan otomatis saat tenant/migrasi
  database tanpa menunggu menu persediaan dibuka.
- **Penggunaan** (`Baglog`, `Bibit`, `Keduanya`) dan **Fase Produksi**
  (`Mixing`, `Logging`, `Sterilisasi`, `Inokulasi`, `Semua Fase`) menandai
  modul dan tahap Produksi Baglog yang memakai bahan; dipakai untuk menyaring
  pilihan bahan di tahap produksi. Nilai kosong dianggap `Baglog` dan
  `Semua Fase`.
- `Stok Minimum`, `Harga per Unit`, `Stok Awal` menerima angka Excel maupun
  format Indonesia (`1.234,5`, `10.000`, `0,5`) dan harus `>= 0`. Batas digit
  mengikuti field model: stok 15 digit/4 desimal, harga 19 digit/4 desimal.
  Boolean dan angka tak terbatas/negatif ditolak.
- `Material Aktif` menerima `Ya`/`Tidak` (juga `1`/`0`, `true`/`false`, kosong
  berarti `Ya`).
- Bahan nonaktif tidak boleh memiliki stok awal.

## 5. Mode impor

### Tambah bahan baru (default)

- Membuat bahan baru; nama yang sudah ada di tenant ditandai error.

### Perbarui yang sudah ada & tambah baru (upsert)

- Nama yang sudah ada diperbarui: kategori, penggunaan, fase produksi, stok
  minimum, harga acuan, status aktif, dan satuan (satuan hanya boleh diganti
  bila bahan belum memiliki mutasi stok dan saldo nol).
- Stok awal untuk bahan lama ditolak dan diarahkan ke menu Mutasi.
- Nama baru dibuat seperti mode tambah.

### Stok awal

Stok awal bahan baru dicatat melalui `post_material_movement(kind=OPENING)` agar
perhitungan biaya rata-rata tertimbang dan jurnal persediaan (bila fitur
`finance` aktif) konsisten. Pratinjau melakukan preflight kesiapan buku besar
tanpa meninggalkan perubahan database: bila buku besar gagal disiapkan, baris
yang memerlukan stok awal diberi error dan konfirmasi diblokir.

## 6. Laporan error

Tombol **Unduh laporan error** menghasilkan `.xlsx` berisi seluruh baris
pratinjau ditambah kolom `Status` dan `Error` (gabungan pesan error per baris).
Kolom teks dibersihkan dari formula injection dengan awalan tanda kutip untuk
nilai yang diawali `=`, `+`, `-`, `@`, tab, atau carriage return.

## 7. Ekspor persediaan

- Tombol **Ekspor Excel** di halaman Persediaan Bahan mengunduh
  `persediaan-bahan-YYYYMMDD.xlsx`.
- Kolom laporan: `Nama Material`, `Kategori`, `Penggunaan`, `Fase Produksi`,
  `Satuan`, `Stok Minimum`, `Harga per Unit`, `Stok Tersedia`,
  `Nilai Persediaan`, `Material Aktif`.
- Ekspor menghormati filter aktif `q` (pencarian nama), `stock=low` (perlu
  restock), `penggunaan`, dan `fase`; tautan ekspor di halaman mempertahankan
  query tersebut.
- Sel teks disanitasi terhadap formula injection.

## 8. Implementasi

- `core/excel.py` — utilitas bersama: sanitasi teks sel, header berwarna,
  lebar kolom, freeze panes, autofilter.
- `inventory/material_excel.py` — pembuatan template, parser validasi/pratinjau,
  token pratinjau (`django.core.signing`), konfirmasi atomik create/upsert,
  ekspor, laporan error.
- `inventory/models.py` + migrasi `inventory/0002_materialimportbatch.py` —
  model `MaterialImportBatch` untuk riwayat impor; kolom `Material.usage` dan
  `Material.production_phase` (migrasi `inventory/0003_material_usage_phase.py`).
- `inventory/forms.py` — `MaterialImportForm` (file + mode).
- `inventory/views.py` & `inventory/urls.py` — nama route:
  `material-import`, `material-import-template`, `material-import-confirm`,
  `material-import-error`, `material-export`.
- `inventory/templates/inventory/material_import.html` — halaman impor;
  `inventory/templates/inventory/materials.html` — tombol ekspor/impor;
  `static/js/app.js` — filter baris error sisi klien.
- Tidak menambah dependensi; memakai `openpyxl>=3.1.5,<3.2` yang sudah ada.

## 9. Verifikasi

- Tes layanan dan tampilan di `inventory/tests/test_material_excel.py`
  mencakup template/dropdown, pratinjau tanpa menulis data (termasuk preflight
  buku besar), validasi lokal/desimal/batas, validasi Penggunaan/Fase Produksi
  dan nilai default, kedua mode impor, aturan satuan dan stok awal, rollback
  atomik, token kedaluwarsa/tenant lain/token lama, ekspor + filter + sanitasi
  formula, laporan error, riwayat 10 terakhir, hak akses, dan gating fitur.
- Audit Playwright 390px untuk halaman bahan dan impor (kosong, pratinjau error,
  pratinjau valid, dialog konfirmasi, hasil impor, riwayat) lolos tanpa overflow
  horizontal.
