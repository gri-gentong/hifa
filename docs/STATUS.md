# Status Proyek — Hifa

Diperbarui: 2026-12-18.

## Tahap saat ini

**Tahap 1 — UI modul identitas & tenant (selesai).**
**Tambahan — Theme engine UI (selesai).**

Fondasi Tahap 0 tetap tersedia:

- Struktur app terpisah: `tenancy`, `inventory`, `production`, `sales`,
  `finance`, `portal`, `hr`, `iot`, `reporting`, `api`, plus `core/` Python murni.
- Settings berbasis environment: PostgreSQL/SQLite, django-redis, Argon2,
  SimpleJWT + blacklist, drf-spectacular, django-filter, CORS, django-htmx,
  Celery + Redis, MAILERS Django 6.1, logging berotasi.
- Custom `tenancy.User` dengan login email (`CharField` + validator Hifa agar
  email bohongan development konsisten di form dan admin), migrasi bersih.
- Validator email development (`ALLOW_FAKE_EMAILS`), backend email konsol.
- Endpoint fondasi: `/health/`, `/api/v1/health/`, `/api/v1/auth/token/`
  (obtain/refresh/verify/revoke), `/api/v1/schema/`, `/api/v1/docs/`.
- Tailwind CSS v4 via npm + vendor HTMX/Alpine/cleave-zen.
- pytest-django + ruff; 75 tes Python + 13 tes Node engine tema; CI workflow; compose PostgreSQL + Redis.

Yang ditambahkan pada Tahap 1:

- Model tenant: `Tenant`, `Membership`, `Feature`, `Plan`, `PlanFeature`,
  `Subscription`, `TenantFeatureAddon`, `TenantAuditLog` (append-only), `AuthEvent`.
- Registrasi tenant mandiri dengan email bohongan di development, verifikasi email
  bertoken bertanda tangan (sekali pakai, kedaluwarsa), halaman status registrasi,
  kirim ulang verifikasi dengan throttle.
- Login email dengan throttle berlapis (IP+email, email, IP), logout, reset kata
  sandi dengan throttle + audit, ubah kata sandi yang mencabut token API (blacklist
  SimpleJWT), pencatatan `AuthEvent`.
- Konteks tenant aktif via middleware + session `tenant_id` yang selalu divalidasi
  keanggotaan, pemilih tenant, isolasi query per tenant.
- Dashboard workspace, pengelolaan anggota tenant (peran, aktif/nonaktif, batas
  `max_users` paket, proteksi pemilik terakhir), riwayat perubahan (feature-gated
  `audit-trail`, filter aksi/pencarian, nilai sebelum/sesudah).
- Administrasi platform khusus staf: daftar/filter/tinjau/edit tenant, persetujuan
  dengan paket (membuat langganan `trialing`), ubah langganan, add-on per tenant,
  CRUD katalog fitur dan paket dengan pengelompokan modul.
- Shell UI Hifa: sidebar + mode mini, tema terang/gelap dasar, menu pengguna,
  modal formulir global 900px, toast global, ikon SVG sprite, parser/formatter
  angka Indonesia (`core/angka.py` + filter `rupiah`/`angka_ringkas`).
- Command idempoten `manage.py seed_catalog` (fitur dan paket Basic/Pro/Premium).
- Session idle timeout (`SESSION_IDLE_TIMEOUT_SECONDS`) dengan event `idle-logout`.

Yang ditambahkan pada Theme engine UI (lihat `docs/TEMA-UI.md`):

- Engine tema murni JS (`static/js/theme/engine.js`) dengan konversi warna OKLCH,
  gamut-map sRGB, penurunan token semantik, dan penjagaan kontras WCAG AA otomatis.
- 7 palet bawaan (Hifa Forest default, Muted Earth, Aurora Mesh, Coastal Mist,
  Citrus Grove, Berry Bloom, Mono Editorial), masing-masing terang/gelap.
- 7 gaya bawaan (Hifa Soft Organic default, Liquid Glass, Aurora Dark, Bento
  Clean, Neobrutalist Accent, Editorial Swiss, Dark Technical).
- 10 knob pengaturan: palet, saturasi, kontras, radius, intensitas bayangan,
  transparansi permukaan, blur kaca, lebar border, kepadatan, gerak, dan latar.
- Mapping `@theme inline` Tailwind v4 untuk radius/spacing/shadow/warna status,
  fallback `:root`/`html.dark`, serta boot script anti-FOUC berbasis cache token.
- Theme Studio di `/settings/theme/`: pemilihan palet/gaya/skema/latar, slider
  modifier, pratinjau komponen, laporan kontras, reset, ekspor/impor JSON,
  toast global + `aria-live`.
- Persistensi `localStorage` (`hifa-theme:v1` + cache CSS `hifa-theme:css:v1`),
  sinkron antar-tab, dukungan skema `system`, dan preferensi reduced motion/contrast.
- Cakupan workspace terautentikasi; halaman publik/auth/PDF tetap tema default.
- Tes unit Node untuk engine (`npm run test:theme`) + tes Django halaman Theme
  Studio; langkah tes tema ditambahkan ke CI.

## Tahap berikutnya

Urutan yang disepakati: **UI per modul dulu, kemudian backend/API**.

1. ~~Modul identitas & tenant melalui UI~~ (selesai).
2. ~~Theme engine UI~~ (selesai — rincian di `docs/TEMA-UI.md`).
3. Modul inventori & keuangan inti.
4. Modul produksi, penjualan, portal, platform admin lanjutan.
5. Modul `reporting`: laporan HPP, rekap produksi/panen/penjualan, ekspor PDF/Excel.
6. Modul `hr`: pekerja, absensi BYOD, koreksi, kasbon, payroll (PPh 21/BPJS opsional).
7. Modul `iot`: perangkat kumbung, ingest sensor, alert, jadwal penyiraman + override.
8. Backend/API per modul di `/api/v1/`.

## Backlog lanjutan Theme engine

- Sinkronisasi tema ke profil pengguna/tenant di database melalui API (saat ini
  `localStorage` per browser).
- Tema khusus cetak/PDF (saat ini PDF memakai tema default).
- Pratinjau tema untuk halaman publik/auth bila diperlukan.
