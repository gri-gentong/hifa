# Status Proyek — Hifa

Diperbarui: 2026-12-18.

## Tahap saat ini

**Tahap 1 — UI modul identitas & tenant (selesai).**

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
- pytest-django + ruff; 74 tes; CI workflow; compose PostgreSQL + Redis.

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

## Tahap berikutnya

Urutan yang disepakati: **UI per modul dulu, kemudian backend/API**.

1. ~~Modul identitas & tenant melalui UI~~ (selesai).
2. Theme engine UI (tambahan yang disetujui; dikerjakan berikutnya — rincian di
   bagian bawah).
3. Modul inventori & keuangan inti.
4. Modul produksi, penjualan, portal, platform admin lanjutan.
5. Modul `reporting`: laporan HPP, rekap produksi/panen/penjualan, ekspor PDF/Excel.
6. Modul `hr`: pekerja, absensi BYOD, koreksi, kasbon, payroll (PPh 21/BPJS opsional).
7. Modul `iot`: perangkat kumbung, ingest sensor, alert, jadwal penyiraman + override.
8. Backend/API per modul di `/api/v1/`.

## Tambahan — Theme engine UI (dikerjakan setelah Tahap 1)

**Theme engine UI** (disetujui sebagai tambahan, sedang diimplementasikan):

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
