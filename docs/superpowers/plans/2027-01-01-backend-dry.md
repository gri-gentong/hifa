# Sub-fase Backend DRY — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Konsolidasi helper backend yang benar-benar duplikat (`_paginate` ×5, `_decimal` pasangan identik, `_lock_tenant` ×5) ke modul bersama yang teruji, tanpa perubahan perilaku.

**Architecture:** Tiga helper baru: `core/pagination.py` (util murni + `django.core.paginator`), `core/decimals.py` (Decimal murni), dan dua fungsi locking di `tenancy/services.py` (butuh `tenancy.models`). Seluruh call site diganti ke impor eksplisit (tanpa alias); definisi lokal dihapus.

**Tech Stack:** Django 6, pytest-django, ruff.

**Spec:** `docs/superpowers/specs/2027-01-01-backend-dry-design.md`

## Global Constraints

- Perilaku 100% sama: pesan error verbatim, semantik validasi, urutan locking, nilai balik fungsi.
- Jangan mengubah aturan bisnis, URL, CSRF, validasi server, atau hak akses.
- `core/` tidak boleh mengimpor model app (hanya util Django seperti paginator); locking masuk `tenancy/services.py`.
- Tes: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest <path> -q`.
- Ruff: `.venv/bin/ruff check <file yang berubah>` — including F401 (impor tak terpakai) setelah definisi lokal dihapus.
- TDD: tes helper baru gagal dulu; commit per task.
- Branch: `feat/backend-dry` (sudah ada, dari `main` @ spec `a2b92d1`).

## Review Focus

1. **Default page size berubah diam-diam** — hr/iot/sales harus tetap 25 (`PAGE_SIZE`), inventory/production tetap 12. Dipatok Task 1: tes unit default=12 + langkah grep call site hr/iot/sales wajib membawa `page_size=PAGE_SIZE` + suite list app.
2. **Parameter query kustom inventory hilang** — `movement_page` (inventory/views.py:229) harus tetap bekerja. Dipatok Task 1: tes unit argumen `parameter`.
3. **Validasi locking longgar/ketat salah** — pk kosong harus `ValueError("Tenant wajib diisi.")` di kedua fungsi; production kini ikut tervalidasi (jalur degeneratif). Dipatok Task 3: tes `tenancy/tests/test_locking.py`.
4. **Semantik/pesan desimal berubah** — kosong→0, tidak valid→`f"Nilai {label} tidak valid."` verbatim, non-finite→pesan sama, bool→galat. Dipatok Task 2: tes `core/tests/test_decimals.py` dengan string pesan persis.
5. **Waktu impor sales/models berubah** — impor lokal `Tenant` dalam fungsi diganti impor modul-level `tenancy.services`. Dipatok Task 3: `manage.py check` + suite penuh (setiap tes mengimpor sales.models).

---

### Task 1: `core/pagination.py` + ganti `_paginate` di 5 app

**Files:**
- Create: `core/pagination.py`
- Create: `core/tests/test_pagination.py`
- Modify: `hr/views.py`, `hr/attendance_views.py`, `iot/views.py`, `inventory/views.py`, `production/views.py`, `sales/views.py`
- Test: `core/tests/test_pagination.py`

**Interfaces:**
- Consumes: tidak ada.
- Produces: `core.pagination.paginate(items, request, *, page_size=12, parameter="page") -> django.core.paginator.Page`. Task 2–3 tidak memakainya.

- [ ] **Step 1: Tulis tes yang gagal**

`core/tests/test_pagination.py`:

```python
"""Tes helper paginasi bersama."""

import pytest
from django.core.paginator import Page
from django.test import RequestFactory

from core.pagination import paginate


@pytest.fixture
def rf():
    return RequestFactory()


@pytest.fixture
def items():
    return list(range(30))


def test_paginate_memakai_default_12_dan_balik_page(rf, items):
    page = paginate(items, rf.get("/"))
    assert isinstance(page, Page)
    assert page.paginator.per_page == 12
    assert page.number == 1
    assert page.paginator.count == 30


def test_paginate_menghormati_page_size(rf, items):
    page = paginate(items, rf.get("/?page=2"), page_size=25)
    assert page.paginator.per_page == 25
    assert page.number == 2
    assert len(page.object_list) == 5


def test_paginate_menghormati_parameter_kustom(rf, items):
    page = paginate(items, rf.get("/?movement_page=2"), page_size=10, parameter="movement_page")
    assert page.number == 2
    assert len(page.object_list) == 10


def test_paginate_kosong(rf):
    page = paginate([], rf.get("/"))
    assert page.paginator.count == 0
    assert list(page.object_list) == []
```

- [ ] **Step 2: Jalankan tes, pastikan gagal**

Run: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest core/tests/test_pagination.py -q`
Expected: FAIL — `ModuleNotFoundError: No named module 'core.pagination'`.

- [ ] **Step 3: Implementasi `core/pagination.py`**

```python
"""Helper paginasi bersama lintas modul (satu-satunya sumber)."""

from django.core.paginator import Paginator


def paginate(items, request, *, page_size=12, parameter="page"):
    """Halamin `items` berdasarkan `?parameter` di query string request."""
    return Paginator(items, page_size).get_page(request.GET.get(parameter))
```

- [ ] **Step 4: Jalankan tes sampai lulus**

Run: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest core/tests/test_pagination.py -q`
Expected: PASS (4 tes).

- [ ] **Step 5: Ganti call site per app**

Urutan dan aturan (tanpa alias; hapus definisi lokal + impor `Paginator` yang jadi tak terpakai — ruff F401 memverifikasi):

- `hr/views.py`: hapus `_paginate` (baris ±53); tambah `from core.pagination import paginate`; 3 call site `_paginate(x, request)` → `paginate(x, request, page_size=PAGE_SIZE)` (konstanta `PAGE_SIZE = 25` tetap di file).
- `hr/attendance_views.py`: ubah `from .views import _base_context, _paginate` → `from .views import _base_context` + `from core.pagination import paginate` + `from .views import PAGE_SIZE`; 2 call site (±341, ±646) → `paginate(..., page_size=PAGE_SIZE)`.
- `iot/views.py`: hapus `_paginate` (±70); impor `paginate`; 3 call site → `paginate(..., page_size=PAGE_SIZE)`.
- `inventory/views.py`: hapus `_paginate` (±106) + impor `Paginator` bila tak terpakai; impor `paginate`; call site tetap (`196`, `586`, `707` default; `229` tetap `page_size=10, parameter="movement_page"` — nama argumen identik).
- `production/views.py`: hapus `_paginate` (±279); impor `paginate`; 5 call site apa adanya (default 12 sama dengan sebelumnya).
- `sales/views.py`: hapus `_paginate` (±187); impor `paginate`; 5 call site → `paginate(..., page_size=PAGE_SIZE)`.

Verifikasi nol sisa: `grep -rn "_paginate" --include='*.py' hr/ iot/ inventory/ production/ sales/` harus kosong.

- [ ] **Step 6: Jalankan suite app + ruff**

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest core/tests hr/tests iot/tests inventory/tests production/tests sales/tests -q
.venv/bin/ruff check core/pagination.py core/tests/test_pagination.py hr/ iot/ inventory/ production/ sales/
```

Expected: semua lulus; ruff bersih.

- [ ] **Step 7: Commit**

```bash
git add core/pagination.py core/tests/test_pagination.py hr/ iot/ inventory/ production/ sales/
git commit -m "refactor(backend): gabung _paginate lima app ke core.pagination"
```

---

### Task 2: `core/decimals.py` + ganti pasangan `_decimal` identik

**Files:**
- Create: `core/decimals.py`
- Create: `core/tests/test_decimals.py`
- Modify: `inventory/services.py`, `pricing/services.py`
- Test: `core/tests/test_decimals.py`

**Interfaces:**
- Consumes: tidak ada.
- Produces: `core.decimals.parse_decimal(value, label) -> Decimal` — `None`/`""` → `Decimal(0)`; selain itu `Decimal(str(value))`; galat → `ValueError(f"Nilai {label} tidak valid.")` (termasuk non-finite dan bool).

- [ ] **Step 1: Tulis tes yang gagal**

`core/tests/test_decimals.py`:

```python
"""Tes helper desimal bersama (semantik inventory/pricing, pesan verbatim)."""

from decimal import Decimal

import pytest

from core.decimals import parse_decimal


def test_kosong_jadi_nol():
    assert parse_decimal(None, "jumlah") == Decimal("0")
    assert parse_decimal("", "jumlah") == Decimal("0")


def test_string_desimal_diterima():
    assert parse_decimal("5000.5", "jumlah") == Decimal("5000.5")
    assert parse_decimal(Decimal("3"), "jumlah") == Decimal("3")


def test_nilai_tidak_valid_pesan_verbatim():
    with pytest.raises(ValueError) as exc:
        parse_decimal("abc", "jumlah")
    assert str(exc.value) == "Nilai jumlah tidak valid."


def test_non_finite_ditolak():
    with pytest.raises(ValueError) as exc:
        parse_decimal(Decimal("Infinity"), "jumlah")
    assert str(exc.value) == "Nilai jumlah tidak valid."


def test_bool_ditolak():
    with pytest.raises(ValueError):
        parse_decimal(True, "jumlah")
```

- [ ] **Step 2: Jalankan tes, pastikan gagal**

Run: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest core/tests/test_decimals.py -q`
Expected: FAIL — modul belum ada.

- [ ] **Step 3: Implementasi `core/decimals.py`**

Salin persis badan `_decimal` yang ada di `inventory/services.py:47-55` (identik dengan `pricing/services.py:17-25`) menjadi `parse_decimal(value, label)`; jangan mengubah pesan atau alur `str()`/`is_finite`.

- [ ] **Step 4: Jalankan tes sampai lulus**

Run: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest core/tests/test_decimals.py -q`
Expected: PASS (5 tes).

- [ ] **Step 5: Ganti call site**

- `inventory/services.py`: hapus definisi `_decimal` (±47-55); `from core.decimals import parse_decimal`; ganti pemanggilan `59` (dalam `_quantize`) dan `697` (`extra_cost = _decimal(extra_cost, "biaya tambahan")`) → `parse_decimal(...)`; hapus `InvalidOperation` dari impor `decimal` bila ruff menandainya tak terpakai (`ROUND_HALF_UP`/`Decimal` masih dipakai).
- `pricing/services.py`: hapus definisi `_decimal` (±17-25); impor `parse_decimal`; ganti pemanggilan `29` (dalam `_quantize`); rapikan impor `decimal` sesuai ruff.
- JANGAN menyentuh `_quantize` di kedua file (semantik berbeda: inventory menolak desimal berlebih, pricing membulatkan).
- JANGAN menyentuh `_decimal` sales/production/finance (varian semantik berbeda — lihat spec).

- [ ] **Step 6: Jalankan suite + ruff**

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest core/tests inventory/tests pricing/tests -q
.venv/bin/ruff check core/decimals.py core/tests/test_decimals.py inventory/services.py pricing/services.py
```

- [ ] **Step 7: Commit**

```bash
git add core/decimals.py core/tests/test_decimals.py inventory/services.py pricing/services.py
git commit -m "refactor(backend): gabung _decimal identik inventory/pricing ke core.decimals"
```

---

### Task 3: Locking tenant di `tenancy/services.py` + ganti `_lock_tenant` ×5

**Files:**
- Create: `tenancy/tests/test_locking.py`
- Modify: `tenancy/services.py`, `sales/models.py`, `sales/services.py`, `production/services.py`, `portal/offers.py`, `portal/requests.py`
- Test: `tenancy/tests/test_locking.py`

**Interfaces:**
- Consumes: `tenancy.models.Tenant` (tambah `Tenant` ke impor `from .models import ...` di `tenancy/services.py`).
- Produces:
  - `tenancy.services.lock_tenant(tenant) -> tenant_id` — validasi pk (`ValueError("Tenant wajib diisi.")` bila kosong), `select_for_update(of=("self",))`, kembalikan `tenant_id`.
  - `tenancy.services.lock_tenant_by_id(tenant_id) -> Tenant` — validasi id, kembalikan objek `Tenant`.

- [ ] **Step 1: Tulis tes yang gagal**

`tenancy/tests/test_locking.py` (fixture `tenant` sudah ada di `tenancy/tests/conftest.py:56`):

```python
"""Tes helper locking tenant bersama."""

import pytest

from tenancy.services import lock_tenant, lock_tenant_by_id

pytestmark = pytest.mark.django_db


def test_lock_tenant_kembalikan_id_dan_objek(tenant):
    locked_id = lock_tenant(tenant)
    assert locked_id == tenant.pk
    locked = lock_tenant_by_id(tenant.pk)
    assert locked.pk == tenant.pk


def test_lock_tenant_pk_kosong_meleempar(tenant):
    tenant.pk = None
    with pytest.raises(ValueError) as exc:
        lock_tenant(tenant)
    assert str(exc.value) == "Tenant wajib diisi."


def test_lock_tenant_by_id_kosong_meleempar():
    with pytest.raises(ValueError) as exc:
        lock_tenant_by_id(None)
    assert str(exc.value) == "Tenant wajib diisi."
```

- [ ] **Step 2: Jalankan tes, pastikan gagal**

Run: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest tenancy/tests/test_locking.py -q`
Expected: FAIL — `ImportError: cannot import name 'lock_tenant'`.

- [ ] **Step 3: Implementasi di `tenancy/services.py`**

Tambahkan `Tenant` ke impor `.models`; tambahkan kedua fungsi di bagian util akhir file:

```python
def lock_tenant(tenant):
    """Kunci baris tenant; kembalikan tenant_id."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    Tenant.objects.select_for_update(of=("self",)).get(pk=tenant_id)
    return tenant_id


def lock_tenant_by_id(tenant_id):
    """Kunci baris tenant berdasarkan id; kembalikan objek Tenant."""
    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    return Tenant.objects.select_for_update(of=("self",)).get(pk=tenant_id)
```

- [ ] **Step 4: Jalankan tes sampai lulus**

Run: `DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest tenancy/tests/test_locking.py -q`
Expected: PASS (3 tes).

- [ ] **Step 5: Ganti call site per file**

- `sales/services.py` (12 call site): hapus definisi `_lock_tenant` (±103); `from tenancy.services import lock_tenant`; semua `_lock_tenant(tenant)` → `lock_tenant(tenant)` (nilai balik `tenant_id` — semantik sama).
- `sales/models.py` (6 call site): hapus definisi `_lock_tenant` (±37-42, termasuk impor lokal `from tenancy.models import Tenant`); `from tenancy.services import lock_tenant_by_id`; `_lock_tenant(tenant_id)` → `lock_tenant_by_id(tenant_id)`. Impor modul-level `tenancy.services` aman: `tenancy` fondasi, tidak mengimpor sales.
- `production/services.py` (9 call site): hapus definisi `_lock_tenant` (±103); impor `lock_tenant`; pemanggilan sebagai statement → tanpa perubahan bentuk. CATATAN: kini tervalidasi (pk kosong → `ValueError` alih-alih `DoesNotExist`); hanya jalur degeneratif.
- `portal/offers.py` (4 call site) + `portal/requests.py` (2 call site): hapus masing-masing definisi `_lock_tenant` (offers ±15, requests ±21); impor `lock_tenant_by_id`; `_lock_tenant(x)` → `lock_tenant_by_id(x)` (nilai balik tidak dipakai).

Verifikasi nol sisa: `grep -rn "def _lock_tenant\|_lock_tenant(" --include='*.py' sales/ production/ portal/` harus kosong.

- [ ] **Step 6: Jalankan suite + ruff + check**

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest tenancy/tests sales/tests production/tests portal/tests -q
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python manage.py check
.venv/bin/ruff check tenancy/services.py tenancy/tests/test_locking.py sales/models.py sales/services.py production/services.py portal/offers.py portal/requests.py
```

Expected: semua lulus; `manage.py check` tanpa error (menangkap masalah waktu impor sales/models).

- [ ] **Step 7: Commit**

```bash
git add tenancy/services.py tenancy/tests/test_locking.py sales/models.py sales/services.py production/services.py portal/offers.py portal/requests.py
git commit -m "refactor(backend): gabung _lock_tenant lima file ke tenancy.services"
```

---

### Task 4: Verifikasi akhir + dokumentasi

**Files:**
- Modify: `docs/superpowers/specs/2027-01-01-backend-dry-design.md` (tambah catatan verifikasi)

- [ ] **Step 1: Verifikasi penuh**

```bash
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/pytest -q
.venv/bin/ruff check core/ tenancy/services.py tenancy/tests/test_locking.py hr/ iot/ inventory/ production/ sales/ portal/ pricing/
```

Expected: seluruh suite lulus; ruff bersih.

- [ ] **Step 2: Catat verifikasi di spec**

Tambahkan bagian "## Catatan Verifikasi" di `docs/superpowers/specs/2027-01-01-backend-dry-design.md`: tanggal, hasil pytest penuh, ruff, jumlah call site yang diganti per keluarga, dan catatan jalur degeneratif production locking.

- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/specs/2027-01-01-backend-dry-design.md
git commit -m "docs: catat verifikasi sub-fase backend DRY"
```

---

## Status Ledger

- [ ] Task 1 — pagination
- [ ] Task 2 — decimals
- [ ] Task 3 — locking
- [ ] Task 4 — verifikasi + dokumentasi