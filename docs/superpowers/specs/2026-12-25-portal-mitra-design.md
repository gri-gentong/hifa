# Portal Mitra dan Catatan Panen — Desain

## Tujuan

Portal mitra mempertemukan tenant dengan buyer dan supplier lintas tenant. Tenant mencatat panen minimal, menerbitkan penawaran, dan buyer yang tertaut menerima notifikasi in-app serta mengirim permintaan. Permintaan ditangani sebagai antrean di portal, bukan pesanan penjualan.

## Di luar lingkup

- Checkout, keranjang, pembayaran, escrow, komisi, sengketa.
- Pembuatan `SalesOrder`, reservasi stok, tagihan, pembayaran.
- Stok, HPP, atau jurnal untuk panen.
- Kumbung, blok, atau rak.
- Akun organisasi mitra dan alur pengadaan supplier.
- Papan penawaran publik.

## Catatan panen

`HarvestRecord` di app `production`: tenant, tanggal panen, varietas, kuantitas kg, grade opsional, catatan, pencatat, waktu dibuat/diubah. Fitur `mushroom-harvest`. Aksi tulis owner/admin/manajer.

## Akun dan tautan

- Mitra adalah kontak perorangan dengan `PortalAccount` satu-ke-satu ke `User`.
- `PartnerLink` menghubungkan akun ke tepat satu `Customer` (buyer) atau `Supplier` (supplier) milik tenant. Satu akun bisa punya banyak tautan lintas tenant dan peran.
- `PartnerInvitation` dikirim ke email dengan token kedaluwarsa 7 hari. Penerimaan membuat atau memakai akun yang sudah ada, lalu mengaktifkan tautan.
- Mencabut tautan langsung menghilangkan akses mitra ke tenant tersebut; data tetap di tenant.
- Supplier untuk sementara hanya melihat tenant tempat ia tertaut.

## Penawaran

`PortalOffer` merujuk satu `HarvestRecord`: kuantitas ditawarkan, harga per kg, tanggal tersedia opsional, catatan, status draf/buka/tutup. Satu penawaran terbuka per panen; kuantitas tidak melebihi panen. Menutup penawaran tidak membatalkan permintaan yang sudah masuk.

Saat penawaran dibuka, setiap akun buyer aktif mendapat satu notifikasi meskipun punya beberapa tautan buyer ke tenant yang sama.

## Permintaan

`PortalRequest`: penawaran, tenant, tautan buyer, kuantitas, pesan, status. Status baru → diterima → selesai, atau ditolak; buyer dapat membatalkan selama belum selesai. Kuantitas divalidasi terhadap penawaran saat dibuat. Beberapa buyer boleh meminta kuantitas yang sama karena bukan reservasi. Perubahan status oleh tenant mengirim notifikasi ke buyer. Tidak ada efek ke penjualan, stok, atau keuangan.

## Akses dan navigasi

- Mitra memakai ruang terpisah `/portal/` dengan shell sendiri; tidak memakai tenant sesi.
- Staf mengelola mitra, penawaran, dan permintaan di `/portal/kelola/` dengan fitur `portal-customer`; aksi tulis owner/admin/manajer.
- Catatan panen ada di menu Produksi dengan fitur `mushroom-harvest`.
- Semua query mitra disaring tautan aktif; semua query staf disaring `request.tenant`.

## Notifikasi

`PortalNotification` per akun: jenis, judul, pesan, kaitan penawaran/permintaan, waktu dibaca. Seller melihat jumlah permintaan baru di submenu Portal. Email hanya untuk undangan dan alur akun yang sudah ada.
