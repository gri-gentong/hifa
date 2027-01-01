# Sub-fase Backend DRY — Konsolidasi Duplikasi Helper (Desain)

Tanggal: 2027-01-01
Branch target: `feat/backend-dry` (dari `main` @ `f36724c`)
Acuan: `docs/STATUS.md` item 10 ("Sisa: backend DRY/API"), spec Fase 2 langkah 5
("konsolidasi query/service berulang antarmodul"). Bagian API `/api/v1/` BUKAN
cakupan dokumen ini.

## Intent dan mengapa

Fase UI/UX 0–2 sudah selesai dan ter-merge. Sisa yang disepakati sebelum backend/API
adalah konsolidasi duplikasi logika backend antarmodul (DRY). Recon menemukan
helper yang disalin-paste lintas app dengan badan identik atau nyaris identik.
Konsolidasi mengurangi titik perubahan ganda dan risiko drift, tanpa mengubah
perilaku.

## Tujuan

1. Gabungkan helper yang benar-benar duplikat ke modul bersama yang teruji.
2. Perilaku 100% sama: pesan error, semantik validasi, urutan locking, dan
   hasil fungsi tidak berubah.
3. Suite existing menjadi jaring pengaman; helper baru punya tes langsung.

## Non-goals

- API `/api/v1/` per modul (fase terpisah).
- Perubahan aturan bisnis, URL, CSRF, validasi server, hak akses.
- Konsolidasi yang mengubah semantik validasi antar-modul (lihat exclusions).
- Redesign struktur app atau pemindahan kode antar-app.

## Constraints

- `core/` saat ini bebas Django (hanya util murni + openpyxl). Helper yang
  butuh Django utility (`django.core.paginator`) boleh masuk `core/`; helper
  yang butuh model app (`tenancy.models.Tenant`) TIDAK masuk `core/` — taruh
  di `tenancy/services.py` (konsep tenant = domain tenancy; mencegah
  dependensi core→app dan lingkaran import, karena `tenancy` sudah mengimpor
  `core.angka` satu arah).
- Pesan error dipertahankan verbatim (user-visible).
- TDD: tes helper baru gagal dulu; commit per keluarga.
- Verifikasi: `pytest` penuh, `ruff check` file berubah.

## Hasil recon: keluarga duplikat dan keputusan

### DIGABUNGKAN

**1. `_paginate` — 5 salinan badan identik.**
`hr/views.py:53`, `iot/views.py:70`, `inventory/views.py:106`,
`production/views.py:279`, `sales/views.py:187`. Semua
`Paginator(...).get_page(request.GET.get("page"))`; inventory punya varian
`parameter="page"` (nama parameter query sama). Default page_size: 25
(hr/iot/sales via PAGE_SIZE) vs 12 (inventory/production).
→ `core/pagination.py::paginate(items, request, *, page_size=12, parameter="page")`.
Setiap app mengganti definisi lokal dengan impor + panggilan eksplisit
(tanpa alias) agar satu sumber sejati.

**2. `_lock_tenant` — 5 salinan, 3 varian semantik.**
- `sales/services.py:103`: objek tenant → validasi pk → lock → return `tenant_id`.
- `sales/models.py:37`: `tenant_id` → validasi → lock (import lokal `Tenant`
  untuk hindari sirkular internal sales).
- `production/services.py:103`: objek tenant → lock TANPA validasi pk.
- `portal/offers.py:15`, `portal/requests.py:21`: `tenant_id` → lock → return
  objek `Tenant` (nilai balik tidak dipakai di semua call site).
→ `tenancy/services.py::lock_tenant(tenant)` (semantik sales/services: return
`tenant_id`) dan `tenancy/services.py::lock_tenant_by_id(tenant_id)` (semantik
portal/sales-models: return objek `Tenant`). Catatan perubahan kecil:
production mendapatkan validasi pk (sebelumnya `get(pk=None)` → `DoesNotExist`;
sesudah → `ValueError("Tenant wajib diisi.")` — hanya jalur degeneratif yang
tidak pernah terjadi dari entry point service). Import lokal sales/models
dihapus.

**3. `_decimal` — hanya pasangan yang identik byte-per-byte.**
`inventory/services.py:47` dan `pricing/services.py:17` identik:
`Decimal(str(value if value not in (None, "") else 0))`, cek `is_finite`,
pesan `f"Nilai {label} tidak valid."`.
→ `core/decimals.py::parse_decimal(value, label)` dengan semantik + pesan
verbatim. `_quantize` masing-masing app TETAP lokal (semantik berbeda:
inventory menolak desimal berlebih, pricing membulatkan ROUND_HALF_UP).

### TIDAK DIGABUNGKAN (dengan alasan)

- **`_decimal` varian lain** (`sales/services.py:70`, `production/services.py:59`,
  `finance/services.py:731`): semantik nilai-kosong dan bool berbeda
  (sales menolak kosong/bool dengan "wajib diisi"; production menerima bool
  sebagai 1; finance melempar `ValidationError` untuk form), plus `_quantize`
  inventory vs pricing berbeda. Menyatukan = parameterisasi semantik validasi;
  satu kesalahan wiring mengubah validasi server (constraint). Ditulis di sini
  sebagai catatan; unifikasi butuh keputusan produk per modul, bukan DRY murni.
- **`_base_context`** (`hr:44`, `iot:58`, `production:271`, `sales:179`):
  signature dan kunci konteks berbeda per app (role flag, fitur, mode operator).
  Bukan duplikat; memaksa = abstraksi paksa.
- **Decorator akses** (`hr_roles_required` vs `iot_roles_required` vs
  `finance_required` vs `inventory_manager_required` vs decorator tahap produksi):
  tumpukan decorator heterogen; `tenant_roles_required` di `tenancy/access.py`
  sudah menjadi sumber bersama untuk app yang memakainya.
- **`_form_errors`** (`iot/views.py:440`) dan **`_as_date`**
  (`sales/services.py:77`): salinan tunggal — bukan duplikasi.
- **Validator integer** (`_positive_int`, `_as_pk`, `_int_or_none`): semantik
  berbeda (raise vs return None vs opsional).

## Keputusan pembangun (sudah saya tetapkan, bisa dikoreksi)

- Penempatan: `core/pagination.py`, `core/decimals.py` (util murni),
  `tenancy/services.py` (locking — butuh `tenancy.models`).
- Panggilan: ganti seluruh call site dengan impor eksplisit (tanpa alias
  `_paginate` lokal) agar sumber tunggal terlihat di kode.
- Tes baru: `core/tests/test_pagination.py`, `core/tests/test_decimals.py`,
  `tenancy/tests/test_locking.py` (validasi + nilai balik; penguncian SQL
  dicakup tes service existing).
- Urutan commit: pagination → decimals → locking (masing-masing RED→GREEN→commit).

## Yang ditinggalkan untuk pembangun

- Daftar call site final per keluarga (hasil grep saat eksekusi).
- Penyesuaian import/ruff setelah penggantian.

## Catatan Verifikasi (2027-01-01)

- `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest -q` — seluruh suite lulus.
- `ruff check` seluruh direktori yang tersentuh — bersih; `manage.py check` tanpa isu.
- Call site yang diganti per keluarga:
  - `paginate`: 22 call site di 6 file (hr/views 3, hr/attendance_views 2,
    iot/views 3, inventory/views 4, production/views 5, sales/views 5);
    5 definisi lokal dihapus. Default page size dipertahankan: hr/iot/sales
    tetap 25 (`page_size=PAGE_SIZE` eksplisit), inventory/production tetap 12
    (default); `parameter="movement_page"` inventory dipertahankan.
  - `parse_decimal`: 3 call site (inventory/services 2, pricing/services 1);
    2 definisi identik dihapus; `_quantize` lokal tetap.
  - `lock_tenant`/`lock_tenant_by_id`: 33 call site di 5 file (sales/services
    12, sales/models 6, production/services 9, portal/offers 4,
    portal/requests 2); 5 definisi dihapus. Impor lokal `Tenant` di
    sales/models dihapus (impor modul-level `tenancy.services`).
- Perubahan jalur degeneratif yang terdokumentasi: `production._lock_tenant`
  kini tervalidasi (pk kosong → `ValueError("Tenant wajib diisi.")` alih-alih
  `DoesNotExist`); hanya terjadi bila service dipanggil tanpa tenant ber-pk —
  tidak terjadi dari entry point manapun.
- Tes baru: `core/tests/test_pagination.py` (4), `core/tests/test_decimals.py`
  (5), `tenancy/tests/test_locking.py` (3).
