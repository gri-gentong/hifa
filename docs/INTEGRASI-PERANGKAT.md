# Integrasi Perangkat — Absensi (HR) dan IoT Kumbung

Status: kerangka app `hr/` dan `iot/` sudah disiapkan; implementasi menyusul
setelah modul inti. Dokumen ini adalah rancangan acuan yang diport dari proyek
referensi agar keputusan tidak hilang.

**Update 2026-12-31:** Modul HR selesai diimplementasikan dan modul IoT
didesain — rincian otoritatif di
`docs/superpowers/specs/2026-12-30-modul-hr-inti-design.md` dan
`docs/superpowers/specs/2026-12-30-modul-iot-design.md`. Bagian doc ini yang
**digantikan**: §3.2 arsitektur MQTT → HTTP device API (keputusan Approach A,
2026-12-30) dan §3.4 kanal alert awal Telegram/WhatsApp → alert in-app dulu
(email/WA menyusul). Bagian §3.1/§3.3 **fail-safe jadwal lokal dipertahankan**
dan dirinci di design doc IoT (arsitektur hybrid: perangkat menjalankan jadwal
lokal dari cache + melaporkan eksekusi; cloud = konfigurasi + override +
watchdog). §2 (HR) terimplementasi dengan beberapa penyesuaian (lihat design
doc HR). Kriteria pilot §4 tetap acuan penerimaan fitur.

## 1. Prinsip

- **BYOD.** Perangkat milik tenant. Platform menyediakan daftar model yang
  didukung dan panduan; tenant memasang, memberi daya, dan merawat perangkat.
- **Tidak ada koneksi masuk dari cloud ke perangkat.** Agen lokal di jaringan
  tenant menarik data dan mengirim keluar lewat HTTPS.
- **Data minimum.** Hanya event absensi dan pembacaan sensor yang disimpan;
  template sidik jari dan foto tidak pernah masuk server.
- **Kontrol harus fail-safe.** Penyiraman tidak boleh bergantung pada koneksi
  internet; jadwal lokal tetap berjalan saat cloud tidak tersedia.

## 2. Modul HR — Kepegawaian, Absensi, dan Payroll

### 2.1 Absensi BYOD

- Kandidat mesin: keluarga ZKTeco dan Solution (wajib diuji per model/firmware);
  daftar resmi hanya berisi model yang sudah teruji.
- Arsitektur: `mesin absensi --LAN--> agen lokal --HTTPS--> API Hifa`.
- Agen lokal (Python) menarik log berkala, menyimpan kursor, mengirim batch.
- Pengiriman idempoten dengan kunci unik `(device, device_log_id)`.
- Kredensial perangkat per tenant, dapat dicabut/dirotasi dari konsol platform.
- Antrean lokal di agen agar data tidak hilang saat internet putus.

### 2.2 Data dan koreksi kehadiran

`AttendanceEvent` minimal: tenant, perangkat, ID user perangkat, waktu kejadian,
arah (masuk/keluar), mode verifikasi, dan ID log perangkat.

Alur wajib sebelum payroll:

1. Pendaftaran pekerja dan pemetaan ID perangkat ke pekerja.
2. Deduplikasi pekerja yang tercatat di beberapa mesin/lokasi.
3. Koreksi absen (lupa sidik jari, mesin rusak) diajukan dan disetujui.
4. Rekap periode dikunci sebelum payroll dijalankan.

### 2.3 Payroll MVP

- Jenis pekerja: **harian** dan **borongan**, plus **kasbon**.
- Upah harian dari kehadiran terkoreksi; upah borongan dari hasil tercatat
  (mis. baglog jadi, panen).
- Kasbon memiliki saldo, cicilan, jadwal potong, dan tidak boleh minus.
- **PPh 21 dan BPJS opsional per tenant**; bila aktif, parameter tarif disimpan
  per periode dan wajib ditinjau akuntan.
- Keluaran: slip gaji PDF (WeasyPrint), rekap per periode, ekspor Excel.
- Koreksi setelah payroll dikunci menjadi penyesuaian periode berikutnya.
- Payroll bukan pengganti akuntan; perhitungan statutori wajib diverifikasi.

### 2.4 Keamanan dan privasi

- Persetujuan pekerja untuk sidik jari; kebijakan retensi dan penghapusan.
- Hanya owner/admin tenant yang dapat melihat data upah; akses dicatat.
- Data payroll tidak pernah lintas tenant, termasuk di laporan platform.

## 3. Modul IoT — Kumbung

### 3.1 Lingkup

- Sensor suhu dan kelembapan per kumbung/zona.
- Alert real-time saat di luar rentang.
- Jadwal penyiraman berjalan lokal, dapat diubah/di-override dari cloud.
- Otomasi closed-loop berbasis sensor ditunda sampai ada data satu musim.

### 3.2 Arsitektur

```text
sensor/aktuator --WiFi/MQTT--> broker --> layanan ingest --> database
        ^                          |
        +---- perintah jadwal/override (dengan ack) ----+
```

- ESP32 + sensor (mis. SHT31) + relay/katup; firmware menyimpan jadwal lokal.
- Perintah cloud punya masa berlaku dan idempotensi; perangkat mengirim ack.
- Broker MQTT (TLS, kredensial per perangkat) dipisahkan dari aplikasi web.
- Celery + Redis dan Firebase Admin disiapkan untuk ingest/alert/push.

### 3.3 Fail-safe wajib

- Internet putus: jadwal lokal tetap berjalan.
- Batas keras durasi penyiraman dan jeda minimum antarpenyiraman.
- Katup default tertutup saat listrik mati atau firmware error.
- Tombol override fisik di perangkat.
- Sensor tidak valid/rusak: alarm, jangan mengambil keputusan otomatis.
- Semua perubahan jadwal dan override tercatat (siapa, kapan, dari mana).

### 3.4 Alert dan data

- Ambang dengan histeresis, deduplikasi, status acknowledged.
- Kanal awal: Telegram atau WhatsApp gateway; eskalasi bila tidak direspons.
- Target pilot: alert terkirim kurang dari satu menit dari kejadian.
- Pembacaan disimpan per 1–5 menit; agregasi harian untuk laporan.
- Retensi awal 90 hari untuk data mentah, lalu agregat; kalibrasi perangkat
  disimpan agar pembacaan dapat dikoreksi.

## 4. Kriteria pilot

**Absensi/payroll:** satu tenant, 50+ pekerja, satu model mesin, sinkronisasi
stabil 7 hari, payroll paralel dengan hitungan manual satu periode dengan
selisih nol, koreksi absen dan kasbon teruji.

**IoT:** satu sampai dua kumbung, data stabil dua minggu, alert terkirim
sesuai target, jadwal tetap berjalan saat internet diputus, override manual
dan fisik terbukti, tidak ada penyiraman ganda.

## 5. Keputusan terbuka

- Daftar model mesin absensi final dan cara pengujiannya.
- Sumber parameter PPh 21/BPJS dan peninjau perubahan.
- Satuan borongan (per baglog, kilogram, atau tugas) dan rumusnya.
- Batas kasbon, cicilan, dan alur persetujuannya.
- Kanal alert (Telegram/WhatsApp), penerima, dan aturan eskalasi.
- Batas durasi/jadwal penyiraman per kumbung dan wewenang perubahannya.
- Pihak pemasang perangkat di lokasi tenant dan biayanya.
