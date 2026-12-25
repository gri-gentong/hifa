# Portal Mitra dan Catatan Panen Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tenant mencatat panen minimal, menerbitkan penawaran ke buyer yang tertaut, buyer menerima notifikasi in-app dan mengirim permintaan, tenant menindaklanjuti permintaan di portal.

**Architecture:** App `portal/` memiliki permukaan mitra terpisah di `/portal/` dan halaman pengelolaan staf di `/portal/kelola/`. Catatan panen disimpan di app `production/`. Akses mitra berasal dari tautan aktif akun; akses staf dari `request.tenant` dan fitur `portal-customer`.

**Tech Stack:** Django 6.1, PostgreSQL, pytest, template Hifa Ledger, Tailwind.

**Spec:** `docs/superpowers/specs/2026-12-25-portal-mitra-design.md`

## Global Constraints

- Bahasa UI Indonesia.
- UI mengikuti Hifa Ledger: tanpa `metric-card`, tanpa `rounded-2xl`, tanpa warna status hardcoded; gunakan `status_badge`, ikon+label, nomor record monospace, angka tabular, teks minimal 12px, maksimal satu `.btn-primary` di luar modal.
- Jangan commit `.env` atau `template-impor-bahan.xlsx`.
- Perubahan CSS/template yang menambah kelas wajib menjalankan `npm run build:css`; naikkan `STATIC_VERSION` di `config/settings.py` dan `.env` lokal (jangan commit `.env`).
- Perintah verifikasi: `.venv/bin/pytest`, `.venv/bin/ruff check .`, `.venv/bin/python manage.py check`, `.venv/bin/python manage.py makemigrations --check --dry-run`.
- Test baru memakai `pytest.mark.django_db`; pertahankan cache clear fixture yang ada.
- Status penawaran: `draft`, `open`, `closed`. Status permintaan: `new`, `accepted`, `declined`, `completed`, `cancelled`. Peran tautan: `buyer`, `supplier`.
- Tidak boleh ada efek ke `SalesOrder`, tagihan, pembayaran, mutasi stok, atau jurnal.

## Review Focus

- Staf tenant A yang juga mitra di tenant B tidak boleh membawa `request.tenant` ke query portal.
- Satu akun dengan beberapa tautan buyer ke tenant yang sama hanya mendapat satu notifikasi per penawaran.
- ID record tenant lain pada form undangan, penawaran, atau permintaan harus ditolak.
- Tautan yang dicabut harus langsung memblokir detail penawaran/permintaan, termasuk lewat tautan notifikasi lama.
- Publikasi penawaran dan penerimaan undangan yang bersamaan tidak boleh menghasilkan data ganda.

---

### Task 1: Catatan panen minimal

**Files:**
- Modify: `production/models.py`
- Create: `production/harvest_forms.py`
- Create: `production/harvest_views.py`
- Modify: `production/urls.py`
- Modify: `tenancy/context_processors.py`
- Create: `production/templates/production/harvest_list.html`
- Create: `production/templates/production/harvest_form.html`
- Create: `production/tests/test_harvest.py`
- Create: migration in `production/migrations/`

**Interfaces:**
- Produces model `HarvestRecord`: `tenant`, `harvest_date`, `variety`, `quantity_kg`, `grade`, `notes`, `recorded_by`, `created_at`, `updated_at`.
- Produces URL names `production-harvest-list`, `production-harvest-create`, `production-harvest-update` at `/produksi/panen/`.
- Produces `production/harvest_forms.py::HarvestRecordForm(tenant=..., instance=...)`.

- [ ] Tulis tes gagal untuk validasi kuantitas positif, varietas harus milik tenant, akses fitur `mushroom-harvest`, peran tulis owner/admin/manajer, daftar/tambah/ubah, dan tidak adanya mutasi stok/jurnal.
- [ ] Jalankan tes baru dan pastikan gagal karena model/view belum ada.
- [ ] Implementasikan `HarvestRecord`, form, view, URL, template, dan item navigasi Catatan Panen di grup Produksi. Daftarkan `mushroom-harvest` pada `NAV_ROUTE_MAP` dan tangani menu di `build_nav_groups`.
- [ ] Buat migrasi dengan `.venv/bin/python manage.py makemigrations production`.
- [ ] Jalankan tes terkait, ruff, dan Django check.
- [ ] Commit perubahan Task 1.

### Task 2: Akun mitra, tautan, undangan, dan penerimaan

**Files:**
- Modify: `portal/models.py`
- Create: `portal/migrations/0001_initial.py`
- Create: `portal/partners.py`
- Create: `portal/forms.py`
- Create: `portal/urls.py`
- Create: `portal/views/__init__.py`
- Create: `portal/views/invitations.py`
- Modify: `config/urls.py`
- Create: `portal/templates/portal/invitation.html`
- Create: `portal/templates/portal/invitation_invalid.html`
- Create: `portal/templates/portal/invitation_register.html`
- Create: `portal/templates/portal/emails/partner_invitation.txt`
- Create: `portal/tests/conftest.py`
- Create: `portal/tests/test_partners.py`

**Interfaces:**
- Models `PortalAccount(user, display_name, created_at, updated_at)`, `PartnerLink(tenant, account, role, customer, supplier, is_active, accepted_at, revoked_at, created_at, updated_at)`, `PartnerInvitation(tenant, role, customer, supplier, email, token, status, expires_at, accepted_at, accepted_by, invited_by, created_at)`.
- `portal/partners.py`:
  - `invite_partner(*, tenant, role, customer=None, supplier=None, email, invited_by, accept_url) -> PartnerInvitation`
  - `resend_partner_invitation(invitation, *, accept_url) -> PartnerInvitation`
  - `cancel_partner_invitation(invitation) -> PartnerInvitation`
  - `accept_partner_invitation(*, token, user, display_name="") -> PartnerLink`
  - `revoke_partner_link(link) -> PartnerLink`
  - `reactivate_partner_link(link) -> PartnerLink`
- URL `portal-invitation` di `/portal/undangan/<uuid:token>/`.
- Form akun baru `PartnerRegistrationForm` (nama tampilan dan kata sandi).

- [ ] Tulis tes gagal: undangan buyer/supplier, email dinormalisasi, record tenant lain ditolak, akun baru dan akun lama menerima, email berbeda ditolak, token kedaluwarsa/dibatalkan ditolak, penerimaan ganda tidak membuat tautan ganda, tautan dicabut lalu diundang ulang mengaktifkan tautan lama.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan model, constraint peran-record, layanan, form, view penerimaan, UUID token, email undangan, dan URL.
- [ ] Buat migrasi `portal`.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 2.

### Task 3: Pengelolaan mitra di sisi tenant

**Files:**
- Create: `portal/access.py`
- Create: `portal/views/common.py`
- Create: `portal/views/manage.py`
- Modify: `portal/forms.py`
- Modify: `portal/urls.py`
- Modify: `tenancy/context_processors.py`
- Create: `portal/templates/portal/manage/home.html`
- Create: `portal/templates/portal/manage/partners.html`
- Create: `portal/templates/portal/manage/partner_invite.html`
- Create: `portal/templates/portal/manage/_subnav.html`
- Create: `portal/tests/test_manage_partners.py`

**Interfaces:**
- `portal/access.py::portal_manage_required` (anggota tenant + fitur `portal-customer`) dan `portal_manage_write_required` (owner/admin/manajer).
- `portal/forms.py::PartnerInviteForm(tenant=..., data=...)`.
- URL names: `portal-manage-home`, `portal-manage-partner-list`, `portal-manage-partner-invite`, `portal-manage-partner-invite-cancel`, `portal-manage-partner-invite-resend`, `portal-manage-partner-revoke`, `portal-manage-partner-reactivate` di bawah `/portal/kelola/`.
- `portal/views/common.py::manage_context(request, **extra)` menambahkan `page_title`, `portal_manage_tab`, `new_request_count` (0 bila belum ada model permintaan).

- [ ] Tulis tes gagal: halaman hanya untuk anggota tenant dengan fitur aktif, aksi tulis menolak operator/viewer, owner/admin/manajer bisa, daftar hanya tenant aktif, undangan record tenant lain ditolak, nomor record dan status memakai komponen Hifa.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan decorator akses, form undangan, view daftar/undang/batalkan/kirim ulang/cabut/aktifkan, URL, template, dan menu Portal Mitra di sidebar workspace.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 3.

### Task 4: Ruang mitra dan notifikasi

**Files:**
- Modify: `portal/models.py`
- Modify: `portal/access.py`
- Create: `portal/notifications.py`
- Create: `portal/views/partner.py`
- Modify: `portal/urls.py`
- Create: `portal/templates/portal/base.html`
- Create: `portal/templates/portal/home.html`
- Create: `portal/templates/portal/notifications.html`
- Create: `portal/templates/portal/no_access.html`
- Create: `portal/tests/test_partner_portal.py`

**Interfaces:**
- Model `PortalNotification(account, tenant, kind, title, message, offer, request, read_at, created_at)` dengan `Kind.OFFER_PUBLISHED` dan `Kind.REQUEST_STATUS`.
- `portal/access.py::portal_account_required`.
- `portal/notifications.py`:
  - `create_notification(*, account, tenant, kind, title, message, offer=None, request=None) -> PortalNotification`
  - `mark_notification_read(notification, *, account) -> PortalNotification`
  - `unread_notification_count(account) -> int`
- URL names `portal-home`, `portal-notification-list`, `portal-notification-read` di `/portal/`.

- [ ] Tulis tes gagal: pengguna tanpa akun mitra ditolak, akun aktif melihat tenant dan peran, tautan nonaktif tidak tampil, notifikasi hanya milik sendiri, tandai dibaca hanya pemilik, staf tenant A yang mitra di tenant B tidak melihat data tenant A.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan model notifikasi, layanan, decorator akun, shell portal terpisah, halaman awal, daftar notifikasi, dan aksi tandai dibaca.
- [ ] Buat migrasi tambahan `portal`.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 4.

### Task 5: Penawaran — model dan layanan

**Files:**
- Modify: `portal/models.py`
- Create: `portal/offers.py`
- Create: migration in `portal/migrations/`
- Create: `portal/tests/test_offer_services.py`

**Interfaces:**
- Model `PortalOffer(tenant, harvest, offered_quantity_kg, price_per_kg, available_from, available_until, notes, status, created_by, created_at, updated_at, published_at, closed_at)`.
- Constraint satu penawaran `open` per `harvest`.
- `portal/offers.py`:
  - `create_offer(*, tenant, harvest, offered_quantity_kg, price_per_kg, available_from=None, available_until=None, notes="", actor=None) -> PortalOffer`
  - `update_offer(offer, *, offered_quantity_kg, price_per_kg, available_from=None, available_until=None, notes="") -> PortalOffer`
  - `publish_offer(offer, *, actor=None) -> PortalOffer`
  - `close_offer(offer, *, actor=None) -> PortalOffer`
  - `buyer_visible_offers(account) -> QuerySet[PortalOffer]` (status `open` dan `closed`, hanya tenant dengan tautan buyer aktif)
- Notifikasi publikasi per akun buyer unik.

- [ ] Tulis tes gagal: kuantitas/harga positif, kuantitas <= panen, harvest tenant lain ditolak, satu penawaran terbuka per panen, publikasi membuat satu notifikasi per akun walau tautan ganda, draf tidak terlihat buyer, tenant tanpa tautan buyer tidak menerima notifikasi.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan model, layanan, transaksi/lock, dan constraint.
- [ ] Buat migrasi `portal`.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 5.

### Task 6: UI penawaran staf dan buyer

**Files:**
- Modify: `portal/forms.py`
- Modify: `portal/views/manage.py`
- Modify: `portal/views/partner.py`
- Modify: `portal/urls.py`
- Modify: `production/harvest_forms.py`
- Modify: `portal/templates/portal/manage/_subnav.html`
- Create: `portal/templates/portal/manage/offers.html`
- Create: `portal/templates/portal/manage/offer_form.html`
- Create: `portal/templates/portal/offer_list.html`
- Create: `portal/templates/portal/offer_detail.html`
- Create: `portal/tests/test_offer_views.py`

**Interfaces:**
- Form `OfferForm(tenant=..., instance=...)`.
- URL names: `portal-manage-offer-list`, `portal-manage-offer-create`, `portal-manage-offer-update`, `portal-manage-offer-publish`, `portal-manage-offer-close`, `portal-offer-list`, `portal-offer-detail`.
- `HarvestRecordForm.clean` menolak perubahan tanggal/varietas/kuantitas bila ada penawaran `open` untuk panen itu.

- [ ] Tulis tes gagal: staf hanya bisa membuat dari panen tenant sendiri, publikasi lewat POST, penutupan lewat POST, penawaran draf/tenant lain tidak bisa dibuka buyer lewat ID, buyer hanya melihat tenant dengan tautan buyer aktif, form panen terkunci saat penawaran terbuka.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan form, view, URL, template daftar/detail/form, dan aksi terbitkan/tutup.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 6.

### Task 7: Permintaan — model dan layanan

**Files:**
- Modify: `portal/models.py`
- Create: `portal/requests.py`
- Create: migration in `portal/migrations/`
- Create: `portal/tests/test_request_services.py`

**Interfaces:**
- Model `PortalRequest(offer, tenant, buyer_link, quantity_kg, message, status, responded_by, responded_at, created_at, updated_at)`.
- `portal/requests.py`:
  - `submit_request(*, offer, buyer_link, quantity_kg, message="", actor=None) -> PortalRequest`
  - `accept_request(request_item, *, actor) -> PortalRequest`
  - `decline_request(request_item, *, actor) -> PortalRequest`
  - `complete_request(request_item, *, actor) -> PortalRequest`
  - `cancel_request(request_item, *, actor) -> PortalRequest`
- Transisi oleh tenant membuat notifikasi `REQUEST_STATUS` ke akun buyer.

- [ ] Tulis tes gagal: hanya tautan buyer aktif tenant yang sama, penawaran harus `open`, kuantitas <= penawaran, transisi sah, transisi terlarang ditolak, buyer lain tidak bisa membatalkan, tenant lain tidak bisa memproses, tidak ada `SalesOrder`/mutasi/jurnal.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan model, layanan transisi, lock baris, dan notifikasi.
- [ ] Buat migrasi `portal`.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 7.

### Task 8: UI permintaan buyer dan antrean tenant

**Files:**
- Modify: `portal/forms.py`
- Modify: `portal/views/partner.py`
- Modify: `portal/views/manage.py`
- Modify: `portal/urls.py`
- Modify: `portal/templates/portal/offer_detail.html`
- Modify: `portal/templates/portal/manage/_subnav.html`
- Create: `portal/templates/portal/request_list.html`
- Create: `portal/templates/portal/request_detail.html`
- Create: `portal/templates/portal/manage/requests.html`
- Create: `portal/templates/portal/manage/request_detail.html`
- Create: `portal/tests/test_request_views.py`

**Interfaces:**
- Form `RequestForm` (kuantitas, pesan).
- URL names: `portal-request-list`, `portal-request-detail`, `portal-request-cancel`, `portal-manage-request-list`, `portal-manage-request-detail`, `portal-manage-request-accept`, `portal-manage-request-decline`, `portal-manage-request-complete`.
- `manage_context` mengisi `new_request_count` dari permintaan `new` tenant aktif.
- View buyer menetapkan `buyer_link` dari tautan buyer aktif pertama akun pada tenant penawaran.

- [ ] Tulis tes gagal: buyer mengirim dari penawaran terbuka, penawaran tertutup menolak, daftar/detail hanya milik akun sendiri, batal hanya pada status yang sah, tenant melihat antrean tenant sendiri dan jumlah baru, aksi menerima/menolak/menyelesaikan, notifikasi muncul di buyer.
- [ ] Jalankan tes dan pastikan gagal.
- [ ] Implementasikan form, view buyer/staf, URL, template, dan badge jumlah permintaan baru di submenu Portal.
- [ ] Jalankan tes, ruff, check.
- [ ] Commit perubahan Task 8.

### Task 9: Integrasi akhir, alur penuh, dan dokumentasi

**Files:**
- Modify: `docs/STATUS.md`
- Modify: `tenancy/context_processors.py` (bila penyorotan/penempatan menu belum lengkap)
- Create: `portal/tests/test_portal_flow.py`
- Modify: `static/css/app.css` bila hasil build berubah
- Modify: `config/settings.py` untuk `STATIC_VERSION`

**Interfaces:**
- Tidak ada antarmuka baru; memverifikasi alur dari Task 1–8.

- [ ] Tulis tes alur penuh: catat panen → undang buyer → buyer menerima → terbitkan penawaran → buyer melihat notifikasi → buyer meminta → tenant menerima → buyer mendapat notifikasi.
- [ ] Jalankan tes alur penuh dan seluruh tes portal/production/tenancy terkait.
- [ ] Perbarui `docs/STATUS.md`.
- [ ] Jalankan `npm run build:css`; bila `static/css/app.css` berubah, naikkan `STATIC_VERSION` di `config/settings.py` dan `.env` lokal tanpa meng-commit `.env`.
- [ ] Jalankan `.venv/bin/pytest`, `.venv/bin/ruff check .`, `.venv/bin/python manage.py check`, `.venv/bin/python manage.py makemigrations --check --dry-run`.
- [ ] Commit perubahan Task 9.
