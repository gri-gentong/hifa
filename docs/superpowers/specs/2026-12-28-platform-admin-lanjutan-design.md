# Desain Platform Admin Lanjutan — Siklus Langganan dan Detail Tenant

Tanggal: 2026-12-28
Status: menunggu persetujuan

## Tujuan

Melengkapi konsol administrasi platform agar staf dapat mengelola siklus hidup
langganan dan add-on tenant secara nyata, menangani langganan yang melewati
tanggal kedaluwarsa, serta melihat riwayat lengkap satu tenant dalam satu
halaman.

Kebutuhan utama:

- Masa berlaku langganan, perpanjangan, dan perpanjangan otomatis dapat diatur
  dari konsol, bukan hanya nama paket dan status.
- Langganan yang melewati `expires_at` ditandai `expired` secara otomatis,
  sehingga status di konsol sesuai dengan hak fitur yang sudah tertutup.
- Add-on tenant dapat diatur masa mulai, masa berakhir, dan harganya; toggle
  aktif/nonaktif tidak lagi mereset tanggal mulai.
- Halaman detail tenant menampilkan profil, ringkasan, riwayat langganan,
  add-on, anggota, dan catatan audit terbaru.
- Tenant list menampilkan tenant yang akan segera kedaluwarsa.

## Non-goals

- Tidak ada mesin tagihan, pembayaran, invoice langganan, atau penagihan
  otomatis. `auto_renew` hanya disimpan dan ditampilkan sebagai penanda.
- Tidak ada pengiriman email/pengingat otomatis kepada tenant.
- Tidak ada pengelolaan akun staf platform di UI.
- Tidak ada impersonasi tenant atau akses lintas tenant baru di workspace.
- Tidak ada API `/api/v1/` baru.
- Tidak ada perubahan skema database atau migrasi baru.
- Tidak menyentuh modul penjualan, termasuk jamur segar.

## Anti-goals

- Jangan menjadikan status `Subscription` tersimpan satu-satunya penentu hak
  fitur; `feature_enabled()` tetap memeriksa status aktif/uji coba, paket aktif,
  dan `expires_at`.
- Jangan memakai `QuerySet.update()` untuk menandai langganan kedaluwarsa karena
  akan melewati sinyal audit append-only.
- Jangan membuat lebih dari satu langganan terbuka untuk satu tenant.
- Jangan mereset `TenantFeatureAddon.starts_at` saat admin hanya mengubah
  toggle aktif/nonaktif.
- Jangan menambah kelas CSS baru, menaikkan `STATIC_VERSION`, atau memakai warna
  hardcoded; gunakan token dan komponen UI yang ada.
- Jangan menambah field/tabel baru bila model yang ada sudah mencukupi.

## Kondisi Saat Ini

- `tenancy/models/catalog.py` sudah memiliki `Subscription.expires_at`,
  `Subscription.auto_renew`, dan `TenantFeatureAddon.starts_at`,
  `TenantFeatureAddon.ends_at`, `TenantFeatureAddon.price`.
- `tenancy/services.py::feature_enabled()` sudah menolak langganan/paket yang
  kedaluwarsa dan add-on yang `ends_at`-nya lewat, tetapi status tersimpan tidak
  pernah berubah menjadi `expired`.
- `tenancy/views.py::subscription_update()` hanya menerima `plan` dan
  `subscription_status`, selalu membatalkan langganan terbuka lalu membuat baris
  baru.
- `tenancy/views.py::tenant_features()` hanya menerima `feature_id` dan
  `is_enabled`, lalu menetapkan `starts_at=timezone.now()`.
- `Tenant.current_subscription` mengembalikan langganan berstatus `active` atau
  `trialing`; properti ini dipakai workspace dan tetap dipertahankan.
- `TenantAuditLog` mencatat perubahan `Tenant`, `Subscription`, dan
  `TenantFeatureAddon` lewat sinyal; aktor mengikuti request yang sedang aktif
  atau tercatat `Sistem` untuk command.
- `tenancy/templates/tenancy/partials/module_tabs.html` dan
  `tenancy/context_processors.py` mendaftar halaman aktif modul platform.

## Pendekatan yang Dipilih

Dari tiga pendekatan yang dibahas, dipilih **riwayat dari baris `Subscription`**:

- Perubahan paket menutup langganan terbuka lama dan membuat baris penerus,
  sehingga riwayat paket menjadi data nyata. Perubahan status/masa berlaku/
  auto-renew pada paket yang sama memperbarui baris aktif di tempat.
- Halaman detail tenant baru menyajikan riwayat tersebut bersama add-on,
  anggota, dan audit.
- Service kedaluwarsa menandai baris lewat tanggal sebagai `expired` dan
  menginvalidasi cache menu; dipanggil saat konsol platform diakses dan lewat
  management command untuk penjadwal.
- Add-on memakai form lengkap untuk status, tanggal mulai, tanggal berakhir,
  dan harga.

Alternatif yang ditolak:

- **Satu baris aktif + audit sebagai riwayat**: lebih sederhana, tetapi tidak
  punya riwayat periode/paket terstruktur untuk ditampilkan dan ditagihkan nanti.
- **Tabel event langganan/add-on baru**: paling kaya, tetapi menambah skema dan
  kompleksitas yang belum dibutuhkan tanpa modul penagihan.

## Aturan Tanggal dan Zona Waktu

- Aplikasi memakai `TIME_ZONE = "Asia/Jakarta"` dan `USE_TZ = True`.
- Input tanggal dari admin dibaca sebagai tanggal lokal:
  - `starts_at` / `started_at` = awal hari lokal (`00:00:00`).
  - `expires_at` / `ends_at` = akhir hari lokal (`23:59:59`).
- Input tanggal di form memakai `DateInput` format `%Y-%m-%d` seperti form
  tanggal lain di proyek.
- Tanggal kedaluwarsa boleh kosong (tanpa batas).
- Validasi:
  - Tanggal berakhir tidak boleh mendahului tanggal mulai.
  - Untuk langganan berstatus terbuka (`active`, `trialing`, `past_due`),
    tanggal kedaluwarsa tidak boleh sebelum tanggal hari ini; admin harus memilih
    status `expired` atau memperpanjang tanggal.
  - Tanggal kedaluwarsa tidak boleh mendahului tanggal mulai baris yang akan
    dihasilkan:
    - Bila form akan memperbarui langganan terbuka dengan paket yang sama,
      pembandingnya adalah tanggal lokal `started_at` langganan itu.
    - Bila form akan membuat baris penerus/baru (tidak ada langganan terbuka
      atau paket berubah), pembandingnya adalah tanggal lokal hari ini karena
      baris baru diberi `started_at = timezone.now()`.
    - Test batas: tanggal kedaluwarsa sama dengan tanggal mulai tetap sah.

## Model dan Service

Tidak ada perubahan model/migrasi. Yang ditambahkan:

### `Tenant.latest_subscription`

Properti baru di model `Tenant` untuk mengambil langganan terbaru dengan urutan
Meta (`-started_at`, `-id`) dari semua status:

```python
@property
def latest_subscription(self):
    return next(iter(self.subscriptions.all()), None)
```

Properti ini memanfaatkan prefetch `subscriptions__plan` bila ada sehingga tidak
menambah query pada daftar tenant. `current_subscription` tetap seperti sekarang
(`active`/`trialing`) dan tidak diubah.

### Service langganan di `tenancy/services.py`

Konstanta `OPEN_SUBSCRIPTION_STATUSES = (ACTIVE, TRIALING, PAST_DUE)`.

`change_subscription(tenant, *, plan, status, expires_at=None, auto_renew=False)`:

1. Dalam `transaction.atomic()`, ambil seluruh langganan terbuka tenant
   (`status__in=OPEN_SUBSCRIPTION_STATUSES`) urut terbaru.
2. Bila ada langganan terbuka terbaru dengan paket yang sama dengan `plan`:
   - Perbarui baris terbaru itu di tempat untuk `status`, `expires_at`,
     `auto_renew` (paket tetap).
   - Bila ada baris terbuka lain yang lebih lama (data lama/manual), tandai
     baris-baris itu `cancelled` dengan `save()` per baris agar invariant satu
     langganan terbuka tetap terjaga dan perubahan tercatat di audit.
3. Selain itu (tidak ada langganan terbuka atau paket berbeda):
   - Tandai semua langganan terbuka lama sebagai `cancelled` dengan `save()` per
     baris agar tercatat di audit.
   - Buat baris `Subscription` baru dengan `plan`, `status`, `expires_at`,
     `auto_renew`, dan `started_at=timezone.now()`.
4. Invalidasi cache navigasi tenant setelah perubahan.
5. Kembalikan langganan yang dibuat/diperbarui.

Dengan aturan ini:

- Ganti paket dari Pro ke Basic lalu membuat langganan baru Basic dan menandai
  Pro `cancelled` (kompatibel dengan perilaku tes yang ada).
- Mengubah masa berlaku/auto-renew langganan Pro yang sama tidak membuat baris
  baru.
- Membatalkan atau mengkedaluwarsakan langganan paket yang sama menutup baris
  terbuka di tempat.
- Mengaktifkan kembali tenant yang langganannya sudah `expired`/`cancelled`
  membuat baris penerus karena tidak ada baris terbuka.

`tenant_review()` tetap memakai modal tinjau yang ada, tetapi persetujuan tenant
memakai aturan langganan yang sama:

- Bila keputusan `active` dan paket dipilih:
  - Tidak ada langganan terbuka → buat langganan baru lewat
    `change_subscription(..., status=trialing, expires_at=None, auto_renew=False)`
    sehingga perilaku persetujuan awal tetap `trialing` dan tes yang ada tetap
    berlaku.
  - Langganan terbuka dengan paket sama → biarkan baris itu apa adanya; jangan
    reset `started_at`, `expires_at`, atau `auto_renew`.
  - Langganan terbuka dengan paket berbeda → panggil `change_subscription()`
    dengan paket baru serta `status`, `expires_at`, dan `auto_renew` yang
    diwarisi dari langganan terbuka saat ini, sehingga riwayat paket tetap
    terbentuk tanpa mengubah masa berlaku/perpanjangan otomatis.
- Keputusan selain `active` tidak menyentuh paket langganan, sesuai perilaku
  sekarang.

`expire_due_subscriptions(now=None, *, tenant=None)`:

- `now` default `timezone.now()`.
- Cari `Subscription` dengan status di `OPEN_SUBSCRIPTION_STATUSES`,
  `expires_at` tidak null, dan `expires_at <= now`; opsional dibatasi satu
  tenant.
- Untuk tiap baris: `status = expired`, simpan dengan `save(update_fields=["status", "updated_at"])`
  agar sinyal audit mencatat perubahan.
- Invalidasi cache navigasi semua tenant terdampak.
- Idempoten; mengembalikan jumlah baris yang diubah.
- Tidak memproses `TenantFeatureAddon`; gating add-on sudah memeriksa `ends_at`.

### Management command `expire_subscriptions`

Lokasi: `tenancy/management/commands/expire_subscriptions.py`.

- Tanpa argumen: memanggil service dan mencetak jumlah langganan yang ditandai
  kedaluwarsa.
- Opsi `--dry-run`: menghitung kandidat tanpa mengubah data dan mencetak jumlah
  kandidat.
- Dipakai penjadwal/cron eksternal; command tidak membuat jadwal sendiri.

## Form

Lokasi: `tenancy/forms.py`.

### `SubscriptionForm`

Form biasa (bukan ModelForm) dengan field:

- `plan`: `ModelChoiceField` dari `Plan` aktif, wajib.
- `status`: pilihan `Subscription.Status.choices`, wajib.
- `expires_at`: `DateField(required=False)` dengan `DateInput(type="date")`.
- `auto_renew`: `BooleanField(required=False)`.

Inisialisasi menerima `subscription=None`:

- Initial mengambil dari langganan terbuka terbaru; bila tidak ada, dari
  langganan terbaru; bila belum ada langganan, `plan` kosong dan `status`
  default `active`.
- `expires_at` diisi tanggal lokal dari `subscription.expires_at`.
- `clean_expires_at()` mengubah tanggal menjadi datetime akhir hari lokal.
- `clean()` memvalidasi aturan tanggal di atas; untuk menentukan tanggal mulai
  pembanding, form memeriksa apakah paket terpilih sama dengan paket langganan
  terbuka terbaru (baris itu akan diperbarui) atau bukan (baris baru akan
  dibuat).

`style_fields(form)` dipakai agar tampilan konsisten.

### `AddonGrantForm`

Form biasa dengan field:

- `is_enabled`: boolean (checkbox) label aktif.
- `starts_at`: `DateField` wajib, `DateInput(type="date")`.
- `ends_at`: `DateField(required=False)`, `DateInput(type="date")`.
- `price`: `DecimalField(min_value=0, max_digits=15, decimal_places=2, initial=0)`.

Inisialisasi menerima `grant=None`:

- Bila grant ada, initial dari grant: tanggal lokal `starts_at`/`ends_at`,
  `is_enabled`, `price`.
- Bila belum ada, initial `starts_at` = hari ini lokal, `is_enabled=True`,
  `price=0`.
- `clean()` memvalidasi `ends_at >= starts_at` dan mengubah tanggal menjadi
  datetime awal/akhir hari lokal untuk disimpan.

## View dan URL

Semua view tetap memakai `_staff_required`.

### URL baru

`platform/tenants/<int:tenant_id>/` → `views.tenant_detail`, nama route
`tenant-detail`.

### `tenant_admin`

- Memanggil `expire_due_subscriptions()` sebelum menyusun konteks.
- `_tenant_admin_context` memakai prefetch `subscriptions__plan`; tiap tenant
  mendapat:
  - `latest_subscription` (dari properti model) untuk nama paket/status terbaru
    yang ditampilkan.
  - `current_plan` dari langganan terbuka terbaru bila ada, fallback paket
    langganan terbaru.
  - `subscription_form` berisi `SubscriptionForm(subscription=...)` dengan
    `auto_id` unik per tenant.
- Metrik signal strip: total tenant, tenant aktif, menunggu tinjauan, segera
  kedaluwarsa, dan add-on aktif.
  - "Segera kedaluwarsa" menghitung **tenant** berstatus `active` yang memiliki
    langganan terbuka (`active`/`trialing`/`past_due`) dengan `expires_at`
    lebih besar dari sekarang dan kurang dari atau sama dengan 30 hari ke depan.
    Tenant `pending`/`suspended`/`rejected`/`archived` tidak dihitung, dan
    langganan yang sudah lewat tanggal sudah ditandai `expired` oleh service
    sebelum metrik dihitung.
- Modal ubah langganan dirender untuk tenant berstatus aktif, memakai field
  `subscription_form` (paket, status, tanggal kedaluwarsa, auto-renew).

### `tenant_detail`

- Memanggil `expire_due_subscriptions()` sebelum membaca data.
- Mengambil tenant dengan prefetch langganan+paket, add-on+fitur+induk,
  keanggotaan+pengguna, dan 10 catatan `TenantAuditLog` terbaru berdasarkan
  `tenant_key`.
- Data yang ditampilkan:
  - Header: nama, slug, status tenant, tombol `Kelola add-on` dan
    `Kembali ke Admin Tenant`.
  - Signal strip: status tenant, paket terbaru, tanggal kedaluwarsa langganan
    terbaru (atau "Tanpa batas"), jumlah add-on aktif.
  - Profil dan kontak: email, telepon, alamat, pemilik, email pemilik, status
    verifikasi email, tanggal dibuat, keputusan tinjauan (status, catatan,
    peninjau, waktu).
  - Riwayat langganan: tabel semua langganan (paket, status, mulai, kedaluwarsa,
    auto-renew, dibuat) urut terbaru.
  - Add-on tenant: tabel fitur, status efektif, mulai, berakhir, harga.
  - Anggota: tabel nama/email, peran, aktif, bergabung.
  - Audit terbaru: 10 catatan (waktu, pelaku, aksi, objek, sumber).
- Hanya baca; perubahan tetap melalui modal/aksi yang sudah ada di daftar tenant
  dan halaman add-on.

### `subscription_update`

- Menerima POST, membangun `SubscriptionForm(request.POST, subscription=...)`.
- Bila valid, memanggil `change_subscription()` lalu redirect `tenant-admin`
  dengan pesan sukses.
- Bila tidak valid, render ulang `tenants.html` dengan form error dan modal
  langganan tenant tersebut terbuka otomatis.
- Konteks `_tenant_admin_context` mendapat parameter tambahan
  `subscription_forms`, `open_modal="subscription"`, dan
  `subscription_tenant_id` agar pola error sama dengan modal tinjau/edit.

### `tenant_features`

- GET: memanggil `expire_due_subscriptions()`, membangun `AddonGrantForm` untuk
  setiap baris katalog berdasarkan grant yang ada.
- Setiap baris katalog menghitung status efektif:
  - `Aktif` bila `is_enabled` dan `starts_at <= now` dan (`ends_at` null atau
    `ends_at > now`).
  - `Terjadwal` bila `is_enabled` dan `starts_at > now`.
  - `Kedaluwarsa` bila `is_enabled` dan `ends_at <= now`.
  - `Nonaktif` bila tidak diaktifkan/tidak ada grant.
- POST: memvalidasi `AddonGrantForm` untuk fitur yang dipilih.
  - Bila valid: `update_or_create()` dengan `is_enabled`, `starts_at`,
    `ends_at`, `price` dari form (tidak lagi mereset `starts_at`), invalidasi
    cache menu, redirect ke halaman add-on.
  - Bila tidak valid: render ulang halaman dengan form error dan modal fitur
    tersebut terbuka otomatis.
- Filter pencarian tetap bekerja; pagination tetap memakai `paginate()`.

## Template dan Navigasi

- `tenancy/templates/tenancy/platform/tenants.html`:
  - Nama tenant menjadi tautan ke detail tenant.
  - Modal ubah paket memakai field `subscription_form`: paket, status langganan,
    tanggal kedaluwarsa, perpanjangan otomatis, pesan bantuan singkat bahwa
    ganti paket membuat riwayat baru dan masa berlaku memperbarui langganan aktif.
  - Kolom paket menampilkan paket/status terbaru, termasuk bila sudah
    kedaluwarsa/dibatalkan, serta tanggal kedaluwarsa bila ada.
  - Menambah metrik segera kedaluwarsa.
- `tenancy/templates/tenancy/platform/tenant_detail.html` (baru):
  - Mengikuti pola halaman platform lain: `page_header`, `module_tabs`,
    `signal-strip`, panel/table, `status_badge`, `empty_state`, `record-table`
    dengan `data-label`, footer.
- `tenancy/templates/tenancy/platform/tenant_features.html`:
  - Modal add-on memakai field form lengkap dan menampilkan error.
  - Tabel menampilkan status efektif, mulai, berakhir, dan harga.
  - Tombol modal menyesuaikan status grant.
- `tenancy/templates/tenancy/partials/module_tabs.html`:
  - Tab Admin Tenant aktif juga untuk route `tenant-detail`.
- `tenancy/context_processors.py`:
  - `PLATFORM_ACTIVE_URLS` mencakup `tenant-detail`.

Tidak ada perubahan CSS/JS. Template detail dan perubahan template tetap lolos
aturan tanpa warna hardcoded, `status_badge`, dan `record-table`.

## Pengujian

Semua tes baru ditulis gagal lebih dulu sebelum implementasi (TDD). Cakupan:

1. **Kedaluwarsa otomatis**
   - `expire_due_subscriptions()` menandai `active`/`trialing`/`past_due` yang
     lewat tanggal menjadi `expired`; tidak menyentuh yang belum lewat, tanpa
     tanggal kedaluwarsa, atau sudah `cancelled`.
   - Audit `TenantAuditLog` mencatat perubahan status; cache navigasi tenant
     diinvalidasi; idempoten.
   - Command `expire_subscriptions` dan `--dry-run` berperilaku benar.
2. **Siklus langganan**
   - Ganti paket menutup langganan lama dan membuat baris baru; riwayat
     menampilkan keduanya.
   - Ubah masa berlaku/auto-renew pada paket sama memperbarui baris yang sama.
   - Mengaktifkan kembali langganan yang sudah kedaluwarsa membuat baris baru.
   - Form menolak tanggal kedaluwarsa sebelum tanggal mulai atau tanggal lampau
     untuk status terbuka; tanggal disimpan sebagai akhir hari lokal.
   - Validasi error menampilkan modal kembali dengan pesan.
3. **Add-on**
   - Form menyimpan `starts_at`, `ends_at`, `price`, dan status; toggle tidak
     mengubah tanggal mulai.
   - Rentang tanggal terbalik ditolak.
   - Status efektif aktif/terjadwal/kedaluwarsa/nonaktif tampil benar;
     `feature_enabled()` mengikuti tanggal.
4. **Halaman detail tenant**
   - Hanya staf; non-staf diarahkan seperti halaman platform lain.
   - Menampilkan profil, ringkasan, riwayat langganan, add-on, anggota, dan audit
     terbaru; tenant tidak ada memberi 404.
   - Tenant list menautkan ke detail, menampilkan metrik segera kedaluwarsa, dan
     modal langganan memuat field baru.
5. **UI**
   - Halaman platform tetap merender tab/filter/header; tes komponen UI
     diperbarui untuk menyertakan `tenant_detail.html` pada pemeriksaan
     `record-table`, `status_badge`, dan tanpa warna hardcoded.

## Dokumentasi

Update `docs/STATUS.md`:

- Ringkasan administrasi platform menyebut siklus langganan (kedaluwarsa,
  auto-renew), add-on bertanggal/harga, halaman detail tenant, dan command
  `expire_subscriptions`.
- Bagian "Tahap berikutnya" menandai platform admin lanjutan selesai dan
  menunjuk tahap berikutnya (pelaporan lanjutan atau backend/API sesuai urutan
  roadmap).

## Serah Terima ke Perencana Implementasi

- Urutan pengerjaan yang wajar: service + command + tes → form + tes → view +
  template + tes → pembaruan tes UI/dokumentasi → verifikasi penuh.
- Semua pesan validasi, notifikasi, dan label UI berbahasa Indonesia.
- Jangan commit `.env` atau file yang tidak terkait; stage file secara eksplisit.
- Jangan merge/push tanpa izin pengguna.
