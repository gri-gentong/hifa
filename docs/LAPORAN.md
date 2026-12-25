# Modul Reporting — Laporan dan Ekspor

Status: kerangka app `reporting/` sudah disiapkan. Laporan keuangan berbasis
buku besar tetap menjadi tanggung jawab app `finance/`; app `reporting/`
menangani laporan operasional lintas modul dan ekspornya.

## 1. Prinsip

- Laporan hanya membaca data yang sudah tersimpan; tidak menghitung ulang
  biaya historis di luar snapshot/aturan domain yang berlaku.
- Semua query dibatasi `tenant=request.tenant` secara eksplisit.
- Satu sumber kebenaran untuk periode laporan (util bulanan bersama), agar
  filter bulan konsisten di semua laporan.
- Ekspor memakai template/helper yang sama dengan tampilan layar — hindari
  duplikasi rumus antara halaman, PDF, dan Excel.
- Sel teks yang diawali `=`, `+`, `-`, atau `@` dinetralkan saat menulis Excel
  untuk mencegah formula injection.
- Format angka global: titik ribuan, koma desimal.

## 2. Cakupan laporan

### 2.1 Laporan HPP (produksi baglog)

- HPP per lot hasil Inokulasi: tanggal, nomor lot, varietas, jumlah baglog,
  reject, baglog baik, komponen biaya (sumber, bibit, bahan pendukung,
  overhead mesin, overhead produksi), total HPP, HPP per baglog, memo reject.
- Total dan rekap bulanan, tren bulanan, filter bulan (GET).
- Sumber angka: snapshot alokasi Inokulasi + overhead produksi final; untuk
  bulan belum final memakai tarif final terakhir sebagai provisional.
- Ekspor: halaman cetak, PDF server-side (WeasyPrint dengan CSS khusus cetak),
  Excel (lembar rincian lot + rekap bulanan, openpyxl).

### 2.2 Laporan Penjualan Bulanan

- Halaman `/laporan/penjualan/` (fitur `sales`, peran owner/admin/manager)
  dengan filter bulan (GET), navigasi bulan lalu/berikutnya, tautan ke Laporan
  HPP, dan mode cetak.
- Signal strip ringkasan: pendapatan bulan, HPP total (HPP snapshot + late
  cost periode), margin, late cost periode, dan piutang akhir bulan.
- Rincian per jenis produk, per produk (snapshot nama produk), dan per
  pelanggan (snapshot pelanggan) berisi qty, pendapatan, HPP dasar, late cost
  periode, HPP total, dan margin; kolom sudah generik untuk produk selain
  baglog.
- Tab aksesibel "Ringkasan" dan "Piutang & Pembayaran": daftar tagihan bulan
  terpilih beserta status biaya (`provisional`/`final`) memakai HPP snapshot
  awal, tabel late cost per periode overhead bulan terpilih, daftar pembayaran,
  dan saldo piutang per akhir bulan.
- Late cost difilter berdasarkan bulan periode overhead (`overhead_period`),
  bukan bulan pembuatan; late cost mengoreksi HPP tanpa mengubah snapshot awal.
  Total setiap tabel per jenis produk, produk, dan pelanggan sama dengan signal
  strip. Untuk bulan sumber yang periode overhead-nya belum final, baris tagihan
  tetap `provisional` dan belum ada late cost.
- Sumber angka: snapshot baris tagihan (`SalesInvoiceLine`), dokumen
  `SalesLateCost`, pembayaran tagihan, dan saldo tagihan; query tenant-scoped
  eksplisit. Belum ada ekspor PDF/Excel khusus laporan penjualan pada tahap ini.

### 2.3 Rekap operasional

- Rekap bulanan Jamur Segar: kg panen, tarif fruiting, HPP/kg rata-rata,
  kg terjual, pendapatan, HPP penjualan, margin, write-off.
- Ringkasan produksi bulanan per tahap (mixing, logging, sterilisasi,
  inokulasi) dan stok baglog/rak.
- Ringkasan penjualan baglog: pesanan, tagihan, pembayaran, piutang, late cost
  (laporan bulanan tersedia di §2.2).
- Ringkasan dashboard: kartu metrik utama sesuai fitur tenant yang aktif.

### 2.4 Laporan keuangan (dimiliki app `finance/`)

- Neraca saldo, laporan laba rugi, neraca, buku besar per akun, rekonsiliasi.
- Modul `reporting/` dapat menyediakan ekspor PDF/Excel untuk laporan tersebut
  memakai data dari `finance.reports` tanpa menduplikasi logika akuntansi.

## 3. Fitur dan hak akses

- Kode fitur katalog: `hpp-report` untuk Laporan HPP dan `sales` untuk Laporan
  Penjualan Bulanan (laporan keuangan mengikuti fitur `finance`; kode laporan
  lain ditambahkan bila tersedia).
- Hanya peran owner/admin/manager tenant yang boleh melihat laporan; gating
  fitur diperiksa di setiap view dan endpoint API.
- Ekspor dan unduhan besar dapat dijalankan lewat Celery bila volumenya besar.

## 4. Rencana implementasi

1. Utilitas periode bulanan bersama + tes.
2. Laporan HPP beserta PDF dan Excel, port dari referensi + tes angka hitung tangan.
3. Rekap Jamur Segar dan ringkasan penjualan/produksi.
4. Ekspor laporan keuangan.
5. Endpoint API `/api/v1/reports/...` setelah UI selesai.
