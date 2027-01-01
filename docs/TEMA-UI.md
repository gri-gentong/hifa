# Theme Engine UI Hifa

Dokumen ini menjelaskan mesin tema antarmuka Hifa: arsitektur token, palet dan
gaya bawaan, sumbu pengaturan (modifier), penjagaan kontras WCAG AA, persistensi,
serta cara menambah palet/gaya baru.

Cakupan saat ini: **shell workspace terautentikasi**. Halaman publik, autentikasi
(login/registrasi/reset) selalu memakai tema default **Studio Mobile** (palet
`studio-mobile` + gaya `studio-rack`, skema gelap) sehingga tidak bergantung pada
preferensi browser. Cetak selalu memakai varian terang palet tersebut.

Hifa Ledger adalah sistem desain utama Hifa (tipografi Plus Jakarta Sans,
kepadatan, SignalStrip, Jejak Batch, dan Ledger Workbench). Palet default Studio
Mobile memakai panel abu-biru gelap, aksen oranye dan hijau; Theme
Studio berperan sebagai kustomisasi lanjutan untuk palet dan
skema warna; pola kerja, tipografi, dan semantik status tidak berubah.

## Arsitektur tiga lapis

```text
Preset palette (hex seed: primary, accent, base, fg)
        + Preset gaya (modifier awal)
        + Override modifier pengguna (localStorage)
                │
                ▼
   Engine OKLCH (static/js/theme/engine.js)
   - konversi hex → OKLCH, gamut-map ke sRGB
   - turunkan token semantik (surface, fg, primary, status, ...)
   - jaga kontras teks WCAG AA otomatis
                │
                ▼
Token semantik CSS (--surface, --fg, --primary, --hifa-radius-scale, ...)
        │                                   │
        ▼                                   ▼
Fallback CSS :root / html.dark       Inline style pada <html> saat runtime
(static/css/theme/tokens.css)        (controller.js)
        │
        ▼
Tailwind v4 @theme inline + komponen (static/css/theme/components.css)
```

Lapisan token:

1. **Preset palette** (`static/js/theme/presets.js`): seed terang dan gelap.
2. **Modifier**: `saturation`, `contrast`, `radiusScale`, `shadowIntensity`,
   `surfaceOpacity`, `blur`, `borderWidth`, `density`, `motionScale`, dan
   `background`. Gaya preset mengisi nilai awal; pengguna dapat menimpanya
   sebagian tanpa kehilangan preset.
3. **Token semantik**: `--surface`, `--surface-raised`, `--surface-muted`,
   `--surface-input`, `--line`, `--line-strong`, `--fg`, `--fg-muted`,
   `--fg-subtle`, `--primary`, `--primary-hover`, `--primary-soft`,
   `--primary-line`, `--on-primary`, `--accent*`, serta token status
   (`--success*`, `--warning*`, `--danger*`, `--info*`).

## Berkas

| Berkas | Peran |
| --- | --- |
| `static/js/theme/presets.js` | Data palet, gaya, rentang modifier, default state, kunci penyimpanan. |
| `static/js/theme/engine.js` | Python-free/pure JS: konversi warna OKLCH, gamut-map, kontras WCAG, `computeTheme`, validasi/impor state. Dipakai browser dan tes Node. |
| `static/js/theme/controller.js` | Terapkan token ke `<html>`, simpan ke `localStorage`, sinkron antar-tab & preferensi sistem, API `window.HifaTheme`. |
| `static/js/theme/studio.js` | Panel Theme Studio (DOM API, tanpa framework): palet, gaya, skema, modifier, pratinjau, laporan kontras, ekspor/impor JSON. |
| `static/js/theme/engine.test.mjs` | Tes unit Node untuk engine (`npm run test:theme`). |
| `static/css/theme/tokens.css` | Fallback `:root` dan `html.dark` yang dihasilkan engine untuk default Hifa. |
| `static/css/theme/components.css` | Penerapan knob (border, gerak, latar, kaca) dan aturan khas tiap gaya. |
| `templates/partials/theme_boot.html` | Skrip inline anti-FOUC: memasang kelas `dark`, atribut `data-hifa-*`, dan cache CSS token sebelum render. |
| `tenancy/templates/tenancy/settings/theme.html` | Halaman Theme Studio di `/settings/theme/`. |
| `static/css/input.css` | Mapping `@theme inline`, skala radius (`--radius-*`), spacing (`--spacing`), shadow, durasi transisi. |

## Palet bawaan

| ID | Nama | Nuansa |
| --- | --- | --- |
| `studio-mobile` | Studio Mobile (default) | Panel abu-biru gelap, oranye dan hijau ala DAW seluler. |
| `forest` | Hifa Command | Teal kontras tinggi, koral aksi, tipografi nila, kanvas lavender terang. |
| `muted-earth` | Muted Earth | Tanah, kayu, kertas alami. |
| `aurora-mesh` | Aurora Mesh | Ungu-biru elektrik dengan gradien kutub. |
| `coastal-mist` | Coastal Mist | Teal pesisir yang sejuk. |
| `citrus-grove` | Citrus Grove | Hijau limau dan oranye cerah. |
| `berry-bloom` | Berry Bloom | Magenta beri yang ekspresif. |
| `mono-editorial` | Mono Editorial | Hitam-putih editorial. |

Setiap palet memiliki seed `light` dan `dark`; engine menghitung seluruh
turunan token untuk kedua skema.

## Gaya bawaan

| ID | Nama | Modifier awal | Catatan |
| --- | --- | --- | --- |
| `studio-rack` | Studio Rack (default) | Radius 0.55, shadow 0.8, latar `plain`, skema gelap | Panel rata, tombol timbul, indikator menyala. |
| `soft-organic` | ERP Clear | Radius 0.7, shadow 0.4, latar `soft` | Permukaan ringkas dengan pemisah yang tegas. |
| `liquid-glass` | Liquid Glass | Radius 1.55, opacity 0.68, blur 18px, latar `mesh` | Permukaan kaca transparan + backdrop blur. |
| `aurora-dark` | Aurora Dark | Latar `aurora`, blur 12px, disarankan skema gelap | Memilih skema gelap otomatis saat dipilih. |
| `bento-clean` | Bento Clean | Radius 0.9, shadow 0.25, latar `plain` | Kartu rapi, bayangan minimal. |
| `neobrutalist-accent` | Neobrutalist Accent | Radius 0.25, border 2px, shadow 1.4, latar `dots` | Border tegas + bayangan blok solid. |
| `editorial-swiss` | Editorial Swiss | Radius 0.15, shadow 0, saturasi 0.85, kontras 1.06, latar `grid` | Judul serif, grid bersih. |
| `dark-technical` | Dark Technical | Radius 0.45, blur 8px, latar `grid`, disarankan gelap | Aksen teknis gelap, label monospace. |

## Knob pengaturan

| Kunci | Rentang | Default | Efek |
| --- | --- | --- | --- |
| `saturation` | 0 – 1.6 | 1 | Mengalikan chroma OKLCH semua seed warna. |
| `contrast` | 0.8 – 1.3 | 1 | Meregangkan lightness menjauh dari titik tengah. |
| `radiusScale` | 0 – 2 | 1 | Mengalikan token `--radius-xs..4xl` Tailwind. |
| `shadowIntensity` | 0 – 2 | 1 | Mengalikan alpha bayangan (`--shadow-*` dan komponen). |
| `surfaceOpacity` | 0.5 – 1 | 1 | Alpha `--surface-raised`; < 1 mengaktifkan mode kaca. |
| `blur` | 0 – 28 px | 0 | `backdrop-filter` saat permukaan transparan. |
| `borderWidth` | 0 – 3 px | 1 | Lebar `.border*`, form field, modal, tabel. |
| `density` | 0.8 – 1.25 | 1 | Mengalikan `--spacing` Tailwind (kepadatan layout). |
| `motionScale` | 0 – 1.5 | 1 | Mengalikan durasi transisi/animasi; 0 = tanpa gerak. |
| `background` | `soft`, `mesh`, `aurora`, `grid`, `dots`, `plain` | `soft` | Pola/gradien latar halaman workspace. |

Preferensi pengurangan gerak sistem (`prefers-reduced-motion`) dan kontras
tinggi (`prefers-contrast`) tetap dihormati sebagai lapisan pengaman.

## Penjagaan kontras WCAG AA

Engine tidak hanya memercayai seed palet. Setelah token diturunkan, setiap warna
di-gamut-map ke sRGB, lalu rasio kontras WCAG dihitung dari luminansi relatif.
Bila pasangan penting belum mencapai ambang, lightness OKLCH warna teks/aksen
disesuaikan seperlunya (chroma dan hue dipertahankan sebisa mungkin):

| Pasangan | Ambang |
| --- | --- |
| `fg` / `surface`, `fg` / `surface-raised`, `fg-muted` / `surface`, `fg-subtle` / `surface` | ≥ 4.5:1 |
| `primary` / `surface`, `on-primary` / `primary`, `primary` / `primary-soft` | ≥ 4.5:1 |
| `fg`, `fg-muted`, `fg-subtle`, `primary` di atas `surface-raised/muted/input` | ≥ 4.5:1 |
| teks status di atas `*-soft`, `on-*` di atas warna solidnya | ≥ 4.5:1 |
| `accent` / `surface` | ≥ 3:1 |
| `line-strong` / `surface` | ≥ 3:1 (kontras komponen non-teks) |

Theme Studio menampilkan seluruh rasio beserta status Lolos/Gagal. Tes Node
memverifikasi semua kombinasi 8 palet × 2 skema × 8 gaya dan modifier ekstrem
selalu lolos AA.

## Persistensi & anti-FOUC

- State aktif disimpan di `localStorage` dengan kunci `hifa-theme:v1` berisi
  JSON `{version, palette, style, scheme, modifiers}`. `modifiers` hanya menyimpan
  override eksplisit pengguna, sehingga pembaruan preset tetap terbaca.
- `localStorage` kunci `hifa-theme:css:v5` menyimpan skema, deklarasi CSS, dan
  atribut dokumen (`style`, `bg`, `surface`, `motion`, `palette`, `themeColor`)
  hasil hitung terakhir. Skrip `theme_boot.html` hanya menyuntikkan cache bila
  skemanya cocok dengan pilihan aktif, sekaligus memulihkan `data-hifa-*` dan
  `<meta name="theme-color">` sebelum paint, mencegah token atau gaya tampilan
  berbeda muncul sesaat saat navigasi.
  Controller lalu mengganti cache dengan inline style pada `<html>`.
- Skema `system` mengikuti `prefers-color-scheme` dan bereaksi saat preferensi
  berubah.
- Perubahan tema di satu tab disinkronkan ke tab lain lewat event `storage`.
- Sinkronisasi tema ke profil pengguna/tenant di database direncanakan setelah
  backend identitas/API dikerjakan; kunci state sudah berversi agar migrasi mudah.

## API browser & event

Controller memasang `window.HifaTheme` setelah inisialisasi:

- `getState()`, `getTheme()`, `setState(state)`, `updateState(partial)`
- `setPalette(id)`, `setStyle(id)`, `setScheme('light'|'dark'|'system')`
- `setModifier(key, value)`, `resetModifiers()`, `resetTheme()`
- `exportState()`, `importState(text)`, `subscribe(listener)`
- `defaultState()`, `resolveScheme(state, prefersDark)`

Event `hifa-theme-change` dipancarkan ke `window` dengan detail
`{state, theme}`. Shell Alpine (`appShell()`) memakai API ini untuk tombol mode
terang/gelap di menu pengguna.

## Theme Studio

Rute `/settings/theme/` (butuh login; tautan tersedia di sidebar dan menu
pengguna). Fitur:

- pemilihan 8 palet, 8 gaya, skema terang/gelap/sistem, dan latar halaman;
- slider 9 modifier dengan nilai langsung;
- pratinjau komponen (input, tombol, badge status, tabel mini, swatch token);
- laporan kontras WCAG AA;
- reset modifier ke preset gaya atau reset seluruh tema ke default Hifa;
- ekspor JSON (salin/unduh), impor JSON dengan validasi versi/palet/gaya/skema.

Semua aksi memberi umpan balik lewat toast global dan pengumuman `aria-live`
(`HifaToast` + announcer), tanpa `alert`/`confirm`/`prompt`.

## Menambah palet atau gaya

1. Tambahkan entri di `PALETTES` atau `STYLES` pada
   `static/js/theme/presets.js`. Palet wajib punya seed `light` dan `dark`
   (`primary`, `accent`, `base`, `fg`); gaya memakai kunci dari
   `DEFAULT_MODIFIERS`, opsional `preferredScheme`.
2. Bila gaya memerlukan aturan visual khusus, tambahkan selektor
   `html[data-hifa-style="<id>"]` di `static/css/theme/components.css`.
3. Palet boleh menambah `elevation.dark` (selisih lightness `raised`, `muted`,
   `input`) dan `status.<skema>` (seed status pengganti).
   Setelah mengubah tema default, jalankan `npm run build:tokens`; jangan
   menyunting `tokens.css` manual.
4. Jalankan `npm run test:theme` dan `npm run build:css`; commit
   `static/css/app.css` bersama perubahan.

## Pengujian

```bash
npm run test:theme        # tes unit engine (Node test runner)
.venv/bin/python -m pytest tenancy/tests/test_tenant_platform.py -k theme
npm run build:css         # pastikan app.css tidak drift
```


## Preferensi panel workspace

Urutan dan visibilitas panel dashboard bukan bagian dari state tema. Preferensi workspace disimpan dengan key per pengguna di browser dan tidak mengubah preset, token, atau pilihan mode terang/gelap.
