# Status Proyek — Hifa

Diperbarui: 2026-12-18.

## Tahap saat ini

**Tahap 0 — Kerangka proyek (selesai).**

Yang sudah tersedia:

- Struktur app terpisah: `tenancy`, `inventory`, `production`, `sales`,
  `finance`, `portal`, `hr`, `iot`, `reporting`, `api`, plus `core/` Python murni.
- Rancangan modul HR/absensi/payroll dan IoT kumbung diport dari
  `docs/INTEGRASI-PERANGKAT.md`; cakupan laporan ada di `docs/LAPORAN.md`.
- Settings berbasis environment: PostgreSQL/SQLite, django-redis, Argon2,
  SimpleJWT + blacklist, drf-spectacular, django-filter, CORS, django-htmx,
  Celery + Redis, MAILERS Django 6.1, logging berotasi.
- Custom `tenancy.User` dengan login email + migrasi awal bersih `0001_initial`.
- Validator email development (`ALLOW_FAKE_EMAILS`) dan backend email konsol.
- Endpoint fondasi: `/health/`, `/api/v1/health/`, `/api/v1/auth/token/`
  (obtain/refresh/verify/revoke), `/api/v1/schema/`, `/api/v1/docs/`.
- Tailwind CSS v4 via npm + vendor HTMX/Alpine/cleave-zen; template dasar.
- pytest-django + ruff; 21 tes awal; CI workflow; compose PostgreSQL + Redis.
- Git repo diinisialisasi di branch `main`.

## Tahap berikutnya

Urutan yang disepakati: **UI per modul dulu, kemudian backend/API**.

1. Modul identitas & tenant melalui UI: registrasi (email bohongan di dev),
   login email, verifikasi email, reset password, pembuatan tenant + membership,
   katalog fitur/paket, audit dasar.
2. Modul inventori & keuangan inti.
3. Modul produksi, penjualan, portal, platform admin.
4. Modul `reporting`: laporan HPP, rekap produksi/panen/penjualan, ekspor PDF/Excel.
5. Modul `hr`: pekerja, absensi BYOD, koreksi, kasbon, payroll (PPh 21/BPJS opsional).
6. Modul `iot`: perangkat kumbung, ingest sensor, alert, jadwal penyiraman + override.
7. Backend/API per modul di `/api/v1/`.

## Tambahan — dikerjakan setelah urutan utama selesai (ditunda)

**Theme engine UI** (disetujui sebagai tambahan, belum diimplementasikan):

- Token semantik berlapis (palet → modifier → token) dengan fallback CSS
  `:root`/`html.dark`, mapping `@theme` Tailwind v4, dan boot script anti-FOUC.
- Palet bawaan: Hifa Forest (default), Muted Earth, Aurora Mesh, Coastal Mist,
  Citrus Grove, Berry Bloom, Mono Editorial (masing-masing terang/gelap).
- Gaya tema bawaan: Hifa Soft Organic (default), Liquid Glass, Aurora Dark,
  Bento Clean, Neobrutalist Accent, Editorial Swiss, Dark Technical.
- Sumbu pengaturan: palet, saturasi, kontras, radius, lebar border, intensitas
  shadow, transparansi/glass blur, kepadatan, gerak, dekorasi latar.
- Panel Theme Studio dengan live preview dan guardrail kontras WCAG AA.
- Persistensi awal `localStorage` (`hifa-theme:v1`); sinkron ke profil user/tenant
  menyusul saat modul identitas selesai.
- Rencana berkas: `static/css/theme/{tokens,components}.css`,
  `static/js/theme/{engine,presets,controller,studio}.js`,
  `templates/partials/{theme_boot,theme_studio}.html`, `docs/TEMA-UI.md`.
