# Platform Admin Lanjutan Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Melengkapi konsol platform Hifa dengan siklus langganan bertanggal (termasuk penandaan kedaluwarsa otomatis), add-on bertanggal dan berharga, metrik tenant segera kedaluwarsa, serta halaman detail tenant dengan riwayat lengkap.

**Architecture:** Model `Subscription` dan `TenantFeatureAddon` yang sudah ada dipakai tanpa migrasi. `tenancy.services` mendapat `change_subscription()`, `expire_due_subscriptions()`, dan `addon_status()`; form baru di `tenancy/forms.py` memvalidasi tanggal lokal; view platform memanggil service, menormalkan langganan kedaluwarsa saat konsol diakses, dan menambah route `tenant-detail` dengan template baru. Command `expire_subscriptions` memanggil service yang sama untuk penjadwal eksternal.

**Tech Stack:** Django, pytest-django, Django templates Hifa Ledger, Tailwind CSS yang sudah ada (tanpa kelas baru), ruff.

**Spec:** `docs/superpowers/specs/2026-12-28-platform-admin-lanjutan-design.md`

## Global Constraints

- Semua pesan validasi, notifikasi, dan label UI berbahasa Indonesia.
- Tidak ada perubahan skema model atau migrasi baru; tidak ada API `/api/v1/` baru.
- Tidak mengubah `feature_enabled()` atau `Tenant.current_subscription`; gating tetap memeriksa status aktif/uji coba, paket aktif, dan `expires_at`.
- Jangan memakai `QuerySet.update()` untuk perubahan status langganan/add-on yang harus tercatat di audit append-only; gunakan `save()`/`update_or_create()` per baris.
- Tanggal lokal aplikasi `Asia/Jakarta`: `starts_at`/`started_at` = awal hari `00:00:00`; `expires_at`/`ends_at` = akhir hari `23:59:59`; input `DateInput` format `%Y-%m-%d`. Tanggal boleh kosong untuk kedaluwarsa/berakhir.
- Hanya `_staff_required` untuk seluruh halaman/aksi platform.
- Tidak menambah kelas CSS baru, tidak menaikkan `STATIC_VERSION`, tidak memakai warna hardcoded; gunakan partial `page_header`, `module_tabs`, `metric`, `status_badge`, `empty_state`, `record-table`, `form_field`.
- Jangan menyentuh `.env`, `template-impor-bahan.xlsx`, modul penjualan, atau file di luar cakupan.
- Stage file secara eksplisit saat commit; jangan merge/push tanpa izin pengguna.
- Verifikasi akhir yang wajib lulus: `.venv/bin/pytest -q`, `.venv/bin/ruff check .`, `.venv/bin/python manage.py check`, `.venv/bin/python manage.py makemigrations --check --dry-run`, `npm run test:theme`, `npm run test:js`.

## Review Focus

- Data lama dengan lebih dari satu langganan terbuka untuk satu tenant: mengubah langganan dengan paket sama harus memperbarui baris terbaru dan membatalkan baris terbuka lain agar invariant satu langganan terbuka terjaga (tes di Task 1).
- Tanggal kedaluwarsa lampau atau sebelum tanggal mulai: form harus menolak dengan pesan tepat, tetapi tanggal yang sama dengan tanggal mulai tetap sah dan tanggal disimpan sebagai akhir hari lokal Asia/Jakarta (tes di Task 3).
- Meninjau ulang tenant aktif dengan paket berbeda: riwayat paket harus membuat baris penerus sambil mewarisi `status`, `expires_at`, dan `auto_renew`; paket sama tidak boleh mereset tanggal/histori (tes di Task 5).
- Toggle add-on hanya mengubah `is_enabled` tanpa mereset `starts_at`; POST tanpa `starts_at` harus ditolak dan tidak mengubah data, sedangkan grant terjadwal/kedaluwarsa harus tercermin di status efektif dan gating (tes di Task 7 + Task 4).
- Kedaluwarsa otomatis saat konsol dibuka dan lewat command harus idempoten, tercatat di `TenantAuditLog`, menginvalidasi cache menu, dan langsung menutup hak fitur tanpa memproses baris yang sudah `cancelled`/`expired` (tes di Task 1, 2, 5, 7).

---

### Task 1: Service siklus dan kedaluwarsa langganan

**Files:**
- Modify: `tenancy/models/tenant.py`
- Modify: `tenancy/services.py`
- Test: `tenancy/tests/test_platform_subscription_service.py` (baru)

**Interfaces:**
- Consumes: model `Subscription`, `Tenant`, `Plan`, `TenantAuditLog`, `invalidate_tenant_nav_cache`.
- Produces:
  - `Tenant.latest_subscription` property → `Subscription | None` (langganan terbaru urutan Meta `-started_at`, `-id` dari semua status).
  - `tenancy.services.OPEN_SUBSCRIPTION_STATUSES: tuple[str, ...]` = `(Subscription.Status.ACTIVE, Subscription.Status.TRIALING, Subscription.Status.PAST_DUE)`.
  - `change_subscription(tenant, *, plan, status, expires_at=None, auto_renew=False) -> Subscription`.
  - `expire_due_subscriptions(now=None, *, tenant=None) -> int`.

- [ ] **Step 1: Tulis tes gagal**

Buat `tenancy/tests/test_platform_subscription_service.py` dengan `pytestmark = pytest.mark.django_db`, fixture dari `conftest.py`, import `change_subscription`, `expire_due_subscriptions`, `feature_enabled`, `nav_cache_key`, `OPEN_SUBSCRIPTION_STATUSES`.

- `test_latest_subscription_mengikuti_urutan_terbaru_termasuk_status_tertutup(tenant, plan)`:
  buat langganan `cancelled` dengan `started_at=timezone.now() + timedelta(days=1)`; assert `tenant.latest_subscription == cancelled`, `tenant.current_subscription.plan == plan` (masih baris aktif lama), dan tenant baru tanpa langganan `latest_subscription is None`.
- `test_change_subscription_paket_sama_memperbarui_baris_di_tempat(tenant, plan)`:
  `original = tenant.current_subscription`; `expires = timezone.now() + timedelta(days=10)`; hasil = `change_subscription(tenant, plan=plan, status=Subscription.Status.ACTIVE, expires_at=expires, auto_renew=True)`; assert `hasil.pk == original.pk`, `tenant.subscriptions.count() == 1`, `hasil.expires_at == expires`, `hasil.auto_renew is True`, `hasil.status == "active"`.
- `test_change_subscription_menutup_baris_terbuka_lama_saat_paket_sama(tenant, plan)`:
  `latest = tenant.current_subscription`; buat `older = Subscription.objects.create(tenant=tenant, plan=plan, status=Subscription.Status.PAST_DUE, started_at=timezone.now() - timedelta(days=2))`; panggil `change_subscription(tenant, plan=plan, status=Subscription.Status.ACTIVE)`; assert hasil.pk == `latest.pk`, `older.refresh_from_db().status == "cancelled"`, `latest.refresh_from_db().status == "active"`.
- `test_change_subscription_ganti_paket_menutup_lama_dan_membuat_baris_baru(tenant, plan)`:
  `original = tenant.current_subscription`; `basic = Plan.objects.create(code="basic", name="Basic", max_users=2)`; hasil = `change_subscription(tenant, plan=basic, status=Subscription.Status.ACTIVE, auto_renew=True)`; assert `hasil.pk != original.pk`, `hasil.plan == basic`, `hasil.auto_renew is True`, `original.refresh_from_db().status == "cancelled"`, jumlah langganan `2`.
- `test_change_subscription_mengaktifkan_kembali_langganan_kedaluwarsa_membuat_baris_penerus(tenant, plan)`:
  set langganan fixture `status = Subscription.Status.EXPIRED; save(update_fields=["status"])`; hasil = `change_subscription(tenant, plan=plan, status=Subscription.Status.TRIALING)`; assert `hasil.pk != expired.pk`, `hasil.status == "trialing"`, langganan lama tetap `expired`, total `2`.
- `test_change_subscription_menginvalidasi_cache_menu(tenant, plan, user)`:
  `key = nav_cache_key(user.pk, tenant.pk)`; `cache.set(key, ["sales"])`; panggil `change_subscription(...)`; assert `cache.get(key) is None`.
- `test_expire_due_subscriptions_menandai_terbuka_lewat_dan_tidak_menyentuh_lainnya(tenant, plan)`:
  pakai `now = timezone.now()`; buat subscription tambahan di tenant yang sama:
  `due_active` (`ACTIVE`, `expires_at=now - timedelta(hours=1)`), `due_trialing` (`TRIALING`, `expires_at=now - timedelta(minutes=1)`), `due_past_due` (`PAST_DUE`, `expires_at=now`), `future` (`ACTIVE`, `expires_at=now + timedelta(days=1)`), `no_expiry` (langganan fixture `ACTIVE`, `expires_at=None`), `cancelled` (`CANCELLED`, `expires_at=now - timedelta(days=1)`), `already_expired` (`EXPIRED`, `expires_at=now - timedelta(days=1)`).
  Panggil `count = expire_due_subscriptions(now=now)`; assert `count == 3`; status `due_active`/`due_trialing`/`due_past_due` = `"expired"`; `future`, `no_expiry`, `cancelled`, `already_expired` tidak berubah. Panggil lagi `expire_due_subscriptions(now=now) == 0` (idempoten).
  Assert audit: `TenantAuditLog.objects.filter(tenant_key=tenant.pk, action=TenantAuditLog.Action.UPDATE, object_type="tenancy.subscription", object_id=str(due_active.pk), after__status="expired").exists()` (dan untuk minimal satu baris due lain).
- `test_expire_due_subscriptions_menginvalidasi_cache_dan_bisa_dibatasi_tenant(tenant, plan, user)`:
  buat tenant kedua aktif `Tenant.objects.create(name="Kedua", slug="kedua", status=Tenant.Status.ACTIVE)` + Membership `OWNER` untuk user + langganan due. Set `cache.set(nav_cache_key(user.pk, tenant.pk), ["x"])` dan untuk tenant kedua. Panggil `expire_due_subscriptions(tenant=tenant_kedua) == 1`; langganan tenant fixture tetap aktif; cache tenant kedua hilang; cache tenant fixture tetap ada. Lalu tandai fixture due dan panggil `expire_due_subscriptions()`; cache tenant fixture hilang; `feature_enabled(tenant, "sales") is False`.
- `test_expire_due_subscriptions_addon_tidak_diproses(tenant, features)`:
  buat `TenantFeatureAddon` dengan `ends_at` lampau dan `is_enabled=True`; panggil `expire_due_subscriptions()`; assert `addon.is_enabled is True` dan `addon.ends_at` tidak berubah (gating add-on tetap memeriksa `ends_at`).

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_subscription_service.py -q`
Expected: FAIL karena `latest_subscription`, `change_subscription`, `expire_due_subscriptions`, dan `OPEN_SUBSCRIPTION_STATUSES` belum ada.

- [ ] **Step 3: Implementasi**

- `tenancy/models/tenant.py`: tambah properti `latest_subscription` yang mengembalikan `next(iter(self.subscriptions.all()), None)`.
- `tenancy/services.py`:
  - import `transaction` dari `django.db`.
  - definisikan `OPEN_SUBSCRIPTION_STATUSES = (Subscription.Status.ACTIVE, Subscription.Status.TRIALING, Subscription.Status.PAST_DUE)`.
  - `change_subscription`: dalam `transaction.atomic()`, ambil daftar langganan terbuka tenant `status__in=OPEN_SUBSCRIPTION_STATUSES` urut `-started_at`, `-id`. Jika daftar tidak kosong dan `open_subs[0].plan_id == plan.pk`: perbarui baris terbaru di tempat (`status`, `expires_at`, `auto_renew`; `save(update_fields=["status", "expires_at", "auto_renew", "updated_at"])`), tandai sisa baris terbuka lain `status=CANCELLED` dengan `save(update_fields=["status", "updated_at"])`, target = baris terbaru. Selain itu: tandai semua baris terbuka `CANCELLED` dengan `save(update_fields=...)`, lalu `Subscription.objects.create(tenant=tenant, plan=plan, status=status, expires_at=expires_at, auto_renew=auto_renew, started_at=timezone.now())` sebagai target. Setelah atomic, `invalidate_tenant_nav_cache(tenant)` dan kembalikan target.
  - `expire_due_subscriptions(now=None, *, tenant=None)`: `now = now or timezone.now()`; queryset `Subscription.objects.filter(status__in=OPEN_SUBSCRIPTION_STATUSES, expires_at__isnull=False, expires_at__lte=now).select_related("tenant")`, tambah `tenant=tenant` bila diberikan; iterasi daftar, set `status = Subscription.Status.EXPIRED`, `save(update_fields=["status", "updated_at"])`, kumpulkan tenant unik, invalidasi cache tiap tenant, kembalikan jumlah baris yang diubah.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_subscription_service.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/models/tenant.py tenancy/services.py tenancy/tests/test_platform_subscription_service.py
git commit -m "feat: tambah service siklus dan kedaluwarsa langganan"
```

---

### Task 2: Management command `expire_subscriptions`

**Files:**
- Create: `tenancy/management/commands/expire_subscriptions.py`
- Test: `tenancy/tests/test_platform_expire_command.py` (baru)

**Interfaces:**
- Consumes: `expire_due_subscriptions` (Task 1), `OPEN_SUBSCRIPTION_STATUSES` (Task 1).
- Produces: command `manage.py expire_subscriptions [--dry-run]`.

- [ ] **Step 1: Tulis tes gagal**

Buat `tenancy/tests/test_platform_expire_command.py`:

- `test_command_menandai_langganan_kedaluwarsa_dan_idempoten(tenant, plan)`:
  buat subscription `active` dengan `expires_at=timezone.now() - timedelta(hours=1)`; panggil `call_command("expire_subscriptions", stdout=out)`; assert out == `"1 langganan ditandai kedaluwarsa.\n"` (atau `in`), status baris menjadi `"expired"`; panggil lagi dengan buffer baru -> output `"0 langganan ditandai kedaluwarsa.\n"`.
- `test_command_dry_run_tidak_mengubah_data(tenant, plan)`:
  buat subscription due; panggil `call_command("expire_subscriptions", "--dry-run", stdout=out)`; assert output `"1 langganan akan ditandai kedaluwarsa.\n"`; status tetap `"active"`, tidak ada audit update baru untuk subscription itu.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_expire_command.py -q`
Expected: FAIL karena command belum ada (`Unknown command`).

- [ ] **Step 3: Implementasi**

Buat `tenancy/management/commands/expire_subscriptions.py`:

- `BaseCommand`, `help = "Tandai langganan terbuka yang melewati tanggal kedaluwarsa sebagai kedaluwarsa."`.
- `add_arguments`: tambah `--dry-run` (`action="store_true"`, help "Hitung kandidat tanpa mengubah data.").
- `handle`: bila `options["dry_run"]`: hitung `Subscription.objects.filter(status__in=OPEN_SUBSCRIPTION_STATUSES, expires_at__isnull=False, expires_at__lte=timezone.now()).count()`, tulis `f"{count} langganan akan ditandai kedaluwarsa."`; selain itu panggil `count = expire_due_subscriptions()` dan tulis `f"{count} langganan ditandai kedaluwarsa."`.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_expire_command.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/management/commands/expire_subscriptions.py tenancy/tests/test_platform_expire_command.py
git commit -m "feat: tambah command expire_subscriptions"
```

---

### Task 3: Form langganan `SubscriptionForm`

**Files:**
- Modify: `tenancy/forms.py`
- Test: `tenancy/tests/test_platform_forms.py` (baru)

**Interfaces:**
- Consumes: `Subscription`, `Plan`, `OPEN_SUBSCRIPTION_STATUSES` (Task 1), `style_fields`.
- Produces: `SubscriptionForm(*args, subscription=None, **kwargs)` dengan field `plan`, `status`, `expires_at` (date → aware datetime akhir hari lokal), `auto_renew`; `form.open_subscription` berisi langganan terbuka terbaru tenant atau `None`.

- [ ] **Step 1: Tulis tes gagal**

Buat `tenancy/tests/test_platform_forms.py` dengan import `Subscription`, `SubscriptionForm`, `Plan`, `Subscription.Status`, `timezone`, `date`, `datetime`, `time`, `timedelta`, `Decimal` sesuai kebutuhan.

- `test_subscription_form_initial_dari_langganan_terbuka_atau_terbaru(tenant, plan)`:
  set langganan fixture `status="active"`, `expires_at` datetime lokal tertentu (mis. `2027-01-31 23:59:59` lokal), `auto_renew=True`, simpan; `form = SubscriptionForm(subscription=tenant.latest_subscription)`; assert `form.initial["plan"] == plan.pk`, `form.initial["status"] == "active"`, `form.initial["expires_at"] == date(2027, 1, 31)`, `form.initial["auto_renew"] is True`.
  Tambah langganan `cancelled` lebih baru (started_at +1 hari) lalu `form = SubscriptionForm(subscription=tenant.latest_subscription)`; assert initial tetap mengambil langganan terbuka (plan/status/expiry/auto_renew milik baris aktif), bukan yang cancelled.
  Tenant tanpa langganan: `form = SubscriptionForm()`; assert `form.initial.get("plan") in (None, "")`, `form.initial["status"] == "active"`.
- `test_subscription_form_menyimpan_tanggal_akhir_hari_lokal_dan_auto_renew(tenant, plan)`:
  POST `{"plan": plan.pk, "status": "active", "expires_at": "2027-01-15", "auto_renew": "on"}`; assert `form.is_valid()`, `timezone.is_aware(form.cleaned_data["expires_at"])`, `timezone.localtime(...).date() == date(2027, 1, 15)`, `timezone.localtime(...).time() == time(23, 59, 59)`, `form.cleaned_data["auto_renew"] is True`.
  POST tanpa `auto_renew` juga valid dengan `auto_renew is False`; `expires_at=""` valid dengan `cleaned_data["expires_at"] is None`.
- `test_subscription_form_menolak_kedaluwarsa_sebelum_mulai_atau_lampau_untuk_status_terbuka(tenant, plan)`:
  set `started_at = timezone.now() - timedelta(days=10)` pada langganan fixture. Kasus 1 (paket sama, status aktif, expiry kemarin): POST `plan=plan.pk`, `status="active"`, `expires_at=(timezone.localdate() - timedelta(days=1)).isoformat()`; assert tidak valid, `"sebelum hari ini"` ada di error `expires_at`. Kasus 2 (paket sama, status `expired`, expiry 12 hari lalu sebelum `started_at`): assert tidak valid, error `expires_at` memuat `"tidak boleh mendahului tanggal mulai"`. Kasus 3 (paket berbeda, status `expired`, expiry kemarin): buat `basic`; POST paket basic, expiry kemarin; assert tidak valid dan error memuat `"tidak boleh mendahului tanggal mulai"` (baris baru mulai hari ini). Kasus 4 (batas): paket sama, status `active`, `expires_at=timezone.localdate().isoformat()` valid; dan paket sama, status `expired`, `expires_at=timezone.localtime(tenant.current_subscription.started_at).date().isoformat()` (tanggal kedaluwarsa sama dengan tanggal mulai baris) juga valid.
- `test_subscription_form_menolak_status_tidak_valid_dan_plan_nonaktif(tenant, plan)`:
  nonaktifkan `plan.is_active=False; save()`; POST plan=plan.pk, status="active" -> tidak valid dengan error pada `plan`. Status `"tidak-ada"` -> tidak valid error `status`.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_forms.py -q -k subscription_form`
Expected: FAIL karena `SubscriptionForm` belum ada.

- [ ] **Step 3: Implementasi**

Di `tenancy/forms.py`:

- Tambah import `datetime`, `date`, `time` dari `datetime`, `timezone` dari `django.utils`, `Subscription` dari `.models`, dan `OPEN_SUBSCRIPTION_STATUSES` dari `.services`.
- Helper modul privat `_local_day_start(value: date) -> datetime` dan `_local_day_end(value: date) -> datetime`: gabungkan tanggal dengan `time(0, 0, 0)` / `time(23, 59, 59)` lalu `timezone.make_aware(..., timezone.get_current_timezone())`.
- `class SubscriptionForm(forms.Form)`:
  - field `plan = forms.ModelChoiceField(queryset=Plan.objects.none(), label="Paket")`; `status = forms.ChoiceField(choices=Subscription.Status.choices, label="Status langganan")`; `expires_at = forms.DateField(required=False, label="Tanggal kedaluwarsa", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), input_formats=["%Y-%m-%d"])`; `auto_renew = forms.BooleanField(required=False, label="Perpanjangan otomatis")`.
  - `__init__(self, *args, subscription=None, **kwargs)`: set `self.subscription = subscription`; cari `self.open_subscription` via query `Subscription.objects.filter(tenant_id=subscription.tenant_id, status__in=OPEN_SUBSCRIPTION_STATUSES).order_by("-started_at", "-id").first()` bila subscription ada; `effective = self.open_subscription or subscription`; set queryset plan aktif; initial dari `effective` (`plan=effective.plan_id`, `status=effective.status`, `expires_at=timezone.localtime(effective.expires_at).date() if effective.expires_at else None`, `auto_renew=effective.auto_renew`) atau default (`plan=None`, `status=Subscription.Status.ACTIVE`, `auto_renew=False`); panggil `style_fields(self)`.
  - `clean_expires_at(self)`: kembalikan `_local_day_end(value) if value else None`.
  - `clean(self)`: validasi aturan tanggal: bila `expires_at` ada, tentukan `start_date` = tanggal lokal `self.open_subscription.started_at` bila `self.open_subscription` ada dan `self.open_subscription.plan_id == plan.pk`, selain itu `timezone.localdate()`; bila `expires_date < start_date` tambah error `expires_at` "Tanggal kedaluwarsa tidak boleh mendahului tanggal mulai langganan."; bila `status in OPEN_SUBSCRIPTION_STATUSES` dan `expires_date < timezone.localdate()` tambah error `expires_at` "Langganan berstatus terbuka tidak boleh kedaluwarsa sebelum hari ini.".

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_forms.py -q -k subscription_form`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/forms.py tenancy/tests/test_platform_forms.py
git commit -m "feat: tambah form langganan dengan masa berlaku dan auto-renew"
```

---

### Task 4: Form add-on `AddonGrantForm` dan status efektif add-on

**Files:**
- Modify: `tenancy/forms.py`
- Modify: `tenancy/services.py`
- Test: `tenancy/tests/test_platform_forms.py` (tambah tes)

**Interfaces:**
- Consumes: `TenantFeatureAddon`, `Feature`, `style_fields`, helper tanggal lokal Task 3.
- Produces:
  - `AddonGrantForm(*args, grant=None, **kwargs)` dengan field `is_enabled`, `starts_at`, `ends_at`, `price`; cleaned dates berupa aware datetime awal/akhir hari lokal.
  - `tenancy.services.addon_status(grant, now=None) -> str` bernilai `"active" | "scheduled" | "expired" | "inactive"`.
  - `tenancy.services.ADDON_STATUS_LABELS: dict[str, str]` = `{"active": "Aktif", "scheduled": "Terjadwal", "expired": "Kedaluwarsa", "inactive": "Nonaktif"}`.

- [ ] **Step 1: Tulis tes gagal**

Tambahkan ke `tenancy/tests/test_platform_forms.py` (import `AddonGrantForm`, `addon_status`, `ADDON_STATUS_LABELS`, `TenantFeatureAddon`, `Decimal`):

- `test_addon_grant_form_initial_dari_grant_atau_default(tenant, features)`:
  buat grant `starts_at` lokal `2027-01-05 00:00:00`, `ends_at` lokal `2027-01-20 23:59:59`, `price=Decimal("25000")`, `is_enabled=True`; `form = AddonGrantForm(grant=grant)`; assert initial `starts_at == date(2027, 1, 5)`, `ends_at == date(2027, 1, 20)`, `is_enabled is True`, `Decimal(form.initial["price"]) == Decimal("25000")`.
  Tanpa grant: `form = AddonGrantForm()`; assert initial `starts_at == timezone.localdate()`, `is_enabled is True`, `Decimal(form.initial["price"]) == Decimal("0")`.
- `test_addon_grant_form_mengonversi_tanggal_dan_menyimpan_harga(tenant, features)`:
  POST `{"is_enabled": "on", "starts_at": "2027-01-01", "ends_at": "2027-01-31", "price": "15000.50"}`; assert valid; `timezone.localtime(cleaned["starts_at"])` = date 2027-01-01 time `00:00:00`; `timezone.localtime(cleaned["ends_at"])` = date 2027-01-31 time `23:59:59`; `cleaned["price"] == Decimal("15000.50")`; `cleaned["is_enabled"] is True`.
  POST tanpa `is_enabled` dan `ends_at=""` valid dengan `is_enabled is False`, `ends_at is None`.
- `test_addon_grant_form_menolak_rentang_terbalik_dan_tanggal_mulai_wajib(tenant, features)`:
  POST `starts_at="2027-02-01"`, `ends_at="2027-01-31"` -> tidak valid, error `ends_at` memuat `"Tanggal berakhir tidak boleh mendahului tanggal mulai."`; POST `starts_at` sama dengan `ends_at` ("2027-02-01") valid; POST tanpa `starts_at` tidak valid dengan error pada `starts_at`.
- `test_addon_status_klasifikasi_aktif_terjadwal_kedaluwarsa_nonaktif(tenant, features)`:
  `now = timezone.now()`; buat objek `TenantFeatureAddon` (boleh `SimpleNamespace` atau instance belum disimpan): `None -> "inactive"`; `is_enabled=False -> "inactive"`; enabled dengan `starts_at=now - 1 jam`, `ends_at=None -> "active"`; `ends_at=now + 1 jam -> "active"`; `starts_at=now + 1 jam`, `ends_at=None -> "scheduled"`; `starts_at=now - 2 jam`, `ends_at=now - 1 jam -> "expired"`; assert `ADDON_STATUS_LABELS` memetakan keempat kode.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_forms.py -q -k addon`
Expected: FAIL karena `AddonGrantForm`, `addon_status`, `ADDON_STATUS_LABELS` belum ada.

- [ ] **Step 3: Implementasi**

- `tenancy/forms.py`: `class AddonGrantForm(forms.Form)` dengan field `is_enabled = forms.BooleanField(required=False, label="Aktif", initial=True)`, `starts_at = forms.DateField(label="Tanggal mulai", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), input_formats=["%Y-%m-%d"])`, `ends_at = forms.DateField(required=False, label="Tanggal berakhir", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), input_formats=["%Y-%m-%d"])`, `price = forms.DecimalField(label="Harga (Rp)", min_value=0, max_digits=15, decimal_places=2, initial=0)`. `__init__(*args, grant=None, **kwargs)`: initial dari grant (tanggal lokal, `is_enabled`, `price`) atau default (`starts_at=timezone.localdate()`, `is_enabled=True`, `price=0`), lalu `style_fields(self)`. `clean_starts_at` → `_local_day_start`; `clean_ends_at` → `_local_day_end` atau `None`; `clean()` menolak `ends_at < starts_at` dengan error pada `ends_at` berpesan `"Tanggal berakhir tidak boleh mendahului tanggal mulai."`.
- `tenancy/services.py`: definisikan `ADDON_STATUS_LABELS` dan `addon_status(grant, now=None)`: `inactive` bila `grant is None` atau `not grant.is_enabled`; `expired` bila `ends_at is not None and ends_at <= now`; `scheduled` bila `starts_at > now`; selain itu `active`.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_forms.py -q -k addon`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/forms.py tenancy/services.py tenancy/tests/test_platform_forms.py
git commit -m "feat: tambah form add-on bertanggal dan status efektif"
```

---

### Task 5: Siklus langganan di view platform dan UI daftar tenant

**Files:**
- Modify: `tenancy/views.py`
- Modify: `tenancy/templates/tenancy/platform/tenants.html`
- Modify: `tenancy/tests/test_tenant_platform.py` (sesuaikan field POST langganan)
- Test: `tenancy/tests/test_platform_subscription_views.py` (baru)

**Interfaces:**
- Consumes: Task 1 service/konstanta, Task 3 `SubscriptionForm`.
- Produces:
  - `_tenant_admin_context(..., subscription_forms=None, subscription_tenant_id=None)` memanggil `expire_due_subscriptions()` di awal, menambahkan `subscription_form` per tenant, metrik `"expiring"`, dan konteks `subscription_tenant_id`.
  - `subscription_update` menerima field `plan`, `status`, `expires_at`, `auto_renew`.
  - `tenant_review` memakai `change_subscription()` untuk persetujuan `active`.

- [ ] **Step 1: Tulis tes gagal**

Di `tenancy/tests/test_tenant_platform.py`, ubah `test_edit_tenant_dan_update_langganan` agar payload POST memakai kunci `status` (bukan `subscription_status`) dan tambahkan `expires_at`/`auto_renew` sesuai kebutuhan; pertahankan assert existing (satu aktif baru, satu cancelled).

Buat `tenancy/tests/test_platform_subscription_views.py` dengan `pytestmark = pytest.mark.django_db`, fixture conftest, import `Plan`, `Subscription`, `Tenant`, `TenantAuditLog`, `timezone`, `timedelta`, `date` dan `reverse`.

- `test_tenant_admin_menormalkan_kedaluwarsa_dan_menghitung_metrik_segera_kedaluwarsa(client, staff_user, tenant, plan)`:
  set langganan fixture `expires_at = timezone.now() - timedelta(hours=1)`; buat tenant aktif lain A dengan langganan `active` expires `now + 10 hari`, tenant aktif B dengan langganan `trialing` expires `now + 5 hari`, tenant aktif C dengan langganan `active` expires `now + 40 hari`, tenant `suspended` D dengan langganan `active` expires `now + 5 hari`. Login staff, GET `tenant-admin` -> 200; `response.context["metrics"]["expiring"] == 2`; langganan fixture `refresh_from_db().status == "expired"`; audit update expired ada; HTML memuat "Segera kedaluwarsa".
- `test_tenant_admin_menampilkan_modal_field_baru_tautan_detail_dan_langganan_terbaru(client, staff_user, tenant, plan)`:
  set langganan fixture `status = Subscription.Status.EXPIRED; expires_at = timezone.now() - timedelta(days=1); save(...)`; GET `tenant-admin`; HTML memuat `reverse("tenant-detail", args=[tenant.pk])`, `name="status"`, `name="expires_at"`, `name="auto_renew"`, teks "Tanggal kedaluwarsa", "Perpanjangan otomatis", "Ganti paket", dan nama paket + label status "Kedaluwarsa" (kolom paket tenant list).
- `test_subscription_update_paket_sama_di_tempat_dan_paket_beda_membuat_riwayat(client, staff_user, tenant, plan)`:
  `original = tenant.current_subscription`; POST ke `subscription-update` dengan `{"plan": plan.pk, "status": "active", "expires_at": "2027-01-31", "auto_renew": "on"}` -> 302; assert total `1`, `original.refresh_from_db()` expiry lokal akhir hari `2027-01-31`, `auto_renew True`, status active.
  Buat `basic`; POST `{"plan": basic.pk, "status": "active", "expires_at": "2027-02-28"}` -> 302; assert total `2`, `original.refresh_from_db().status == "cancelled"`, ada satu `Subscription` aktif dengan `plan == basic`; pesan sukses mengikuti redirect memuat "diperbarui".
- `test_subscription_update_invalid_merender_modal_dengan_error(client, staff_user, tenant, plan)`:
  POST `{"plan": plan.pk, "status": "active", "expires_at": (timezone.localdate() - timedelta(days=1)).isoformat()}` -> 200; HTML memuat pesan error "sebelum hari ini" dan dialog langganan tenant memiliki `data-open-on-load="true"`; data langganan tidak berubah (masih 1 baris, expiry lama `None`).
- `test_tenant_review_paket_beda_mewarisi_masa_berlaku_dan_menutup_langganan_lama(client, staff_user, tenant, plan)`:
  set langganan fixture aktif dengan `expires_at = timezone.now() + timedelta(days=20)` dan `auto_renew=True`; buat `basic`; POST `tenant-review` `{"status": "active", "plan": basic.pk, "review_note": "Ganti paket"}` -> 302; assert `original.refresh_from_db().status == "cancelled"`; baris aktif baru `plan == basic`, `status == "active"`, `expires_at == expires` (bandingkan waktu), `auto_renew is True`; total `2`.
- `test_tenant_review_paket_sama_tidak_mereset_langganan_dan_kedaluwarsa_dibuat_penerus(client, staff_user, tenant, plan)`:
  set langganan fixture aktif dengan `expires_at` dan `auto_renew=True`, catat `started_at`; POST `tenant-review` paket sama -> 302; assert baris sama, `expires_at`/`auto_renew`/`started_at` tidak berubah, total `1`.
  Lalu set langganan fixture `status="expired"`; buat tenant kedua tanpa langganan? Untuk skenario reinstate gunakan tenant kedua aktif dengan langganan `expired` (started_at lampau) dan membership; POST `tenant-review` status active paket plan -> 302; assert total 2, baris lama tetap expired, baris baru `status == "trialing"`, `expires_at is None`, `auto_renew is False`.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_subscription_views.py tenancy/tests/test_tenant_platform.py -q -k "subscription or tinjau or langganan"`
Expected: FAIL karena form/field/template/route belum mendukung siklus baru.

- [ ] **Step 3: Implementasi**

Di `tenancy/views.py`:

- Tambah import `timedelta` dari `datetime`, form `SubscriptionForm`, dan service `OPEN_SUBSCRIPTION_STATUSES`, `change_subscription`, `expire_due_subscriptions`.
- `_tenant_admin_context`: tambah parameter `subscription_forms=None`, `subscription_tenant_id=None`; panggil `expire_due_subscriptions()` di awal; per tenant set `latest = tenant.latest_subscription`, cari `open_subscription = next((sub for sub in tenant.subscriptions.all() if sub.status in OPEN_SUBSCRIPTION_STATUSES), None)`, set `tenant.active_subscription = open_subscription`, `tenant.current_plan = open_subscription.plan if open_subscription else (latest.plan if latest else None)`, `tenant.subscription_form = subscription_forms.get(tenant.pk) or SubscriptionForm(subscription=latest, auto_id=f"id_subscription_{tenant.pk}_%s")`; tambah metrik `"expiring"` = jumlah `Tenant` berstatus `ACTIVE` yang punya `subscriptions` berstatus di `OPEN_SUBSCRIPTION_STATUSES`, `expires_at` tidak null, `> now`, dan `<= now + timedelta(days=30)` (pakai `.distinct().count()`); tambah `"subscription_tenant_id": subscription_tenant_id` di konteks.
- `tenant_review`: pada cabang `decision == Tenant.Status.ACTIVE`, ambil langganan terbuka terbaru `tenant.subscriptions.filter(status__in=OPEN_SUBSCRIPTION_STATUSES).order_by("-started_at", "-id").first()`:
  - tidak ada → `change_subscription(tenant, plan=plan, status=Subscription.Status.TRIALING, expires_at=None, auto_renew=False)`;
  - paket berbeda → `change_subscription(tenant, plan=plan, status=current.status, expires_at=current.expires_at, auto_renew=current.auto_renew)`;
  - paket sama → biarkan baris apa adanya (tidak memanggil service).
- `subscription_update`: `tenant = get_object_or_404(...)`; `latest = tenant.latest_subscription`; `form = SubscriptionForm(request.POST, subscription=latest, auto_id=f"id_subscription_{tenant.pk}_%s")`; jika valid panggil `change_subscription(tenant, plan=..., status=..., expires_at=..., auto_renew=...)`, `messages.success(request, f"Langganan {tenant.name} diperbarui: {subscription.plan.name} ({subscription.get_status_display()}).")`, redirect `tenant-admin`; jika tidak valid `messages.error(request, "Langganan tidak valid. Periksa kembali paket, status, dan tanggal kedaluwarsa.")` dan render `tenants.html` dengan `_tenant_admin_context(request, subscription_forms={tenant.pk: form}, open_modal="subscription", subscription_tenant_id=tenant.pk)`.

Di `tenancy/templates/tenancy/platform/tenants.html`:

- Tambah metric "Segera kedaluwarsa" (value `metrics.expiring`, detail "Berakhir dalam 30 hari", icon `clock`).
- Nama tenant menjadi tautan ke `{% url 'tenant-detail' item.id %}`.
- Kolom paket: tampilkan `item.latest_subscription.plan.name`, status (`get_status_display`), tanggal kedaluwarsa bila ada, dan penanda "Perpanjangan otomatis" bila `auto_renew`; bila belum ada langganan tampilkan "Belum ada langganan". Tombol "Ubah paket" tetap hanya untuk `item.status == 'active'`; tenant non-aktif tetap menampilkan keterangan "Ditentukan saat disetujui".
- Modal langganan hanya dirender untuk tenant aktif; label "Ubah langganan {{ item.name }}", deskripsi bantuan: "Ganti paket menutup langganan lama dan membuat riwayat baru. Mengubah status, masa berlaku, atau perpanjangan otomatis memperbarui langganan aktif pada paket yang sama."; dialog punya `data-open-on-load="true"` bila `open_modal == 'subscription' and subscription_tenant_id == item.id`; render field memakai `{% include 'tenancy/platform/_tenant_form_fields.html' with form=item.subscription_form %}` (tampilkan non-field errors bila ada); tombol submit "Simpan langganan".

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_subscription_views.py tenancy/tests/test_tenant_platform.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/views.py tenancy/templates/tenancy/platform/tenants.html tenancy/tests/test_platform_subscription_views.py tenancy/tests/test_tenant_platform.py
git commit -m "feat: kelola siklus langganan dari konsol platform"
```

---

### Task 6: Halaman detail tenant dan navigasi

**Files:**
- Modify: `tenancy/urls.py`
- Modify: `tenancy/views.py`
- Modify: `tenancy/templates/tenancy/partials/module_tabs.html`
- Modify: `tenancy/context_processors.py`
- Create: `tenancy/templates/tenancy/platform/tenant_detail.html`
- Test: `tenancy/tests/test_platform_tenant_detail.py` (baru)

**Interfaces:**
- Consumes: Task 1 `expire_due_subscriptions`, Task 4 `addon_status`/`ADDON_STATUS_LABELS`; model `TenantAuditLog`, `Membership`.
- Produces: route `tenant-detail` di `platform/tenants/<int:tenant_id>/`; view `tenant_detail(request, tenant_id)`; template `tenancy/platform/tenant_detail.html`.

- [ ] **Step 1: Tulis tes gagal**

Buat `tenancy/tests/test_platform_tenant_detail.py` dengan `pytestmark = pytest.mark.django_db`, fixture conftest, import model dan `reverse`.

- `test_tenant_detail_hanya_staf_dan_404(client, tenant, user, staff_user)`:
  login `user` -> GET `reverse("tenant-detail", args=[tenant.pk])` status 302; login `staff_user` -> id tidak ada (`Tenant.objects.order_by("-pk").first().pk + 999`) status 404; id tenant ada status 200.
- `test_tenant_detail_menampilkan_profil_riwayat_addon_anggota_dan_audit(client, staff_user, tenant, user, plan, features)`:
  buat `basic = Plan.objects.create(code="basic", name="Basic", max_users=2)`; ubah langganan fixture menjadi `cancelled` dengan `started_at = timezone.now() - timedelta(days=10)` lalu buat langganan aktif `basic` dengan `expires_at` masa depan dan `auto_renew=True`; buat `TenantFeatureAddon` untuk `features["iot"]` (`is_enabled=True`, `starts_at` lampau, `ends_at` masa depan, `price=Decimal("75000.50")`); GET detail sebagai staff -> 200. HTML memuat: `"Detail Tenant"`, `tenant.name`, `tenant.slug`, `"Profil dan kontak"`, `"budi@hifa"`, `"Pemilik"`, `"Riwayat langganan"`, `"Pro"`, `"Basic"`, `"Dibatalkan"`, `"Aktif"`, `"Add-on tenant"`, `"Monitor IoT"`, `"75.000"`, `"Anggota tenant"`, `"Audit terbaru"`, `"Waktu"`, `"Pelaku"`, `"Aksi"`, `"Objek"`, `"Sumber"`, `"Kelola add-on"`, `"Kembali ke Admin Tenant"`, `reverse("tenant-features", args=[tenant.pk])`, `reverse("tenant-admin")`, `aria-current="page"`, `"module-tabs"`, `"page-header"`, `"signal-strip"`, `"record-table"`, `"status_badge"`; urutan riwayat menaruh `"Basic"` sebelum `"Pro"` (baris terbaru dulu). Pastikan template memuat label `data-label="Paket"`, `data-label="Status"`, `data-label="Email"`, `data-label="Harga"`, `data-label="Pelaku"`.
- `test_tenant_detail_menormalkan_langganan_kedaluwarsa_saat_dibuka(client, staff_user, tenant)`:
  set langganan fixture `expires_at = timezone.now() - timedelta(hours=1)`; GET detail -> 200; langganan `refresh_from_db().status == "expired"`; `response.context["latest_subscription"].status == "expired"`; HTML memuat `"Kedaluwarsa"`.
- `test_tenant_detail_tanpa_data_menampilkan_empty_state(client, staff_user)`:
  buat tenant `pending` tanpa membership/langganan/add-on (`Tenant.objects.create(name="Kosong", slug="kosong")`); GET detail -> 200; HTML memuat `"Tanpa batas"` dan `html.count("empty-state") >= 3`.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_tenant_detail.py -q`
Expected: FAIL karena route/view/template `tenant-detail` belum ada.

- [ ] **Step 3: Implementasi**

- `tenancy/urls.py`: tambah `path("platform/tenants/<int:tenant_id>/", views.tenant_detail, name="tenant-detail")`.
- `tenancy/views.py`: import `addon_status`, `ADDON_STATUS_LABELS` dari `.services`. Implementasi `@_staff_required def tenant_detail(request, tenant_id)`:
  - `tenant = get_object_or_404(Tenant, pk=tenant_id)`; panggil `expire_due_subscriptions(tenant=tenant)`; ambil ulang tenant dengan `select_related("reviewed_by").prefetch_related("subscriptions__plan", "feature_addons__feature__parent", "memberships__user").get(pk=tenant.pk)`.
  - `subscriptions = list(tenant.subscriptions.all())`; `latest_subscription = tenant.latest_subscription`; `now = timezone.now()`; bangun `addons` list berisi item `{"grant": grant, "feature": grant.feature, "status": addon_status(grant, now), "status_label": ADDON_STATUS_LABELS[status]}` dari `tenant.feature_addons.all()`.
  - `audit_entries = list(TenantAuditLog.objects.filter(tenant_key=tenant.pk).order_by("-created_at", "-id")[:10])`; untuk tiap entri set `object_type_display` dengan `apps.get_model(entry.object_type)` seperti `audit_trail`; `owner_membership` = membership `OWNER` pertama dari prefetch.
  - render dengan konteks `page_title="Detail Tenant"`, `tenant_item=tenant`, `subscriptions=subscriptions`, `latest_subscription=latest_subscription`, `addons=addons`, `owner_membership=owner_membership`, `audit_entries=audit_entries`, `active_addon_count=sum(1 for row in addons if row["status"] == "active")`.
- `tenancy/templates/tenancy/platform/tenant_detail.html` (baru, extends `base.html`, `{% load number_format %}`, blok title `Detail Tenant {{ tenant_item.name }} · Hifa`):
  - Header `page-header` dengan eyebrow "Admin Tenant / {{ tenant_item.name }}", title "Detail Tenant", description berisi nama/slug; diikuti `module_tabs` module `platform`; `page-actions` berisi tautan "Kembali ke Admin Tenant" (`tenant-admin`) dan "Kelola add-on" (`tenant-features`).
  - `signal-strip`: metric Status tenant (`tenant_item.get_status_display`, detail slug, is_text=True), Paket terbaru (`latest_subscription.plan.name|default:'—'`, detail status langganan terbaru atau "Belum ada langganan", is_text=True), Kedaluwarsa (`latest_subscription.expires_at|date:'d M Y'|default:'Tanpa batas'`, is_text=True), Add-on aktif (`active_addon_count`).
  - Section "Profil dan kontak" dengan daftar label: Email usaha, Telepon, Alamat, Pemilik, Email pemilik, Verifikasi email (Terverifikasi/Belum diverifikasi), Dibuat, Keputusan tinjauan (status, Catatan tinjauan, Peninjau, Waktu tinjauan; nilai kosong "—").
  - Section "Riwayat langganan": tabel `data-table record-table` kolom Paket, Status, Mulai, Kedaluwarsa, Perpanjangan otomatis (Ya/Tidak), Dibuat; status badge (active/trialing success; past_due warning; expired danger; cancelled neutral); empty_state bila belum ada.
  - Section "Add-on tenant": tabel kolom Fitur, Status efektif (badge berdasarkan `row.status`: active success/Aktif, scheduled warning/Terjadwal, expired danger/Kedaluwarsa, inactive neutral/Nonaktif), Mulai, Berakhir, Harga (`{{ row.grant.price|rupiah }}`); empty_state bila kosong.
  - Section "Anggota tenant": tabel kolom Nama, Email, Peran, Status (badge Aktif/Nonaktif), Bergabung; empty_state.
  - Section "Audit terbaru": tabel kolom Waktu, Pelaku (`actor_label|default:'Sistem'`), Aksi (`get_action_display`), Objek (`object_label|default:object_type_display` + tipe/id), Sumber (`get_source_display`); empty_state.
  - Footer standar platform.
- `tenancy/templates/tenancy/partials/module_tabs.html`: tambahkan `request.resolver_match.url_name == 'tenant-detail'` pada kondisi aktif/aria-current tab Admin Tenant.
- `tenancy/context_processors.py`: tambah `"tenant-detail"` ke `PLATFORM_ACTIVE_URLS`.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_tenant_detail.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/urls.py tenancy/views.py tenancy/templates/tenancy/platform/tenant_detail.html tenancy/templates/tenancy/partials/module_tabs.html tenancy/context_processors.py tenancy/tests/test_platform_tenant_detail.py
git commit -m "feat: tambah halaman detail tenant dengan riwayat lengkap"
```

---

### Task 7: Pengelolaan add-on tenant dengan tanggal dan harga

**Files:**
- Modify: `tenancy/views.py`
- Modify: `tenancy/templates/tenancy/platform/tenant_features.html`
- Modify: `tenancy/tests/test_tenant_platform.py` (sesuaikan payload test toggle)
- Test: `tenancy/tests/test_platform_addon_views.py` (baru)

**Interfaces:**
- Consumes: Task 4 `AddonGrantForm`, `addon_status`, `ADDON_STATUS_LABELS`; Task 1 `expire_due_subscriptions`.
- Produces: `_tenant_features_context(request, tenant, *, addon_forms=None, open_modal="", addon_feature_id=None)`; `tenant_features` menerima field `is_enabled`, `starts_at`, `ends_at`, `price` dan menampilkan status efektif.

- [ ] **Step 1: Tulis tes gagal**

Di `tenancy/tests/test_tenant_platform.py`, ubah `test_toggle_addon_tenant` agar payload POST menyertakan `starts_at: timezone.localdate().isoformat()`, `ends_at: ""`, `price: "0"`, dan saat menonaktifkan pakai `is_enabled: "0"` (atau hilangkan field); pertahankan assert `is_enabled` dan `feature_enabled`.

Buat `tenancy/tests/test_platform_addon_views.py` dengan `pytestmark = pytest.mark.django_db`:

- `test_form_addon_menyimpan_tanggal_harga_dan_toggle_tidak_mereset_starts_at(client, staff_user, tenant, features)`:
  login staff, GET `tenant-features` -> 200; POST `feature_id`, `is_enabled="on"`, `starts_at="2027-01-10"`, `ends_at="2027-01-20"`, `price="25000"` -> 302; grant baru punya `to_before` lokal 2027-01-10 `00:00:00`, ends lokal 2027-01-20 `23:59:59`, `price == Decimal("25000")`, `is_enabled is True`; `feature_enabled(tenant, "iot") is False` karena terjadwal di masa depan.
  Simpan `original_starts = addon.starts_at`; POST `feature_id`, `starts_at="2027-01-10"`, `ends_at="2027-01-20"`, `price="25000"` tanpa `is_enabled` -> 302; `addon.refresh_from_db()` `is_enabled is False`, `starts_at == original_starts` (tidak direset).
  POST `feature_id` saja (tanpa `starts_at`) -> 200; HTML memuat pesan error wajib isi pada field `starts_at` (`"wajib diisi" in html.lower()`); data addon tidak berubah (`is_enabled` tetap False, `starts_at` tetap `original_starts`).
- `test_addon_rentang_terbalik_ditolak_dan_modal_terbuka(client, staff_user, tenant, features)`:
  POST `feature_id`, `is_enabled="on"`, `starts_at="2027-02-01"`, `ends_at="2027-01-31"`, `price="1000"` -> 200; HTML memuat `"Tanggal berakhir tidak boleh mendahului tanggal mulai."` dan dialog `addon-modal-{{ features.iot.pk }}` memiliki `data-open-on-load="true"`; `TenantFeatureAddon` tidak dibuat.
- `test_addon_status_efektif_tampil_dan_gating_mengikuti_tanggal(client, staff_user, tenant, features)`:
  buat fitur add-on tambahan `scheduled-addon` ("Add-on Terjadwal"), `expired-addon` ("Add-on Kedaluwarsa"), `inactive-addon` ("Add-on Nonaktif"), semuanya `is_addon=True`. Buat grant untuk `iot` (aktif: starts lampau, ends masa depan), scheduled (starts `now + 1 hari`), expired (starts `now - 2 hari`, ends `now - 1 jam`), inactive (`is_enabled=False`). Login staff, GET `tenant-features` -> 200; petakan `{row["feature"].code: row["grant_status"] for row in response.context["catalog"]}` (atau iterasi `catalog` yang berupa list) -> assert `iot == "active"`, `scheduled-addon == "scheduled"`, `expired-addon == "expired"`, `inactive-addon == "inactive"`; `feature_enabled` True hanya untuk `iot`; HTML memuat "Terjadwal" dan "Kedaluwarsa".
- `test_tenant_features_menormalkan_langganan_kedaluwarsa(client, staff_user, tenant)`:
  set langganan fixture `expires_at` lampau; GET `tenant-features` -> 200; `refresh_from_db().status == "expired"`.

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `.venv/bin/pytest tenancy/tests/test_platform_addon_views.py tenancy/tests/test_tenant_platform.py -q -k "addon"`
Expected: FAIL karena form/view/template add-on belum memakai field baru.

- [ ] **Step 3: Implementasi**

Di `tenancy/views.py`:

- Import `AddonGrantForm`, `addon_status`, `ADDON_STATUS_LABELS`, `expire_due_subscriptions` (bila belum).
- Buat `_tenant_features_context(request, tenant, *, addon_forms=None, open_modal="", addon_feature_id=None)` yang mempertahankan logika filter/pagination/plan_feature_ids; setiap baris katalog setelah pagination mendapat `form = addon_forms.get(feature.pk) or AddonGrantForm(grant=grant, auto_id=f"id_addon_{feature.pk}_%s")`, `grant_status = addon_status(grant, now)`, `grant_status_label = ADDON_STATUS_LABELS[status]`; konteks menyertakan `open_modal` dan `addon_feature_id`.
- `tenant_features`: panggil `expire_due_subscriptions()` di awal; pada POST ambil grant yang ada (`TenantFeatureAddon.objects.filter(tenant=tenant, feature=feature).first()`), bangun `AddonGrantForm(request.POST, grant=grant, auto_id=f"id_addon_{feature.pk}_%s")`; jika valid `update_or_create` dengan `is_enabled`, `starts_at`, `ends_at`, `price` dari `cleaned_data` (jangan reset `starts_at`), invalidasi cache, `messages.success(request, f"Add-on {feature.name} diperbarui untuk {tenant.name}.")`, redirect `tenant-features`; jika tidak valid `messages.error(request, "Add-on tidak valid. Periksa kembali tanggal dan harga.")` dan render template dengan `_tenant_features_context(..., addon_forms={feature.pk: form}, open_modal="addon", addon_feature_id=feature.pk)`; GET memakai helper tanpa form error.

Di `tenancy/templates/tenancy/platform/tenant_features.html`:

- Tambah `{% load number_format %}`.
- Dialog add-on: `data-open-on-load="true"` bila `open_modal == 'addon' and addon_feature_id == row.feature.pk`; judul `Ubah add-on` bila `row.grant` ada selain itu `Aktifkan add-on`; hidden `feature_id`; tampilkan non-field errors; render field form via `{% include 'tenancy/platform/_tenant_form_fields.html' with form=row.form %}`.
- Tabel kolom Fitur, Jenis, Termasuk paket, Status add-on (badge memakai `row.grant_status`: active success/check "Aktif", scheduled warning/clock "Terjadwal", expired danger/alert "Kedaluwarsa", else neutral/clock "Nonaktif"), Mulai (`row.grant.starts_at|date:'d M Y'|default:'—'`), Berakhir (`row.grant.ends_at|date:'d M Y'|default:'—'`), Harga (`row.grant.price|rupiah` default "—"), Aksi; button label `Ubah add-on` bila grant ada selain itu `Aktifkan add-on`; empty_state colspan `8`; pertahankan `data-label="Aksi"`.

- [ ] **Step 4: Verifikasi**

Run: `.venv/bin/pytest tenancy/tests/test_platform_addon_views.py tenancy/tests/test_tenant_platform.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tenancy/views.py tenancy/templates/tenancy/platform/tenant_features.html tenancy/tests/test_platform_addon_views.py tenancy/tests/test_tenant_platform.py
git commit -m "feat: kelola add-on tenant dengan tanggal, harga, dan status efektif"
```

---

### Task 8: Tes komponen UI, dokumentasi status, dan verifikasi penuh

**Files:**
- Modify: `tenancy/tests/test_ui_components.py`
- Modify: `docs/STATUS.md`

**Interfaces:**
- Consumes: template `tenant_detail.html` (Task 6), seluruh perubahan Task 1–7.
- Produces: cakupan UI/dokumentasi dan bukti verifikasi penuh.

- [ ] **Step 1: Perbarui tes UI dan jalankan untuk memastikan cakupan baru**

- Di `tenancy/tests/test_ui_components.py`:
  - `test_platform_produksi_dan_auth_tanpa_warna_hardcoded_memakai_token_dan_status_badge`: tambahkan `"tenant_detail.html"` ke tuple `("tenants.html", "plans.html", "features.html", "tenant_features.html", "tenant_detail.html")` untuk assert `status_badge.html`.
  - `test_tabel_detail_pembelian_jurnal_platform_pengaturan_pengguna_memakai_record_table`: tambahkan path `root / "tenancy/templates" / "tenancy" / "platform" / "tenant_detail.html"` ke akhir list `templates`; lalu baca `detail = (root / "tenancy/templates" / "tenancy" / "platform" / "tenant_detail.html").read_text(encoding="utf-8")` dan assert `'data-label="Paket"' in detail`, `'data-label="Status"' in detail`, `'data-label="Email"' in detail`, `'data-label="Harga"' in detail`.
- Jalankan `.venv/bin/pytest tenancy/tests/test_ui_components.py -q`; pastikan test baru mencakup `tenant_detail.html` dan lulus setelah template Task 6 ada.

- [ ] **Step 2: Perbarui `docs/STATUS.md`**

- Pada ringkasan administrasi platform, ganti butir administrasi platform menjadi:
  "Administrasi platform khusus staf: daftar/filter/tinjau/edit tenant, halaman detail tenant (profil, ringkasan, riwayat langganan, add-on, anggota, audit terbaru), siklus langganan dengan tanggal kedaluwarsa dan perpanjangan otomatis, penandaan kedaluwarsa otomatis melalui service saat konsol diakses serta command `manage.py expire_subscriptions` (termasuk `--dry-run`), metrik tenant segera kedaluwarsa, add-on per tenant dengan tanggal mulai/berakhir dan harga, persetujuan dengan paket (membuat langganan `trialing`), CRUD katalog fitur dan paket dengan pengelompokan modul."
- Pada bagian "Tahap berikutnya" item 5, tandai platform admin lanjutan selesai dan arahkan tahap berikutnya ke item 6 `reporting`, misalnya: "~~Platform admin lanjutan (siklus langganan, add-on bertanggal/harga, detail tenant)~~ (selesai); jamur segar menunggu desain stok/HPP panen; lanjut ke Modul `reporting` (tahap 6)."

- [ ] **Step 3: Verifikasi penuh**

Run:
```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
npm run test:theme
npm run test:js
git status --short
```
Expected: pytest, ruff, check Django, dan tes npm lulus; `makemigrations --check --dry-run` menyatakan "No changes detected"; `git status --short` hanya menampilkan file yang direncanakan (tidak ada `.env` atau file lokal tak terkait).

- [ ] **Step 4: Commit**

```bash
git add tenancy/tests/test_ui_components.py docs/STATUS.md
git commit -m "test: lengkapi cakupan UI dan dokumentasi platform admin lanjutan"
```
