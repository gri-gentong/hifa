# Rencana Implementasi — Konsistensi Form, Modal, dan Drawer

Status: **Disetujui untuk implementasi pada branch terpisah**  
Branch: `fix/form-modal-layout-consistency`  
Basis: `main` pada `6fe979bc39a55ed038e249146d21dae0bd5b4c23`  
Batas perubahan: tidak melakukan merge ke `main`.

## 1. Tujuan

Menyelaraskan seluruh form dan overlay Hifa dengan kontrak pada `docs/DESIGN.md` §5, §8–10 dan `docs/KOMPONEN-UI.md`, tanpa mengubah aturan bisnis, endpoint, validasi server, hak akses, atau makna data transaksi.

## 2. Standar yang menjadi acuan

| Kebutuhan | Wadah |
|---|---|
| 1–4 field atau konfirmasi | Dialog 420–480px |
| 5–12 field, edit kontekstual | Drawer kanan 480–640px |
| Repeater, multi-tahap, impor | Form Page / Wizard |
| Edit satu field yang aman | Inline editing |
| Filter/pencarian | Toolbar / popover |

Setiap dialog harus:
- Ditulis eksplisit di template, bukan dipilih otomatis saat halaman dimuat.
- Memakai satu dialog host bersama per halaman. Konten aksi per record disimpan sebagai `<template>` inert lalu dikloning ke host saat dipilih, bukan merender satu dialog per baris.
- Memiliki `aria-labelledby` dan `aria-describedby` yang menunjuk ke judul dan uraian dampak yang unik.
- Menyediakan ringkasan kesalahan yang dapat menaut ke field, penanda error inline, dan fokus ke field invalid pertama.
- Menampilkan state submit sedang diproses (label dan disabled).
- Mencegah kehilangan perubahan yang belum tersimpan.
- Mengembalikan fokus ke pemicu setelah ditutup.

Drawer mengikuti prinsip aksesibilitas yang sama, lebar 480–640px pada desktop/tablet, dan tidak menutupi konteks kerja secara berlebihan. Form Page memakai section, ringkasan/validasi yang relevan, dan footer aksi sticky.

## 3. Temuan dan cakupan perbaikan

### P0 — Repeater berada di dalam dialog

Form berikut harus menjadi halaman penuh, bukan modal lebar:
- `inventory/templates/inventory/purchases.html` — draft pembelian dengan repeater baris material.
- `production/templates/production/mixing.html` — batch Mixing dan resep Mixing dengan repeater bahan.
- `production/templates/production/logging.html` — pencatatan Logging dengan repeater bahan.
- `production/templates/production/sterilization.html` — pencatatan sterilisasi dengan repeater sumber dan bahan.
- `production/templates/production/inoculation.html` — pencatatan inokulasi dengan repeater sumber, alokasi, dan bahan.
- `production/templates/production/bibit.html` — resep Persiapan Bahan bibit dengan repeater bahan.

Pertahankan URL, method, CSRF, nama field, formset/repeater index, batas jumlah baris, serta alur validasi server. Tombol aksi dari daftar diarahkan ke Form Page; bila form memiliki error, halaman harus kembali menampilkan data posted dan pesan kesalahan.

### P0 — Dialog per record

Ubah dialog yang dirender di dalam loop menjadi satu dialog bersama per fungsi dan isi record terpilih melalui data pemicu/atribut data atau mekanisme HTMX yang telah tersedia:
- Detail material: `inventory/templates/inventory/materials.html` dan `inventory/templates/inventory/partials/material_detail_modal.html`.
- Terima pembelian: `inventory/templates/inventory/purchases.html`.
- Selesaikan inkubasi dan pembatalan batch bibit: `production/templates/production/bibit.html`.
- Pengelolaan tenant, tinjau tenant, edit tenant: `tenancy/templates/tenancy/platform/tenants.html`.
- Edit paket: `tenancy/templates/tenancy/platform/plans.html`.
- Edit fitur: `tenancy/templates/tenancy/platform/features.html`.
- Ubah akses anggota: `tenancy/templates/tenancy/settings/members.html`.
- Tambah/edit kumbung: `production/templates/production/kumbung_list.html`.
- Edit/hapus overhead per record: `production/templates/production/overhead.html`.
- Kelola add-on tenant per fitur: `tenancy/templates/tenancy/platform/tenant_features.html`.

Jangan menaruh dialog di dalam loop. Hindari ID duplikat. Data yang dimasukkan ke atribut harus di-escape oleh template engine dan tidak boleh memuat HTML mentah.

### P1 — Komponen overlay dan ukuran

- Tambahkan token/kelas dialog ringkas 420–480px.
- Tambahkan drawer kontekstual 480–640px, termasuk overlay, header, body scroll, footer, tombol close, dan state responsif pada lebar kontrak 1440/1024/820/744.
- Pertahankan varian lama hanya bila masih dipakai; migrasikan pemakaiannya secara bertahap dan hapus varian usang setelah tidak ada referensi.
- Pastikan dialog/drawer tidak bertumpuk (overlay-on-overlay).

### P1 — Aksesibilitas dan perilaku

- Tambahkan relasi label/deskripsi yang valid dan ID unik.
- Implementasikan error summary berbasis tautan, fokus ke error pertama, dan dukungan error Django field/non-field.
- Tambahkan submit pending state tanpa mengubah request atau validasi.
- Tambahkan konfirmasi perubahan belum tersimpan hanya untuk form yang benar-benar dirty; submit normal dan navigasi sukses tidak boleh memicu konfirmasi.
- Kembalikan fokus ke pemicu, dukung Escape sesuai kontrak, dan cegah body scroll saat overlay terbuka.
- Pastikan keyboard trap/focus containment mengikuti perilaku native `<dialog>` atau implementasi drawer yang dapat diakses.

## 4. Strategi implementasi

1. Audit ulang template, view, form, URL, JavaScript, CSS, dan test terkait untuk memastikan setiap temuan masih valid dan memetakan konteks data yang diperlukan.
2. Implementasikan komponen dialog/drawer dan helper aksesibilitas bersama, dengan progressive enhancement dan tanpa dependensi baru.
3. Migrasikan form repeater ke Form Page sambil mempertahankan endpoint dan kontrak POST.
4. Migrasikan dialog per-record ke satu instance bersama per fungsi.
5. Lengkapi ARIA, error summary, pending state, dirty-state guard, dan pemulihan fokus.
6. Tambahkan regression tests untuk markup, jumlah dialog, ARIA references, alur validasi, dan JavaScript overlay.
7. Jalankan test suite terkait, seluruh pytest, JavaScript tests, CSS build, dan CI. Lakukan audit browser pada 1440/1024/820/744 jika runner tersedia.
8. Dokumentasikan hasil, keterbatasan pengujian, dan daftar perubahan.

## 5. Kriteria penerimaan

- Tidak ada form dengan repeater di dalam dialog.
- Tidak ada dialog per-record yang dirender dalam loop; setiap fungsi memiliki satu dialog bersama.
- Setiap dialog memiliki judul/deskripsi yang terhubung melalui ARIA dan ID tidak duplikat.
- Error summary mengarah ke field terkait dan fokus berpindah ke field invalid pertama.
- Submit state terlihat dan mencegah submit ganda.
- Perubahan belum tersimpan tidak hilang tanpa peringatan.
- Fokus kembali ke pemicu setelah overlay ditutup.
- Drawer berada pada rentang 480–640px di desktop/tablet.
- Tidak ada regresi pada hak akses, CSRF, URL, validasi server, atau data bisnis.
- Tes backend, frontend, CSS build, dan CI lulus.

## 6. Risiko dan mitigasi

| Risiko | Mitigasi |
|---|---|
| Migrasi repeater mengubah indeks atau payload | Pertahankan nama field/index dan uji POST valid serta invalid |
| Dialog bersama menampilkan data record yang salah | Uji pergantian record berurutan dan reset state tiap open |
| Dirty guard menghalangi submit/navigasi | Tandai form bersih sebelum submit; hanya guard pada perubahan aktual |
| ARIA ID bertabrakan | ID tetap per dialog bersama dan validasi referensi pada rendered HTML |
| Drawer menutup konteks atau fokus keyboard | Uji tab order, Escape, focus restore, dan viewport tablet |
| Perubahan CSS merusak overlay lain | Regresi visual komponen overlay dan theme terang/gelap |

## 7. Di luar cakupan

- Perubahan model, schema database, atau aturan transaksi.
- Perubahan alur otorisasi dan permission.
- Redesign seluruh halaman yang tidak terkait form/overlay.
- Dukungan layout web ponsel di bawah 640px; kanal ponsel Hifa menggunakan aplikasi Android native sesuai kontrak desain.

## 8. Kebijakan branch dan rilis

Seluruh perubahan dan perbaikan CI dilakukan pada `fix/form-modal-layout-consistency`. Branch ini boleh diajukan sebagai Pull Request ke `main` setelah selesai, tetapi **tidak akan di-merge** sebagai bagian dari pekerjaan ini.
