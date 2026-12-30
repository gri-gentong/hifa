# Catatan Optimasi Performa

Dokumen ini mencatat optimasi yang dilakukan tanpa mengubah aturan bisnis, hasil perhitungan, atau batas isolasi tenant.

## Perubahan

### HPP reporting
- Tren HPP 12 bulan membaca lot melalui satu queryset dengan relasi biaya diprefetch.
- Data dikelompokkan per bulan di memori setelah satu kali pembacaan rentang.

### Tenancy dan dashboard
- Entitlement beberapa fitur dihitung secara batch: satu query untuk grant paket dan satu query untuk add-on.
- Sidebar tidak lagi menjalankan pemeriksaan entitlement terpisah untuk setiap fitur dan subfitur.
- Dashboard mengambil seluruh entitlement yang diperlukan dalam satu batch.
- Kedaluwarsa subscription menggunakan satu bulk UPDATE. Baris tetap dikunci selama proses dan audit append-only tetap ditulis satu per subscription dalam transaksi yang sama.

### Reporting penjualan
- Metrik bulanan memakai agregasi database, bukan memuat seluruh invoice dan baris invoice ke memori.
- Piutang dihitung dengan agregasi pembayaran per invoice di database, tanpa memprefetch seluruh riwayat pembayaran ke Python.

### Persediaan
- Jumlah material dan stok kritis dihitung dengan agregasi database.
- Material tanpa baris saldo tetap dihitung sebagai stok nol, sama seperti perilaku properti `current_stock`.


### Pengiriman aset frontend
- Script shell utama sudah memakai `defer`; controller tema dimuat sebagai ES module.
- Production static storage sudah memakai WhiteNoise `CompressedManifestStaticFilesStorage`, sehingga aset dikompresi dan diberi nama berbasis manifest.
- Tidak ditambahkan bundler atau lapisan cache kedua yang berpotensi menggandakan mekanisme yang sudah aktif.

## Batasan dan konsistensi

- Semua query data tenant tetap dibatasi oleh tenant aktif.
- Snapshot HPP, late cost, pembayaran, piutang, dan nilai persediaan tidak diubah definisinya.
- Audit trail tidak dilewati oleh bulk update subscription.
- Indeks utama untuk invoice tanggal tenant, pembayaran invoice/tanggal, late cost tenant/periode, jurnal tenant/tanggal, dan proses produksi tenant/tanggal sudah tersedia pada model saat ini; migrasi indeks tambahan tidak dibuat tanpa bukti execution plan.

## Verifikasi

Regression tests mengunci jumlah query untuk:
- HPP trend 1 bulan dibanding 12 bulan.
- Entitlement banyak fitur.
- Metrik penjualan bulanan.
- Rekap piutang.
- Metrik persediaan.

CI tetap menjadi gerbang akhir untuk lint, tes Python, tes JavaScript, pemeriksaan Django, migrasi, dan build CSS.

## Benchmark produksi

Waktu respons dan penggunaan CPU/memori harus dibandingkan pada dataset representatif dengan PostgreSQL dan konfigurasi cache yang sama. Angka benchmark tidak dicantumkan sebelum pengukuran tersebut benar-benar dijalankan.
