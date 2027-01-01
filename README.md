# Hifa — manajemen budidaya jamur

Hifa adalah aplikasi multi-tenant untuk pembudidaya jamur (Tiram Putih, Tiram Coklat,
Jamur Kuping). Proyek ini adalah **tulis ulang bertahap** dari Miselium dengan
pendekatan DRY, app domain terpisah, dan migrasi bersih.

Status saat ini: **Tahap 1 — UI modul identitas & tenant** dan **theme engine UI**
(default Studio Mobile; `/settings/theme/`, lihat `docs/TEMA-UI.md`). Modul inventori, keuangan, produksi,
penjualan, dan seterusnya menyusul; backend/API per modul dikerjakan setelah UI-nya.

## Stack

- Python 3.14, Django 6.1, PostgreSQL (SQLite hanya jalur cadangan eksplisit)
- UI: Django Templates, Tailwind CSS v4 (npm CLI), AlpineJS, HTMX, cleave-zen
- API: Django REST Framework, SimpleJWT (Bearer + blacklist), drf-spectacular,
  django-filter, django-cors-headers
- Async & cache: Celery + Redis, django-redis
- Lain-lain: Argon2 password hasher, WeasyPrint (PDF), openpyxl (Excel),
  qrcode, Firebase Admin (push notification)
- Tes & lint: pytest + pytest-django, factory_boy, freezegun, Faker, ruff

## Struktur proyek

```text
config/        settings, env, urls, celery, wsgi/asgi
core/          aturan hitung Python murni (tanpa impor Django) — diisi bertahap
tenancy/       User (email), tenant, membership, fitur/paket, audit
inventory/     material, saldo, pembelian, stok baglog, rak
production/    mixing, logging, mesin/energi, sterilisasi, inokulasi, overhead, panen
sales/         penjualan baglog & jamur segar, harga, invoice, pembayaran
finance/       COA, jurnal, periode, saldo awal, laporan
portal/        akun & akses portal pelanggan, notifikasi, tagihan
hr/            kepegawaian, absensi BYOD, koreksi kehadiran, kasbon, payroll
iot/           sensor/aktuator kumbung, alert, jadwal penyiraman, ingest perangkat
reporting/     laporan operasional lintas modul (HPP, produksi, panen, penjualan)
               beserta ekspor PDF/Excel
api/           DRF /api/v1: auth JWT, router, skema OpenAPI
templates/     template global
static/        css (input Tailwind + hasil build), js/vendor
docs/          status & catatan proyek
```

## Menjalankan lokal

Prasyarat: Python 3.14 + `.venv` yang sudah disiapkan, Node.js + npm, serta
Docker (opsional untuk PostgreSQL/Redis via compose).

```bash
cp .env.example .env
# Sesuaikan DB_PASSWORD; untuk jalur cepat tanpa Docker: DB_ENGINE=sqlite

docker compose up -d db redis    # lewati bila memakai SQLite
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

UI: `http://127.0.0.1:8000/`.
Health: `GET /health/` dan `GET /api/v1/health/`.
Dokumentasi API: `http://127.0.0.1:8000/api/v1/docs/` (skema di `/api/v1/schema/`).

### Celery worker & beat (modul IoT)

Modul IoT memakai Celery beat untuk watchdog (tiap 300 detik) dan pembersihan
`IoTReading` (> `IOT_READING_RETENTION_DAYS`, default 90 hari) setiap hari
pukul 03:00 waktu Asia/Jakarta. Untuk produksi/development non-eager, jalankan
Redis, worker, dan beat.

Via compose (service `worker` dan `beat` sudah tersedia):

```bash
docker compose up -d db redis worker beat
```

Atau di host dengan `.venv` (Redis lokal harus berjalan):

```bash
CELERY_TASK_ALWAYS_EAGER=0 .venv/bin/celery -A config worker -l info
CELERY_TASK_ALWAYS_EAGER=0 .venv/bin/celery -A config beat -l info
```

`CELERY_TASK_ALWAYS_EAGER=0` wajib dipakai saat menjalankan worker/beat agar
task tidak dieksekusi inline di proses pemanggil. Verifikasi jadwal beat:

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python -c "from config.celery import app; print(list(app.conf.beat_schedule))"
```

Hasil yang diharapkan memuat dua entri: `iot-watchdog` (interval 300 detik)
dan `iot-cleanup-readings` (harian 03:00 Asia/Jakarta).

### Email bohongan di development

Saat `DJANGO_DEBUG=1`:

- `DJANGO_EMAIL_BACKEND` default ke backend konsol, sehingga email (verifikasi,
  reset kata sandi) dicetak ke terminal, bukan dikirim keluar.
- Untuk memeriksa email tanpa menyalinnya dari terminal, ubah `DJANGO_EMAIL_BACKEND`
  di `.env` menjadi `django.core.mail.backends.filebased.EmailBackend`. Email akan
  disimpan sebagai berkas `.log` di `logs/emails` (atau lokasi
  `DJANGO_EMAIL_FILE_PATH` yang dipilih). Email reset dikirim dengan encoding
  `7bit` agar URL tetap utuh dan bisa langsung disalin. Email lain dapat memakai
  quoted-printable; pada berkas MIME mentah, `=` di ujung baris menandakan baris
  berlanjut dan bukan bagian dari isi email. Tampilkan isi email yang sudah
  didekode sebelum menyalin tautan dari email tersebut:

  ```bash
  .venv/bin/python -c 'from email import policy; from email.parser import BytesParser; from pathlib import Path; p=max(Path("logs/emails").glob("*.log"), key=lambda p:p.stat().st_mtime); m=BytesParser(policy=policy.default).parsebytes(p.read_bytes()); print(m.get_body(preferencelist=("plain",)).get_content())'
  ```

  Salin URL penuh dari hasil dekode, dari `http://` sampai garis miring terakhir.
  Backend ini tidak mengirim email ke luar.
- `REGISTRATION_EMAIL_VERIFICATION_REQUIRED=0` secara default, jadi pendaftaran
  tidak tertahan menunggu verifikasi.
- `ALLOW_FAKE_EMAILS=1` mengizinkan alamat seperti `budi@hifa` atau
  `budi@contoh.local` lewat `tenancy.validators.validate_email_address`.
  Nilai ini **ditolak keras** bila `DJANGO_DEBUG=0`.

### Frontend

```bash
npm install
npm run build:css      # build static/css/app.css (Tailwind v4 CLI)
npm run watch:css      # mode pantau saat mengembangkan UI
npm run test:theme     # tes unit engine tema (Node test runner)
npm run test:js        # tes utilitas JS global (dropdown unik repeater)
```

`static/css/app.css` adalah hasil build dan di-commit; jangan disunting tangan.
HTMX 2.0.11, AlpineJS 3.17.6, dan cleave-zen 0.0.17 di-vendor di
`static/js/vendor/` dengan atribusi lisensi.

## Tes & lint

```bash
.venv/bin/python -m pytest    # default SQLite + locmem + eager Celery
.venv/bin/ruff check .
.venv/bin/python manage.py makemigrations --check --dry-run
```

`config/test_settings.py` dipakai pytest secara default. Untuk menguji
PostgreSQL, set environment sebelum pytest:

```bash
DB_ENGINE=postgresql DB_NAME=hifa DB_USER=hifa DB_PASSWORD=... .venv/bin/python -m pytest
```

## Autentikasi & API

- `AUTH_USER_MODEL = tenancy.User` dengan `USERNAME_FIELD = "email"`.
- `POST /api/v1/auth/token/` — body `{"email": "...", "password": "..."}` →
  `access` + `refresh` (Bearer).
- `POST /api/v1/auth/token/refresh/`, `/verify/`, `/revoke/` (blacklist refresh token).
- Semua endpoint domain nantinya memuat tenant secara eksplisit lewat
  `X-Tenant-ID` + pengecekan membership; tidak ada manager yang memfilter otomatis.

## Aturan proyek

1. `core/` Python murni tanpa impor Django; uang/jumlah memakai `Decimal`.
2. Isolasi tenant eksplisit di setiap query; setiap view/endpoint baru wajib
   punya tes lintas tenant.
3. Operasi stok/lot dalam `transaction.atomic()` + `select_for_update()`.
4. Migrasi di-commit dan tidak diedit setelah diterapkan; proyek ini memakai
   migrasi awal bersih (tanpa impor migrasi/data Miselium).
5. Tidak ada `alert()`/`confirm()`/`prompt()`; notifikasi memakai toast global.
6. Format angka: titik ribuan, koma desimal; parser `core/angka.py`.
7. Jangan commit rahasia (`.env`, kredensial DB, `SECRET_KEY`).
8. Kerja lewat cabang untuk fitur; commit per tahap.
