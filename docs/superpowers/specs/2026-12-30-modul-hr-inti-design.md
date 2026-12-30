# Desain Modul HR Inti — Pekerja, Absensi, Kasbon, dan Payroll

Tanggal: 2026-12-30
Status: menunggu persetujuan

## Tujuan

Menambahkan tahap pertama Modul `hr` (fitur katalog `hr`, paket Pro/Premium)
agar owner/admin tenant dapat mengelola siklus kepegawaian inti di Hifa:

- Data pekerja harian dan borongan dengan **jadwal/periode gaji yang dapat
  diatur per pekerja** (mingguan, dua mingguan, atau bulanan).
- Registry perangkat absensi BYOD dan API ingest event absensi yang idempoten
  (siap dihubungkan agen lokal pada tahap berikutnya).
- Rekap kehadiran per periode gaji dari event perangkat dan/atau
  koreksi/kehadiran manual yang disetujui.
- Catatan kerja borongan.
- Komponen gaji opsional per tenant: **lembur (overtime), bonus, uang makan,
  tunjangan jabatan, tunjangan hadir**, serta potongan opsional **PPh 21 dan
  BPJS** (nominal manual, belum mesin tarif otomatis). Masing-masing dapat
  diaktifkan/dinonaktifkan dan bersifat opsional per pekerja/periode.
- Kasbon dengan saldo, cicilan per periode gaji, dan potongan payroll.
- Penguncian periode gaji sebelum payroll.
- Payroll draft/final per jadwal & periode dengan snapshot, slip gaji PDF, dan
  ekspor Excel.
- Panel/gerbang fitur `hr`, peran, isolasi tenant, dan audit akses data upah.

Contoh yang harus didukung: pekerja A upah harian dengan jadwal gaji mingguan,
pekerja B borongan dengan jadwal dua mingguan, dan pekerja C dengan jadwal
bulanan. **Cara hitung upah (`pay_type`) dan kapan dibayar (`pay_schedule`)
adalah dua pengaturan terpisah**, sehingga keempat kombinasi harian/borongan ×
jadwal gaji dapat dipakai.

Tahap ini tidak membutuhkan perangkat keras absensi fisik atau agen lokal;
API ingest sudah disiapkan agar agen dapat dihubungkan tanpa mengubah model
inti.

## Non-goals

- Tidak ada integrasi merek/model mesin absensi (ZKTeco/Solution) atau agen
  lokal Python pada tahap ini; hanya kontrak API ingest.
- Tidak ada mesin perhitungan tarif PPh 21/BPJS otomatis atau parameter
  statutori lain (PTKP, tarif progresif, batas upah BPJS, iuran pemberi kerja).
  PPh 21 dan BPJS tersedia hanya sebagai potongan opsional berisi nominal
  manual per periode; perhitungan tarif otomatis ditunda.
- Tidak ada komponen gaji kustom di luar tujuh komponen opsional di atas
  (lima penerimaan + PPh 21 + BPJS) pada tahap ini.
- Tidak ada jurnal otomatis ke `finance/`; akun `PAYROLL_EXPENSE` dan
  `PAYROLL_PAYABLE` belum dipakai oleh payroll tahap ini.
- Tidak ada portal pekerja, absensi lewat HP pribadi, cuti, lembur, shift,
  atau penjadwalan.
- Tidak ada penggabungan beberapa jadwal gaji dalam satu payroll run; satu run
  selalu milik satu jadwal gaji dan satu periode.
- Tidak ada pembatalan payroll final, pembayaran gaji di luar payroll, atau
  repayment kasbon manual di luar pemotongan payroll.
- Tidak ada riwayat perubahan jadwal gaji per tanggal; perubahan jadwal
  berlaku untuk run yang dibuat setelah perubahan (lihat aturan di bawah).
- Tidak ada perubahan skema pada app lain selain penambahan app `hr`; katalog
  fitur `hr` sudah ada dan tidak perlu migrasi data seed.
- Tidak ada kelas CSS baru, nilai warna hardcoded, kenaikan `STATIC_VERSION`,
  perubahan `.env`, stash pengguna, atau file pengguna di luar cakupan.

## Prinsip

- Semua query HR eksplisit `tenant=tenant`; seluruh FK data HR terikat tenant
  dan divalidasi agar tidak bisa lintas tenant.
- Uang memakai `Decimal` (2 desimal, pembulatan `ROUND_HALF_UP`); kuantitas
  borongan memakai `Decimal` 4 desimal. Tidak memakai float.
- Waktu event disimpan timezone-aware; pengelompokan hari memakai
  `timezone.localtime()`.
- Event mentah tidak diubah setelah tersimpan; koreksi adalah lapisan override
  yang disetujui. Payroll final menyimpan snapshot sehingga perubahan master
  setelahnya tidak mengubah run final.
- Semua teks validasi, notifikasi, UI, PDF, dan pesan API berbahasa Indonesia.
- Teks pengguna yang ditulis ke Excel selalu melewati `sanitize_excel_text()`.
- Operasi yang mengubah saldo/status (finalisasi payroll, persetujuan kasbon)
  berjalan dalam `transaction.atomic()` dan mengunci baris terkait.

## Pilihan Pendekatan

### A. Event mentah + rekap periode terhitung + jadwal gaji per pekerja + snapshot payroll (dipilih)

Setiap pekerja punya `PaySchedule` (mingguan/dua mingguan/bulanan dengan tanggal
anchor). Periode (`PayPeriod`) dihitung dari jadwal dan tanggal anchor, lalu
dikunci per jadwal. Event perangkat disimpan apa adanya dengan idempotensi
`(device, device_log_id)`, rekap harian dihitung dari event yang terpetakan ke
pekerja dan di-override koreksi disetujui, lalu payroll run dibuat per jadwal +
periode sebagai snapshot item final.

Kelebihan: mendukung periode gaji berbeda per pekerja sejak awal, jejak audit
event tetap ada, duplikasi/keterlambatan event bisa ditangani, dan angka final
tidak berubah setelah kunci. Kekurangan: rekap dan payroll harus selalu
berparameter jadwal+rentang tanggal, bukan sekadar bulan.

### B. Satu periode gaji global per tenant (bulanan)

Lebih sederhana, tetapi tidak memenuhi kebutuhan pekerja dengan gaji mingguan
atau dua mingguan dan akan memaksa perubahan model besar bila ditambahkan
kemudian.

### C. Payroll per pekerja dengan tanggal manual tanpa jadwal

Fleksibel, tetapi tidak ada pengelompokan run, rawan tumpang tindih/dobel
bayar, dan menyulitkan kunci periode serta rekap.

**Keputusan:** pendekatan A. Integrasi agen/hardware dan statutori menjadi
tahap terpisah setelah inti HR stabil.

## Fitur dan Hak Akses

- Semua route HTML HR mensyaratkan fitur katalog `hr` aktif untuk tenant.
  Bila nonaktif: 403 dengan pesan
  `Fitur SDM / HR belum aktif untuk tenant ini.`
- Peran:
  - **Owner/Admin**: akses penuh — jadwal gaji, pekerja, perangkat/pemetaan,
    kehadiran, koreksi, borongan, kasbon, kunci periode, penyesuaian, payroll,
    slip, ekspor, dan semua data upah.
  - **Manager**: hanya dashboard HR (tanpa metrik upah), rekap/daftar event
    kehadiran, daftar koreksi, pengajuan koreksi/kehadiran manual, dan form
    pengajuan kasbon terbatas (`/hr/kasbon/ajukan/`) yang tidak menampilkan
    daftar, saldo, atau detail kasbon. Tidak boleh melihat tarif harian, jumlah
    borongan, daftar/detail kasbon, payroll, atau ekspor.
  - **Operator/Viewer**: 403
    `Anda tidak memiliki hak untuk tindakan ini.`
- Koreksi yang dibuat owner/admin langsung berstatus `approved` (pencatat dan
  penyetuju sama). Koreksi yang dibuat manager berstatus `pending` dan harus
  disetujui/ditolak owner/admin.
- Akses data upah (halaman pekerja yang memuat tarif, kasbon, payroll, slip,
  ekspor payroll) hanya owner/admin dan wajib dicatat sebagai
  `TenantAuditLog.Action.READ`.
- Semua perubahan model `hr` ikut audit otomatis dengan menambahkan `"hr"` ke
  `tenancy/audit_trail.py` (`_eligible`). Field bernama token/secret tetap
  dikecualikan oleh mekanisme redaksi yang sudah ada.

## Navigasi dan UI

- Sidebar menambahkan kelompok **SDM** dengan entri **SDM / HR** ke route
  `hr-dashboard`; `NAV_ROUTE_MAP` dan `NAV_ACTIVE_PREFIXES` (`hr-`) diperbarui.
- Tab modul HR (`module_tabs.html`): Ringkasan, Pekerja, Jadwal Gaji,
  Kehadiran, Borongan, Komponen Gaji, Kasbon, Payroll, Perangkat. Tab yang
  memuat upah disembunyikan dari manager.
- Halaman memakai komponen/kelas CSS yang sudah ada (`ledger-panel`,
  `data-table`, `signal-strip`, `btn-primary`, `btn-secondary`, partial
  `empty_state.html`, `status_badge.html`, `metric.html`, dll.). Tidak ada
  kelas CSS baru atau warna hardcoded.
- Dashboard `/hr/` memuat: jumlah pekerja aktif, kehadiran hari ini (dari
  jadwal masing-masing), koreksi menunggu, ringkasan jadwal/periode berjalan,
  tautan cepat. Metrik kasbon/payroll hanya tampil untuk owner/admin.
- Halaman kehadiran dan payroll memakai pemilih **jadwal gaji** + periode.
  Nilai periode ditentukan dari tanggal yang dipilih lewat aturan `PaySchedule`
  (bukan filter bulan global). Tampilan selalu menampilkan rentang tanggal
  periode secara eksplisit (`dd MMM yyyy – dd MMM yyyy`).

## Model Data

Semua model di app `hr` (migrasi baru `hr`), dengan `tenant` FK ke
`tenancy.Tenant` dan validasi tenant di form/service.

### HrSetting

- Satu baris per tenant (`OneToOneField` ke `tenancy.Tenant`, nama terkait
  `hr_setting`), dibuat lazy lewat `get_or_create` service.
- Boolean opsional, semuanya default `False`:
  `enable_overtime`, `enable_bonus`, `enable_meal_allowance`,
  `enable_position_allowance`, `enable_attendance_allowance`,
  `enable_pph21`, `enable_bpjs`.
- Komponen yang nonaktif untuk tenant tidak ditampilkan di form pekerja/entri
  dan nilainya dianggap 0 saat perhitungan payroll, meskipun data lama masih
  tersimpan. Mengubah pengaturan hanya boleh owner/admin dan ter-audit.

### PaySchedule

- `tenant`, `name`, `frequency` (`weekly`/`biweekly`/`monthly`),
  `anchor_date`, `is_active`, `created_at`, `updated_at`.
- Nama unik per tenant (case-insensitive via validasi form/service).
- Aturan batas periode dari `anchor_date`:
  - `weekly`: jendela 7 hari berulang yang dimulai pada/berpatokan
    `anchor_date` (bisa mundur/maju).
  - `biweekly`: jendela 14 hari berulang berpatokan `anchor_date`.
  - `monthly`: jendela mulai tanggal `anchor_date.day` bulan berjalan sampai
    sehari sebelum tanggal tersebut bulan berikutnya; tanggal di luar akhir
    bulan dijepit ke hari terakhir bulan. `anchor_date.day == 1` berarti bulan
    kalender (1–akhir bulan).
- Service `period_bounds_for(schedule, date)` mengembalikan `(start_date,
  end_date)` inklusif. Tidak boleh ada dua `PayPeriod` yang tumpang tindih
  untuk jadwal yang sama.

### Worker

- `tenant`, `full_name`, `employee_code` (boleh kosong; unik per tenant bila
  diisi), `phone`, `notes` (opsional).
- `pay_type`: `daily` (harian) atau `piece_rate` (borongan).
- `daily_rate` `Decimal(15,2)` (0 untuk borongan; wajib > 0 untuk harian saat
  form disimpan).
- `pay_schedule` FK `PaySchedule` (PROTECT, wajib, satu tenant).
- Komponen gaji opsional per pekerja (semua default 0/kosong = tidak diberi):
  - `overtime_rate` `Decimal(15,2)` default 0 (tarif awal per jam saat membuat
    entri lembur; entri tetap menyimpan tarifnya sendiri).
  - `meal_allowance_amount` `Decimal(15,2)` default 0 dan
    `meal_allowance_basis` (`per_period`/`per_present_day`, default
    `per_present_day`).
  - `position_allowance_amount` `Decimal(15,2)` default 0 (tetap per periode).
  - `attendance_allowance_amount` `Decimal(15,2)` default 0 dan
    `attendance_allowance_basis` (`per_period`/`per_present_day`, default
    `per_present_day`).
- `start_date`, `end_date` (opsional), `is_active` (default True),
  `created_at`, `updated_at`.
- Pekerja tidak dihapus; dinonaktifkan/diisi `end_date`.
- Mengubah `pay_schedule` worker ditolak bila worker punya item pada
  `PayrollRun` berstatus draft. Run final tetap snapshot; perubahan jadwal
  hanya memengaruhi run/periode yang dibuat setelahnya.

### PayPeriod

- `tenant`, `schedule` FK `PaySchedule` (PROTECT), `start_date`, `end_date`,
  `status` (`open`/`locked`), `locked_at`, `locked_by`, `created_at`,
  `updated_at`.
- Unik `(tenant, schedule, start_date)`. `start_date <= end_date`. Dibuat
  `get_or_create` lewat service saat periode dipilih butuh penguncian.
- **Kunci periode** (owner/admin): hanya untuk periode jadwal tersebut; tolak
  bila masih ada `AttendanceCorrection` `pending` milik pekerja jadwal itu
  pada rentang tanggal periode. Setelah terkunci, buat/ubah/hapus koreksi dan
  catatan borongan pekerja jadwal itu pada tanggal dalam periode ditolak.
- **Buka kunci** (owner/admin): hanya bila belum ada `PayrollRun` (draft
  maupun final) untuk `PayPeriod` itu. Draf payroll boleh dihapus owner/admin
  agar periode dapat dibuka kembali; payroll final tidak dapat dihapus. Saat
  periode dibuka, event `is_late=True` milik pekerja jadwal tersebut pada
  rentang periode direset menjadi `is_late=False` sehingga ikut terhitung saat
  dikunci kembali. Semua kunci/buka kunci ter-audit.

### AttendanceDevice

- `tenant`, `name`, `code` (kode perangkat unik global, dibuat sistem),
  `is_active`, `token_hash`, `token_last4`, `last_seen_at`, `notes`,
  `created_at`, `updated_at`.
- Token mentah hanya ditampilkan sekali saat dibuat/dirotasi; yang disimpan
  adalah hash SHA-256 dan 4 karakter terakhir.
- Aksi UI owner/admin: buat perangkat, rotasi token, aktif/nonaktifkan
  (pencabutan kredensial). Pengelolaan dari konsol platform ditunda bersama
  integrasi perangkat.

### WorkerDeviceIdentity

- `tenant`, `worker`, `device`, `device_user_id`, `is_active`, timestamps.
- Unik `(tenant, device, device_user_id)` dan `(tenant, worker, device)`.
- `worker` dan `device` harus satu tenant. Satu pekerja boleh dipetakan ke
  beberapa perangkat/lokasi agar kehadirannya digabung, bukan dobel.
- Event lama tetap menyimpan `worker` hasil pemetaan saat event diterima;
  perubahan pemetaan tidak mengubah event historis. Saat pemetaan dibuat,
  event belum terpetakan (`worker=None`) dari perangkat + `device_user_id`
  tersebut diisi `worker`; bila tanggal lokal event berada dalam `PayPeriod`
  terkunci milik jadwal worker itu, event ditandai `is_late=True` sehingga
  tidak mengubah periode terkunci.

### AttendanceEvent

- `tenant`, `device` (PROTECT), `device_user_id`, `occurred_at` (aware),
  `direction` (`in`/`out`), `verification_mode` (opsional), `device_log_id`,
  `worker` (nullable, hasil pemetaan saat ingest), `is_late` (default False),
  `received_at` (auto_now_add).
- Unik `(tenant, device, device_log_id)` untuk idempotensi.
- Index `(tenant, occurred_at)` dan
  `(tenant, device, device_user_id, occurred_at)`.
- Tidak menyimpan template sidik jari, foto, atau payload mentah perangkat.

### AttendanceCorrection

- `tenant`, `worker`, `date`, `is_present` (bool), `check_in` (time,
  nullable), `check_out` (time, nullable), `reason`, `status`
  (`pending`/`approved`/`rejected`), `requested_by`, `requested_at`,
  `approved_by`, `approved_at`, `rejection_reason`, timestamps.
- Mewakili kehadiran manual sekaligus koreksi absen.
- Bila `is_present=False`, `check_in`/`check_out` harus kosong. Bila keduanya
  diisi, `check_out >= check_in`.
- Hanya satu koreksi `pending` per `(tenant, worker, date)` yang boleh ada.
  Bila sudah ada koreksi `approved` untuk hari itu, koreksi `approved` terbaru
  (berdasarkan `approved_at`, `id`) menggantikan yang lama.
- Tanggal yang berada pada `PayPeriod` berstatus `locked` milik jadwal pekerja
  tidak dapat dibuat/diubah. Pesan:
  `Periode sudah dikunci. Catat penyesuaian di periode berikutnya.`

### PieceWorkRecord

- `tenant`, `worker` (hanya pekerja `piece_rate`), `work_date`,
  `description`, `quantity` `Decimal(15,4)` > 0, `unit_label` (mis. `baglog`,
  `kg`, `tugas`), `unit_rate` `Decimal(15,2)` > 0, `amount` `Decimal(15,2)`
  = `quantity * unit_rate` (dibulatkan `ROUND_HALF_UP`), `created_by`,
  timestamps.
- Tidak boleh dibuat/diubah/dihapus pada tanggal yang berada dalam periode
  terkunci milik jadwal pekerja.

### PayrollComponentEntry

- `tenant`, `worker` (jadwal harus sama dengan period), `period` FK
  `PayPeriod` (PROTECT), `component` (`overtime`/`bonus`/`pph21`/`bpjs`),
  `entry_date` (opsional; bila diisi harus di dalam rentang period, wajib untuk
  `overtime`), `quantity` `Decimal(15,4)` > 0 (jam lembur untuk `overtime`;
  `1` untuk `bonus`/`pph21`/`bpjs`), `rate` `Decimal(15,2)` > 0 (tarif per jam
  untuk `overtime`; nominal untuk `bonus`/`pph21`/`bpjs`), `amount`
  `Decimal(15,2)` = `quantity * rate` (`ROUND_HALF_UP`), `description`
  (opsional), `created_by`, timestamps.
- Hanya owner/admin. Beberapa entri per pekerja/periode diperbolehkan.
- `pph21` dan `bpjs` adalah **nominal potongan manual** yang diisi owner/admin
  per periode; sistem tidak menghitung tarif pajak/iuran secara otomatis.
- Tidak boleh dibuat/diubah/dihapus bila `period.status == locked`. Komponen
  yang nonaktif di `HrSetting` tidak ditampilkan dan dianggap 0 saat
  perhitungan; data lama tetap tersimpan.

### EmployeeAdvance (Kasbon)

- `tenant`, `worker`, `principal_amount` `Decimal(15,2)` > 0,
  `remaining_balance` `Decimal(15,2)` >= 0, `installment_amount`
  `Decimal(15,2)` > 0 dan <= `principal_amount` (**cicilan per payroll run**),
  `start_date` (tanggal mulai potong), `reason`, `status`
  (`pending`/`active`/`rejected`/`paid`), `requested_by`, `requested_at`,
  `approved_by`, `approved_at`, `rejection_reason`, timestamps.
- Manager mengajukan lewat form terbatas -> `pending` (tanpa akses melihat
  saldo/daftar/detail); owner/admin membuat -> langsung `active`.
  Owner/admin menyetujui (`active`) atau menolak (`rejected`) pengajuan
  pending. Tidak ada batas nominal keras selain validasi form; keputusan
  nominal ada di owner/admin.
- Saldo tidak boleh negatif; status menjadi `paid` saat saldo 0.
- Kasbon `active` dipotong pada payroll run bila `period.start_date >=
  start_date` (jadwal pekerja) dan saldo > 0.

### AdvanceRepayment

- `tenant`, `advance`, `payroll_run`, `amount` `Decimal(15,2)` > 0,
  `created_at`.
- Unik `(advance, payroll_run)`; dibuat saat payroll difinalisasi, bukan saat
  draft dihitung/dihitung ulang.

### PayrollAdjustment

- `tenant`, `worker`, `period` FK `PayPeriod` (PROTECT; harus jadwal milik
  worker), `amount` `Decimal(15,2)` bertanda (boleh positif bonus atau negatif
  potongan, tidak boleh 0), `description`, `created_by`, `created_at`.
- Hanya owner/admin. Dipakai juga untuk penyesuaian atas koreksi setelah
  payroll periode sebelumnya final.
- Tidak boleh ditambahkan bila `PayrollRun` untuk `period` itu sudah `final`.
  Pesan: `Payroll periode ini sudah dikunci. Buat penyesuaian di periode berikutnya.`

### PayrollRun

- `tenant`, `period` FK `PayPeriod` (PROTECT, unik — satu run per periode),
  `status` (`draft`/`final`), `created_by`, `created_at`, `finalized_by`,
  `finalized_at`, `updated_at`.
- Draft hanya dapat dibuat/dihitung ulang bila `period.status == locked`.
  Bila belum: pesan
  `Kunci rekap periode terlebih dahulu sebelum menjalankan payroll.`
- Draft dapat dihitung ulang (item dihitung ulang dari data periode terkunci,
  penyesuaian, dan kasbon aktif), dan dapat dihapus owner/admin (ter-audit)
  agar periode dapat dibuka kembali. Final tidak dapat diubah/dihitung ulang/
  dihapus/dibatalkan.

### PayrollItem

- `tenant`, `payroll_run`, `worker` (PROTECT), snapshot `worker_name`,
  `employee_code`, `pay_type`, `days_present` (int), `daily_rate`,
  `piece_amount`, `base_wage`, `overtime_amount`, `bonus_amount`,
  `meal_allowance_amount`, `position_allowance_amount`,
  `attendance_allowance_amount`, `adjustment_amount`, `gross_wage`,
  `pph21_deduction`, `bpjs_deduction`, `advance_deduction`,
  `total_deductions`, `net_wage` (uang `Decimal(15,2)`).
- Unik `(run, worker)`. Semua field komponen adalah snapshot; komponen yang
  nonaktif/0 tersimpan 0.

## Aturan Perhitungan

### Rekap kehadiran harian

Untuk periode `PayPeriod` milik jadwal S dengan rentang `[start_date,
end_date]`, ambil pekerja yang jadwal gajinya S. Untuk setiap pekerja dan
tanggal lokal dalam rentang:

1. Ambil event `tenant`, `worker` terisi, `is_late=False`, dan tanggal lokal
   event dalam rentang periode. Event dari beberapa perangkat untuk pekerja
   yang sama digabung dalam satu hari (tidak dihitung dua kali).
2. Hari dianggap hadir bila ada minimal satu event. `check_in` = waktu lokal
   event `in` paling awal; `check_out` = waktu lokal event `out` paling akhir.
   Bila hanya ada salah satu arah, sisi lainnya kosong; tetap hadir.
3. Bila ada koreksi `approved` untuk pekerja+tanggal itu, koreksi terbaru
   menggantikan hasil event: `is_present=False` -> tidak hadir;
   `is_present=True` -> hadir dengan `check_in`/`check_out` dari koreksi (boleh
   kosong).
4. Event dengan `worker=None` tidak masuk rekap pekerja dan ditampilkan/
   dihitung sebagai event belum terpetakan pada halaman perangkat/kehadiran.
5. Event `is_late=True` tidak mengubah rekap selama periodenya terkunci. Bila
   periode dibuka (hanya mungkin sebelum ada payroll run), event tersebut
   direset menjadi `is_late=False` dan ikut terhitung saat dikunci kembali.

### Upah

Untuk payroll run pada `PayPeriod` jadwal S dengan rentang `[start_date,
end_date]`:

- Pekerja `daily`: `days_present` = jumlah hari hadir dalam rentang;
  `base_wage = days_present * daily_rate`.
- Pekerja `piece_rate`: `piece_amount` = jumlah `PieceWorkRecord.amount` dengan
  `work_date` dalam rentang; `base_wage = piece_amount`; `days_present` tetap
  dicatat untuk informasi tetapi tidak dikalikan tarif.
- **Komponen opsional** hanya dihitung bila flag terkait di `HrSetting` tenant
  bernilai `True`; bila `False`, nilainya 0:
  - `overtime_amount` = jumlah `PayrollComponentEntry.amount` komponen
    `overtime` untuk pekerja+period.
  - `bonus_amount` = jumlah `PayrollComponentEntry.amount` komponen `bonus`
    untuk pekerja+period.
  - `meal_allowance_amount`: bila `meal_allowance_basis == per_present_day`,
    `meal_allowance_amount_worker * days_present`; bila `per_period`, nominal
    penuh per payroll run untuk pekerja yang masuk daftar payroll.
  - `position_allowance_amount` = nominal penuh `position_allowance_amount`
    worker per payroll run.
  - `attendance_allowance_amount`: bila
    `attendance_allowance_basis == per_present_day`, nominal worker ×
    `days_present`; bila `per_period`, nominal penuh per payroll run untuk
    pekerja yang masuk daftar payroll.
  - `pph21_deduction` = jumlah `PayrollComponentEntry.amount` komponen `pph21`
    untuk pekerja+period (nominal manual).
  - `bpjs_deduction` = jumlah `PayrollComponentEntry.amount` komponen `bpjs`
    untuk pekerja+period (nominal manual).
- `adjustment_amount` = jumlah `PayrollAdjustment` untuk pekerja + `PayPeriod`
  itu (penyesuaian lain/di luar komponen bernama).
- `gross_wage = base_wage + overtime_amount + bonus_amount +
  meal_allowance_amount + position_allowance_amount +
  attendance_allowance_amount + adjustment_amount`. Bila `gross_wage < 0`,
  draft/finalisasi ditolak dengan pesan validasi Indonesia yang menyebut
  pekerja.
- Pekerja yang masuk payroll: `pay_schedule == S`, jendela kerja
  (`start_date`/`end_date`) beririsan dengan rentang periode, dan
  (`is_active=True` atau punya kehadiran/piece work dalam rentang). Ketentuan
  komponen `per_period` mengikuti daftar pekerja yang masuk payroll ini.
- `fixed_deductions = pph21_deduction + bpjs_deduction`. Bila
  `gross_wage - fixed_deductions < 0`, draft/finalisasi ditolak dengan pesan
  validasi Indonesia yang menyebut pekerja karena potongan PPh 21/BPJS melebihi
  upah bruto.
- `advance_deduction`: untuk kasbon `active` dengan `start_date <=
  period.start_date`, urutkan dari `approved_at`, `id` terlama. Alokasikan
  `min(installment_amount, remaining_balance)` selama masih ada sisa
  `gross_wage - fixed_deductions`; total potongan tidak boleh membuat
  `net_wage < 0`.
- `total_deductions = pph21_deduction + bpjs_deduction + advance_deduction`.
- `net_wage = gross_wage - total_deductions`.

### Finalisasi payroll

Dalam satu transaksi:

1. Kunci baris `PayrollRun`; tolak bila sudah `final`.
2. Pastikan `PayPeriod` milik run berstatus `locked`.
3. Tegakkan urutan kronologis **per jadwal gaji**: tolak finalisasi bila masih
   ada periode lebih awal pada jadwal yang sama yang berstatus `locked` tetapi
   belum punya `PayrollRun` final (termasuk bila periode lebih awal masih
   berupa draf). Jadwal gaji berbeda tidak saling memblokir. Pesan:
   `Finalisasi payroll harus berurutan. Selesaikan payroll periode sebelumnya terlebih dahulu.`
4. Hitung ulang snapshot item; tolak bila ada `gross_wage < 0` atau
   `gross_wage - pph21_deduction - bpjs_deduction < 0`.
5. Untuk setiap potongan kasbon > 0, buat `AdvanceRepayment` (unik per
   advance+run), kurangi `remaining_balance` dengan penguncian baris, dan
   ubah status kasbon menjadi `paid` bila saldo 0.
6. Set status run `final`, isi `finalized_by`/`finalized_at`.
7. Semua teks/angka item tersimpan sebagai snapshot; perubahan pekerja setelah
   ini tidak mengubah run final.

## API Ingest Absensi

- Endpoint: `POST /api/v1/hr/attendance-events/` (DRF `APIView`, tanpa session
  auth; autentikasi header perangkat).
- Header: `X-Device-Code` dan `X-Device-Token`.
- Body JSON:
  ```json
  {
    "events": [
      {
        "device_log_id": "log-1",
        "device_user_id": "12",
        "occurred_at": "2026-12-30T07:55:00+07:00",
        "direction": "in",
        "verification_mode": "fingerprint"
      }
    ]
  }
  ```
- Validasi: `events` list maksimal 500 item; field wajib terisi;
  `direction` `in`/`out`; `occurred_at` ISO-8601 dengan offset zona waktu
  (naive ditolak). Batch tidak valid -> 400 tanpa menyimpan event.
- Autentikasi: kode perangkat harus ada, aktif, fitur `hr` aktif, dan token
  cocok dengan hash (perbandingan constant-time). Gagal -> 401/403 tanpa detail
  rahasia. Perbarui `last_seen_at` saat sukses.
- Idempotensi: `get_or_create` per `(tenant, device, device_log_id)`;
  duplikat dihitung `duplicates` dan tidak mengubah data.
- `worker` diisi dari `WorkerDeviceIdentity` aktif pada saat event diterima
  (bila ada). Bila worker diketahui dan tanggal lokal event berada pada
  `PayPeriod` berstatus `locked` milik jadwal worker itu, event disimpan
  dengan `is_late=True` dan dihitung pada `late`; tidak mengubah rekap selama
  periode terkunci. Bila worker belum diketahui, `is_late=False`; saat
  pemetaan dibuat aturan backfill di atas berlaku.
- Respons sukses 200: `{"accepted": n, "duplicates": n, "late": n}`
  (`accepted` mencakup event baru yang `late`).
- Token dibuat/dirotasi lewat service HR; token mentah tidak pernah ditulis ke
  log/audit.

## Halaman dan Route Utama

Semua route HTML memakai `@hr_required` / `@hr_roles_required` dan
`@require_GET`/`@require_POST` sesuai aksi.

- `/hr/` — dashboard HR (`hr-dashboard`).
- `/hr/jadwal-gaji/`, `/hr/jadwal-gaji/baru/`,
  `/hr/jadwal-gaji/<id>/ubah/` — daftar/form jadwal gaji (owner/admin).
- `/hr/pekerja/`, `/hr/pekerja/baru/`, `/hr/pekerja/<id>/ubah/` — daftar/form
  pekerja termasuk pilihan jadwal gaji (owner/admin).
- `/hr/perangkat/`, `/hr/perangkat/baru/`, `/hr/perangkat/<id>/` — registry
  perangkat, rotasi token, aktif/nonaktif, pemetaan ID perangkat ke pekerja
  serta daftar event belum terpetakan (owner/admin).
- `/hr/kehadiran/` — pilih jadwal gaji + tanggal/periode, rekap harian per
  pekerja, daftar event, status periode, kunci/buka kunci (owner/admin), tombol
  catat kehadiran manual/koreksi; manager hanya melihat rekap/event dan
  mengajukan koreksi.
- `/hr/koreksi/baru/`, `/hr/koreksi/<id>/setujui/`,
  `/hr/koreksi/<id>/tolak/` — form dan persetujuan koreksi.
- `/hr/borongan/`, `/hr/borongan/baru/`, `/hr/borongan/<id>/ubah/` — catatan
  borongan dengan filter jadwal/periode (owner/admin).
- `/hr/komponen-gaji/` — pengaturan flag komponen opsional per tenant
  (owner/admin), dengan penjelasan bahwa PPh 21/BPJS adalah nominal manual dan
  belum dihitung otomatis.
- `/hr/payroll/komponen/` — daftar entri komponen opsional dengan filter jadwal
  gaji + periode (owner/admin).
- `/hr/payroll/komponen/baru/`, `/hr/payroll/komponen/<id>/ubah/` — entri
  lembur/bonus/potongan PPh 21/BPJS per pekerja+periode (owner/admin).
- `/hr/kasbon/`, `/hr/kasbon/baru/`, `/hr/kasbon/<id>/`, persetujuan/penolakan
  kasbon (owner/admin; list/detail memuat saldo/cicilan). Manager hanya dapat
  POST `/hr/kasbon/ajukan/` dengan form terbatas tanpa melihat list/detail/
  saldo.
- `/hr/payroll/` — pilih jadwal gaji + tanggal/periode, daftar periode/run;
  `/hr/payroll/<id>/` detail run; buat draft, hitung ulang draft, hapus draft,
  finalisasi, tambah penyesuaian, slip PDF per item
  (`/hr/payroll/<run_id>/slip/<item_id>/pdf/`), ekspor Excel
  (`/hr/payroll/<run_id>/excel/`) — owner/admin.
- Route API ingest didaftarkan di `api/urls.py` lewat include URL HR.

## Ekspor dan Cetak

- **Slip gaji PDF** per item payroll: A4 portrait, WeasyPrint, memuat identitas
  tenant, nama jadwal gaji, rentang periode, nama/kode pekerja, jenis pekerja,
  jumlah hari hadir/tarif atau rincian ringkas borongan, komponen upah
  (lembur, bonus, uang makan, tunjangan jabatan, tunjangan hadir — tampilkan
  baris yang aktif/nonzero), penyesuaian lain, upah bruto, potongan PPh 21,
  potongan BPJS, potongan kasbon, total potongan, upah bersih, waktu dibuat,
  dan catatan bahwa dokumen bukan bukti pembayaran atau perhitungan statutori
  resmi. Tanpa warna hardcoded (border default).
  `Content-Disposition inline; filename="slip-<period_start>-<period_end>-<item_id>.pdf"`.
- **Ekspor Excel payroll** `attachment; filename="payroll-<schedule_id>-<period_start>-<period_end>.xlsx"`
  dengan lembar:
  - `Rekap Payroll`: semua item + total, menyebut jadwal dan rentang periode,
    dengan kolom upah dasar, lembur, bonus, uang makan, tunjangan jabatan,
    tunjangan hadir, penyesuaian lain, upah bruto, potongan PPh 21, potongan
    BPJS, potongan kasbon, total potongan, dan upah bersih.
  - `Kehadiran`: rekap harian pekerja jadwal itu pada rentang periode.
  - `Borongan`: rincian `PieceWorkRecord` pekerja jadwal itu pada rentang.
  - `Kasbon`: daftar kasbon pekerja jadwal itu dan saldo/potongan periode.
- Format sel: qty `#,##0.0000`, uang `#,##0.00`, tanggal `DD-MM-YYYY`,
  datetime `DD-MM-YYYY HH:MM`; lebar kolom, header berwarna memakai helper
  `core.excel`, grid disembunyikan. Semua teks pengguna lewat
  `sanitize_excel_text()`.

## Audit

- Perubahan model `hr` masuk audit otomatis setelah `"hr"` ditambahkan ke
  `_eligible` di `tenancy/audit_trail.py`.
- Pembacaan data upah (halaman pekerja owner/admin, kasbon, payroll, slip,
  ekspor payroll) menulis `TenantAuditLog` dengan `action=read`, `source=web`,
  `object_type`/`object_label` yang jelas, aktor dari request. Tidak menulis
  token atau isi sensitif.
- Tes harus membuktikan akses non-owner/admin ditolak dan akses owner/admin
  meninggalkan jejak READ.

## Ketahanan dan Kualitas

- Semua form memfilter queryset `tenant=tenant` dan memvalidasi relasi lintas
  tenant (jadwal/pekerja/perangkat/device identity, borongan, kasbon, payroll,
  penyesuaian).
- Daftar dan rekap memakai `select_related`; perhitungan payroll/rekap
  mengelompokkan data di memori per pekerja agar tidak N+1 untuk 50+ pekerja.
- API idempoten terhadap retry batch; duplikat tidak menggandakan event.
- Kunci periode dan finalisasi payroll atomik; uji kegagalan validasi tidak
  mengubah saldo kasbon maupun status run.
- Tes wajib mencakup contoh tiga pekerja dengan jadwal mingguan, dua mingguan,
  dan bulanan: batas periode dari anchor, pemisahan run per jadwal, kunci
  periode per jadwal (tidak saling mengunci), event terlambat per jadwal,
  pemotongan kasbon per periode, urutan finalisasi per jadwal, serta isolasi
  tenant. Ditambah tes komponen opsional: flag tenant mati -> komponen 0,
  flag aktif + tarif/basis/entri pekerja -> nominal benar, entri
  lembur/bonus/PPh 21/BPJS terkunci saat periode dikunci, snapshot komponen di
  PayrollItem/slip/Excel, PPh 21/BPJS hanya potongan manual (tidak ada
  perhitungan tarif otomatis), serta penolakan bila potongan PPh 21/BPJS
  melebihi upah bruto. Ditambah tes model/service, API ingest
  (idempoten, auth, late, tenant), view/peran/gating fitur, form validation,
  PDF/Excel (sanitasi formula, format), audit READ, dan tidak ada regresi
  modul lain.
- Verifikasi akhir: full `.venv/bin/pytest -q`, `ruff check .`,
  `manage.py check`, `manage.py makemigrations --check --dry-run`,
  `npm run test:theme`, `npm run test:js`, dan cek drift `npm run build:css`.

## Yang Diserahkan ke Builder

- Detail nama field/route/konstanta dan pembagian task implementasi.
- Ikon sidebar/tab yang sesuai dari sprite yang sudah ada.
- Pola persis template/partial yang dipakai (mengikuti halaman HR/laporan
  yang sudah ada) tanpa menambah kelas CSS.
- Susunan kolom tetap di PDF/Excel selama memuat data wajib di atas dan
  format yang ditentukan.
