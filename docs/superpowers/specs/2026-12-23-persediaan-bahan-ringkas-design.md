# Desain Ringkas: Persediaan Bahan — Ringkasan Bibit F0/F1/F2 dan Tabel Material Padat

Tanggal: 2026-12-23
Status: Menunggu persetujuan

## Intent dan alasan

Halaman Persediaan Bahan saat ini menampilkan satu kartu ringkasan bibit untuk
setiap kombinasi jenis jamur × filial. Jumlah kartu ikut bertambah setiap kali
jenis jamur ditambahkan di Pengaturan Usaha. Tabel daftar material juga memakai
10 kolom sehingga melebar dan memaksa scroll horizontal.

Tujuan perubahan:

- Ringkasan bibit disatukan menjadi tepat 3 kartu: F0, F1, dan F2, masing-masing
  memuat seluruh jenis jamur aktif dari Pengaturan Usaha.
- Tabel daftar material dibuat lebih ringkas, tetapi semua detail informasi
  tetap tersedia tanpa dihapus.

## Goals

- Tiga kartu bibit selalu berurutan F0, F1, F2 dan menampilkan semua jenis jamur
  aktif tenant, termasuk yang stoknya 0.
- Tabel material hanya menampilkan kolom inti sehingga nyaman dibaca tanpa
  scroll horizontal yang lebar.
- Detail yang tidak lagi tampil di kolom tabel tersedia lengkap lewat tombol
  **Detail** pada setiap baris material.
- Filter, pencarian, pagination, ekspor Excel, dan aksi yang sudah ada tetap
  berfungsi seperti sebelumnya.

## Non-goals

- Tidak menambah filial F3; sistem tetap memakai F0/F1/F2.
- Tidak mengubah model data, mutasi stok, atau logika bisnis persediaan.
- Tidak mengubah format ekspor/impor Excel atau API.

## Pendekatan yang dipertimbangkan

- **Opsi A — Tabel padat 4 kolom dengan detail di baris kedua**: semua detail
  terlihat langsung, tetapi baris menjadi lebih tinggi dan lebar tabel masih
  cukup besar.
- **Opsi B — Daftar kartu baris**: paling nyaman di layar sempit, tetapi kurang
  terasa sebagai tabel untuk membandingkan banyak item dan halaman menjadi
  panjang.
- **Opsi C — Tabel ringkas + panel detail (dipilih)**: tabel hanya memuat kolom
  inti; detail klasifikasi dan nilai dibuka lewat tombol **Detail**. Paling
  ringkas secara visual dan seluruh informasi tetap dapat diakses.

## Desain yang dipilih

### 1. Kartu ringkasan bibit F0/F1/F2

- `_bibit_summary(tenant)` di `inventory/views.py` mengembalikan tiga kelompok
  kartu berurutan F0, F1, F2.
- Setiap kartu memuat daftar jenis jamur aktif tenant dari Pengaturan Usaha
  (diurutkan sesuai urutan jenis jamur), dengan nama jenis jamur dan stok dalam
  satuan material bibit (Botol).
- Jika katalog produk untuk suatu jenis jamur/filial belum tersedia, stok
  ditampilkan 0 agar jenis jamur tetap muncul.
- Jika tenant belum memiliki jenis jamur aktif, `bibit_summary` kosong dan
  bagian ringkasan tetap disembunyikan seperti sekarang; peringatan Pengaturan
  Usaha tetap tampil.
- Tata letak kartu: tiga kolom sejajar di layar lebar dan menumpuk vertikal di
  layar sempit.

### 2. Tabel material ringkas (Opsi C)

Kolom tabel menjadi 4:

| Kolom | Isi |
| --- | --- |
| Material | Nama material |
| Stok | Stok tersedia + satuan |
| Kondisi | Badge `Tersedia` atau `Restock` |
| Aksi | Tombol **Detail**, tautan **Riwayat harga**, serta **Edit** dan **Koreksi harga** bila pengguna berwenang |

Detail yang dipindahkan ke panel tidak dihapus, melainkan ditampilkan lengkap
di modal **Detail material**:

- Nama material dan badge kondisi
- Varietas
- Jenis Bibit
- Kategori
- Penggunaan
- Fase produksi
- Stok tersedia
- Stok minimum
- Harga per unit

Modal memakai dialog dan gaya modal aplikasi yang sudah ada (`data-modal-open`,
`mp-form-dialog mp-form-dialog--compact`), dirender per baris material melalui
partial agar tetap sederhana dan tanpa JavaScript baru. Tombol tutup tersedia
di header dan footer modal.

### 3. Pengujian

- Tes tampilan kartu: tepat tiga kartu F0/F1/F2, memuat semua jenis jamur aktif
  termasuk stok 0, urutan benar, dan bagian tersembunyi saat belum ada jenis
  jamur.
- Tes tabel ringkas: kolom inti tersedia, tombol Detail membuka modal berisi
  seluruh detail informasi, dan aksi tetap mengikuti hak akses pengguna.
- Tes regresi filter, ekspor, serta peringatan bibit yang sudah ada.
- Menjalankan seluruh tes Python, tes JS, lint, `manage.py check`, rebuild CSS,
  dan menaikkan `STATIC_VERSION`.

## Ukuran pekerjaan

Perubahan kecil: hanya template Persediaan Bahan, helper ringkasan di view
inventory, partial modal detail, tes, CSS build, dan dokumentasi. Tidak ada
migrasi database.
