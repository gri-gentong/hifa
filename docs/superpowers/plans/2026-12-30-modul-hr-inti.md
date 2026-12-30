# Modul HR Inti Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menghadirkan modul `hr` tahap pertama: pekerja, jadwal/periode gaji, perangkat + ingest absensi idempoten, rekap kehadiran, koreksi, borongan, komponen gaji manual opsional, kasbon, kunci periode, payroll draft/final bersnapshot, slip PDF, ekspor Excel, serta gating peran/fitur/audit.

**Architecture:** Event absensi mentah disimpan apa adanya; rekap harian dihitung dari event `is_late=False` yang ditimpa koreksi `approved` terbaru. `PaySchedule` per pekerja menentukan batas `PayPeriod`; periode dikunci per jadwal sebelum payroll. Payroll run dihitung dari data periode terkunci menjadi snapshot `PayrollItem`, lalu finalisasi berurutan per jadwal membuat `AdvanceRepayment` atomik. Semua logika domain ada di service modul `hr`, form memvalidasi input, view hanya mengatur akses/konteks/redirect.

**Tech Stack:** Django, Django REST Framework, openpyxl, WeasyPrint, pytest.

**Spec:** `docs/superpowers/specs/2026-12-30-modul-hr-inti-design.md`

## Global Constraints

- Semua pesan validasi, notifikasi, UI, API, PDF, dan Excel berbahasa Indonesia; teks yang selalu sama dengan spec ditulis verbatim.
- Semua query HR eksplisit `tenant=tenant`; setiap relasi FK divalidasi satu tenant; data tenant lain harus 404 untuk detail/form/aksi.
- Uang `Decimal(15,2)` dengan `ROUND_HALF_UP`; kuantitas borongan `Decimal(15,4)`; tidak memakai `float`.
- Waktu event timezone-aware; pengelompokan hari memakai `timezone.localtime()`; batas tanggal periode adalah tanggal lokal (`Asia/Jakarta`).
- Event mentah tidak diubah setelah tersimpan kecuali reset `is_late=False` saat buka kunci; koreksi adalah lapisan override; payroll final adalah snapshot.
- Jangan menyentuh perubahan pengguna yang belum di-commit: `finance/forms.py`, `inventory/forms.py`, `static/css/app.css`, `static/css/input.css`, `tenancy/templatetags/form_grid.py`, `tenancy/tests/test_ui_components.py`, `.github/copilot-instructions.md`. Jangan menyentuh `.env`, `template-impor-bahan.xlsx`, atau stash pengguna.
- Tidak ada kelas CSS baru, warna hardcoded, kenaikan `STATIC_VERSION`, atau perubahan skema app lain selain `hr`.
- Tidak merge/push branch `feat/hr-core` tanpa izin eksplisit user; PR #5 tetap terpisah.
- Jalankan perintah Django dengan `DJANGO_ENV_FILE="$PWD/.env"`; gunakan `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/python manage.py`.
- Commit per task hanya stage file task terkait; jangan `git add -A`/`git add .`.
- Teks pengguna yang ditulis ke Excel wajib lewat `sanitize_excel_text()`.
- Akses owner/admin ke data upah wajib menulis `TenantAuditLog` `action=read`, `source=web`.

## Review Focus

1. **Batas periode, zona waktu, dan event terlambat** — anchor mingguan/dua mingguan/bulanan (termasuk penjepitan akhir bulan), pengelompokan hari lokal, event `is_late=True` tidak mengubah rekap terkunci, reset hanya event pekerja jadwal itu dalam rentang periode saat unlock, tolak koreksi/borongan/komponen pada periode terkunci. Pemilik tes: Task 2, 5, 6, 7, 9.
2. **Matematika payroll, snapshot, dan saldo kasbon** — flag komponen mati menghasilkan 0, basis `per_present_day`/`per_period`, tolak `gross_wage < 0` dan `gross_wage - pph21 - bpjs < 0` dengan pesan menyebut pekerja, potongan kasbon dibatasi agar `net_wage >= 0`, urutan kronologis finalisasi hanya per jadwal, kegagalan validasi tidak mengubah saldo/status run, snapshot final tidak berubah setelah master diubah. Pemilik tes: Task 7, 8, 9, 10.
3. **Isolasi tenant, peran, fitur, dan audit** — FK lintas tenant ditolak, objek tenant lain 404, manager tidak dapat melihat tarif/borongan/kasbon/payroll/ekspor tetapi dapat mengajukan koreksi/kasbon lewat route terbatas, operator/viewer 403, fitur nonaktif 403 dengan pesan verbatim, owner/admin membaca data upah meninggalkan jejak READ. Pemilik tes: Task 1, 4, 8, 12, 13, 14, 15.
4. **Keamanan perangkat dan idempotensi API ingest** — header wajib, token constant-time, perangkat nonaktif/fitur mati ditolak tanpa bocor detail, batch tidak valid (termasuk >500 atau datetime naive) 400 tanpa menyimpan apa pun, duplikat dihitung, token mentah hanya tampil sekali dan tidak masuk audit/log, backfill pemetaan menandai event periode terkunci sebagai `is_late`. Pemilik tes: Task 5, 11, 13.
5. **Ekspor, tampilan, dan sanitasi** — PDF A4 portrait & Excel 4 lembar memuat data wajib, nama file/Content-Disposition benar, teks pengguna disanitasi formula, format angka/tanggal sesuai, tidak ada kelas CSS baru/warna hardcoded/string non-Indonesia. Pemilik tes: Task 10, 13, 14, 15, 16.

## File Structure

Baru di app `hr`:

- `hr/models.py` — seluruh model & enum HR.
- `hr/migrations/0001_initial.py` — migrasi awal HR (dibuat `makemigrations hr`).
- `hr/periods.py` — batas periode dari `PaySchedule`, format rentang, `ensure_period`.
- `hr/preferences.py` — akses lazy `HrSetting` dan metadata komponen.
- `hr/access.py` — decorator `hr_required`, `hr_roles_required`, pesan akses HR.
- `hr/audit.py` — `record_hr_read`.
- `hr/attendance.py` — token/perangkat, autentikasi device, ingest batch, pemetaan identitas + backfill, rekap harian, koreksi.
- `hr/records.py` — borongan, entri komponen gaji, penyesuaian, validasi ubah jadwal pekerja.
- `hr/advances.py` — pengajuan/persetujuan kasbon, alokasi potongan, repayment.
- `hr/payroll.py` — kunci/buka periode, hitung draft, simpan/hitung ulang, hapus draft, finalisasi.
- `hr/exports.py` — slip gaji PDF dan ekspor Excel payroll.
- `hr/forms.py` — seluruh form HR.
- `hr/views.py` — dashboard, jadwal, pekerja, perangkat, pengaturan komponen.
- `hr/attendance_views.py` — kehadiran, kunci periode, koreksi, borongan, entri komponen, kasbon.
- `hr/payroll_views.py` — daftar/detail/aksi payroll, penyesuaian, slip, Excel.
- `hr/urls.py` — route HTML HR.
- `hr/api_views.py`, `hr/api_urls.py` — endpoint ingest absensi.
- `hr/tests/conftest.py` + `test_*.py` — fixture & tes per domain.
- `hr/templates/hr/*.html` — template halaman, form, slip PDF.

File bersama yang diubah minimal:

- `tenancy/audit_trail.py` — tambah `"hr"` ke `_eligible`.
- `tenancy/context_processors.py` — `NAV_ROUTE_MAP["hr"]="hr-dashboard"`, `NAV_ACTIVE_PREFIXES["hr"]=("hr-", "api-hr-")`, grup `("sdm", "SDM")` di `WORKFLOW_GROUPS` dan pemetaan grup untuk fitur `hr`.
- `tenancy/templates/tenancy/partials/module_tabs.html` — cabang tab modul HR.
- `config/urls.py` — `path("hr/", include("hr.urls"))`.
- `api/urls.py` — `path("hr/", include("hr.api_urls"))`.
- `docs/STATUS.md` — tandai status modul HR tahap pertama setelah verifikasi akhir.

---

### Task 1: Model HR, migrasi, dan registrasi audit

**Files:**
- Modify: `hr/models.py`
- Create: `hr/migrations/0001_initial.py` (generate)
- Modify: `tenancy/audit_trail.py`
- Create: `hr/tests/conftest.py`, `hr/tests/test_models.py`

**Interfaces:**
- Produces model & enum: `HrSetting`, `PaySchedule` (`Frequency.WEEKLY/BIWEEKLY/MONTHLY`), `Worker` (`PayType.DAILY/PIECE_RATE`, `AllowanceBasis.PER_PERIOD/PER_PRESENT_DAY`), `PayPeriod` (`Status.OPEN/LOCKED`), `AttendanceDevice`, `WorkerDeviceIdentity`, `AttendanceEvent` (`Direction.IN/OUT`), `AttendanceCorrection` (`Status.PENDING/APPROVED/REJECTED`), `PieceWorkRecord`, `PayrollComponentEntry` (`Component.OVERTIME/BONUS/PPH21/BPJS`), `EmployeeAdvance` (`Status.PENDING/ACTIVE/REJECTED/PAID`), `AdvanceRepayment`, `PayrollAdjustment`, `PayrollRun` (`Status.DRAFT/FINAL`), `PayrollItem`.
- Constraint/unique sesuai spec: `HrSetting.tenant` OneToOne; `PayPeriod` unik `(tenant, schedule, start_date)`; `AttendanceEvent` unik `(tenant, device, device_log_id)` + index `(tenant, occurred_at)` dan `(tenant, device, device_user_id, occurred_at)`; `WorkerDeviceIdentity` unik `(tenant, device, device_user_id)` dan `(tenant, worker, device)`; `AttendanceCorrection` partial unique `(tenant, worker, date)` untuk `status=pending`; `AdvanceRepayment` unik `(advance, payroll_run)`; `PayrollRun.period` OneToOne `PayPeriod`; `PayrollItem` unik `(payroll_run, worker)`; `Worker.employee_code` conditional unique `(tenant, employee_code)` bila tidak kosong; `PaySchedule` unik `(tenant, name)` dengan validasi case-insensitive di form/service.
- `related_name` konsisten: `folder hr_setting` pada Tenant, `pay_schedules`, `workers`, `pay_periods`, `attendance_devices`, `attendance_events`, `attendance_corrections`, `piecework_records`, `component_entries`, `advances`, `advance_repayments`, `payroll_adjustments`, `payroll_runs`, `payroll_items`.
- Semua model punya `tenant` FK (`CASCADE` kecuali relasi PROTECT yang ditentukan spec), `verbose_name` Indonesia, `ordering` deterministik; `DecimalField(max_digits=15, decimal_places=2)` uang, `(15,4)` kuantitas; `MinValueValidator` untuk nilai > 0/≥ 0 sesuai spec; `PayrollAdjustment.amount != 0`; `PayPeriod` check `start_date <= end_date`; `AttendanceCorrection` check bila `is_present=False` maka check_in/out null.
- `AttendanceDevice.code` unik global, `token_hash`/`token_last4`; field sensitif jangan pernah disimpan mentah.

- Step 1: Tulis `hr/tests/test_models.py` yang gagal dulu: buat minimal tiap model untuk tenant A; verifikasi constraint unique (event/log, period/start, identity, pending correction, repayment, payroll run/period, item/worker, employee_code), check constraint correction (`is_present=False` dengan jam ditolak), `string` representasi berisi nama/identitas Indonesia, dan `HrSetting` default semua flag `False`.
- Step 2: Tulis `hr/tests/test_models.py::test_hr_model_changes_are_audited`: buat `PaySchedule`/`Worker` via `TenantAuditLog` aktif (pakai `set_audit_request`/fixture request seperti pola app lain) dan pastikan log CREATE tercatat setelah `"hr"` ditambahkan ke `_eligible`; pastikan field mengandung `token`/`secret` tidak muncul di snapshot audit.
- Step 3: Jalankan `.venv/bin/pytest hr/tests/test_models.py -q` → harus gagal karena model belum ada.
- Step 4: Implementasikan `hr/models.py` lengkap dengan helper kuantisasi (`quantize_money`, `quantize_quantity`), validasi `clean()` dasar (jadwal satu tenant, worker borongan/harian, tenant cocok untuk relasi), dan `save()` yang memanggil `full_clean()`? Pilih pola repo: validasi bisnis di service/form + `clean()` untuk konsistensi data; `save()` mengkuantisasi uang/kuantitas pada model yang punya `amount`. Tambahkan `"hr"` ke `_eligible` di `tenancy/audit_trail.py`.
- Step 5: Jalankan `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python manage.py makemigrations hr` lalu `.venv/bin/pytest hr/tests/test_models.py -q` → lulus. Pastikan migrasi hanya di app `hr`.
- Step 6: Commit file task: `git add hr/models.py hr/migrations/0001_initial.py hr/tests/conftest.py hr/tests/test_models.py tenancy/audit_trail.py && git commit -m "feat(hr): add core HR models and audit registration"`.

**Consumes:** `tenancy.models.Tenant`, `settings.AUTH_USER_MODEL`, `tenancy.audit_trail._eligible`.
**Produces:** seluruh model HR untuk task berikutnya.

---

### Task 2: Batas periode jadwal gaji (`hr/periods.py`)

**Files:**
- Create: `hr/periods.py`, `hr/tests/test_periods.py`

**Interfaces:**
- `period_bounds_for(schedule: PaySchedule, target_date: date) -> tuple[date, date]` — inklusif.
  - `weekly`: start = `anchor_date + floor((target_date - anchor_date)/7)*7 days`; end = start + 6.
  - `biweekly`: langkah 14 hari.
  - `monthly`: periode dimulai tanggal `anchor_day` (`anchor_date.day`) bulan target; bila tanggal target < tanggal jepit bulan itu, mulai bulan sebelumnya. Tanggal anchor dijepit ke hari terakhir bulan (mis. anchor 31 → Feb 28/29), end = sehari sebelum tanggal jepit bulan berikutnya.
- `format_period_range(start_date, end_date) -> str` — format `dd MMM yyyy – dd MMM yyyy` dengan singkatan bulan Indonesia (`Jan, Feb, Mar, Apr, Mei, Jun, Jul, Agu, Sep, Okt, Nov, Des`).
- `ensure_period(tenant, schedule, target_date) -> PayPeriod` — hitung bounds, tolak bila `schedule.tenant_id != tenant.pk`; `get_or_create` kunci `(tenant, schedule, start_date)` dengan defaults `end_date`; bila baris sudah ada tetapi `end_date` berbeda, perbarui `end_date` hanya bila period masih `open` (dan tidak overlap); tolak bila ada `PayPeriod` lain jadwal sama yang tumpang tindih. Harus aman dipanggil berulang.
- `local_day_bounds(day: date) -> tuple[datetime, datetime]` — batas awal/akhir hari lokal (`timezone.make_aware`, akhir eksklusif) untuk filter `occurred_at`.

- Step 1: Tes gagal untuk: anchor weekly (tanggal sebelum anchor, anchors mid-week), biweekly, monthly anchor 1 = bulan kalender, monthly anchor 15 (target sebelum & sesudah tgl 15), anchor 31 di Februari/30-hari clamp, format label, `ensure_period` idempotent, tenant mismatch ditolak, dan rentang tidak tumpang tindih.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_periods.py -q` → gagal.
- Step 3: Implementasi `hr/periods.py` dengan aritmetika `datetime.date`/`calendar.monthrange`, tanpa `float`/`timedelta` atas datetime aware.
- Step 4: Jalankan tes → lulus. Periksa manual contoh tiga pekerja: A mingguan anchor Senin, B dua mingguan, C bulanan anchor 1/15/31.
- Step 5: Commit: `git add hr/periods.py hr/tests/test_periods.py && git commit -m "feat(hr): add pay schedule period bounds"`.

**Consumes:** model Task 1.
**Produces:** `period_bounds_for`, `format_period_range`, `ensure_period`, `local_day_bounds` untuk seluruh service/view/export.

---

### Task 3: Preferensi komponen HR (`hr/preferences.py`)

**Files:**
- Create: `hr/preferences.py`, `hr/tests/test_preferences.py`

**Interfaces:**
- `COMPONENT_META`: mapping flag/komponen ke label & keterangan Indonesia:
  - `overtime` → flag `enable_overtime`, label `Lembur`;
  - `bonus` → `enable_bonus`, `Bonus`;
  - `meal_allowance` → `enable_meal_allowance`, `Uang makan`;
  - `position_allowance` → `enable_position_allowance`, `Tunjangan jabatan`;
  - `attendance_allowance` → `enable_attendance_allowance`, `Tunjangan hadir`;
  - `pph21` → `enable_pph21`, `Potongan PPh 21` (nominal manual);
  - `bpjs` → `enable_bpjs`, `Potongan BPJS` (nominal manual).
- `get_hr_setting(tenant) -> HrSetting` — `get_or_create(tenant=tenant)` lazy; tidak menulis audit untuk pembacaan.
- `enabled_flags(setting) -> dict[str, bool]` dan `is_component_enabled(setting, component) -> bool` (komponen string `overtime`/`bonus`/`meal_allowance`/`position_allowance`/`attendance_allowance`/`pph21`/`bpjs`; nama tak dikenal → `False`).
- `save_hr_setting(tenant, data, *, user) -> HrSetting` — update field boolean dari dict/cleaned_data, validasi hanya boolean yang dikenal, tidak mengubah data lama di tabel lain.

- Step 1: Tes gagal: default semua False, lazy hanya satu baris per tenant, isolasi tenant, `is_component_enabled` untuk 7 komponen dan nama tak dikenal, `save_hr_setting` mengubah flag & ter-audit UPDATE.
- Step 2: Jalankan tes → gagal. Implementasi `hr/preferences.py`.
- Step 3: Tes lulus; commit `git add hr/preferences.py hr/tests/test_preferences.py && git commit -m "feat(hr): add tenant HR component preferences"`.

**Consumes:** `HrSetting` Task 1.
**Produces:** helper flag untuk form, perhitungan payroll, dan template.

---

### Task 4: Akses HR dan audit baca data upah

**Files:**
- Create: `hr/access.py`, `hr/audit.py`, `hr/tests/test_audit.py`

**Interfaces:**
- Konstanta pesan verbatim: `HR_FEATURE_MESSAGE = "Fitur SDM / HR belum aktif untuk tenant ini."`, `HR_FORBIDDEN_MESSAGE = "Anda tidak memiliki hak untuk tindakan ini."`.
- `hr_required(view_func)` — `tenant_access_required` + cek `feature_enabled(request.tenant, "hr")`; bila nonaktif `HttpResponseForbidden(HR_FEATURE_MESSAGE)`.
- `hr_roles_required(*roles)` — `hr_required` + cek peran membership (superuser selalu boleh); peran tidak cocok → `HttpResponseForbidden(HR_FORBIDDEN_MESSAGE)`.
- `HR_MANAGER_ROLES = (OWNER, ADMIN, MANAGER)`, `HR_WAGE_ROLES = (OWNER, ADMIN)`.
- `record_hr_read(tenant, user, *, object_type, object_id="", object_label="", request=None)` — buat `TenantAuditLog` (`action=READ`, `source=WEB`, `tenant_key`/`tenant_name`, `actor_key`/`actor_label` dari user, `request_path=request.path` bila ada); tidak pernah menulis token/secret/data sensitif; bila `tenant`/`user` kosong no-op.

- Step 1: Tes gagal: `record_hr_read` membuat entri READ dengan aktor & path; tidak mengubah `before`/`after`; `hr_roles_required` dengan fitur mati/aktif dan role owner/admin/manager/operator/viewer (pakai `RequestFactory` + fixture membership & subscription seperti `reporting/tests`/`sales/tests`); memastikan operator mendapat pesan verbatim.
- Step 2: Jalankan tes → gagal. Implementasi `hr/access.py` (delegasi ke `tenancy.access`) dan `hr/audit.py`.
- Step 3: Tes lulus; commit `git add hr/access.py hr/audit.py hr/tests/test_audit.py && git commit -m "feat(hr): add HR access decorators and read audit helper"`.

**Consumes:** `tenancy.access`, `tenancy.services.feature_enabled`, `tenancy.models.TenantAuditLog`, `Membership`.
**Produces:** decorator & helper audit untuk semua view HR.

---

### Task 5: Perangkat, ingest absensi, pemetaan, dan backfill (`hr/attendance.py` bagian 1)

**Files:**
- Create: `hr/attendance.py`, `hr/tests/test_attendance.py`

**Interfaces (bagian perangkat & ingest):**
- Exception domain: `DeviceAuthError(status_code: int, message: str)` dan `AttendancePayloadError(message: str)`.
- `hash_device_token(raw: str) -> str` — SHA-256 hex; `generate_device_token() -> tuple[str, str, str]` → `(raw, token_hash, token_last4)` memakai `secrets.token_urlsafe(32)`.
- `create_device(tenant, *, name, notes="", user=None) -> tuple[AttendanceDevice, str]` — kode unik global (mis. `DEV-<acak huruf besar/angka>` dicek sampai unik), simpan hash+last4, kembalikan token mentah sekali; validasi nama wajib dan unik case-insensitive per tenant (pesan Indonesia).
- `rotate_device_token(device, *, user=None) -> str` — ganti hash/last4, kembalikan token mentah baru.
- `set_device_active(device, is_active: bool, *, user=None) -> AttendanceDevice`.
- `verify_device_credentials(code: str, token: str) -> AttendanceDevice` — cari `AttendanceDevice.objects.select_related("tenant")` by `code`; wajib ada, `is_active=True`, fitur `hr` aktif untuk tenant, dan `hmac.compare_digest(hash_token(token), device.token_hash)`; gagal: kode/token kosong atau tidak cocok → `DeviceAuthError(401, "Kredensial perangkat tidak valid.")`; nonaktif/fitur mati → `DeviceAuthError(403, "Perangkat tidak diizinkan.")`; jangan ungkap detail.
- `create_worker_identity(tenant, *, worker, device, device_user_id, user=None) -> WorkerDeviceIdentity` — validasi worker & device satu tenant, `device_user_id` wajib unik per `(tenant, device)`, worker unik per `(tenant, device)`; setelah dibuat backfill event `tenant, device, device_user_id, worker=None` → isi `worker`; untuk event yang tanggal lokalnya berada dalam `PayPeriod` berstatus `locked` milik `worker.pay_schedule`, set `is_late=True` (event lain `is_late` tetap); jalankan dalam `transaction.atomic()`. Event historis yang sudah punya worker tidak diubah.
- `toggle_worker_identity(identity, is_active: bool, *, user=None)`.
- `parse_event_payload(payload) -> list[dict]` — validasi body: `events` wajib list 1..500; tiap item dict; `device_log_id` dan `device_user_id` string non-kosong; `direction` `in`/`out`; `occurred_at` ISO-8601 dengan offset (`datetime.fromisoformat` lalu wajib `tzinfo is not None` dan `utcoffset() is not None`); `verification_mode` opsional string; semua error → `AttendancePayloadError` dengan pesan Indonesia (batch ditolak seluruhnya).
- `ingest_attendance_events(device, events, *, received_at=None) -> dict` — `events` sudah tervalidasi; dalam `transaction.atomic()`: untuk tiap event `get_or_create(tenant=device.tenant, device=device, device_log_id=...)`; bila dibuat, cari `WorkerDeviceIdentity` aktif `(tenant, device, device_user_id)` → `worker`; bila worker ada dan tanggal lokal `occurred_at` masuk `PayPeriod` locked jadwal worker → `is_late=True` dan hitung `late`; duplikat tidak mengubah data; perbarui `device.last_seen_at`; kembalikan `{"accepted": baru, "duplicates": dup, "late": late}`. Batch kosong/salah bentuk ditolak lebih awal.
- `authenticate_and_ingest(code, token, payload) -> dict` — helper opsional untuk API view: verify → parse → ingest; perbarui `last_seen_at`; API view memetakan `DeviceAuthError`/`AttendancePayloadError` ke respons.

- Step 1: Tulis tes gagal: token unit (hash stabil, raw tidak sama dengan hash, last4 4 karakter), `create_device` kode unik + token mentah tidak tersimpan, rotasi tidak menerima token lama, `verify_device_credentials` sukses/gagal/nonaktif/fitur mati tanpa bocor detail, validasi payload (500+ item, kosong, naive datetime, direction salah, field wajib) semuanya 400/exception, ingest idempoten (batch diulang → duplicates, tidak duplikat), event tanpa identity → worker None, event dengan identity → worker terisi, event dalam periode locked → `is_late=True` dan dihitung `late`, `accepted` mencakup late, pemetaan baru mem-backfill event belum terpetakan dan menandai late untuk periode locked, event sudah mapped tidak berubah saat identity diubah/dinonaktifkan, `last_seen_at` diperbarui, isolasi tenant.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_attendance.py -q` → gagal.
- Step 3: Implementasi `hr/attendance.py` bagian di atas. Gunakan `local_day_bounds` Task 2 untuk menentukan tanggal lokal event dan periode; gunakan `select_for_update` pada device/identity saat ingest/backfill bila perlu; hindari query per event untuk lookup identity & period (prefetch/map di memori untuk batch).
- Step 4: Tes lulus; commit `git add hr/attendance.py hr/tests/test_attendance.py && git commit -m "feat(hr): add attendance devices, ingest, and mapping"`.

**Consumes:** model Task 1, `periods.py` Task 2, `feature_enabled`.
**Produces:** API perangkat/ingest, backfill identity, helper hash/token.

---

### Task 6: Rekap kehadiran harian dan koreksi (`hr/attendance.py` bagian 2)

**Files:**
- Modify: `hr/attendance.py`
- Create: `hr/tests/test_recap.py`

**Interfaces:**
- Dataclass `DailyAttendanceRow`: `worker`, `date`, `is_present`, `check_in` (`time|None`), `check_out` (`time|None`), `source` (`"event"|"correction"|"none"`), `events_count`.
- `is_date_in_locked_period(tenant, worker, target_date) -> bool` — cek `PayPeriod` tenant, schedule `worker.pay_schedule`, `status=locked`, `start_date <= target_date <= end_date`.
- `daily_recap(tenant, schedule, start_date, end_date) -> list[DailyAttendanceRow]` — untuk pekerja `tenant, pay_schedule=schedule` (termasuk nonaktif yang punya event/koreksi? rekap menampilkan pekerja jadwal; sertakan seluruh worker jadwal yang punya jendela kerja beririsan rentang, urut nama/id, tanggal lalu nama):
  1. Ambil event `tenant=tenant, worker__pay_schedule=schedule, worker__isnull=False, is_late=False, occurred_at` dalam batas hari lokal `start_date`..`end_date` (pakai `local_day_bounds`), `select_related("worker")`.
  2. Kelompokkan per `(worker_id, local_date)`; hadir bila ≥1 event; `check_in` = `localtime(occurred_at).time()` paling awal untuk direction `in`; `check_out` = paling akhir direction `out`; bila tanpa arah terkait sisi kosong.
  3. Ambil `AttendanceCorrection` `status=approved` untuk tenant+worker jadwal itu, date dalam rentang; pilih terbaru per `(worker_id, date)` berdasarkan `(approved_at, id)`; override hasil event: `is_present=False` → tidak hadir; `is_present=True` → hadir dengan jam dari koreksi (boleh kosong).
  4. Hari tanpa event/koreksi → `is_present=False`, source `none`.
  5. Semua data diambil dengan query terbatas (bukan query per pekerja/hari) untuk 50+ pekerja.
- `unmapped_event_count(tenant, schedule=None)` / `unmapped_events_queryset(tenant, ...)` — event `worker__isnull=True` untuk halaman perangkat/kehadiran.
- Exception `HRActionError(Exception)` (didefinisikan di `hr/attendance.py` atau `hr/errors.py`; gunakan satu exception domain konsisten lintas HR, mis. `hr/errors.py::HRActionError` yang dibuat di task ini dan diimpor task lain).
- `create_correction(tenant, *, worker, date, is_present, check_in=None, check_out=None, reason, user) -> AttendanceCorrection` — validasi worker tenant, `date` bukan tanggal periode terkunci jadwal worker → `HRActionError("Periode sudah dikunci. Catat penyesuaian di periode berikutnya.")`; `is_present=False` wajib check_in/out kosong; `is_present=True` boleh kosong; bila keduanya diisi `check_out >= check_in`; tolak bila sudah ada koreksi `pending` untuk `(tenant, worker, date)` (pesan Indonesia, mis. `"Masih ada koreksi menunggu persetujuan untuk pekerja dan tanggal ini."`); bila user owner/admin → `status=approved`, `approved_by=user`, `approved_at=now`; manager → `status=pending`; isi `requested_by`, `requested_at`; `transaction.atomic()` + kunci baris terkait untuk cegah duplikat pending.
- `approve_correction(correction, *, user)` — hanya owner/admin (view menjaga); wajib `pending`; set `approved`, `approved_by`, `approved_at`; tolak bila tanggal kini berada di periode terkunci? Spec hanya membuat/mengubah pada locked ditolak; persetujuan atas koreksi pending pada periode yang lalu terkunci seharusnya tidak terjadi karena lock menolak bila ada pending; tetap cek locked dan tolak dengan pesan periode dikunci.
- `reject_correction(correction, *, user, rejection_reason)` — wajib `pending`, set `rejected`, `approved_by=user` (atau `approved_by` diisi penyetuju keputusan), `approved_at=now`, `rejection_reason` wajib non-kosong.
- `attendance_events_for_period(tenant, schedule, start_date, end_date)` — queryset event periode termasuk `is_late=True` untuk tampilan status, urut `occurred_at`.

- Step 1: Tulis tes gagal: rekap kosong, event `in` saja/`out` saja/keduanya, event dari dua perangkat digabung 1 hari, event `is_late=True` diabaikan, koreksi approved menimpa event (hadir→tidak hadir dan sebaliknya), koreksi terbaru berdasarkan `approved_at,id` menang, koreksi pending tidak mengubah rekap, tanggal diluar rentang diabaikan, isolasi tenant, jumlah query konstan untuk banyak pekerja (mis. `assertNumQueries`/hitung query ≤ beberapa), create koreksi owner langsung approved, manager pending, pending ganda ditolak, tanggal locked ditolak dengan pesan verbatim, validasi jam (`check_out < check_in`, `is_present=False` dengan jam), approve/reject mengubah status dan rejection_reason wajib.
- Step 2: Jalankan tes → gagal. Implementasi bagian rekap/koreksi + `hr/errors.py`.
- Step 3: Tes lulus; commit `git add hr/errors.py hr/attendance.py hr/tests/test_recap.py && git commit -m "feat(hr): add attendance recap and corrections"`.

**Consumes:** Task 1, 2, 5.
**Produces:** rekap untuk dashboard/payroll/ekspor, koreksi untuk view.

---

### Task 7: Borongan, komponen gaji, penyesuaian, dan ubah jadwal pekerja (`hr/records.py`)

**Files:**
- Create: `hr/records.py`, `hr/tests/test_records.py`

**Interfaces:**
- `quantize_money`/`quantize_quantity` diimpor dari models.
- `create_piecework_record(tenant, *, worker, work_date, description, quantity, unit_label, unit_rate, user) -> PieceWorkRecord` — worker harus tenant sama dan `pay_type=piece_rate` (pesan Indonesia); tolak bila `work_date` di periode terkunci jadwal worker dengan pesan verbatim periode dikunci; `quantity > 0`, `unit_rate > 0`, `unit_label` & `description` wajib; `amount = quantize_money(quantity * unit_rate)`; `created_by=user`.
- `update_piecework_record(record, *, work_date, description, quantity, unit_label, unit_rate, user) -> PieceWorkRecord` — tolak bila tanggal lama ATAU tanggal baru berada pada periode terkunci; hitung ulang `amount`; validasi sama.
- `delete_piecework_record(record, *, user)` — tolak bila tanggalnya di periode terkunci.
- `piecework_queryset(tenant, schedule=None, start_date=None, end_date=None)` — filter `tenant`, worker jadwal, `work_date` rentang; select_related worker.
- `create_component_entry(tenant, *, worker, period, component, entry_date=None, quantity=Decimal("1"), rate, description="", user) -> PayrollComponentEntry` — `period.tenant_id == tenant.id`, `worker.tenant_id == tenant.id`, `worker.pay_schedule_id == period.schedule_id`; komponen salah ditolak; `entry_date` wajib untuk `overtime` dan bila diisi harus dalam `[period.start_date, period.end_date]`; `quantity > 0`, `rate > 0`; `amount = quantize_money(quantity * rate)`; tolak bila `period.status=locked` dengan pesan periode dikunci; `created_by=user`; validasi flag komponen aktif? Form menyaring komponen nonaktif; service **tidak** menghapus data lama dan tetap mengizinkan entri baru hanya jika flag aktif untuk komponen terkait (tolak dengan pesan `"Komponen gaji ini belum diaktifkan untuk tenant."` bila nonaktif) agar konsisten dengan UI.
- `update_component_entry(entry, *, worker=None, entry_date=None, quantity=None, rate=None, description=None, user) -> PayrollComponentEntry` — tolak bila `entry.period.status=locked` atau flag komponen nonaktif; validasi worker satu jadwal/tenant; hitung ulang `entry_date`, `quantity`, `rate`, `amount`, `description`; tidak mengubah `period`/`component`.
- `component_entries_queryset(tenant, schedule=None, period=None)` — filter tenant/schedule/period, select_related worker, period, schedule.
- `create_adjustment(tenant, *, worker, period, amount, description, user) -> PayrollAdjustment` — validasi tenant, worker & period satu jadwal; `amount != 0`; `description` wajib; tolak bila `PayrollRun` untuk period itu berstatus `final` dengan pesan verbatim `"Payroll periode ini sudah dikunci. Buat penyesuaian di periode berikutnya."`; draft boleh (recalc berikutnya memakai); `created_by=user`.
- `adjustments_queryset(tenant, period)`.
- `validate_worker_schedule_change(worker, new_schedule) -> None` — tolak dengan `HRActionError("Jadwal gaji pekerja tidak dapat diubah selama ada payroll draft yang memuat pekerja ini.")` bila worker punya `PayrollItem` dengan `payroll_run.status=draft` (untuk jadwal lama).
- `save_worker(worker, *, data, user=None) -> Worker` — helper opsional yang memanggil `validate_worker_schedule_change` lalu `full_clean()` dan `save()`; form juga memanggil validasi ini.

- Step 1: Tulis tes gagal: borongan hanya piece_rate, amount dibulatkan `ROUND_HALF_UP` (mis. 3 × 1.335 → 4,01), tolak periode locked pada create/update/delete termasuk memindahkan tanggal dari locked ke terbuka, validasi qty/rate/label; komponen period/worker jadwal beda ditolak, overtime tanpa entry_date ditolak, entry_date di luar rentang ditolak, locked ditolak, flag mati creation ditolak, multiple entries diperbolehkan, amount dibulatkan; adjustment beda jadwal ditolak, amount 0 ditolak, final ditolak dengan pesan verbatim, draft diizinkan, update penyesuaian? (tidak wajib route ubah; cukup create). Perubahan `pay_schedule` worker ditolak bila ada item draft, diizinkan bila hanya final, diizinkan bila tidak ada item.
- Step 2: Jalankan tes → gagal. Implementasi `hr/records.py`.
- Step 3: Tes lulus; commit `git add hr/records.py hr/tests/test_records.py && git commit -m "feat(hr): add piecework, payroll components, and adjustments"`.

**Consumes:** Task 1, 2, 3, 6 (`is_date_in_locked_period`, `get_hr_setting`).
**Produces:** service entri data payroll & validasi jadwal pekerja.

---

### Task 8: Kasbon (`hr/advances.py`)

**Files:**
- Create: `hr/advances.py`, `hr/tests/test_advances.py`

**Interfaces:**
- `submit_advance_request(tenant, *, worker, principal_amount, installment_amount, start_date, reason, user) -> EmployeeAdvance` — untuk manager (dan bisa dipakai owner/admin sebagai pengajuan): status `pending`, `requested_by=user`, `requested_at=now`, `remaining_balance=principal_amount`; validasi worker tenant, `principal_amount > 0`, `0 < installment_amount <= principal_amount`, `reason` wajib, `start_date` wajib.
- `create_advance(tenant, *, worker, principal_amount, installment_amount, start_date, reason, user) -> EmployeeAdvance` — owner/admin: status `active`, `approved_by=user`, `approved_at=now`, `requested_by=user`, `requested_at=now`; validasi sama.
- `approve_advance(advance, *, user)` — hanya `pending`; set `active`, `approved_by=user`, `approved_at=now`; atomic + lock baris advance.
- `reject_advance(advance, *, user, rejection_reason)` — hanya `pending`; `rejection_reason` wajib; set `rejected`, `approved_by=user`, `approved_at=now`; atomic.
- `advance_queryset(tenant)` — select_related worker, urut terbaru; `advance_balance_rows` bila perlu untuk list.
- `deductible_advances(worker, period_start: date)` — advance `tenant=worker.tenant, worker=worker, status=active, remaining_balance > 0, start_date <= period_start`, urut `(approved_at, id)`; select_for_update bila dipanggil dalam transaksi finalisasi (opsi parameter `for_update=False`).
- `allocate_advance_deductions(advances, available: Decimal) -> list[tuple[EmployeeAdvance, Decimal]]` — alokasikan berurutan `min(installment_amount, remaining_balance, sisa_available)` selama sisa > 0; hasil hanya amount > 0; pure function agar mudah diuji.
- `apply_advance_repayments(run, deductions, *, user=None) -> list[AdvanceRepayment]` — dipanggil finalisasi dalam transaksi; untuk tiap `(advance, amount)` kunci baris advance (`select_for_update`), pastikan saldo masih cukup (ambil `min(amount, remaining_balance)` jika berubah? Finalisasi menghitung ulang di transaksi sehingga pakai saldo terkini; rencanakan: panggil `deductible_advances(..., for_update=True)` di payroll finalization lalu hitung ulang), buat `AdvanceRepayment(tenant, advance, payroll_run=run, amount)`, kurangi `remaining_balance`, set status `paid` bila 0; panggil `full_clean`/validasi agar tidak negatif.
- `advance_deductions_for_run(run)` — untuk ekspor/detail: final pakai `AdvanceRepayment`, draft pakai snapshot `PayrollItem.advance_deduction`/data adv.

- Step 1: Tulis tes gagal: submit → pending dan belum memotong, create owner → active, approve/reject (reject butuh alasan), validasi nominal (`installment > principal`, nol/negatif, reason kosong), isolasi tenant, `deductible_advances` hanya active + saldo > 0 + start_date <= period.start_date + urut approved_at,id, alokasi tidak melebihi available dan memilih installment lebih kecil dari saldo, `apply_advance_repayments` membuat repayment unik, mengurangi saldo, status paid saat 0, saldo tidak negatif, gagal bila unique repayment sudah ada (tidak menggandakan).
- Step 2: Jalankan tes → gagal. Implementasi `hr/advances.py`.
- Step 3: Tes lulus; commit `git add hr/advances.py hr/tests/test_advances.py && git commit -m "feat(hr): add employee advances and repayment allocation"`.

**Consumes:** Task 1, 6 (`HRActionError`).
**Produces:** service kasbon untuk view & payroll.

---

### Task 9: Kunci periode, perhitungan payroll, dan finalisasi (`hr/payroll.py`)

**Files:**
- Create: `hr/payroll.py`, `hr/tests/test_payroll.py`

**Interfaces:**
- `lock_period(tenant, schedule, target_date, *, user) -> PayPeriod` — `ensure_period`, tolak tenant mismatch; bila sudah locked return idempotent; bila ada `AttendanceCorrection` `pending` untuk pekerja jadwal tsb dengan `date` dalam rentang periode → `HRActionError` pesan Indonesia menyebut koreksi pending; set `locked`, `locked_at=now`, `locked_by=user`; atomic + lock baris period (cegah race).
- `unlock_period(period, *, user) -> PayPeriod` — tolak bila ada `PayrollRun` (draft/final) untuk period (`"Hapus draf payroll terlebih dahulu sebelum membuka kunci periode."`); set `open`, `locked_at=None`, `locked_by=None`; reset `AttendanceEvent.is_late=False` untuk tenant, `worker__pay_schedule=period.schedule`, tanggal lokal `occurred_at` dalam `[period.start_date, period.end_date]`, `is_late=True`; jangan menyentuh event worker jadwal lain; atomic + lock period.
- `payroll_included_workers(tenant, period, attendance_rows) -> list[Worker]` — worker `tenant, pay_schedule=period.schedule`; jendela kerja beririsan: `start_date <= period.end_date and (end_date is null or end_date >= period.start_date)`; include bila `is_active=True` atau punya kehadiran hadir atau `PieceWorkRecord` pada rentang. Evaluasi dari data in-memory (attendance rows + set worker id dari piecework) tanpa N+1.
- `calculate_payroll_items(period, *, setting=None, lock_advances=False) -> list[PayrollItem]` (belum disimpan, instance PayrollItem terisi snapshot, `payroll_run` diisi pemanggil; `lock_advances=True` memanggil `deductible_advances(..., for_update=True)` sehingga dipakai di transaksi finalisasi) — langkah:
  - Ambil rekap harian `daily_recap(tenant, period.schedule, period.start_date, period.end_date)`.
  - Ambil agregat `PieceWorkRecord` per worker dalam rentang, `PayrollComponentEntry` per worker+period per komponen, `PayrollAdjustment` per worker+period.
  - Ambil `get_hr_setting(tenant)`. Untuk tiap worker masuk daftar:
    - `days_present` = jumlah hari `is_present`; daily: `base_wage = days_present * daily_rate`; piece_rate: `piece_amount = sum(piece amount)`, `base_wage = piece_amount`.
    - Komponen penerimaan hanya bila flag aktif; `overtime_amount`/`bonus_amount` = sum entry; `meal_allowance_amount` = basis per_present_day × days_present atau per_period nominal penuh; `position_allowance_amount` = nominal penuh; `attendance_allowance_amount` = basis × days_present / nominal penuh.
    - `adjustment_amount` = sum adjustment.
    - `gross_wage = base + overtime + bonus + meal + position + attendance + adjustment`; jika `< 0` → `HRActionError(f"Upah bruto {worker.full_name} tidak boleh negatif.")` (sebut nama pekerja).
    - `pph21_deduction`/`bpjs_deduction` hanya bila flag aktif; jumlah entry; jika `gross_wage - pph21 - bpjs < 0` → `HRActionError(f"Potongan PPh 21/BPJS {worker.full_name} melebihi upah bruto.")`.
    - `fixed = pph21 + bpjs`; `available = gross_wage - fixed`; `deductions = allocate_advance_deductions(deductible_advances(worker, period.start_date, for_update=lock_advances), available)`; `advance_deduction = sum(amount)`; `total_deductions = fixed + advance_deduction`; `net_wage = gross_wage - total_deductions`.
    - Snapshot field worker: `worker_name=worker.full_name`, `employee_code=worker.employee_code`, `pay_type=worker.pay_type`, `daily_rate=worker.daily_rate`; semua field uang dikuantisasi 2 desimal.
  - Urut item berdasarkan `(worker_name.lower(), worker_id)` atau `(worker_id)` deterministik; gunakan `(worker.full_name, worker.id)`.
- `create_payroll_run(tenant, period, *, user) -> PayrollRun` — periode harus `status=locked`; bila belum → `HRActionError("Kunci rekap periode terlebih dahulu sebelum menjalankan payroll.")`; tenant cocok; tolak bila period sudah punya run; atomic: buat run draft + hitung & simpan item (`bulk_create` setelah validasi). Bila perhitungan gagal, transaksi rollback (tidak ada run tersimpan).
- `recalculate_payroll_run(run, *, user=None) -> PayrollRun` — tolak final; period harus locked; atomic + lock run; hitung ulang item lalu ganti item draft (`delete`+`bulk_create`); **tidak** membuat `AdvanceRepayment`/tidak mengubah saldo kasbon.
- `delete_payroll_run(run, *, user)` — tolak final (`"Payroll final tidak dapat dihapus."`); hapus draft (item cascade); ter-audit otomatis; tidak mengubah saldo kasbon.
- `finalize_payroll_run(run, *, user) -> PayrollRun` — dalam `transaction.atomic()`:
  1. `select_for_update` run; tolak bila sudah final.
  2. Pastikan `period.status == locked`; tolak dengan pesan kunci periode.
  3. Urutan kronologis per jadwal: bila ada `PayPeriod` lain tenant & schedule sama dengan `start_date < period.start_date`, `status=locked`, dan tidak punya `PayrollRun` berstatus final → `HRActionError("Finalisasi payroll harus berurutan. Selesaikan payroll periode sebelumnya terlebih dahulu.")` (periode lebih awal masih draft ikut memblokir; jadwal lain tidak memblokir).
  4. Hitung ulang item dari data terkunci dengan `calculate_payroll_items(period, lock_advances=True)` (validasi negatif + alokasi kasbon atas baris advance yang sudah dikunci); ganti item draft dengan snapshot baru; jika validasi gagal transaksi rollback.
  5. Buat `AdvanceRepayment` untuk setiap item dengan `advance_deduction > 0` memakai snapshot alokasi tadi (`apply_advance_repayments` dengan advance yang sudah terkunci), kurangi `remaining_balance`, dan ubah status `paid` bila 0; jangan mengubah saldo sebelum semua validasi langkah 3–4 lulus.
  6. Set `status=final`, `finalized_by=user`, `finalized_at=now`; simpan.
- `payroll_items_queryset(run)` — select_related worker; `payroll_run_for_period(tenant, period)` helper.
- `payroll_summary(run)` — total gross/deductions/net/advance untuk tampilan.

- Step 1: Tulis tes gagal yang mencakup contoh 3 pekerja (A harian mingguan, B borongan dua mingguan, C harian bulanan):
  - lock periode per jadwal tidak saling mengunci; lock ditolak bila ada koreksi pending; lock idempotent; unlock ditolak bila ada run draft/final; unlock mereset `is_late` hanya event pekerja jadwal itu & rentang itu; lock lagi menghitung event tersebut.
  - draft ditolak bila period belum locked dengan pesan verbatim; create draft sukses setelah locked; recalc memperbarui item; delete draft sukses & periode bisa unlock; final tidak bisa recalc/delete.
  - perhitungan harian `days_present * daily_rate`, borongan sum `amount`, `days_present` tetap tercatat, pemisahan run per jadwal, worker active tanpa kehadiran tetap masuk dengan komponen `per_period` penuh, worker nonaktif tanpa kehadiran/piecework tidak masuk, worker nonaktif dengan piecework/kehadiran masuk, jendela kerja `start_date`/`end_date` beririsan, `per_present_day` vs `per_period` uang makan & tunjangan hadir, tunjangan jabatan penuh, flag komponen mati → 0 walau data lama ada, flag aktif + entri → nominal benar, PPh21/BPJS manual nominal (tidak ada tarif otomatis), penyesuaian positif/negatif, tolak gross negatif (pesan menyebut nama), tolak `gross - pph21 - bpjs < 0` (pesan menyebut nama), kasbon dipotong sesuai urutan & instalasi, potongan kasbon dibatasi agar `net_wage >= 0`, saldo kasbon tidak berubah saat draft/recalc, finalisasi membuat repayment, mengurangi saldo, status paid saat 0, finalisasi kedua kali ditolak, urutan kronologis per jadwal (periode lebih awal locked tanpa final/draft menghalangi; jadwal berbeda tidak menghalangi), kegagalan validasi pada finalisasi tidak mengubah saldo/status/repayment, snapshot final tidak berubah setelah nama/tarif/jadwal worker diubah.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_payroll.py -q` → gagal.
- Step 3: Implementasi `hr/payroll.py`; gunakan agregasi query + grouping di memori, `transaction.atomic`, `select_for_update`; hindari N+1.
- Step 4: Tes lulus; commit `git add hr/payroll.py hr/tests/test_payroll.py && git commit -m "feat(hr): add period locking and payroll engine"`.

**Consumes:** Task 2–8 (`periods`, `preferences`, `attendance`, `records`, `advances`, `HRActionError`).
**Produces:** service lock/calculations/finalization untuk API/views/exports.

---

### Task 10: Slip gaji PDF dan ekspor Excel payroll (`hr/exports.py`)

**Files:**
- Create: `hr/exports.py`, `hr/templates/hr/slip_pdf.html`, `hr/tests/test_exports.py`

**Interfaces:**
- `slip_pdf_response(request, item: PayrollItem) -> HttpResponse` — render `hr/slip_pdf.html` dengan konteks: `tenant`, `item`, `run`, `period`, `schedule`, `generated_at=timezone.localtime()`; WeasyPrint `HTML(string=html, base_url=request.build_absolute_uri("/")).write_pdf()`; `Content-Type: application/pdf`; `Content-Disposition: inline; filename="slip-<period_start>-<period_end>-<item_id>.pdf"` (tanggal ISO `YYYY-MM-DD`); A4 portrait; border default tanpa warna hardcoded; memuat: identitas tenant, nama jadwal, rentang periode terformat, nama/kode pekerja, jenis pekerja (Harian/Borongan), ringkasan kehadiran (`days_present` hari × tarif atau rincian borongan `piece_amount`), komponen penerimaan yang aktif/nonzero (lembur, bonus, uang makan, tunjangan jabatan, tunjangan hadir), penyesuaian lain, upah bruto, potongan PPh 21, BPJS, kasbon, total potongan, upah bersih, waktu dibuat, catatan `"Dokumen ini bukan bukti pembayaran atau perhitungan statutori resmi."`. Render angka dengan helper `number_format`/format ribuan Indonesia, bukan float.
- `build_payroll_export(tenant, run) -> dict` — kumpulkan data untuk 4 lembar:
  - `items`: semua `PayrollItem` run urut nama/kode;
  - `attendance_rows`: rekap harian `daily_recap(tenant, period.schedule, period.start_date, period.end_date)`;
  - `piecework_records`: `PieceWorkRecord` worker jadwal tsb dalam rentang, select_related worker;
  - `advances`: kasbon pekerja jadwal tsb (`EmployeeAdvance` tenant, worker jadwal, select_related) beserta `period_deduction` dari snapshot item (draft) atau `AdvanceRepayment` run (final);
  - `totals`: total kolom uang; `schedule`, `period`.
- `payroll_excel_response(run) -> HttpResponse` — buka workbook `Workbook()`, 4 sheet:
  - `Rekap Payroll`: judul + tenant + jadwal + rentang periode; header kolom: Pekerja, Kode, Jenis, Hari Hadir, Upah Dasar, Lembur, Bonus, Uang Makan, Tunjangan Jabatan, Tunjangan Hadir, Penyesuaian Lain, Upah Bruto, Potongan PPh 21, Potongan BPJS, Potongan Kasbon, Total Potongan, Upah Bersih; baris item + baris Total; format uang `#,##0.00`; freeze pane & autofilter/grid disembunyikan.
  - `Kehadiran`: Pekerja, Kode, Tanggal (`DD-MM-YYYY`), Hadir (Ya/Tidak), Jam Masuk, Jam Keluar, Sumber; data rekap harian.
  - `Borongan`: Tanggal, Pekerja, Kode, Deskripsi, Kuantitas (`#,##0.0000`), Satuan, Tarif (`#,##0.00`), Jumlah (`#,##0.00`).
  - `Kasbon`: Pekerja, Kode, Tanggal Mulai (`DD-MM-YYYY`), Alasan, Pokok, Sisa Saldo, Cicilan, Potongan Periode Ini, Status (label Indonesia).
  - Semua teks pengguna (nama, kode, alasan, deskripsi, unit_label) lewat `sanitize_excel_text()`; header memakai `append_styled_header`/`HEADER_FILL`/`HEADER_FONT` dari `core.excel`; lebar kolom `set_column_widths`; tanggal `DD-MM-YYYY`, datetime `DD-MM-YYYY HH:MM`; `sheet.sheet_view.showGridLines = False`.
  - `Content-Type` XLSX; `Content-Disposition: attachment; filename="payroll-<schedule_id>-<period_start>-<period_end>.xlsx"`.
- `slip_context(item, tenant, generated_at)` helper opsional agar template mudah dites tanpa PDF.

- Step 1: Tulis tes gagal: PDF response header/Content-Type/`%PDF`, filename sesuai, isi teks penting muncul di HTML yang dirender (tenant, jadwal, rentang, nama pekerja, komponen nonzero, catatan bukan bukti); Excel 4 sheet ada, header & baris benar, total benar, nama file benar, teks berbahaya `=SUM(1,1)`/`+cmd`/`-1` disanitasi di semua sel teks pengguna (nama pekerja, deskripsi borongan, alasan kasbon, unit_label), format sel uang/qty/tanggal, grid disembunyikan, kuantitas borongan 4 desimal, kasbon saldo/potongan periode benar (draft vs final repayment), PDF/Excel tidak error saat komponen mati/0.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_exports.py -q` → gagal.
- Step 3: Implementasi `hr/exports.py` + `slip_pdf.html` mengikuti struktur dokumen `reporting/templates/reporting/hpp_pdf.html`, tetapi tanpa warna hardcoded: gunakan `@page { size: A4 portrait; }`, border shorthand tanpa literal warna (`border: 0.5pt solid;`), tanpa `background-color`/hex color, dan teks default hitam; cetak angka dengan filter `number_format`/format ribuan Indonesia.
- Step 4: Tes lulus; commit `git add hr/exports.py hr/templates/hr/slip_pdf.html hr/tests/test_exports.py && git commit -m "feat(hr): add payroll slip PDF and Excel export"`.

**Consumes:** Task 6 (`daily_recap`), Task 8, Task 9 (`payroll_summary`, `payroll_items_queryset`), `core.excel`, `core.periods`/`periods.format_period_range`.
**Produces:** file ekspor untuk view payroll.

---

### Task 11: API ingest absensi (`hr/api_views.py`, `hr/api_urls.py`, wiring URL)

**Files:**
- Create: `hr/api_views.py`, `hr/api_urls.py`, `hr/tests/test_api.py`
- Modify: `api/urls.py` (tambah `path("hr/", include("hr.api_urls"))`; route HR HTML ditambahkan di Task 13)

**Interfaces:**
- `AttendanceEventIngestView(APIView)` — `authentication_classes = []`, `permission_classes = [AllowAny]`; `post(request)`:
  - Ambil header `X-Device-Code` & `X-Device-Token` (`request.headers.get`).
  - Panggil `authenticate_and_ingest(code, token, request.data)` (Task 5); sukses → `Response({"accepted": n, "duplicates": n, "late": n}, status=200)`.
  - `DeviceAuthError` → `Response({"detail": message}, status=e.status_code)`; `AttendancePayloadError` → `Response({"detail": message}, status=400)`.
  - Jangan log token; jangan bocorkan detail internal.
- `hr/api_urls.py`: `path("attendance-events/", AttendanceEventIngestView.as_view(), name="api-hr-attendance-events")`.
- `api/urls.py`: `path("hr/", include("hr.api_urls"))` setelah route auth.
- CSRF aman karena APIView DRF dengan session auth dimatikan; hanya header device.

- Step 1: Tulis tes gagal: endpoint `reverse("api-hr-attendance-events")` = `/api/v1/hr/attendance-events/`; sukses 200 bentuk respons; duplikat retry batch → duplicates; tanpa header 401; token salah/kode tidak ada 401 tanpa bocor hash; perangkat nonaktif 403; fitur `hr` nonaktif 403; batch >500/naive/field kurang 400 dan tidak menyimpan event; tenant isolasi (device tenant lain tidak bisa menulis tenant lain); `last_seen_at` terupdate; late event 200 dengan late count.
- Step 2: Jalankan tes → gagal. Implementasi API view & wiring.
- Step 3: Tes lulus; commit `git add hr/api_views.py hr/api_urls.py hr/tests/test_api.py api/urls.py && git commit -m "feat(hr): expose attendance event ingest API"`.

**Consumes:** Task 5 (`authenticate_and_ingest`, exceptions).
**Produces:** endpoint ingest untuk agen lokal.

---

### Task 12: Form HR (`hr/forms.py`)

**Files:**
- Create: `hr/forms.py`, `hr/tests/test_forms.py`

**Interfaces (semua queryset terfilter `tenant=tenant`, pesan validasi Indonesia; `field_spans`/`AngkaDecimalField`/`AngkaInput` mengikuti pola `sales/forms.py`/`production/forms.py` bila cocok):**
- `PayScheduleForm(tenant, *args, **kwargs)` — field `name`, `frequency`, `anchor_date`, `is_active`; validasi nama unik case-insensitive per tenant (kecuali instance sendiri), field labels Indonesia; `save()`.
- `WorkerForm(tenant, *args, **kwargs)` — field `full_name`, `employee_code`, `phone`, `notes`, `pay_type`, `daily_rate`, `pay_schedule` (queryset jadwal tenant; form baru menampilkan/mengizinkan jadwal aktif, form ubah menyertakan jadwal yang sedang dipakai agar tidak gagal validasi), `overtime_rate`, `meal_allowance_amount`, `meal_allowance_basis`, `position_allowance_amount`, `attendance_allowance_amount`, `attendance_allowance_basis`, `start_date`, `end_date`, `is_active`. Validasi: `pay_type=daily` → `daily_rate > 0`; `piece_rate` → `daily_rate = 0` (form memaksa/validasi); `end_date >= start_date` bila diisi; `employee_code` unik per tenant bila diisi; `pay_schedule` satu tenant; saat ubah, panggil `validate_worker_schedule_change`; komponen nonaktif di `HrSetting`: di `__init__`, hapus field komponen terkait dari `self.fields` (`overtime_rate` bila `enable_overtime` mati; `meal_allowance_amount` + `meal_allowance_basis` bila `enable_meal_allowance` mati; `position_allowance_amount` bila `enable_position_allowance` mati; `attendance_allowance_amount` + `attendance_allowance_basis` bila `enable_attendance_allowance` mati). Karena ModelForm hanya mengonstruksi field yang ada di `self.fields`, nilai lama pada instance tetap tersimpan saat ubah dan nilai default model (0/`per_present_day`) dipakai saat buat baru. Tes memastikan field nonaktif tidak ada di `form.fields` dan komponen aktif tampil. PPh21/BPJS bukan field Worker.
- `DeviceForm(tenant, *args, **kwargs)` — `name`, `notes`; validasi nama unik case-insensitive per tenant; `save()` memanggil `create_device`/update (tanpa token di form).
- `WorkerDeviceIdentityForm(tenant, device, *args, **kwargs)` — `worker` queryset worker tenant (bisa semua aktif/tidak), `device_user_id`; validasi worker tenant, device milik tenant, keunikan; `save()` memanggil `create_worker_identity`.
- `AttendanceCorrectionForm(tenant, *args, **kwargs)` — `worker` queryset worker tenant, `date`, `is_present`, `check_in`, `check_out` (widget time), `reason`; `__init__` saring jadwal/range? Validasi field sesuai service; `save(user)` memanggil `create_correction`; `clean` memastikan `is_present=False` → check_in/out kosong dan `check_out >= check_in`.
- `CorrectionRejectForm` — `rejection_reason` wajib.
- `PieceWorkRecordForm(tenant, *args, **kwargs)` — `worker` queryset `pay_type=piece_rate` tenant, `work_date`, `description`, `quantity`, `unit_label`, `unit_rate`; validasi tenant & >0; `save(user)` memanggil create/update service (memetakan `HRActionError` ke `non_field_errors`/field).
- `HrSettingForm(tenant, *args, **kwargs)` — 7 checkbox boolean sesuai `HrSetting`; simpan via `save_hr_setting`.
- `PayrollComponentEntryForm(tenant, *args, **kwargs)` — field `worker` (queryset worker tenant), `component` (choices komponen yang flag-nya aktif di `HrSetting`), `entry_date`, `quantity`, `rate`, `description`; `__init__` menerima `period`/`form` dan membatasi worker ke `pay_schedule=period.schedule`; validasi period tenant, jadwal worker sama, entry_date wajib untuk overtime & dalam rentang, flag aktif, locked ditolak service; `save(user)` memanggil create/update.
- `PayrollAdjustmentForm(tenant, period?, *args, **kwargs)` — `worker` queryset worker jadwal period (diberikan saat form dipakai di detail run), `amount` (boleh negatif, tidak 0), `description`; `save(user, period)` panggil `create_adjustment`.
- `EmployeeAdvanceForm(tenant, *args, **kwargs)` — owner/admin fields `worker`, `principal_amount`, `installment_amount`, `start_date`, `reason`; `save(user)` create active.
- `AdvanceRequestForm(tenant, *args, **kwargs)` — manager form terbatas fields yang sama (tanpa info saldo/daftar), `save(user)` submit pending; validasi nominal.
- Semua form `clean_*` memunculkan pesan Indonesia; jangan ada field token di form.

- Step 1: Tulis tes gagal untuk tiap form: queryset tenant isolation, validasi wajib & nominal, daily/piece_rate rules, employee_code unik, pay_schedule lintas tenant ditolak, ubah jadwal saat draft ditolak, field komponen nonaktif absen dari form & aktif muncul, correction validation (jam & is_present), piecework worker hanya piece_rate, setting 7 flag, component form filter worker jadwal & component aktif, adjustment amount 0 ditolak, advance installment > principal ditolak, manager request form menyimpan pending.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_forms.py -q` → gagal.
- Step 3: Implementasi `hr/forms.py` mengikuti pola form aplikasi lain (`sales/forms.py`, `production/forms.py`, `tenancy/form_grid.py` form styling).
- Step 4: Tes lulus; commit `git add hr/forms.py hr/tests/test_forms.py && git commit -m "feat(hr): add HR forms and validation"`.

**Consumes:** Task 1–9.
**Produces:** form untuk seluruh halaman HR.

---

### Task 13: View inti HR, perangkat, pengaturan komponen, dan routing (`hr/views.py`, `hr/urls.py`, `config/urls.py`)

**Files:**
- Create: `hr/views.py`, `hr/urls.py`
- Create templates: `hr/templates/hr/dashboard.html`, `hr/templates/hr/schedule_list.html`, `hr/templates/hr/schedule_form.html`, `hr/templates/hr/worker_list.html`, `hr/templates/hr/worker_form.html`, `hr/templates/hr/device_list.html`, `hr/templates/hr/device_form.html`, `hr/templates/hr/device_detail.html`, `hr/templates/hr/component_settings.html`
- Modify: `config/urls.py` (`path("hr/", include("hr.urls"))` sebelum include tenancy catch-all)
- Create: `hr/tests/test_views.py`

**Interfaces:**
- `hr/urls.py` route HTML (nama sesuai daftar berikut; route API tetap di `api/urls.py` Task 11):
  - `hr-dashboard` `/` (GET, owner/admin/manager)
  - `hr-schedule-list` `/jadwal-gaji/`, `hr-schedule-create` `/jadwal-gaji/baru/`, `hr-schedule-update` `/jadwal-gaji/<int:pk>/ubah/` (owner/admin)
  - `hr-worker-list` `/pekerja/`, `hr-worker-create` `/pekerja/baru/`, `hr-worker-update` `/pekerja/<int:pk>/ubah/` (owner/admin)
  - `hr-device-list` `/perangkat/`, `hr-device-create` `/perangkat/baru/`, `hr-device-detail` `/perangkat/<int:pk>/`, `hr-device-rotate-token` `/perangkat/<int:pk>/rotasi-token/` (POST), `hr-device-toggle` `/perangkat/<int:pk>/toggle/` (POST), `hr-device-identity-create` `/perangkat/<int:pk>/identitas/baru/` (POST), `hr-device-identity-toggle` `/perangkat/identitas/<int:pk>/toggle/` (POST) (owner/admin)
  - `hr-component-settings` `/komponen-gaji/` (GET/POST, owner/admin)
- `hr/views.py`:
  - `hr_dashboard(request)`: `@hr_roles_required(*HR_MANAGER_ROLES)` + `@require_GET`; konteks jumlah pekerja aktif, kehadiran hari ini per jadwal masing-masing (pakai `daily_recap` untuk tiap jadwal aktif atau rekap per jadwal hari ini; hindari N+1), jumlah koreksi pending (tenant), ringkasan jadwal/periode berjalan (jadwal aktif + `period_bounds_for` hari ini), tautan cepat; metrik kasbon (total sisa saldo aktif) & payroll (jumlah draft/final) hanya dihitung/dikirim untuk owner/admin (`is_wage_manager` context). Template menampilkan tanpa metrik upah untuk manager.
  - `hr_schedule_list/create/update`: owner/admin; list select_related; form memakai `PayScheduleForm(tenant=..., instance=...)`; POST sukses `messages.success` Indonesia dan redirect list; GET form template.
  - `hr_worker_list/create/update`: owner/admin; list filter pencarian `q` (nama/kode) & status & jadwal bila diinginkan; setiap GET list/create/update memanggil `record_hr_read(tenant, user, object_type="hr.worker", object_id=..., object_label=..., request=request)`; form memakai `WorkerForm(tenant=..., instance=...)`; POST simpan via form (validasi ubah jadwal).
  - `hr_device_list/create/detail`: owner/admin; create memakai `DeviceForm`, setelah sukses tampilkan token mentah sekali di halaman detail/list via `messages`? Spec token mentah hanya ditampilkan sekali saat dibuat/dirotasi — jangan taruh di pesan flash yang bertahan? Simpan token di session sekali atau render halaman langsung dengan konteks `new_token` (POST response render detail/list dengan token; reload tidak menampilkannya). Rotasi token: POST → render halaman `device_detail.html` dengan `new_token` (bukan redirect yang menyimpan token di session). Toggle: aktif/nonaktif + redirect detail. Identity create: POST form identity (bisa memakai modal form atau POST dari halaman detail) → backfill via service; identity toggle POST.
  - `hr_device_detail` juga menampilkan daftar `WorkerDeviceIdentity` perangkat, daftar event belum terpetakan (`worker__isnull=True`, prefetch/limit/paginate), status token (`token_last4`, `last_seen_at`), dan form pemetaan.
  - `hr_component_settings`: GET menampilkan `HrSettingForm` + penjelasan PPh 21/BPJS nominal manual & belum dihitung otomatis; POST simpan via `save_hr_setting`, `messages.success`.
  - Semua GET objek detail/form memakai `get_object_or_404(Model, pk=pk, tenant=request.tenant)`; semua route memakai `@hr_roles_required` (yang punya `@require_http_methods`/`@require_POST` sesuai aksi; default GET dan POST pada form create/update/settings).
  - Template memakai `{% include 'tenancy/partials/module_tabs.html' with module='hr' is_wage_manager=... %}` dan partial existing (`page_header`, `ledger-panel`, `data-table`, `empty_state`, `status_badge`, `metric`, `pagination`, `icon`, `form_field.html` dengan loop `form` seperti `sales/templates/sales/customer_form.html`), tanpa kelas/warna baru; `module='hr'` context di setiap halaman.

- Step 1: Tulis tes gagal: feature nonaktif 403 pesan verbatim di tiap route; operator/viewer 403; manager hanya boleh dashboard (200, tanpa metrik upah) dan ditolak 403 di route owner/admin (jadwal/pekerja/perangkat/komponen); owner/admin akses semua; isolasi tenant (objek tenant lain 404 untuk update/detail/rotate/toggle/identity); CRUD jadwal nama unik case-insensitive; CRUD pekerja memuat pilihan jadwal & tarif, ubah jadwal draft ditolak, manager tidak bisa akses form pekerja; buat perangkat menampilkan token mentah sekali dan tidak di GET berikutnya, rotasi menampilkan token baru & token lama gagal, toggle nonaktif, identity create menolak lintas tenant dan mem-backfill event, toggle identity; settings 7 checkbox tersimpan dan penjelasan PPh 21/BPJS muncul; audit READ tercatat di GET list/form pekerja (owner/admin) dan tidak tercatat untuk akses yang ditolak; CSRF/require_POST untuk aksi POST.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_views.py -q` → gagal.
- Step 3: Implementasi view, URL, template; `config/urls.py`.
- Step 4: Tes lulus; commit `git add hr/views.py hr/urls.py hr/templates/hr/dashboard.html hr/templates/hr/schedule_list.html hr/templates/hr/schedule_form.html hr/templates/hr/worker_list.html hr/templates/hr/worker_form.html hr/templates/hr/device_list.html hr/templates/hr/device_form.html hr/templates/hr/device_detail.html hr/templates/hr/component_settings.html hr/tests/test_views.py config/urls.py && git commit -m "feat(hr): add HR dashboard, master data, and device views"`.

**Consumes:** Task 3, 4, 5, 6, 12; `tenancy` partials.
**Produces:** route inti + pola template HR.

---

### Task 14: View kehadiran, koreksi, borongan, entri komponen, kasbon (`hr/attendance_views.py`)

**Files:**
- Create: `hr/attendance_views.py`
- Create templates: `hr/templates/hr/attendance.html`, `hr/templates/hr/correction_form.html`, `hr/templates/hr/piecework_list.html`, `hr/templates/hr/piecework_form.html`, `hr/templates/hr/component_entry_list.html`, `hr/templates/hr/component_entry_form.html`, `hr/templates/hr/advance_list.html`, `hr/templates/hr/advance_form.html`, `hr/templates/hr/advance_detail.html`, `hr/templates/hr/advance_request.html`
- Modify: `hr/urls.py`
- Create: `hr/tests/test_attendance_views.py`

**Interfaces (route & nama):**
- `hr-attendance` `/kehadiran/` GET, `@hr_roles_required(*HR_MANAGER_ROLES)`: query `schedule` (id, default jadwal aktif pertama tenant) & `date` (YYYY-MM-DD, default hari ini; parse aman, fallback hari ini); hitung bounds `period_bounds_for(schedule, date)`; `format_period_range`; cari `PayPeriod` existing untuk `(tenant, schedule, start_date)`; rekap `daily_recap`; daftar event periode (termasuk late); event belum terpetakan untuk jadwal/tenant; tampilkan status periode dan tombol kunci/buka kunci hanya owner/admin; tombol catat kehadiran/koreksi & pengajuan untuk manager. Selector jadwal menampilkan nama jadwal tenant; jadwal bukan milik tenant diabaikan/404 (pakai get_object_or_404 bila `schedule` diberikan).
- `hr-period-lock` POST `/kehadiran/periode/kunci/` owner/admin: ambil `schedule` + `date` POST (validasi, `get_object_or_404` jadwal tenant), panggil `lock_period`; `HRActionError` → `messages.error`; sukses `messages.success`; redirect kembali ke attendance dengan query schedule & date.
- `hr-period-unlock` POST `/kehadiran/periode/buka-kunci/` owner/admin: `period` id POST (get_object_or_404 tenant), panggil `unlock_period`; pesan error/sukses; redirect.
- `hr-correction-create` `/koreksi/baru/` GET/POST, `@hr_roles_required(*HR_MANAGER_ROLES)`: form `AttendanceCorrectionForm(tenant=...)`, `form.save(user=request.user)`, sukses pesan sesuai status (owner/admin `"Kehadiran langsung dicatat."` / manager `"Pengajuan koreksi dikirim untuk persetujuan."`), redirect attendance (preserve schedule/date? redirect ke `hr-attendance` + query worker.pay_schedule & date). GET boleh prefill dari query `worker` & `date` (validasi tenant).
- `hr-correction-approve` POST `/koreksi/<int:pk>/setujui/` owner/admin: get objek tenant, `approve_correction`, pesan sukses/error, redirect attendance.
- `hr-correction-reject` POST `/koreksi/<int:pk>/tolak/` owner/admin: `CorrectionRejectForm` POST; sukses `reject_correction`, error validasi flash, redirect attendance. Daftar koreksi (pending/riwayat) ditampilkan di halaman kehadiran (manager & owner/admin).
- `hr-piecework-list` `/borongan/` GET owner/admin: query `schedule` + `date` filter periode via `period_bounds_for`; list `piecework_queryset` + selector; tombol tambah/ubah.
- `hr-piecework-create` `/borongan/baru/` GET/POST owner/admin; `hr-piecework-update` `/borongan/<int:pk>/ubah/` GET/POST owner/admin; `PieceWorkRecordForm(tenant=...)`; error `HRActionError` → `form.add_error(None, ...)`; sukses redirect list dengan messages.
- `hr-component-entry-list` `/payroll/komponen/` GET owner/admin: query `schedule` + `date`, bounds, cari period existing; list `component_entries_queryset`; tombol tambah hanya bila period ada (locked requirement untuk entri? entri hanya bisa dibuat untuk period; jika period belum ada, tampilkan info pilih kunci periode dulu / atau ensure period on create). Form create memerlukan period id (`period` POST/GET) dan jadwal; lebih sederhana: route create menerima query/POST `period` (id) atau `schedule`+`date` lalu `ensure_period`? Karena entri tidak wajib locked, period harus ada? PayPeriod dibuat lazy; untuk entri komponen periode perlu PayPeriod → create view jika period belum ada panggil `ensure_period`? Spec PayPeriod dibuat lazy lewat service saat periode dipilih butuh penguncian, tetapi payroll component entry FK period; jadi buat period via `ensure_period` saat create (bukan saat view). Plan: create view menerima `schedule`+`date` atau `period` id; jika belum ada period, saat simpan panggil `ensure_period`; tampilkan rentang. Update hanya owner/admin dan period locked ditolak service.
- `hr-component-entry-create` `/payroll/komponen/baru/` GET/POST owner/admin; `hr-component-entry-update` `/payroll/komponen/<int:pk>/ubah/` GET/POST owner/admin; form dengan `period` (get/create via `ensure_period`), save/update service, error service ditampilkan.
- `hr-advance-list` `/kasbon/` GET owner/admin: list kasbon tenant + saldo/cicilan; panggil `record_hr_read`; tombol buat.
- `hr-advance-create` `/kasbon/baru/` GET/POST owner/admin: `EmployeeAdvanceForm(tenant=...)` → create active; `record_hr_read` saat GET (form memuat data worker); redirect detail.
- `hr-advance-detail` `/kasbon/<int:pk>/` GET owner/admin: detail saldo, status, riwayat repayment? (minimal saldo/cicilan/status); `record_hr_read`; tombol approve/reject bila pending.
- `hr-advance-approve` POST `/kasbon/<int:pk>/setujui/`, `hr-advance-reject` POST `/kasbon/<int:pk>/tolak/` owner/admin: reject form alasan (bisa form inline/post `rejection_reason` wajib); `approve_advance`/`reject_advance`; messages; redirect detail.
- `hr-advance-request` GET/POST `/kasbon/ajukan/` `@hr_roles_required(*HR_MANAGER_ROLES)`: manager (dan owner/admin) memakai `AdvanceRequestForm`, `submit_advance_request` → pending; **tidak** memuat daftar/saldo/detail kasbon, tidak memanggil `record_hr_read`; sukses pesan `"Pengajuan kasbon dikirim untuk persetujuan."`, redirect dashboard; GET template form terbatas dengan penjelasan tanpa saldo.
- Semua view memakai `hr_roles_required`, `require_GET`/`require_POST`, objek tenant-fetched 404; template memuat `module='hr'`; owner/admin halaman kasbon mencatat READ.

- Step 1: Tulis tes gagal: attendance page owner vs manager (manager 200 tanpa tombol kunci/upah, owner tombol kunci), selector period bounds & rentang ditampilkan, event/rekap/tombol koreksi, event belum terpetakan; lock/unlock endpoint owner only (manager 403), error pending ditampilkan, redirect & query; correction create owner langsung approved, manager pending, approve/reject owner only, reject butuh alasan, 404 lintas tenant, locked period error message; piecework CRUD + filter + locked error; component entry list/create/update + period bounds + flag; advance list/detail/create/approve/reject owner only, manager hanya `/kasbon/ajukan/` GET/POST 200/302 dan 403 di list/detail/create/approve/reject, tidak ada saldo/daftar pada halaman ajukan; audit READ tercatat untuk owner/admin pada kasbon list/detail/create GET, tidak untuk manager ajukan; fitur mati/operator forbidden.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_attendance_views.py -q` → gagal.
- Step 3: Implementasi view/template/url; gunakan helper parsing query tanggal/schedule konsisten (buat helper internal `_selected_schedule_and_bounds(request, tenant)`).
- Step 4: Tes lulus; commit `git add hr/attendance_views.py hr/urls.py hr/templates/hr/attendance.html hr/templates/hr/correction_form.html hr/templates/hr/piecework_list.html hr/templates/hr/piecework_form.html hr/templates/hr/component_entry_list.html hr/templates/hr/component_entry_form.html hr/templates/hr/advance_list.html hr/templates/hr/advance_form.html hr/templates/hr/advance_detail.html hr/templates/hr/advance_request.html hr/tests/test_attendance_views.py && git commit -m "feat(hr): add attendance, piecework, component entry, and advance views"`.

**Consumes:** Task 4, 6, 7, 8, 12.
**Produces:** halaman operasional absensi & kasbon.

---

### Task 15: View payroll, penyesuaian, slip, ekspor (`hr/payroll_views.py`)

**Files:**
- Create: `hr/payroll_views.py`
- Create templates: `hr/templates/hr/payroll_list.html`, `hr/templates/hr/payroll_detail.html`, `hr/templates/hr/adjustment_form.html`
- Modify: `hr/urls.py`
- Create: `hr/tests/test_payroll_views.py`

**Interfaces (semua owner/admin, `hr_roles_required(HR_WAGE_ROLES)`):**
- `hr-payroll-list` `/payroll/` GET: query `schedule` (default aktif pertama) + `date` (default hari ini); bounds via `period_bounds_for`; tampilkan rentang periode; daftar `PayPeriod` existing untuk jadwal tenant (yang punya run atau semua periode jadwal? tampilkan riwayat `PayPeriod` jadwal urut terbaru + status lock + run status) dan daftar `PayrollRun` tenant (filter jadwal/periode opsional); tombol buat draft hanya bila period locked & belum ada run; `record_hr_read` (object_type `hr.payroll`, label `Daftar payroll`).
- `hr-payroll-create` POST `/payroll/baru/`: parameter `schedule` + `date` → `ensure_period` + `create_payroll_run(tenant, period, user=request.user)`; error `HRActionError` → `messages.error`; sukses redirect detail run; audit auto + `record_hr_read`? detail akan mencatat READ.
- `hr-payroll-detail` `/payroll/<int:pk>/` GET: run tenant; items, summary, period/schedule, status; tombol hitung ulang/hapus/finalisasi (draft), penyesuaian form; `record_hr_read` (object_type `hr.payroll_run`, object_id=pk, label).
- `hr-payroll-recalculate` POST `/payroll/<int:pk>/hitung-ulang/`; `recalculate_payroll_run`; messages; redirect detail.
- `hr-payroll-delete` POST `/payroll/<int:pk>/hapus/`; `delete_payroll_run`; redirect list.
- `hr-payroll-finalize` POST `/payroll/<int:pk>/finalisasi/`; `finalize_payroll_run`; success message; redirect detail.
- `hr-payroll-adjustment-create` POST `/payroll/<int:pk>/penyesuaian/baru/` (bisa GET form? spec route tambah penyesuaian; implement GET/POST dengan template/form modal `component_entry_form`? Buat template `adjustment_form.html` atau tampilkan inline form di detail; rencanakan GET/POST `/payroll/<int:pk>/penyesuaian/baru/` dengan `PayrollAdjustmentForm`, period = run.period; error `HRActionError` → messages/form error; sukses redirect detail dan ingatkan hitung ulang draf). Tambahkan file template `hr/adjustment_form.html` di daftar.
- `hr-payroll-slip-pdf` GET `/payroll/<int:run_pk>/slip/<int:item_pk>/pdf/`: `get_object_or_404(PayrollItem, pk=item_pk, payroll_run_id=run_pk, tenant=request.tenant)` (pastikan run tenant), `record_hr_read(..., object_type="hr.payroll_slip", object_id=item.pk, object_label=...)`, return `slip_pdf_response(request, item)`.
- `hr-payroll-excel` GET `/payroll/<int:pk>/excel/`: run tenant, `record_hr_read(object_type="hr.payroll_export", ...)`, return `payroll_excel_response(run)`.
- `record_hr_read` juga di list/detail (semua GET data upah); jangan tulis token.
- Template detail memuat rincian snapshot semua kolom komponen (tampilkan baris komponen sesuai flag/nonzero; PPh21/BPJS manual), tombol aksi sesuai status, form penyesuaian, tautan slip PDF per item dan ekspor Excel, ringkasan total.

- Step 1: Tulis tes gagal: manager/operator 403 di semua route payroll termasuk slip/excel; owner akses; feature off 403; list menampilkan rentang periode dari `schedule`+`date` & riwayat; create draft sebelum lock error flash + tidak ada run; create setelah lock redirect & run+items ada; detail menampilkan snapshot & total; recalc draft mengubah item; finalize sukses & mengunci (tombol/aksi ditolak setelah final), finalize sebelum lock/urutan error flash; delete draft sukses, delete final error; adjustment create draft sukses, final error pesan verbatim; 404 lintas tenant untuk detail/aksi/slip/excel; slip PDF header/isi & item run lain/tenant lain 404; excel header/filename/4 sheet; audit READ tercatat pada list, detail, slip, excel, tidak tercatat pada POST finalize (yang tercatat hanya perubahan otomatis) — minimal tes READ ada untuk GET.
- Step 2: Jalankan `.venv/bin/pytest hr/tests/test_payroll_views.py -q` → gagal.
- Step 3: Implementasi view/template/url.
- Step 4: Tes lulus; commit `git add hr/payroll_views.py hr/urls.py hr/templates/hr/payroll_list.html hr/templates/hr/payroll_detail.html hr/templates/hr/adjustment_form.html hr/tests/test_payroll_views.py && git commit -m "feat(hr): add payroll views, slip, and export endpoints"`.

**Consumes:** Task 4, 7, 9, 10, 12.
**Produces:** alur payroll end-to-end lewat UI.

---

### Task 16: Navigasi, tab modul, dan konsistensi UI

**Files:**
- Modify: `tenancy/context_processors.py`, `tenancy/templates/tenancy/partials/module_tabs.html`
- Modify/create test: `hr/tests/test_navigation.py` (atau tambah di `hr/tests/test_views.py`; pilih file baru agar tidak bentrok)

**Interfaces:**
- `tenancy/context_processors.py`: `NAV_ROUTE_MAP["hr"] = "hr-dashboard"`; `NAV_ACTIVE_PREFIXES["hr"] = ("hr-", "api-hr-")`; `WORKFLOW_GROUPS` tambahkan `("sdm", "SDM")` (mis. setelah `laporan`/sebelum `pengaturan`), tambahkan ikon grup `"sdm": "users"` di map ikon `visible_groups`; di `build_nav_groups` tambahkan cabang `if feature.code == "hr"` yang memanggil `add("sdm", _nav_item("SDM / HR", "hr-dashboard", "users", active=active_code == "hr", description="..."))`; jangan menambah ikon sprite baru (gunakan `users`). Nav mengikuti `feature_enabled` sehingga semua peran yang fiturnya aktif melihat entri SDM/HR; operator tetap ditolak 403 oleh decorator saat membuka halaman.
- `module_tabs.html`: cabang `{% elif module == 'hr' %}` dengan tab:
  - Ringkasan (`hr-dashboard`) — visible semua role;
  - Kehadiran (`hr-attendance` + related `hr-period-*`, `hr-correction-*`) — visible semua role;
  - Pekerja (`hr-worker-list/create/update`), Jadwal Gaji (`hr-schedule-list/create/update`), Borongan (`hr-piecework-*`), Komponen Gaji (`hr-component-settings`, `hr-component-entry-*`), Kasbon (`hr-advance-*`), Payroll (`hr-payroll-*`), Perangkat (`hr-device-*`) — hanya bila `is_wage_manager` (context tambahan dari view atau `can_manage`? definisikan `is_wage_manager` di context view HR; untuk aman template cek `is_wage_manager` dan setiap view HR mengirimnya);
  - active state & `aria-current="page"` sesuai pola tab existing; manajer tidak melihat tab yang memuat upah/data owner.
- Semua view HR mengirim `module="hr"` dan `is_wage_manager` context (tambahkan di view Task 13–15 bila belum; tes memeriksa tab).
- `templates` seluruh HR hanya memakai kelas/partial existing; tidak ada perubahan `static/css/*`; tidak ada `style` warna hardcoded.

- Step 1: Tulis tes gagal: sidebar memuat kelompok `SDM` & entri `SDM / HR` URL `hr-dashboard` untuk tenant dengan fitur `hr` aktif (owner), tidak muncul bila fitur nonaktif; nav active untuk url `hr-*`; tab HR tampil di dashboard & halaman HR, tab upah muncul untuk owner/admin, tab Kehadiran/Ringkasan tetap ada untuk manager, tab Pekerja/Payroll/Kasbon/Borongan/Komponen/Perangkat/Jadwal tidak muncul untuk manager; `module_tabs.html` dirender tanpa error; tidak ada kelas CSS baru (cek diff `static/css` kosong).
- Step 2: Jalankan tes → gagal. Implementasi context processor + template tab (pastikan semua view sudah set `module` & `is_wage_manager`).
- Step 3: Tes lulus; commit `git add tenancy/context_processors.py tenancy/templates/tenancy/partials/module_tabs.html hr/views.py hr/attendance_views.py hr/payroll_views.py hr/tests/test_navigation.py && git commit -m "feat(hr): add HR navigation and module tabs"`.

**Consumes:** Task 13–15 templates & views.
**Produces:** navigasi HR terintegrasi.

---

### Task 17: Verifikasi menyeluruh dan pembaruan status

**Files:**
- Modify: `docs/STATUS.md` (baris roadmap HR tahap pertama)
- Create: tidak ada kode produk baru; perbaiki temuan verifikasi pada task terkait (stage hanya file yang diperbaiki).

**Interfaces:** tidak ada interface baru.

- Step 1: Jalankan seluruh tes: `.venv/bin/pytest -q` → semua lulus (termasuk tes HR & tidak ada regresi modul lain).
- Step 2: Jalankan `.venv/bin/ruff check .` → bersih.
- Step 3: Jalankan `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python manage.py check` dan `... manage.py makemigrations --check --dry-run` → tidak ada error/migrasi tertunda; pastikan tidak ada migrasi app lain.
- Step 4: Jalankan `npm run test:theme` dan `npm run test:js`. Untuk cek drift CSS, **jangan** jalankan `npm run build:css` karena menimpa `static/css/app.css`/`input.css` yang sedang dimodifikasi user; bila perlu jalankan CLI Tailwind ke berkas sementara (`npx tailwindcss -i ./static/css/input.css -o /tmp/hifa-hr-css-check.css --minify`), lalu pastikan diff template HR tidak menambah kelas baru/warna hardcoded (grep template HR dan `git diff -- tenancy/templates/tenancy/partials/module_tabs.html`).
- Step 5: Periksa `git status --short` — hanya file HR/docs/task yang berubah; file pengguna yang belum di-commit tetap utuh dan tidak ter-stage. Periksa `git diff --stat` dan grep template HR untuk memastikan tidak ada kelas CSS baru/warna hardcoded, semua pesan berbahasa Indonesia.
- Step 6: Update `docs/STATUS.md` menandai Modul HR tahap pertama (core) selesai/terverifikasi dengan ringkasan; commit hanya file task: `git add docs/STATUS.md && git commit -m "docs: update HR core module status"` (jika ada perbaikan kode, commit terpisah per area).
- Step 7: Laporkan hasil verifikasi dengan output nyata; jangan push/merge ke remote tanpa izin eksplisit user. PR #5 tetap terpisah.

**Consumes:** seluruh task 1–16.
**Produces:** modul HR inti terverifikasi di branch `feat/hr-core`.

---

## Catatan Eksekusi

- Pilih satu mode eksekusi: **subagent-driven-development** (disarankan; subagent per task dengan review di antara) atau **executing-plans** (inline di sesi ini).
- Jangan pernah stage file pengguna yang belum di-commit. Sebelum setiap commit periksa `git diff --cached --name-only`.
- Jika implementasi mengungkap kebutuhan perubahan interface antar-task, perbarui plan ini dan sebutkan alasan sebelum melanjutkan.
