# Desain Modul IoT — Monitor & Kendali Irigasi Kumbung

Tanggal: 2026-12-30
Status: draf (menunggu builder check + persetujuan user)
Roadmap: `docs/STATUS.md` item 8 — "Modul `iot`: perangkat kumbung, ingest sensor, alert, jadwal penyiraman + override"

## Maksud dan Mengapa

Kumbung jamur membutuhkan iklim yang stabil (suhu & kelembapan) dan penyiraman
yang disiplin. Saat ini staf memeriksa kondisi manually dan menyiram sesuai
jadwal sendiri; penyimpangan iklim atau jadwal yang terlewat baru ketahuan
keterlaluan, dan hasilnya adalah baglog gagal berbuah.

Modul `iot` membawa monitoring real-time + kendali nyata:

1. Perangkat sensor (ESP-32, dan keluarga Arduino yang mampu WiFi) mengirim
   pembacaan suhu/kelembapan ke API ingest.
2. Sistem membandingkan pembacaan dengan ambang per Kumbung dan memicu alert
   in-app bila menyimpang.
3. Jadwal penyiraman per Kumbung dieksekusi otomatis (Celery beat) sebagai
   perintah ke perangkat pengendali (katup/pompa), dengan lapor-hasil dari
   perangkat.
4. Staff/manager dapat override manual (buka/tutup/hentikan) sesuai keperluan.

Pengguna: owner/admin/manager tenant petumbuh jamur; perangkat dipasang di
Kumbung yang sudah dimodelkan di app `production`.

## Tujuan

- Registry perangkat dengan autentikasi kode+token (pola `AttendanceDevice` HR:
  token mentah sekali tampil, hash SHA-256, `token_last4`, toggle aktif,
  `last_seen_at`), terikat tenant dan Kumbung.
- API ingest pembacaan sensor batch idempoten (duplikat dihitung, batch ≤500,
  datetime wajib aware), kolom bertipe `Decimal(5,2)` untuk suhu/kelembapan.
- Ambang (threshold) suhu & kelembapan per Kumbung; evaluasi saat ingest;
  alert in-app dengan dedup (satu alert terbuka per jenis per Kumbung).
- Jadwal penyiraman per Kumbung (waktu mulai, durasi, harian/hari tertentu,
  aktif/nonaktif) dieksekusi otomatis oleh Celery beat → antrean perintah →
  perangkat eksekusi → lapor hasil; idempoten per jadwal per hari.
- Override manual: buka irigasi (durasi), tutup, hentikan semua — dengan
  semantics "stop" yang membatalkan perintah buka yang masih pending.
- Siklus hidup perintah + watchdog: pending→dispatched→completed/failed;
  watchdog menandai perintah yang tidak di-claim/tidak terlapor dan perangkat
  offline, memicu alert (tidak ada kehilangan perintah diam-diam).
- UI `/iot/`: dashboard per Kumbung (kondisi terkini, status perangkat,
  jadwal, alert), manajemen perangkat, panel Kumbung (ambang, jadwal, kontrol
  manual), riwayat perintah; tab modul + entri sidebar grup "Monitor IoT".
- Gating fitur `iot` (add-on katalog) + peran; audit otomatis untuk perubahan
  model (`"iot"` ditambahkan ke `_eligible` di `tenancy/audit_trail.py`).

## Bukan Tujuan (v1)

- Tidak ada broker MQTT / WebSocket / Channels (lihat Pendekatan).
- Tidak ada kode firmware di repo ini — hanya kontrak API (`docs/IOT.md`);
  sketch firmware ESP-32 contoh bersifat opsional (keputusan builder).
- Tidak ada alert email/WhatsApp di v1 — in-app dulu; model alert extensible.
- Tidak ada zoning multi-katup per rak — satu saluran irigasi per Kumbung;
  target per-rak adalah ekstensi masa depan.
- Tidak ada analitik tren/history chart beyond tampilan pembacaan terkini +
  riwayat mentah per Kumbung (tabel sederhana).
- Tidak ada kalibrasi sensor / manajemen drift.
- Tidak ada kontrol beberapa Kumbung sekaligus dalam satu perintah ("hentikan
  semua" = per Kumbung, dipicu berurutan dari UI).

## Anti-tujuan (yang membuat modul ini gagal meski "jalan")

- Perintah hilang tanpa jejak (perangkat tidak ack) → wajib watchdog + alert.
- Kebocoran lintas tenant (perangkat/data/perintah) → semua query terfilter
  `tenant=tenant`; kredensial perangkat tidak pernah bocor ke audit/log/UI
  setelah tampil sekali.
- Spam alert (satu penyimpangan berkelanjutan memicu puluhan notifikasi) →
  dedup via alert terbuka per (Kumbung, jenis).
- Jadwal bergeser karena zona waktu → semua waktu lokal `Asia/Jakarta`
  (`timezone.localtime`), timestamp perangkat aware.
- Katup menyala tanpa batas → durasi perintah dibatasi validator (10 detik s/d
  3600 detik).

## Constraint

- Berulang dari seluruh proyek: pesan UI/validasi/API berbahasa Indonesia;
  query eksplisit `tenant=tenant`; FK lintas tenant divalidasi; `Decimal`
  tanpa `float`; waktu timezone-aware; grouping hari lokal.
- Tidak ada kelas CSS baru, warna hardcoded, atau kenaikan `STATIC_VERSION`;
  template memakai partial shell yang ada (`page_header`, `ledger-panel`,
  `data-table`, `empty_state`, `status_badge`, `metric`/`signal-strip`,
  `pagination`, `form_field`, `module_tabs`).
- Fitur `iot` sudah di-seed sebagai add-on non-core (`seed_catalog.py`,
  sort 85) — gating memakai `feature_enabled(tenant, "iot")`.
- Celery + Redis sudah terpasang (`config/celery.py`, autodiscover `tasks.py`
  per app); `CELERY_BEAT_SCHEDULE` belum ada di settings — akan ditambahkan
  (satu-satunya perubahan settings yang dibutuhkan modul ini).
- Perubahan file bersama yang diperlukan: `config/settings.py` (beat
  schedule), `api/urls.py` (include `iot.api_urls`),
  `config/urls.py` (include `iot.urls`), `tenancy/context_processors.py`
  (grup nav "Monitor IoT" + `_notification_count` alert IoT),
  `tenancy/templates/tenancy/partials/module_tabs.html` (cabang `iot`),
  `tenancy/audit_trail.py` (`"iot"` ke `_eligible`). Tidak ada file user
  uncommitted yang disentuh.
- Presimen yang ditaiki: `hr` (auth perangkat + ingest batch + gating +
  token sekali tampil), `portal` (notifikasi in-app), `reporting` (ekspor/
  PDF tidak relevan di sini, tapi pola view+gating sama).

## Pendekatan

Tiga alternatif komunikasi perangkat dievaluasi (diskusi dengan user, 2026-12-30):

**A. HTTP device API + Celery beat (DIPILIH).**
Perangkat (ESP-32/ESP8266/board Arduino+WiFi — semua bisa HTTPS JSON dari
Arduino IDE) bicara ke `/api/v1/iot/`: auth kode+token (pola HR), POST
pembacaan batch idempoten, poll antrean perintah (claim + result), heartbeat
via `last_seen_at`. Jadwal dievaluasi Celery beat per menit → baris perintah.
Trade-off: latensi perintah = interval poll (5–15 dtk — cukup untuk katup
irigasi); semua dalam satu codebase Django, testable dengan test client, tanpa
infrastruktur baru; board Arduino non-WiFi bisa dijembatani gateway lokal
(pola agen HR) sebagai ekstensi masa depan.

**B. MQTT broker + service bridge (DITOLAK).**
Real-time dua arah, standar IoT — tapi butuh broker (Mosquitto/EMQX) + service
bridge terpisah (paho-mqtt) yang harus dideploy/dimonitor, autentikasi &
isolasi tenant diimplement ulang di bridge, dan dua codebase untuk dites.
Berlebihan untuk kendali katup ber-gradi detik dengan jumlah perangkat kecil.

**C. WebSocket / Django Channels (DITOLAK).**
Koneksi persisten real-time — tapi menambah ASGI server + channels layer +
async views, penyimpangan besar dari monolit WSGI yang ada. Tidak sepadan.

## Keputusan user (2026-12-30)

- Modul memberi **kendali nyata ke alat irigasi** (bukan sekadar pencatat):
  penyiraman berjalan mandiri sesuai jadwal atau di-override sesuai keperluan.
- Perangkat: **ESP-32 sudah disiapkan user**; sistem harus mendukung **keluarga
  Arduino** (ESP8266/NodeMCU, Uno R4 WiFi, board Arduino + shield WiFi/Ethernet).
- Pendekatan komunikasi: **A** (HTTP device API + Celery beat).
- Alert: asisten user — in-app dulu (email/WA menyusul).

## Arsitektur & Model Data (app `iot`)

Semua model: `tenant` FK (CASCADE, `related_name` eksplisit), validasi FK satu
tenant di `clean()`, pesan ValidationError Indonesia.

### `IoTDevice`
- `name` CharField(80); `code` CharField(40) **unique global** (pola HR);
  `token_hash` CharField(64); `token_last4` CharField(4); `is_active` bool
  default True; `kumbung` FK `production.Kumbung` PROTECT (required);
  `is_controller` bool default False (perangkat boleh mengeksekusi perintah);
  `last_seen_at` DateTime null; `notes` TextField blank; timestamps.
- **Invariant: maksimal satu perangkat aktif `is_controller` per Kumbung**
  (divalidasi saat save/update; sensor boleh banyak). Keputusan builder-marked:
  menyederhanakan pengiriman perintah v1 (satu tujuan per perintah).
- Token: `secrets.token_urlsafe(32)`; hash SHA-256; mentah hanya tersedia saat
  create/rotate (render sekali, tidak di session/flash/audit). Helper token
  didefinisikan lokal di `iot/` (duplikasi sadar ~10 baris dari HR demi
  menghindari kopling lintas app — keputusan builder).

### `IoTReading`
- `device` FK PROTECT; `kumbung` FK PROTECT (denormalized dari device untuk
  query/alert); `device_log_id` CharField(100); `occurred_at` DateTime (aware,
  dilaporkan perangkat); `temperature_c` Decimal(5,2) null; `humidity_pct`
  Decimal(5,2) null; `received_at` auto.
- `UniqueConstraint(tenant, device, device_log_id)` — idempotensi batch.
- Check: minimal satu metrik non-null per pembacaan.

### `IoTThreshold`
- `kumbung` FK PROTECT **unique per tenant** (satu set ambang per Kumbung);
  `temp_min`/`temp_max`/`humidity_min`/`humidity_max` Decimal(5,2) null
  (null = tidak dicek); `enabled` bool default True; `updated_at`.
- Validasi: bila terisi, min < max.

### `IoTAlert`
- `kumbung` FK PROTECT; `device` FK null SET_NULL; `kind` TextChoices:
  `temp_low`, `temp_high`, `humidity_low`, `humidity_high`, `device_offline`,
  `command_failed`, `controller_missing`; `message` CharField(200) Indonesia
  (contoh: "Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C");
  `value`/`threshold` Decimal null; `created_at`; `acknowledged_at`/
  `acknowledged_by` null.
- **Dedup:** alert baru `(kumbung, kind)` dibuat hanya bila tidak ada alert
  type sama yang belum di-acknowledge untuk Kumbung itu.
- Ack: UI (owner/admin/manager) → `acknowledged_at/by`.

### `WateringSchedule`
- `kumbung` FK PROTECT; `name` CharField(80); `start_time` TimeField (lokal
  Asia/Jakarta); `duration_seconds` PositiveInteger, validator 10..3600;
  `daily` bool default True; `weekdays` CharField("") bila daily, lain comma-
  separated "0..6" (0=Senin) — divalidasi; `enabled` bool default True;
  `created_by` FK null SET_NULL; timestamps.
- Beberapa jadwal per Kumbung diperbolehkan (mis. pagi + sore).

### `IrrigationCommand`
- `kumbung` FK PROTECT; `schedule` FK null SET_NULL; `source` TextChoices
  `schedule`|`manual`; `kind` TextChoices `open`|`close`|`stop`;
  `duration_seconds` null (wajib untuk `open`); `trigger_date` DateField null;
  `status` TextChoices `pending`|`dispatched`|`completed`|`failed`|`cancelled`;
  `created_by` FK null; `created_at`, `dispatched_at`, `completed_at` null;
  `result_note` CharField(200) blank.
- `UniqueConstraint(schedule, trigger_date, condition=schedule__isnull=False)`
  — satu eksekusi per jadwal per hari (idempoten terhadap beat overlap/catch-up).
- Semantik `stop` (manual): batalkan (`cancelled`) perintah `open` yang masih
  `pending`/`dispatched` untuk Kumbung tsb, lalu buat perintah `stop` (perangkat
  menutup katup segera). Keputusan builder-marked.
- Perintah schedule dibuat hanya bila Kumbung punya perangkat controller aktif;
  bila tidak ada → skip + alert `controller_missing` (dedup).

## Kontrak API Perangkat (`iot/api_urls.py`, prefix `/api/v1/iot/`)

Auth: header `X-Device-Code` + `X-Device-Token` (pola HR; perbandingan
constant-time via `hmac.compare_digest`; respons error generik tanpa detail
internal; semua endpoint meng-update `last_seen_at` perangkat).

- `POST /readings/` — body `{"readings": [{device_log_id, occurred_at,
  temperature_c?, humidity_pct?}]}` (≤500). Validasi: datetime aware, metrik
  dalam rentang masuk akal (mis. -20..60°C, 0..100%), device_log_id ≤100.
  Respons: `{"accepted": n, "duplicates": n, "alerts_created": n}`.
  Evaluasi threshold per Kumbung dilakukan sinkron saat ingest.
- `GET /commands/` — daftar perintah `pending` untuk Kumbung perangkat
  (hanya bila `is_controller`): `[{id, kind, duration_seconds, created_at}]`.
- `POST /commands/<id>/claim/` — `pending` → `dispatched` (set `dispatched_at`).
  Tolak bila bukan perintah perangkat itu / status salah.
- `POST /commands/<id>/result/` — body `{"status": "completed"|"failed",
  "note"?}` — hanya dari status `dispatched` → terminal.
- Exception domain `iot.errors` (pola HR): `DeviceAuthError(status_code,
  message)`, `IoTPayloadError(message)`; view memetakan ke 401/403/400.

Dokumentasikan kontrak ini (endpoint, auth, contoh payload, guidance poll 5–15
dtk, retry/backoff, jam device wajib NTP/aware) di `docs/IOT.md`. Sketch
ESP-32 contoh opsional di dokumen yang sama (non-normatif).

## Otomasi & Watchdog (Celery)

`CELERY_BEAT_SCHEDULE` (settings) + `iot/tasks.py` (autodiscover):

- `iot.execute_schedules` — tiap 60 dtk: untuk setiap `WateringSchedule`
  `enabled`: bila `daily` atau hari-ini ∈ `weekdays`, dan
  `timezone.localtime().time() >= start_time`, dan belum ada command
  `(schedule, hari-ini)` → buat `IrrigationCommand(open, duration, source=
  schedule)` bila Kumbung punya controller aktif (else alert
  `controller_missing`). Catch-up dalam hari yang sama diperbolehkan (beat
  mati sesaat → perintah tetap dibuat saat beat hidup lagi).
- `iot.watchdog` — tiap 300 dtk:
  - command `pending` > 5 menit → `failed` + alert `command_failed`;
  - command `dispatched` tanpa result: `open` lewat `duration_seconds + 5
    menit` grace → `failed` + alert; `close`/`stop` lewat 5 menit → `failed`
    + alert;
  - perangkat aktif dengan `last_seen_at` < now−15 menit (atau NULL setelah
    pernah terlihat) → alert `device_offline` (dedup).

Task dipanggil langsung (sinkron) dalam tes; beat hanya wiring produksi.

## UI & Navigasi (`iot/views.py`, `iot/urls.py`, prefix `/iot/`)

Decorator `iot_required` + `iot_roles_required(*roles)` (pola `hr/access.py`;
pesan fitur: "Fitur Monitor IoT belum aktif untuk tenant ini.").

Peran (usulan — koreksi user disambut):
- **owner/admin/manager**: dashboard, daftar/detail perangkat (baca), riwayat
  perintah, CRUD jadwal, set ambang, kontrol manual (buka/tutup/stop), ack
  alert.
- **owner/admin saja**: manajemen registry perangkat (buat, rotasi token,
  toggle aktif/nonaktif) — kredensial sensitif, sama seperti perangkat HR.

Halaman:
- `/iot/` dashboard: kartu per Kumbung (pembacaan terkini + status terhadap
  ambang: normal/rendah/tinggi/tidak-dicek, status controller online/offline,
  jadwal hari ini, jumlah alert terbuka), panel alert (ack), kontrol cepat
  per Kumbung (buka N menit — pilihan 5/15/30 + input bebas dibatasi validator,
  tutup, stop), tautan riwayat.
- `/iot/perangkat/` daftar; `/iot/perangkat/baru/` form (create → render
  detail dengan `new_token` sekali); `/iot/perangkat/<id>/` detail (status,
  Kumbung, controller, token_last4, last_seen, rotate/toggle untuk
  owner/admin); `/iot/perangkat/<id>/rotasi-token/` POST.
- `/iot/kumbung/` daftar Kumbung + ringkasan ambang/jadwal;
  `/iot/kumbung/<id>/` panel per Kumbung: form ambang, daftar+CRUD jadwal
  (inline/modal form), kontrol manual.
- `/iot/perintah/` riwayat perintah (filter Kumbung/status/tanggal), baris
  expandable dengan `result_note`.
- `module_tabs` cabang `iot`: Ringkasan, Perangkat, Kumbung, Riwayat Perintah.
- Sidebar: grup workflow baru `("iot", "Monitor IoT")` + entri "Monitor IoT"
  → `iot-dashboard`, ikon existing `bell` (tidak menambah sprite).
- `_notification_count` (context_processors) += jumlah alert IoT belum ack
  (link ke `iot-dashboard`); `config/urls.py` += `path("iot/",
  include("iot.urls"))`; `api/urls.py` += `path("iot/",
  include("iot.api_urls"))`.

## Audit & Keamanan

- `"iot"` ditambahkan ke `_eligible` di `tenancy/audit_trail.py` → perubahan
  model (perangkat, jadwal, ambang, perintah, ack alert) ter-audit otomatis
  (actor dari konteks request; create/rotate token menyimpan hash, bukan
  token mentah).
- Tidak ada audit READ eksplisit (bukan data upah) — keputusan builder-marked.
- Token perangkat: tidak pernah dicatat di audit/log, tidak masuk flash
  session; tampil sekali saat create/rotate.
- Isolasi tenant: semua query `tenant=tenant`; object lain tenant → 404;
  perangkat tidak boleh mengirim/mengklaim perintah Kumbung lain.

## Tes (per domain, pytest-django)

- `test_models.py`: validasi model, invariant controller-per-Kumbung,
  constraint idempotensi reading & command, validator durasi/weekdays.
- `test_api.py`: auth perangkat (401/403 generik, tanpa bocor hash), ingest
  idempoten + duplikat + batch >500 + naive datetime 400, claim/result state
  machine, lintas-tenant 404, `last_seen_at`.
- `test_automation.py`: `execute_schedules` (daily/weekdays/catch-up/idempoten
  per hari/controller-missing), `watchdog` (pending timeout, dispatched
  timeout, device offline).
- `test_alerts.py`: evaluasi threshold (low/high/unchecked/disabled), dedup
  alert terbuka, ack.
- `test_views.py`: gating fitur (403 verbatim), peran (manager vs owner/admin
  per route), 404 lintas tenant, CRUD jadwal/ambang/perangkat, kontrol manual
  (+semantik stop), token sekali tampil, audit otomatis.
- `test_navigation.py`: grup sidebar + tab modul + `_notification_count`.

## Yang Diserahkan ke Builder

- Markup template persis mengikuti partial shell yang ada; layout kartu/panel.
- Detail form Django (field_spans, AngkaDecimalField untuk ambang/durasi bila
  cocok) mengikuti pola `sales/forms.py`/`hr/forms.py`.
- Konstanta timing watchdog (default di atas: 5/5/15 menit) dan nilai validasi
  rentang masuk akal sensor.
- Struktur file internal (`iot/services.py` untuk logika ingest/schedule/
  alert agar view tipis), urutan task, dan nama test per file.
- Apakah sketch firmware ESP-32 contoh disertakan di `docs/IOT.md` (opsional).
- Detail migrasi (nama, urutan) dan seed/fixture tes.

## Estimasi Ukuran

Modul seukuran HR tetapi tanpa matematika payroll: ~6 model + migrasi, auth +
API perangkat (4 endpoint), 2 task beat, threshold+alert, jadwal, UI ~7 halaman
+ tab + nav, perubahan 6 file bersama, ~70-90 tes. Perkiraan 14-18 task
implementasi + verifikasi akhir.