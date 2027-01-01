# Kontrak Perangkat dan Panduan Firmware IoT Kumbung

Dokumen ini adalah kontrak resmi antara aplikasi Hifa (cloud) dengan perangkat
IoT Kumbung (ESP-32 atau keluarga Arduino berkemampuan WiFi/Ethernet). Sumber
kebenaran implementasi: `iot/api_views.py`, `iot/api_urls.py`,
`iot/device_auth.py`, `iot/services.py`, `iot/alerts.py`, `iot/tasks.py`,
`iot/models.py`, dan
`docs/superpowers/specs/2026-12-30-modul-iot-design.md`.

Semua permintaan memakai HTTPS JSON ke prefix `/api/v1/iot/`; semua pesan error
berbahasa Indonesia. Tidak ada broker MQTT, WebSocket, atau koneksi masuk dari
cloud ke perangkat pada v1.

## 1. Arsitektur hybrid

```text
[cloud]  jadwal (sumber kebenaran) ──GET /schedules/──▶ [perangkat]
[cloud]  ambang/threshold ◀─evaluasi─ ingest readings ◀──POST /readings/── [sensor]
[cloud]  override manual ──command (poll/claim/result)──▶ [perangkat→katup]
[perangkat] eksekusi lokal (jadwal cache + jam NTP) ──POST /executions/──▶ [cloud]
[cloud]  watchdog: slot vs laporan; timeout command; offline ──▶ alert in-app
```

Pembagian tanggung jawab:

- **Cloud** = sumber kebenaran konfigurasi (jadwal penyiraman, ambang, registry
  perangkat), pengirim perintah override eksplisit (`open`/`close`/`stop`),
  evaluator alert saat ingest, dan pengawas (Celery beat: watchdog + retensi).
- **Perangkat** = mengambil dan meng-cache jadwal di flash, menjalankan jadwal
  secara lokal tanpa bergantung internet, melaporkan pembacaan sensor dan
  eksekusi secara batch idempoten, serta mengeksekusi perintah override cloud
  dengan prioritas lebih tinggi pada siklus tersebut.

Tidak ada endpoint cloud untuk memicu slot jadwal terjadwal — slot dimiliki
perangkat. Dengan demikian tidak ada penyiraman ganda secara desain: command
cloud hanya untuk override. Setiap permintaan yang lolos autentikasi
memperbarui `last_seen_at` perangkat sebagai heartbeat, termasuk respons `400`
(validasi payload) dan `404` — bukan hanya respons `200`. Penolakan `403` saat
autentikasi (perangkat nonaktif atau fitur `iot` tenant mati) terjadi sebelum
pembaruan heartbeat, sehingga `last_seen_at` tidak berubah.

Satu Kumbung dapat memiliki banyak perangkat sensor, tetapi **maksimal satu
perangkat aktif dengan `is_controller=True`**. Hanya controller yang menerima
jadwal dan perintah override.

## 2. Autentikasi dan keamanan perangkat

Setiap endpoint wajib mengirim dua header:

| Header | Isi |
| --- | --- |
| `X-Device-Code` | Kode perangkat unik global (`IoTDevice.code`, maks. 40 karakter) |
| `X-Device-Token` | Token mentah perangkat (`secrets.token_urlsafe(32)`) |

Aturan token:

- Cloud hanya menyimpan `token_hash` = SHA-256 hex dari token mentah dan
  `token_last4` (4 karakter terakhir) untuk identifikasi di UI.
- Token mentah **hanya tampil sekali** saat perangkat dibuat atau saat rotasi
  token di UI; tidak disimpan di session, flash message, audit trail, maupun log.
- Perbandingan hash memakai `hmac.compare_digest` (constant-time).
- **Rotasi token** dilakukan owner/admin dari registry perangkat di UI; setelah
  rotasi, token lama langsung tidak valid dan firmware wajib memperoleh token
  baru sebelum mengirim ulang antrean. Nonaktifkan perangkat lama bila perangkat
  fisik diganti.

Respons error generik (tidak membocorkan hash, token, atau informasi apakah kode
atau token yang salah):

| Status | `detail` | Penyebab |
| --- | --- | --- |
| `401` | `"Kredensial perangkat tidak valid."` | Header hilang/kosong, kode tidak ditemukan, atau hash token tidak cocok |
| `403` | `"Perangkat tidak diizinkan."` | `is_active=False` **atau** fitur `iot` tenant nonaktif (langganan lapsed) |
| `400` | `"Payload permintaan tidak valid."` | Body bukan JSON objek / tidak dapat diparse |
| `400` | Pesan validasi spesifik (lihat tiap endpoint) | Field wajib hilang, format salah, batas terlampaui, status transisi tidak valid |
| `404` | `"Perintah tidak ditemukan."` | ID perintah tidak ada di tenant perangkat (termasuk perintah tenant lain) |

Catatan: di halaman UI, fitur `iot` nonaktif menampilkan pesan
`"Fitur Monitor IoT belum aktif untuk tenant ini."`, sedangkan API perangkat
sengaja memakai `403` generik `"Perangkat tidak diizinkan."`.

Gunakan TLS, simpan kode + token di flash perangkat (bukan di source code yang
dibagikan), dan rotasi token bila kredensial diduga bocor.

## 3. Endpoint perangkat

Semua contoh di bawah memakai `Content-Type: application/json` dan header autentikasi
`X-Device-Code` + `X-Device-Token`. Semua respons sukses berstatus `200`.

### 3.1 `POST /api/v1/iot/readings/` (`api-iot-readings`)

Ingest batch pembacaan sensor secara idempoten; evaluasi ambang (histeresis)
dilakukan sinkron saat ingest.

Contoh permintaan:

```json
{
  "readings": [
    {
      "device_log_id": "rd-20261231-091500-0001",
      "occurred_at": "2026-12-31T09:15:00+07:00",
      "temperature_c": "28.50",
      "humidity_pct": "82.00"
    },
    {
      "device_log_id": "rd-20261231-092000-0002",
      "occurred_at": "2026-12-31T09:20:00+07:00",
      "temperature_c": "28.75",
      "humidity_pct": "81.50"
    }
  ]
}
```

Contoh respons:

```json
{
  "accepted": 2,
  "duplicates": 0,
  "alerts_created": 0
}
```

Aturan validasi dan perilaku:

- Kunci `readings` wajib berupa daftar; maksimal **500** pembacaan per
  permintaan (`"Maksimal 500 pembacaan per permintaan."`). Kunci hilang →
  `"Data pembacaan wajib disertakan."`.
- `device_log_id` wajib string non-kosong, maksimal **100 karakter**, unik per
  `(tenant, device)`.
- `occurred_at` wajib **timezone-aware** ISO-8601 (mis. `+07:00` atau `Z`);
  timestamp naive ditolak (`"Waktu kejadian wajib menyertakan zona waktu."`),
  format salah → `"Format waktu kejadian tidak valid."`.
- `temperature_c` dan `humidity_pct` opsional, menerima angka atau string
  desimal (`Decimal(5,2)`), bool ditolak; **minimal satu metrik wajib ada**
  (`"Pembacaan wajib memiliki minimal satu metrik suhu atau kelembapan."`).
- Rentang layak: suhu **-20..60 °C**, kelembapan **0..100 %**. Nilai di luar
  rentang **tidak disimpan** dan memicu alert `sensor_invalid` (dedup);
  `accepted` tidak bertambah, `alerts_created` dapat bertambah.
- Duplikat `(tenant, device, device_log_id)` dihitung di `duplicates`, tidak
  disimpan ulang, dan tidak mengevaluasi ulang alert.

### 3.2 `GET /api/v1/iot/schedules/` (`api-iot-schedules`)

Daftar jadwal penyiraman aktif (`enabled=True`) milik tenant + Kumbung perangkat,
diurutkan berdasarkan `start_time, id`. Hanya untuk `is_controller=True`;
perangkat sensor mengembalikan `[]` dengan status `200`.

Contoh respons:

```json
[
  {
    "id": 1,
    "name": "Pagi Kumbung A",
    "start_time": "06:30:00",
    "duration_seconds": 120,
    "daily": true,
    "weekdays": ""
  },
  {
    "id": 2,
    "name": "Sore Mingguan",
    "start_time": "16:00:00",
    "duration_seconds": 90,
    "daily": false,
    "weekdays": "0,2,4"
  }
]
```

- `start_time` format `HH:MM:SS` dalam waktu lokal **Asia/Jakarta**.
- `duration_seconds` bilangan bulat **10..3600** detik (wajib keras di firmware).
- `daily=true` → berlaku setiap hari dan `weekdays` kosong; `daily=false` →
  `weekdays` daftar angka `0..6` dipisah koma (`0` = Senin, `6` = Minggu).
- Perangkat mengambil ulang daftar ini pada tiap siklus poll dan memperbarui
  cache flash bila berubah.

### 3.3 `POST /api/v1/iot/executions/` (`api-iot-executions`)

Laporan eksekusi jadwal lokal (batch idempoten, maksimal **500** per permintaan).
Kunci `executions` wajib berupa daftar (`"Data laporan eksekusi wajib disertakan."`).

Contoh permintaan:

```json
{
  "executions": [
    {
      "device_log_id": "ex-20261231-063000-0001",
      "schedule_id": 1,
      "started_at": "2026-12-30T23:30:00+00:00",
      "ended_at": "2026-12-30T23:32:00+00:00",
      "status": "completed",
      "note": "Katup terbuka sesuai durasi"
    }
  ]
}
```

Contoh respons:

```json
{
  "accepted": 1,
  "duplicates": 0
}
```

Aturan validasi:

- `device_log_id` wajib string non-kosong ≤100 karakter; idempoten per
  `(tenant, device, device_log_id)`.
- `schedule_id` wajib ID jadwal yang berada pada tenant + Kumbung perangkat
  (`"Jadwal laporan eksekusi ke-1 tidak ditemukan."` bila tidak cocok).
- `started_at` dan `ended_at` wajib **timezone-aware**, dan `ended_at` tidak
  boleh sebelum `started_at`. Contoh di atas memakai UTC yang setara dengan
  `2026-12-31T06:30:00+07:00`.
- `status` hanya `"completed"` atau `"failed"`.
- `note` opsional, string ≤200 karakter.
- Setiap laporan baru yang diterima memicu auto-resolve alert `schedule_missed`
  untuk jadwal + tanggal lokal (`Asia/Jakarta`) dari `started_at` tersebut.

### 3.4 `GET /api/v1/iot/commands/` (`api-iot-commands`)

Daftar perintah override berstatus `pending` untuk tenant + Kumbung perangkat,
diurutkan `created_at, id`. Hanya controller; non-controller mengembalikan `[]`
dengan status `200`.

Contoh respons:

```json
[
  {
    "id": 12,
    "kind": "open",
    "duration_seconds": 60,
    "created_at": "2026-12-31T10:05:00+07:00"
  }
]
```

- `kind`: `"open"` (dengan `duration_seconds` 10..3600), `"close"`, atau `"stop"`.
- Untuk `close`/`stop`, `duration_seconds` bernilai `null`.
- Bila daftar kosong, tidak ada command yang perlu diklaim pada siklus ini.

### 3.5 `POST /api/v1/iot/commands/<id>/claim/` (`api-iot-command-claim`)

Klaim satu perintah `pending` menjadi `dispatched` dan mengisi `dispatched_at`.
Tidak memerlukan body. Perangkat harus controller aktif pada tenant + Kumbung
yang sama dengan perintah; pelanggaran isolasi menghasilkan `400` generik
(`"Perangkat tidak berwenang mengendalikan perintah ini."` /
`"Perangkat tidak berwenang atas perintah Kumbung ini."`), dan ID perintah dari
tenant lain menghasilkan `404` `"Perintah tidak ditemukan."`.

Contoh respons (`200`):

```json
{
  "id": 12,
  "kind": "open",
  "duration_seconds": 60,
  "status": "dispatched",
  "created_at": "2026-12-31T10:05:00+07:00",
  "dispatched_at": "2026-12-31T10:05:08+07:00",
  "completed_at": null,
  "result_note": ""
}
```

Bila status bukan `pending` → `400`
`"Hanya perintah berstatus pending yang dapat diklaim."`. Setelah claim
berhasil, firmware wajib menjalankan perintah dan melaporkan hasilnya; bila
tidak, watchdog menandainya `failed` setelah batas waktu.

### 3.6 `POST /api/v1/iot/commands/<id>/result/` (`api-iot-command-result`)

Laporkan hasil perintah `dispatched` menjadi status terminal (`completed` atau
`failed`), mengisi `completed_at` dan `result_note`.

Contoh permintaan:

```json
{
  "status": "completed",
  "note": "Katup dibuka 60 detik lalu ditutup"
}
```

Contoh respons (`200`):

```json
{
  "id": 12,
  "kind": "open",
  "duration_seconds": 60,
  "status": "completed",
  "created_at": "2026-12-31T10:05:00+07:00",
  "dispatched_at": "2026-12-31T10:05:08+07:00",
  "completed_at": "2026-12-31T10:06:08+07:00",
  "result_note": "Katup dibuka 60 detik lalu ditutup"
}
```

Validasi: `status` wajib (`"Status hasil perintah wajib diisi."`), hanya
`"completed"`/`"failed"` (`"Status hasil perintah tidak valid."`); `note`
opsional berupa teks ≤200 karakter (`"Catatan hasil perintah harus berupa teks."`
/ `"Catatan hasil perintah maksimal 200 karakter."`); hanya perintah
`dispatched` yang boleh diselesaikan
(`"Hanya perintah berstatus dispatched yang dapat diselesaikan."`).

## 4. Polling, retry/backoff, dan idempotensi

- **Interval poll 5–15 detik** untuk controller (mis. 10 detik); perangkat sensor
  cukup mengirim pembacaan setiap 1–5 menit sambil menjaga heartbeat minimal
  satu kali per 15 menit agar tidak terpicu alert `device_offline`.
- Satu siklus controller: sinkronkan jam (bila perlu) → `GET /commands/` dan
  `GET /schedules/` (fetch jadwal **hanya untuk memperbarui cache**, bukan
  memicu relay) → bila ada command, `claim`, eksekusi, `result` dengan
  **pengecekan command mendahului aktivasi relay / slot jadwal lokal** (§5.5)
  → flush antrean `POST /readings/` dan `POST /executions/` (pecah per ≤500 item).
- **Retry/backoff eksponensial** saat timeout koneksi, TLS/DNS gagal, atau 5xx:
  mis. 2 → 4 → 8 → 16 → 30 → 60 detik dengan jitter, plafon 60 detik; kembali
  ke interval normal setelah satu siklus sukses. Jangan mengulang request yang
  sedang berjalan secara paralel (satu worker HTTP tunggal).
- **Idempotensi `device_log_id`**: setiap item antrean diberi ID unik stabil
  yang **tidak berubah saat retry** (mis. gabungan prefix `rd-`/`ex-`, counter
  monotonic, dan waktu kejadian, ≤100 karakter). Simpan antrean log di media
  persisten perangkat (LittleFS/SPIFFS/NVS/EEPROM) **sebelum** mengirim.
  **HTTP `200` adalah ACK untuk seluruh batch yang dikirim**; field
  `accepted`, `duplicates`, dan `alerts_created` hanya informasi, bukan syarat
  ACK. Setelah `200`, hapus semua entri batch dari antrean — termasuk pembacaan
  di luar rentang layak (suhu -20..60 °C, kelembapan 0..100 %): server sengaja
  tidak menyimpannya dan tidak menaikkan `accepted` maupun `duplicates`, tetapi
  tetap menaikkan `alerts_created` bila alert `sensor_invalid` baru dibuat
  (dedup berlaku). **Jangan mengulang item tersebut**, karena akan memicu retry
  tanpa akhir. Retry dengan `device_log_id` yang sama hanya untuk timeout,
  gangguan jaringan, atau 5xx; bila menerima `400` (payload ditolak), perbaiki
  payload terlebih dahulu tanpa mengganti `device_log_id`. Dengan begitu retry
  tidak menggandakan data maupun alert.
- Antrean wajib bertahan saat reboot, fitur lapsed (`403`), dan internet putus.
  Bila kapasitas penuh, prioritaskan laporan eksekusi dan hasil perintah, lalu
  pembacaan terbaru; jangan menimpa entri yang belum di-ACK sembarangan.
- Selalu kirim `occurred_at`, `started_at`, `ended_at` dengan offset zona waktu
  (`+07:00` atau `Z`), bukan timestamp naive.

## 5. Tanggung jawab firmware (wajib)

Berikut tanggung jawab yang **harus** dipenuhi firmware perangkat; cloud tidak
dapat menggantikannya.

### 5.1 Jam NTP dan free-running clock

- Saat online, sinkronkan jam dari NTP (mis. `pool.ntp.org` / `time.nist.gov`)
  dengan zona waktu `Asia/Jakarta` (UTC+7), idealnya saat boot dan periodik
  (mis. tiap jam atau bila drift terdeteksi).
- Saat offline, gunakan free-running clock (`millis()`/RTC) yang terus berjalan
  dari baseline NTP terakhir; simpan baseline + waktu sinkron ke flash/RTC agar
  jadwal tetap tepat setelah reboot tanpa internet.
- **Jangan pernah mengirim waktu naive atau epoch 1970/1970-01-01**; bila jam
  belum pernah tersinkron (mis. baterai RTC habis), tahan pengiriman antrean
  sampai NTP/RTC valid, tetapi tetap jalankan fail-safe katup tertutup.

### 5.2 Cache jadwal di flash

- Simpan hasil `GET /schedules/` ke flash (LittleFS/SPIFFS/NVS/EEPROM) bersama
  `fetched_at` dan checksum/versi; tulis secara atomik (tulis file sementara,
  lalu rename) agar tidak korup saat listrik padam.
- Fetch ulang tiap poll bila online; bila gagal, **tetap pakai cache terakhir**
  dan jangan mengosongkannya. Perangkat baru yang belum pernah mendapat jadwal
  tidak menjalankan penyiraman sampai cache pertama diterima.
- Jadwal yang dinonaktifkan/dihapus di cloud harus hilang dari cache setelah
  sinkronisasi berikutnya.

### 5.3 Mesin eksekusi jadwal lokal

- Evaluasi jadwal secara lokal setiap detik memakai waktu Asia/Jakarta:
  - Cocokkan tanggal: `daily=true` → setiap hari; `daily=false` →
    `weekday` lokal termasuk daftar `weekdays` (`0` = Senin, `1` = Selasa, …,
    `6` = Minggu; string dipisah koma).
  - Cocokkan waktu: `start_time` (`HH:MM:SS`) dengan toleransi kecil (mis. ±5
    detik) dan jalankan selama `duration_seconds` (batasi keras 10..3600 detik).
  - Jendela yang melewati tengah malam harus dibungkus ke hari berikutnya.
- **Jeda minimum 30 menit antar eksekusi** (diukur dari `ended_at` eksekusi
  sebelumnya ke `started_at` berikutnya) wajib ditegakkan firmware, sebagai
  tambahan dari validasi tumpang tindih jadwal di cloud. Bila dua slot bentrok,
  jalankan yang lebih dulu dan lewati/geser yang berikutnya sesuai kebijakan
  jeda; **jangan pernah menyiram dua kali untuk slot yang sama**.
- Tandai slot yang sudah dieksekusi (jadwal ID + tanggal lokal + `start_time`)
  di flash agar reboot di tengah siklus tidak mengulang penyiraman yang sama.
- Setelah selesai, buat satu laporan eksekusi dengan `device_log_id` unik,
  `schedule_id` dari cache, `started_at`/`ended_at` aware, `status`
  `"completed"` bila durasi penuh dan relay normal, atau `"failed"` bila
  terhenti / gagal membuka katup / timeout, serta `note` singkat (≤200
  karakter); masukkan ke antrean laporan.

### 5.4 Katup default tertutup (fail-safe)

- Katup **default tertutup** saat listrik mati, saat boot, saat reset, saat
  WiFi/cloud mati, atau saat firmware hang: pilih wiring relay dan logika pin
  sehingga kondisi tanpa daya/ tanpa `digitalWrite` aktif = katup tertutup.
- Inisialisasi pin relay ke posisi tertutup **sebelum** inisialisasi WiFi/NTP.
- Pasang hardware watchdog (`esp_task_wdt` / WDT) yang di-feed hanya bila loop
  sehat; bila reset, katup kembali tertutup. Terapkan juga batas durasi keras
  pada timer penyiraman (maksimum `duration_seconds` + toleransi kecil) agar
  katup tidak pernah terbuka tanpa batas.
- Satu saluran irigasi per Kumbung; tidak ada zoning multi-katup di v1.

### 5.5 Prioritas perintah cloud atas jadwal lokal

- Pada setiap siklus poll, periksa `GET /commands/` **lebih dulu** sebelum
  mengaktifkan relay atau memulai slot jadwal lokal yang jatuh pada siklus itu;
  `GET /schedules/` pada siklus yang sama hanya memperbarui cache jadwal, bukan
  perintah untuk menyiram.
- Bila ada command `pending`: `claim` terlebih dahulu. Command `stop`/`close`
  segera menutup katup dan membatalkan/menghentikan eksekusi jadwal lokal yang
  sedang berjalan; command `open` membuka katup selama `duration_seconds`
  dengan batas keras, mengambil prioritas atas jadwal lokal untuk siklus tersebut.
- Setelah eksekusi command, kirim `POST /commands/<id>/result/` dengan status
  `"completed"`/`"failed"` dan `note`. Slot jadwal lokal yang telah di-override
  pada siklus itu **tidak dijalankan** (katup tetap tertutup sampai jeda 30
  menit terpenuhi atau siklus berikutnya), sehingga tidak ada penyiraman ganda.
- Guard cloud menolak `open` baru bila masih ada `open` `pending`/`dispatched`,
  tetapi firmware tetap wajib menghentikan penyiraman lokal saat menerima
  `stop`/`close`.

### 5.6 Tombol override fisik

- Sediakan tombol fisik pada perangkat (dengan debounce) untuk override darurat:
  membuka katup selama durasi tetap yang aman (mis. 60 detik) atau
  menutup/ menghentikan penyiraman segera.
- Override buka tetap tunduk pada batas durasi keras dan jeda minimum 30 menit;
  override tutup/berhenti darurat **selalu** diizinkan dan memutus relay
  seketika.
- Bila memungkinkan, catat override fisik sebagai laporan/indikator lokal agar
  petugas mengetahui penyiraman terjadi di luar jadwal cloud.

### 5.7 Antrean laporan dan retry sampai ACK

- Setiap pembacaan sensor dan setiap eksekusi jadwal ditulis ke antrean
  persisten di flash sebelum dikirim; kirim dengan `device_log_id` yang sama
  sampai server memberi ACK (`200`).
- Flush saat online dalam batch ≤500; hapus entri hanya setelah ACK. Retry
  memakai backoff eksponensial (§4).
- Saat koneksi terputus berjam-jam, antrean eksekusi tetap tersimpan dan
  di-flush saat reconnect; cloud menerimanya secara idempoten dan otomatis
  menyelesaikan alert `schedule_missed` yang terlanjur muncul.

### 5.8 Perilaku saat fitur lapsed / 403 dan indikator status

- Respons `403` `"Perangkat tidak diizinkan."` berarti perangkat dinonaktifkan
  atau fitur `iot` tenant tidak aktif. **Jangan menghapus antrean atau token**,
  jangan melakukan brute-force rotasi kredensial, dan jangan berhenti menjalankan
  jadwal lokal: buffer semua pembacaan/eksekusi, tunda retry dengan backoff
  panjang (mis. 5–15 menit), dan lanjutkan setelah kredensial/token diperbarui
  atau fitur aktif kembali. Karena ingest idempoten, flush ulang aman.
- Indikator status (LED/ buzzer, bersifat anjuran):
  - LED mati / hijau stabil: katup tertutup, jam valid, poll normal.
  - LED menyala terus: katup terbuka (penyiraman berjalan).
  - Berkedip lambat: menunggu NTP / jaringan.
  - Berkedip cepat: antrean laporan tertunda / retry aktif.
  - Merah atau pola peringatan: `403`/error sensor berulang / WDT reset.

## 6. Alert, watchdog, dan retensi di cloud

Semua alert adalah in-app, dengan **dedup** satu alert terbuka
(`acknowledged_at IS NULL`) per `(tenant, kumbung, kind)` dan **re-alert maksimal
1× per 60 menit** setelah alert ditandai diakui (`RE_ALERT_INTERVAL`).

- **Histeresis ambang** (`iot/alerts.py`): suhu **0,5 °C**, kelembapan **2 % RH**.
  Alert `temp_high`/`humidity_high` hanya re-arm setelah nilai kembali
  `<= batas_maks - band`; `temp_low`/`humidity_low` re-arm setelah
  `>= batas_min + band`. Ambang dengan `enabled=False` tidak mengevaluasi alert.
- **Rentang sensor tidak layak** di luar -20..60 °C / 0..100 % → pembacaan tidak
  disimpan, alert `sensor_invalid` (dedup).
- **Watchdog** `iot.tasks.run_watchdog` berjalan tiap **300 detik** (5 menit),
  melewati Kumbung `is_active=False`:
  - Command `pending` > **5 menit** → `failed` + alert `command_failed`.
  - Command `dispatched` tanpa result: `open` lewat
    `dispatched_at + duration_seconds + 5 menit`, `close`/`stop` lewat
    `dispatched_at + 5 menit` → `failed` + alert `command_failed`.
  - `schedule_missed`: untuk slot hari ini dan kemarin (Asia/Jakarta) pada
    jadwal aktif yang cocok `daily`/`weekdays`, bila `now >= start_time + 2 jam`
    dan belum ada `IrrigationExecution` pada hari lokal itu → alert. Laporan
    telat yang tiba kemudian otomatis meng-ack alert ini.
  - `controller_missing`: ada jadwal aktif tanpa perangkat controller aktif.
  - `device_offline`: perangkat aktif yang `last_seen_at` lebih tua dari
    **15 menit** (setelah pernah terlihat).
- **Retensi**: `iot.tasks.cleanup_readings` berjalan harian pukul **03:00
  Asia/Jakarta** (`crontab(hour=3)`) dan menghapus `IoTReading` dengan
  `received_at` lebih tua dari `IOT_READING_RETENTION_DAYS` (default **90 hari**).
  `IrrigationExecution` **tidak dihapus pada v1** (volume kecil, dipertahankan
  sebagai riwayat eksekusi).

Jenis alert yang dikenal: `temp_low`, `temp_high`, `humidity_low`,
`humidity_high`, `device_offline`, `command_failed`, `controller_missing`,
`sensor_invalid`, `schedule_missed`.

## 7. Sketch ESP-32 contoh (opsional, non-normatif)

> **Non-normatif.** Cuplikan berikut hanya ilustrasi alur HTTPS + header auth +
> antrean idempoten. Bukan firmware produksi: perlu penyesuaian sertifikat CA,
> pustaka sensor/relay, manajemen partisi flash, WDT, tombol fisik, dan mesin
> jadwal lokal sesuai §5.

```cpp
// Ilustrasi ESP-32 (Arduino framework) — bukan kode produksi.
#include <WiFi.h>
#include <HTTPClient.h>
#include <time.h>

const char* HOST = "https://hifa.example/api/v1/iot/";
const char* DEVICE_CODE = "KMB-A-SENSOR-01";
const char* DEVICE_TOKEN = "placeholder-saat-provisioning"; // ganti dari UI, simpan di flash perangkat; jangan commit token mentah ke source bersama
// Konstanta board (sesuaikan wiring): RELAY_PIN, RELAY_CLOSED, WIFI_SSID, WIFI_PASS.
uint32_t seq = 0; // counter monotonic untuk device_log_id unik

void setup() {
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, RELAY_CLOSED); // fail-safe: katup tertutup
  Serial.begin(115200);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  configTime(7 * 3600, 0, "pool.ntp.org", "time.nist.gov"); // Asia/Jakarta
}

// Awasi time(NULL): kirim antrean hanya bila tahun >= 2026; saat offline
// gunakan free-running clock (millis + baseline NTP terakhir) untuk jadwal.
time_t now = time(nullptr);
time_t local = now + 7 * 3600; // Asia/Jakarta (UTC+7)
char occurred_at[32];
strftime(occurred_at, sizeof(occurred_at), "%Y-%m-%dT%H:%M:%S+07:00", gmtime(&local));

String logId = "rd-" + String(seq++) + "-" + String(now); // < 100 char, stabil saat retry
String body = String("{\"readings\":[{\"device_log_id\":\"") + logId +
              "\",\"occurred_at\":\"" + occurred_at +
              "\",\"temperature_c\":\"28.50\",\"humidity_pct\":\"82.00\"}]}";

HTTPClient http;
http.begin(String(HOST) + "readings/");
http.addHeader("Content-Type", "application/json");
http.addHeader("X-Device-Code", DEVICE_CODE);
http.addHeader("X-Device-Token", DEVICE_TOKEN);
int code = http.POST(body);
http.end();
// if (code == 200) hapus seluruh batch dari antrean flash (200 = ACK,
// termasuk untuk pembacaan di luar rentang yang memicu sensor_invalid);
// else retry dengan backoff (2, 4, 8, 16, 30, 60 dtk) memakai logId yang SAMA.
```
