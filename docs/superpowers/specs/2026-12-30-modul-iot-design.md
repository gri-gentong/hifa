# Desain Modul IoT — Monitor & Kendali Irigasi Kumbung

Tanggal: 2026-12-30 (diperbarui 2026-12-31)
Status: draf final — menunggu persetujuan user
Roadmap: `docs/STATUS.md` item 8 — "Modul `iot`: perangkat kumbung, ingest sensor, alert, jadwal penyiraman + override"

## Maksud dan Mengapa

Kumbung jamur membutuhkan iklim yang stabil (suhu & kelembapan) dan penyiraman
yang disiplin. Saat ini staf memeriksa kondisi manually dan menyiram sesuai
jadwal sendiri; penyimpangan iklim atau jadwal yang terlewat baru ketahuan
keterlaluan, dan hasilnya adalah baglog gagal berbuah.

Modul `iot` membawa monitoring real-time + kendali nyata dengan **arsitektur
hybrid**: perangkat menjalankan jadwal penyiraman secara mandiri (tahan
internet putus) sambil cloud menjadi sumber kebenaran konfigurasi, pengendali
override, dan pengawas.

1. Perangkat sensor (ESP-32, dan keluarga Arduino yang mampu WiFi) mengirim
   pembacaan suhu/kelembapan ke API ingest.
2. Sistem membandingkan pembacaan dengan ambang per Kumbung dan memicu alert
   in-app bila menyimpang (dengan histeresis + interval re-alert minimum).
3. Jadwal penyiraman per Kumbung dikelola cloud, **disinkronkan ke perangkat
   yang mengeksekusinya secara lokal** (bahkan saat internet putus), dan setiap
   eksekusi dilaporkan ke cloud.
4. Staff/manager dapat override manual (buka/tutup/hentikan) lewat perintah
   cloud yang diprioritaskan firmware di atas jadwal lokal untuk siklus itu.

Pengguna: owner/admin/manager tenant petumbuh jamur; perangkat dipasang di
Kumbung yang sudah dimodelkan di app `production`.

## Tujuan

- Registry perangkat dengan autentikasi kode+token (pola `AttendanceDevice` HR:
  token mentah sekali tampil, hash SHA-256, `token_last4`, toggle aktif,
  `last_seen_at`), terikat tenant dan Kumbung.
- API ingest pembacaan sensor batch idempoten (duplikat dihitung, batch ≤500,
  datetime wajib aware), kolom bertipe `Decimal(5,2)` untuk suhu/kelembapan.
- Ambang (threshold) suhu & kelembapan per Kumbung; evaluasi saat ingest;
  alert in-app dengan dedup + **histeresis** + **interval re-alert minimum 60
  menit** setelah ack.
- Jadwal penyiraman per Kumbung (waktu mulai, durasi, harian/hari tertentu,
  aktif/nonaktif) sebagai sumber kebenaran di cloud; **dieksekusi perangkat
  secara lokal** dari cache flash (mandiri saat internet putus); cloud
  menyediakan endpoint sinkronisasi jadwal + pelaporan eksekusi idempoten.
- Override manual (buka durasi N / tutup / stop) lewat perintah cloud dengan
  ack + prioritas firmware atas jadwal lokal untuk siklus tersebut.
- Watchdog cloud: timeout perintah override; **slot jadwal yang diharapkan vs
  laporan eksekusi** (terlambat > 2 jam tanpa laporan → `schedule_missed`,
  ter-resolve otomatis bila laporan telat tiba); perangkat offline; jadwal
  aktif tanpa perangkat controller.
- Retensi: pembersihan readings > 90 hari (setting) oleh task beat harian.
- UI `/iot/`: dashboard per Kumbung (kondisi terkini, status perangkat, jadwal,
  eksekusi terakhir, alert), manajemen perangkat, panel Kumbung (ambang, jadwal,
  kontrol manual, riwayat eksekusi), riwayat perintah override; tab modul +
  entri sidebar grup "Monitor IoT".
- **Infra Celery diperkenalkan modul ini**: service `worker` + `beat` di
  `compose.yaml`, instruksi README, langkah verifikasi (belum ada proses
  worker/beat di repo).
- Gating fitur `iot` (add-on katalog) + peran; audit otomatis untuk perubahan
  model (`"iot"` ke `_eligible` DAN `audited_model_labels()` di
  `tenancy/audit_trail.py`).

## Bukan Tujuan (v1)

- Tidak ada broker MQTT / WebSocket / Channels (lihat Pendekatan).
- Tidak ada kode firmware di repo ini — hanya kontrak API + panduan tanggung
  jawab firmware (`docs/IOT.md`); eksekusi jadwal lokal adalah tanggung jawab
  firmware (kontrak & panduan didokumentasikan di sini). Sketch firmware
  ESP-32 contoh bersifat opsional (keputusan builder).
- Tidak ada alert email/WhatsApp di v1 — in-app dulu; model alert extensible.
- Tidak ada zoning multi-katup per rak — satu saluran irigasi per Kumbung.
- Tidak ada analitik tren/history chart beyond pembacaan terkini + riwayat
  eksekusi/pembacaan mentah sederhana.
- Tidak ada kalibrasi sensor / manajemen drift.
- Tidak ada "hentikan semua" lintas Kumbung dalam satu perintah (per Kumbung,
  dipicu berurutan dari UI).

## Anti-tujuan (yang membuat modul ini gagal meski "jalan")

- Perintah/halaman eksekusi hilang tanpa jejak → wajib watchdog + alert +
  laporan eksekusi idempoten dari perangkat.
- Kebocoran lintas tenant (perangkat/data/perintah) → semua query terfilter
  `tenant=tenant`; kredensial perangkat tidak pernah bocor ke audit/log/UI
  setelah tampil sekali.
- Spam alert (satu penyimpangan berkelanjutan memicu puluhan notifikasi) →
  dedup alert terbuka + histeresis + interval re-alert minimum.
- Penyiraman ganda → slot jadwal dimiliki perangkat (cloud tidak pernah
  membuat command terjadwal); perintah `open` cloud ditolak bila sudah ada
  `open` pending/dispatched di Kumbung itu.
- Jadwal bergeser karena zona waktu → semua waktu lokal `Asia/Jakarta`
  (`timezone.localtime`), timestamp perangkat aware (NTP).
- Katup menyala tanpa batas → durasi perintah divalidasi 10–3600 detik +
  jeda minimum antarpenyiraman 30 menit (firmware + validasi tumpang tindih
  jadwal).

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
- Celery + Redis terpasang (`config/celery.py`, autodiscover `tasks.py`) tetapi
  **belum ada proses worker/beat yang berjalan di repo**; modul ini
  memperkenalkannya (keputusan user 2026-12-31). `CELERY_BEAT_SCHEDULE` belum
  ada di settings — akan ditambahkan.
- Perubahan file bersama: `config/settings.py` (beat schedule + setting retensi),
  `compose.yaml` (service `worker` + `beat`), `README.md` (instruksi jalan),
  `api/urls.py` (include `iot.api_urls`), `config/urls.py` (include `iot.urls`),
  `tenancy/context_processors.py` (grup nav "Monitor IoT" + `_notification_count`
  alert IoT), `tenancy/templates/tenancy/partials/module_tabs.html` (cabang
  `iot`), `tenancy/views.py` + `tenancy/templates/tenancy/dashboard.html`
  (panel "Perlu perhatian" += item alert IoT), `tenancy/audit_trail.py`
  (`"iot"` ke `_eligible` + `audited_model_labels()`),
  `docs/INTEGRASI-PERANGKAT.md` (catatan supersede parsial). Tidak ada file
  user uncommitted yang disentuh.
- Presimen: `hr` (auth perangkat + ingest batch + gating + token sekali tampil),
  `portal` (notifikasi in-app), `reporting` (pola view+gating).

## Pendekatan

Tiga alternatif komunikasi perangkat dievaluasi (diskusi dengan user, 2026-12-30):

**A. HTTP device API + Celery beat (DIPILIH).**
Perangkat (ESP-32/ESP8266/board Arduino+WiFi — semua bisa HTTPS JSON dari
Arduino IDE) bicara ke `/api/v1/iot/`: auth kode+token (pola HR), POST
pembacaan batch idempoten, poll antrean perintah override (claim + result),
fetch jadwal + lapor eksekusi, heartbeat via `last_seen_at`. Trade-off:
latensi perintah = interval poll (5–15 dtk — cukup untuk katup irigasi);
semua dalam satu codebase Django, testable dengan test client, tanpa
infrastruktur baru (kecuali worker/beat yang memang diperkenalkan modul ini);
board Arduino non-WiFi bisa dijembatani gateway lokal sebagai ekstensi.

**B. MQTT broker + service bridge (DITOLAK).**
Real-time dua arah, standar IoT — tapi butuh broker (Mosquitto/EMQX) + service
bridge terpisah yang harus dideploy/dimonitor, autentikasi & isolasi tenant
diimplement ulang di bridge, dan dua codebase untuk dites.

**C. WebSocket / Django Channels (DITOLAK).**
Koneksi persisten real-time — tapi menambah ASGI server + channels layer +
async views, penyimpangan besar dari monolit WSGI yang ada.

## Keputusan user (2026-12-30/31)

- Modul memberi **kendali nyata ke alat irigasi**: penyiraman berjalan mandiri
  sesuai jadwal atau di-override sesuai keperluan.
- Perangkat: **ESP-32 sudah disiapkan user**; sistem harus mendukung **keluarga
  Arduino** (ESP8266/NodeMCU, Uno R4 WiFi, board Arduino + shield WiFi/Ethernet).
- Pendekatan komunikasi: **A** (HTTP device API + Celery beat).
- Alert: **in-app dulu** (email/WA menyusul).
- **Infra Celery: modul ini yang memperkenalkan worker + beat** — service di
  `compose.yaml`, instruksi README, langkah verifikasi.
- **Kebijakan re-alert: setuju** — alert jenis sama yang masih berlaku
  di-re-alert maks. 1× per 60 menit setelah ack + **histeresis** band (0,5°C /
  2% RH) agar tidak flapping di ambang.
- **Catch-up/keterlambatan: setuju 2 jam** — dipetakan ke hybrid sebagai grace
  period watchdog: slot lokal yang diharapkan tidak terlapor > 2 jam →
  `schedule_missed` (auto-resolve bila laporan telat tiba).
- **Retensi: masuk v1** — pembersihan readings > 90 hari (setting) + dicatat
  di `docs/IOT.md`.
- **Pembagian peran: setuju** — owner/admin/manager = dashboard, baca perangkat,
  jadwal, ambang, kontrol manual, ack alert; owner/admin saja = create/rotasi
  token/toggle perangkat.
- **Fail-safe jadwal lokal: OPSI 2 — HYBRID (2026-12-31).** Perangkat
  menjalankan jadwal lokal dari cache flash (jam NTP); cloud = sumber kebenaran
  konfigurasi + perintah override eksplisit (dengan ack) + pengawasan watchdog.
  Tidak ada penyiraman ganda secara desain: slot jadwal dimiliki perangkat,
  command cloud hanya untuk override. `INTEGRASI-PERANGKAT.md` §3.2 (MQTT)
  digantikan Approach A (HTTP); §3.3 fail-safe **dipertahankan** dan dirinci
  di doc ini.

### Keputusan builder (minor, dari builder check + resolusi hybrid)

- Alert IoT juga tampil di panel "Perlu perhatian" dashboard utama (badge
  `_notification_count` konsisten dengan isinya).
- Fitur IoT mati/langganan → 403 persis pola HR; `docs/IOT.md` mencatat
  firmware sebaiknya mem-buffer + retry saat lapsed (ingest idempoten aman).
- Watchdog/eksekusi melewati Kumbung `is_active=False`.
- Jeda minimum antarpenyiraman 30 menit (konstanta; ditegakkan firmware +
  validasi tumpang tindih jadwal di cloud).
- Sensor di luar rentang layak (-20..60°C, 0..100%) → ditolak dari evaluasi +
  alert `sensor_invalid` (dedup); katup default tertutup + tombol override
  fisik → guidance firmware.
- `"iot"` ke `_eligible` DAN `audited_model_labels()`.
- Jenis alert: `temp_low`, `temp_high`, `humidity_low`, `humidity_high`,
  `device_offline`, `command_failed`, `controller_missing`, `sensor_invalid`,
  `schedule_missed`.
- `IrrigationCommand` disederhanakan menjadi **override manual saja** (tanpa FK
  schedule/trigger_date/source) karena slot jadwal dimiliki perangkat.
- Guard perintah: `open` baru ditolak bila sudah ada `open`
  pending/dispatched di Kumbung itu; perintah manual ditolak bila Kumbung tidak
  punya perangkat controller aktif (pesan jelas, bukan command mati).
- `schedule_missed` ter-resolve otomatis (auto-ack dengan catatan) bila laporan
  eksekusi telat tiba untuk slot tersebut.
- Validasi jadwal: tidak boleh ada tumpang tindih jendela (start..start+duration)
  antar jadwal aktif Kumbung yang sama.
- Retensi v1 hanya `IoTReading` (90 hari); `IrrigationExecution` volume kecil
  (~beberapa baris/hari/Kumbung) — tidak dibersihkan di v1.

## Arsitektur & Model Data (app `iot`)

Semua model: `tenant` FK (CASCADE, `related_name` eksplisit), validasi FK satu
tenant di `clean()`, pesan ValidationError Indonesia.

Aliran data hybrid:

```text
[cloud]  jadwal (sumber kebenaran) ──GET /schedules/──▶ [perangkat]
[cloud]  ambang/threshold ◀─evaluasi─ ingest readings ◀──POST /readings/── [sensor]
[cloud]  override manual ──command (poll/claim/result)──▶ [perangkat→katup]
[perangkat] eksekusi lokal (jadwal cache + jam NTP) ──POST /executions/──▶ [cloud]
[cloud]  watchdog: slot vs laporan; timeout command; offline ──▶ alert in-app
```

### `IoTDevice`
- `name` CharField(80); `code` CharField(40) **unique global** (pola HR);
  `token_hash` CharField(64); `token_last4` CharField(4); `is_active` bool
  default True; `kumbung` FK `production.Kumbung` PROTECT (required);
  `is_controller` bool default False (boleh mengeksekusi jadwal + perintah);
  `last_seen_at` DateTime null; `notes` TextField blank; timestamps.
- **Invariant: maksimal satu perangkat aktif `is_controller` per Kumbung**
  (divalidasi saat save/update; sensor boleh banyak).
- Token: `secrets.token_urlsafe(32)`; hash SHA-256; mentah hanya saat
  create/rotate (render sekali, tidak di session/flash/audit). Helper token
  lokal di `iot/` (duplikasi sadar ~10 baris dari HR demi menghindari kopling
  lintas app — keputusan builder).

### `IoTReading`
- `device` FK PROTECT; `kumbung` FK PROTECT (denormalized dari device);
  `device_log_id` CharField(100); `occurred_at` DateTime (aware, dilaporkan
  perangkat); `temperature_c` Decimal(5,2) null; `humidity_pct` Decimal(5,2)
  null; `received_at` auto.
- `UniqueConstraint(tenant, device, device_log_id)` — idempotensi batch.
- Check: minimal satu metrik non-null per pembacaan.

### `IoTThreshold`
- `kumbung` FK PROTECT **unique per tenant** (satu set ambang per Kumbung);
  `temp_min`/`temp_max`/`humidity_min`/`humidity_max` Decimal(5,2) null
  (null = tidak dicek); `enabled` bool default True; `updated_at`.
- Validasi: bila terisi, min < max.
- Histeresis: band tetap (0,5°C / 2% RH) dipakai evaluasi — alert menyala saat
  keluar band DAN kembali masuk band untuk re-arm (detail di section Alert).

### `IoTAlert`
- `kumbung` FK PROTECT; `device` FK null SET_NULL; `kind` TextChoices (lihat
  daftar di keputusan builder); `message` CharField(200) Indonesia (contoh:
  "Suhu Kumbung A 31.20°C melebihi batas maksimum 28.00°C"); `value`/
  `threshold` Decimal null; `created_at`; `acknowledged_at`/`acknowledged_by`
  null; `resolved_note` CharField(200) blank (untuk auto-resolve).
- **Dedup:** alert baru `(kumbung, kind)` dibuat hanya bila tidak ada alert
  type sama yang belum di-acknowledge untuk Kumbung itu.
- **Re-alert:** setelah ack, kondisi masih menyimpang → alert baru dibuat maks.
  1× per 60 menit (interval minimum, konstanta).
- **Histeresis:** evaluasi memakai band histeresis — kondisi "keluar" dihitung
  terhadap ambang, "masuk kembali" (re-arm) terhadap ambang ± band; mencegah
  flapping di sekitar ambang.
- Ack: UI (owner/admin/manager) → `acknowledged_at/by`. Auto-resolve
  `schedule_missed` oleh laporan telat → `acknowledged_at=now` +
  `resolved_note`.

### `WateringSchedule`
- `kumbung` FK PROTECT; `name` CharField(80); `start_time` TimeField (lokal
  Asia/Jakarta); `duration_seconds` PositiveInteger, validator 10..3600;
  `daily` bool default True; `weekdays` CharField("") bila daily, lain comma-
  separated "0..6" (0=Senin) — divalidasi; `enabled` bool default True;
  `created_by` FK null SET_NULL; timestamps.
- **Di-fetch perangkat controller via `GET /iot/schedules/`** dan cache di
  flash; eksekusi adalah tanggung jawab perangkat.
- Beberapa jadwal per Kumbung diperbolehkan; **validasi tumpang tindih**: jendela
  (start..start+duration) tidak boleh tumpang tindih antar jadwal aktif Kumbung
  yang sama.

### `IrrigationCommand` (override manual saja)
- Cloud **tidak** membuat command untuk slot terjadwal (dimiliki perangkat);
  model ini khusus override eksplisit dari UI.
- `kumbung` FK PROTECT; `kind` TextChoices `open`|`close`|`stop`;
  `duration_seconds` null (wajib untuk `open`; validator 10..3600);
  `status` TextChoices `pending`|`dispatched`|`completed`|`failed`|`cancelled`;
  `created_by` FK null; `created_at`, `dispatched_at`, `completed_at` null;
  `result_note` CharField(200) blank.
- Guard: `open` baru ditolak bila sudah ada `open` pending/dispatched di
  Kumbung itu; semua command manual ditolak bila Kumbung tidak punya perangkat
  controller aktif (pesan jelas).
- Semantik `stop`: batalkan (`cancelled`) command `open` pending/dispatched
  Kumbung tsb, lalu buat command `stop` (perangkat menutup katup segera).

### `IrrigationExecution` (laporan eksekusi lokal perangkat)
- `schedule` FK PROTECT (related_name `executions`); `device` FK PROTECT;
  `kumbung` FK PROTECT (denormalized); `device_log_id` CharField(100);
  `started_at`/`ended_at` DateTime (aware, dilaporkan perangkat); `status`
  TextChoices `completed`|`failed`; `note` CharField(200) blank; `received_at`
  auto.
- `UniqueConstraint(tenant, device, device_log_id)` — idempotensi batch
  laporan (perangkat mengantre saat offline, flush saat reconnect).
- Watchdog memakainya untuk membandingkan slot diharapkan vs terlapor.

## Kontrak API Perangkat (`iot/api_urls.py`, prefix `/api/v1/iot/`)

Auth: header `X-Device-Code` + `X-Device-Token` (pola HR; perbandingan
constant-time via `hmac.compare_digest`; respons error generik tanpa detail
internal; semua endpoint meng-update `last_seen_at` perangkat).

- `POST /readings/` — body `{"readings": [{device_log_id, occurred_at,
  temperature_c?, humidity_pct?}]}` (≤500). Validasi: datetime aware, metrik
  dalam rentang layak, device_log_id ≤100. Respons:
  `{"accepted": n, "duplicates": n, "alerts_created": n}`. Evaluasi threshold
  (dengan histeresis) dilakukan sinkron saat ingest.
- `GET /schedules/` — jadwal penyiraman aktif untuk Kumbung perangkat (hanya
  bila `is_controller`): `[{id, name, start_time, duration_seconds, daily,
  weekdays}]`. Perangkat cache di flash; fetch ulang tiap poll.
- `POST /executions/` — batch laporan eksekusi lokal
  `{"executions": [{device_log_id, schedule_id, started_at, ended_at, status,
  note?}]}` (≤500). Idempoten per (device, device_log_id). Perangkat mengantre
  saat offline, flush saat reconnect. Respons: `{"accepted": n,
  "duplicates": n}`.
- `GET /commands/` — daftar command override `pending` untuk Kumbung perangkat
  (hanya `is_controller`): `[{id, kind, duration_seconds, created_at}]`.
- `POST /commands/<id>/claim/` — `pending` → `dispatched` (set `dispatched_at`).
- `POST /commands/<id>/result/` — body `{"status": "completed"|"failed",
  "note"?}` — hanya dari `dispatched` → terminal.
- **Tidak ada endpoint pemicu jadwal terjadwal dari cloud** — slot jadwal
  dimiliki perangkat (hybrid).
- Exception domain `iot.errors` (pola HR): `DeviceAuthError(status_code,
  message)`, `IoTPayloadError(message)`; view memetakan ke 401/403/400.

Dokumentasikan kontrak ini (endpoint, auth, contoh payload, guidance poll 5–15
dtk, retry/backoff, jam device wajib NTP) di `docs/IOT.md`, termasuk
**tanggung jawab firmware eksekusi jadwal lokal**: NTP sync + jam free-run,
cache jadwal di flash, mesin eksekusi lokal pada `start_time` dengan durasi,
katup default tertutup, jeda minimum 30 menit antarpenyiraman, antrean laporan
+ retry sampai ack, **prioritas perintah cloud atas jadwal lokal untuk siklus
tersebut**, tombol override fisik. Sketch ESP-32 contoh opsional (non-normatif).

## Otomasi & Watchdog (Celery)

Penyiraman terjadwal dijalankan perangkat; task beat cloud = pengawasan +
pembersihan. `CELERY_BEAT_SCHEDULE` (settings) + `iot/tasks.py`:

- `iot.watchdog` — tiap 300 dtk:
  - Command override: `pending` > 5 menit → `failed` + alert `command_failed`;
    `dispatched` tanpa result (open: `duration_seconds + 5 menit` grace;
    close/stop: 5 menit) → `failed` + alert.
  - Slot jadwal: untuk setiap jadwal aktif (Kumbung aktif), slot hari ini/kemarin
    yang cocok daily/weekdays dan sudah lewat `start_time + 2 jam` TANPA
    `IrrigationExecution` → alert `schedule_missed` (dedup; **auto-resolve**
    bila laporan telat tiba untuk slot itu).
  - Jadwal aktif Kumbung tanpa perangkat controller aktif → alert
    `controller_missing` (dedup).
  - Perangkat aktif dengan `last_seen_at` < now−15 menit (atau NULL setelah
    pernah terlihat) → alert `device_offline` (dedup).
- `iot.cleanup_readings` — harian: hapus `IoTReading` lebih tua dari
  `IOT_READING_RETENTION_DAYS` (default 90, setting).

Task dipanggil langsung (sinkron) dalam tes; beat hanya wiring produksi.
**Modul ini memperkenalkan proses worker + beat** (service compose + README).

## UI & Navigasi (`iot/views.py`, `iot/urls.py`, prefix `/iot/`)

Decorator `iot_required` + `iot_roles_required(*roles)` (pola `hr/access.py`;
pesan fitur: "Fitur Monitor IoT belum aktif untuk tenant ini.").

Peran (disetujui user):
- **owner/admin/manager**: dashboard, daftar/detail perangkat (baca), riwayat
  perintah, CRUD jadwal, set ambang, kontrol manual (buka/tutup/stop), ack
  alert.
- **owner/admin saja**: manajemen registry perangkat (buat, rotasi token,
  toggle aktif/nonaktif).

Halaman:
- `/iot/` dashboard: kartu per Kumbung (pembacaan terkini + status terhadap
  ambang: normal/rendah/tinggi/tidak-dicek, status controller online/offline,
  jadwal hari ini, **eksekusi terakhir (laporan perangkat)**, jumlah alert
  terbuka), panel alert (ack), kontrol cepat per Kumbung (buka N menit —
  pilihan 5/15/30 + input bebas dibatasi validator, tutup, stop), tautan riwayat.
- `/iot/perangkat/` daftar; `/iot/perangkat/baru/` form (create → render detail
  dengan `new_token` sekali); `/iot/perangkat/<id>/` detail (status, Kumbung,
  controller, token_last4, last_seen, rotate/toggle untuk owner/admin);
  `/iot/perangkat/<id>/rotasi-token/` POST.
- `/iot/kumbung/` daftar Kumbung + ringkasan ambang/jadwal;
  `/iot/kumbung/<id>/` panel per Kumbung: form ambang, daftar+CRUD jadwal,
  kontrol manual, **riwayat eksekusi terbaru**.
- `/iot/perintah/` riwayat command override (filter Kumbung/status/tanggal),
  baris expandable dengan `result_note`.
- `module_tabs` cabang `iot`: Ringkasan, Perangkat, Kumbung, Riwayat Perintah.
- Sidebar: grup workflow baru `("iot", "Monitor IoT")` + entri "Monitor IoT" →
  `iot-dashboard`, ikon existing `bell`.
- `_notification_count` (context_processors) += jumlah alert IoT belum ack;
  panel "Perlu perhatian" dashboard utama += item alert IoT (link `/iot/`);
  `config/urls.py` += `path("iot/", include("iot.urls"))`; `api/urls.py` +=
  `path("iot/", include("iot.api_urls"))`.

## Audit & Keamanan

- `"iot"` ke `_eligible` DAN `audited_model_labels()` di
  `tenancy/audit_trail.py` → perubahan model (perangkat, jadwal, ambang,
  perintah, eksekusi, ack alert) ter-audit otomatis.
- Tidak ada audit READ eksplisit (bukan data upah) — keputusan builder.
- Token perangkat: tidak pernah dicatat di audit/log, tidak masuk flash
  session; tampil sekali saat create/rotate.
- Isolasi tenant: semua query `tenant=tenant`; object lain tenant → 404;
  perangkat tidak boleh mengambil jadwal/mengklaim perintah/melaporkan
  eksekusi Kumbung lain.

## Tes (per domain, pytest-django)

- `test_models.py`: validasi model, invariant controller-per-Kumbung,
  constraint idempotensi reading & execution, validator durasi/weekdays/
  tumpang tindih jadwal.
- `test_api.py`: auth perangkat (401/403 generik, tanpa bocor hash), ingest
  idempoten + duplikat + batch >500 + naive datetime 400, fetch schedules
  (controller only, Kumbung sendiri), laporan executions (idempoten, batch,
  lintas-tenant ditolak), claim/result state machine, `last_seen_at`.
- `test_automation.py`: `watchdog` (timeout command, `schedule_missed` +
  auto-resolve laporan telat, `controller_missing`, device offline, Kumbung
  nonaktif dilewati), `cleanup_readings` (retensi 90 hari).
- `test_alerts.py`: evaluasi threshold (low/high/unchecked/disabled),
  histeresis (flapping di ambang), dedup + re-alert 60 menit, ack.
- `test_views.py`: gating fitur (403 verbatim), peran (manager vs owner/admin
  per route), 404 lintas tenant, CRUD jadwal/ambang/perangkat, kontrol manual
  (+guard open ganda, +semantik stop, +tolak tanpa controller), token sekali
  tampil, audit otomatis.
- `test_navigation.py`: grup sidebar + tab modul + `_notification_count` +
  panel "Perlu perhatian".

## Yang Diserahkan ke Builder

- Markup template persis mengikuti partial shell yang ada; layout kartu/panel.
- Detail form Django (field_spans, AngkaDecimalField untuk ambang/durasi bila
  cocok) mengikuti pola `sales/forms.py`/`hr/forms.py`.
- Konstanta timing watchdog (default di atas: 5/5/15/30/60 menit, grace 2 jam)
  dan rentang layak sensor.
- Struktur file internal (`iot/services.py` untuk logika ingest/schedule-sync/
  alert/watchdog agar view tipis), urutan task, dan nama test per file.
- Composition service worker/beat di `compose.yaml` + instruksi README +
  langkah verifikasi (versi image, command, restart policy) mengikuti pola
  service `db`/`redis` yang ada.
- Apakah sketch firmware ESP-32 contoh disertakan di `docs/IOT.md` (opsional).
- Detail migrasi (nama, urutan) dan seed/fixture tes.

## Estimasi Ukuran

Modul seukuran HR tetapi tanpa matematika payroll; hybrid menambah 1 model
(`IrrigationExecution`) + 2 endpoint (schedules, executions) + panduan firmware:
~7 model + migrasi, auth + API perangkat (6 endpoint), 2 task beat,
threshold+histeresis+alert, jadwal, UI ~7 halaman + tab + nav + panel
dashboard, perubahan ~9 file bersama (termasuk compose/README), ~80-100 tes.
Perkiraan 15-19 task implementasi + verifikasi akhir.