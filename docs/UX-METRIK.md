# Metrik UX Hifa

Instrumentasi ringan ada di `static/js/app.js` melalui `window.HifaUxMetrics`.
Data hanya disimpan lokal di browser (`localStorage` kunci `hifa:ux-metrics`,
maksimal 100 entri terakhir) dan tidak dikirim ke server.

## Cara memakai

```js
window.HifaUxMetrics.snapshot(); // daftar entri { name, duration_ms, at, ... }
window.HifaUxMetrics.clear();    // bersihkan data lokal
```

Yang dicatat:

- `form_submit`: durasi dari submit hingga halaman ditinggalkan (`pagehide`).
- `dialog_open`: durasi dialog modal terbuka hingga ditutup.

## Target awal (desktop & tablet)

| Metrik | Target | Catatan |
| --- | ---: | --- |
| `form_submit` median | ≤ 1.500 ms | Form biasa dengan koneksi lokal/tenant standar. |
| `form_submit` p90 | ≤ 3.000 ms | Jika lebih, periksa query/percobaan ulang di halaman tujuan. |
| `dialog_open` median | ≤ 30 detik | Cukup untuk mengisi modal ringan tanpa terputus. |
| Submit ganda | 0 | Tombol submit langsung disabled + spinner setelah submit pertama. |
| Kehilangan input saat validasi gagal | 0 | Form server-bound mempertahankan nilai dan menampilkan error di dekat field. |

Target ini adalah baseline untuk evaluasi bertahap; bukan aturan bisnis.
