# Metrik UX Hifa

Instrumentasi ringan ada di `static/js/ux-metrics.js` (dimuat sebelum `app.js`)
melalui `window.HifaUxMetrics`. Data hanya disimpan lokal di browser
(`localStorage` kunci `hifa:ux-metrics`, maksimal 100 entri terakhir) dan tidak
dikirim ke server. Logika modul diuji lewat `npm run test:js`
(`static/js/ux-metrics.test.mjs`).

## Cara memakai

```js
window.HifaUxMetrics.snapshot(); // daftar entri { name, duration_ms, at, ... }
window.HifaUxMetrics.summary();  // agregat per nama metrik (lihat bawah)
window.HifaUxMetrics.clear();    // bersihkan data lokal
```

## `summary()`

Mengelompokkan entri berdasarkan `name` dan mengembalikan:

```js
{
  form_submit: { count: 12, median_ms: 940, p90_ms: 2400, max_ms: 5100 },
  dialog_open: { count: 5, median_ms: 12000, p90_ms: 40000, max_ms: 61000 },
}
```

- `median_ms`: median durasi (rata-rata dua nilai tengah untuk jumlah genap).
- `p90_ms`: persentil ke-90 dengan metode nearest-rank.
- `max_ms`: durasi terpanjang.
- Semua nilai dibulatkan ke milidetik; metrik tanpa entri tidak muncul.
- `summary()` tidak pernah melempar saat `localStorage` diblokir (mode privat).

Evaluasi terhadap target di bawah dilakukan manual dari konsol browser:
`copy(JSON.stringify(window.HifaUxMetrics.summary(), null, 2))`.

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
