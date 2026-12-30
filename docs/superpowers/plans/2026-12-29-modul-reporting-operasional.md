# Rekap Operasional dan Ekspor Laporan Penjualan Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menyediakan rekap operasional produksi/stok rak/panen dengan ekspor PDF/Excel, serta ekspor PDF/Excel untuk Laporan Penjualan yang sudah ada.

**Architecture:** Angka rekap operasional dihitung di satu modul domain (`reporting/operational.py`) lalu dipakai bersama oleh HTML, PDF, dan Excel. View operasional dipisah di `reporting/operational_views.py`; ekspor penjualan ditambahkan ke `reporting/views.py` dan memakai `build_sales_report()` yang sudah ada.

**Tech Stack:** Django 6.1, WeasyPrint, openpyxl, pytest, Tailwind/Hifa ledger UI yang ada.

**Spec:** `docs/superpowers/specs/2026-12-29-modul-reporting-operasional-design.md`

## Global Constraints

- Semua pesan validasi/notifikasi/UI Bahasa Indonesia.
- Jangan ubah `.env`, `template-impor-bahan.xlsx`, stash pengguna, atau perubahan pengguna di luar cakupan (`finance/forms.py`, `inventory/forms.py`, `tenancy/templatetags/form_grid.py`, `tenancy/tests/test_ui_components.py`, `static/css/*`, `.github/copilot-instructions.md` saat plan ditulis).
- Tidak ada migrasi/skema baru, kelas CSS baru, warna hardcoded, atau kenaikan `STATIC_VERSION`.
- Semua query laporan dibatasi eksplisit `tenant=tenant` atau filter relasi yang setara.
- Semua teks pengguna yang ditulis ke Excel wajib lewat `sanitize_excel_text()`.
- Format angka tampilan memakai filter `angka_ringkas`/`rupiah`; Excel memakai format sel angka.
- Peran laporan: owner/admin/manager. Gating rekap operasional: fitur `reporting`; gating laporan/ekspor penjualan: fitur `sales`.
- Verifikasi akhir dari root repo dengan `DJANGO_ENV_FILE="$PWD/.env"` saat memanggil `manage.py`.

## Review Focus

- Isolasi tenant dan bulan: data tenant/bulan lain tidak boleh muncul di HTML, PDF, atau Excel.
- Formula injection: teks pengguna berawalan `=`, `+`, `-`, `@`, tab, atau CR dinetralkan di semua sel Excel.
- Otorisasi: operator/viewer dan fitur nonaktif mendapat 403 untuk HTML, PDF, dan Excel.
- Bulan kosong dan stok snapshot: bulan tanpa transaksi tetap 200, angka nol; stok rak adalah posisi saat laporan dibuat dan tidak ikut terfilter bulan.
- Batas kuantitas/desimal: total kg dan biaya memakai `Decimal`; rak tanpa kapasitas menampilkan sisa kapasitas kosong, bukan error.

---

### Task 1: Domain rekap operasional

**Files:**
- Create: `reporting/operational.py`
- Create: `reporting/tests/test_operational_report.py`
- Modify: `reporting/tests/conftest.py` (tambah fitur `reporting` ke fixture `features`)

**Interfaces:**
- Consumes: model production `MixingBatch`, `BaglogLogging`, `SterilizationRun`, `InoculationRun`, `HarvestRecord`, `IncubationRackLot`, `KumbungRackLot`; helper `core.periods.month_label`, `shift_month`.
- Produces:
  - `StageSummary(key: str, label: str, document_label: str, document_count: int, input_count: int, reject_count: int, good_count: int, total_cost: Decimal)`
  - `RackStockRow(location: str, rack_name: str, capacity: int | None, active_lots: int, stock_count: int, remaining_capacity: int | None)`
  - `HarvestVarietyRow(variety_name: str, record_count: int, quantity_kg: Decimal)`
  - `HarvestDetailRow(harvest_date: date, variety_name: str, grade: str, rack_name: str, quantity_kg: Decimal, notes: str)`
  - `OperationalReport(month_start, month_label, stage_rows, stock_rows, harvest_by_variety, harvest_details, harvest_record_count, harvest_kg)` dengan properti `mixing_batch_count`, `logging_baglog_count`, `sterilization_good_count`, `inoculation_good_count`, `incubation_stock_count`, `kumbung_stock_count`, `total_stock_count`, `stock_active_lot_count`.
  - `build_operational_report(tenant, month_start) -> OperationalReport`.

- [ ] **Step 1: Tulis tes domain gagal**

Di `reporting/tests/conftest.py`, tambah `Feature.objects.create(code="reporting", name="Laporan & Analitik", sort_order=47)` pada fixture `features` dan masukkan ke dict hasil.

Buat `reporting/tests/test_operational_report.py` dengan fixture sebaran:

```python
from datetime import date
from decimal import Decimal

import pytest

from production.models import (
    BaglogLogging,
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    InoculationAllocation,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
    MixingBatch,
    Variety,
)
from reporting.operational import (
    HarvestVarietyRow,
    build_operational_report,
)
from reporting.tests.helpers import ChainFactory

pytestmark = pytest.mark.django_db


def test_build_operational_report_summarizes_stages_stock_harvest_and_isolates(
    tenant, owner, other_tenant
):
    from reporting.operational import build_operational_report

    month = date(2026, 12, 1)
    previous = date(2026, 11, 1)
    # Dua chain pada bulan terpilih, satu chain bulan lalu, satu chain tenant lain.
    chain_a = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10),
        baglog_count=100,
        reject_count=5,
        source_cost="100000",
        seed_cost="20000",
        material_cost="5000",
        variety_name="Tiram Putih",
    )
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 12),
        baglog_count=50,
        reject_count=2,
        source_cost="50000",
        seed_cost="10000",
        material_cost="2500",
        variety_name="Tiram Putih",
    )
    ChainFactory(tenant, owner).chain(process_date=date(2026, 11, 10))
    ChainFactory(other_tenant[0], other_tenant[1]).chain(
        process_date=date(2026, 12, 10)
    )
    MixingBatch.objects.filter(tenant=tenant, process_date__month=12).update(
        total_cost=Decimal("75000")
    )
    BaglogLogging.objects.filter(tenant=tenant, process_date__month=12).update(
        total_cost=Decimal("25000")
    )

    rack_inc = IncubationRack.objects.create(
        tenant=tenant, name="Rak A", capacity=100
    )
    incubation_lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack_inc,
        inoculation_allocation=chain_a,
        quantity=20,
        reject_count=2,
        transferred_count=3,
        incubation_start=date(2026, 12, 11),
    )
    IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack_inc,
        inoculation_allocation=InoculationAllocation.objects.filter(
            run__tenant=tenant, variety__name="Tiram Putih"
        ).exclude(pk=chain_a.pk).first(),
        quantity=5,
        transferred_count=5,
        incubation_start=date(2026, 12, 11),
    )
    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung 1")
    rack_kumbung = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=50
    )
    KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack_kumbung,
        incubation_lot=incubation_lot,
        quantity=10,
        remaining_count=7,
    )
    variety = Variety.objects.get(tenant=tenant, name="Tiram Putih")
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        kumbung_rack=rack_kumbung,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("2.5"),
        grade="A",
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        harvest_date=date(2026, 12, 16),
        quantity_kg=Decimal("1.25"),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        harvest_date=date(2026, 11, 16),
        quantity_kg=Decimal("9"),
    )

    report = build_operational_report(tenant, month)

    assert report.month_start == month
    assert report.month_label == "Desember 2026"
    assert [(row.key, row.document_count, row.input_count) for row in report.stage_rows] == [
        ("mixing", 2, 150),
        ("logging", 2, 150),
        ("sterilization", 2, 150),
        ("inoculation", 2, 150),
    ]
    assert report.stage_rows[0].total_cost == Decimal("75000")
    assert report.stage_rows[1].total_cost == Decimal("25000")
    inoculation = report.stage_rows[3]
    assert inoculation.reject_count == 7
    assert inoculation.good_count == 143
    assert inoculation.total_cost == Decimal("187500")
    assert report.mixing_batch_count == 2
    assert report.logging_baglog_count == 150
    assert report.sterilization_good_count == 150
    assert report.inoculation_good_count == 143

    assert [(row.location, row.rack_name, row.stock_count, row.active_lots) for row in report.stock_rows] == [
        ("Inkubasi", "Rak A", 15, 1),
        ("Kumbung", "Kumbung 1 · Rak 1", 7, 1),
    ]
    assert report.incubation_stock_count == 15
    assert report.kumbung_stock_count == 7
    assert report.total_stock_count == 22
    assert report.stock_active_lot_count == 2
    assert report.stock_rows[0].remaining_capacity == 85
    assert report.stock_rows[1].remaining_capacity == 43

    assert report.harvest_record_count == 2
    assert report.harvest_kg == Decimal("3.75")
    assert report.harvest_by_variety == [
        HarvestVarietyRow("Tiram Putih", 2, Decimal("3.75"))
    ]
    assert report.harvest_details[0].rack_name == "Kumbung 1 · Rak 1"
    assert report.harvest_details[0].grade == "A"
    assert report.harvest_details[0].quantity_kg == Decimal("2.5")


def test_build_operational_report_empty_month_keeps_current_stock_snapshot(
    tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 11, 10)
    )
    rack = IncubationRack.objects.create(
        tenant=tenant, name="Rak Snapshot", capacity=20
    )
    IncubationRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        inoculation_allocation=allocation,
        quantity=5,
        incubation_start=date(2026, 11, 11),
    )

    report = build_operational_report(tenant, date(2026, 10, 1))
    assert report.stage_rows[0].document_count == 0
    assert all(row.input_count == 0 for row in report.stage_rows)
    assert all(row.total_cost == Decimal("0") for row in report.stage_rows)
    assert report.harvest_record_count == 0
    assert report.harvest_kg == Decimal("0")
    assert report.harvest_by_variety == []
    assert report.harvest_details == []
    assert report.stock_rows[0].rack_name == "Rak Snapshot"
    assert report.total_stock_count == 5


def test_harvest_variety_order_is_quantity_desc_then_name(tenant, owner):
    alpha = Variety.objects.create(
        tenant=tenant, name="Alpha", code="alpha", is_active=True
    )
    beta = Variety.objects.create(
        tenant=tenant, name="Beta", code="beta", is_active=True
    )
    gamma = Variety.objects.create(
        tenant=tenant, name="Gamma", code="gamma", is_active=True
    )
    for variety, quantity in (
        (alpha, Decimal("2")),
        (beta, Decimal("2")),
        (gamma, Decimal("4")),
    ):
        HarvestRecord.objects.create(
            tenant=tenant,
            variety=variety,
            harvest_date=date(2026, 12, 15),
            quantity_kg=quantity,
        )

    report = build_operational_report(tenant, date(2026, 12, 1))
    assert [row.variety_name for row in report.harvest_by_variety] == [
        "Gamma",
        "Alpha",
        "Beta",
    ]
```

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `pytest reporting/tests/test_operational_report.py -q`
Expected: FAIL karena modul `reporting.operational` / `build_operational_report` belum ada.

- [ ] **Step 3: Implementasi `reporting/operational.py`**

Implementasikan dataclass dan `build_operational_report` sesuai Interface. Gunakan agregasi Django (`Count`, `Sum`, `F`) dengan `.filter(tenant=tenant, ...)` eksplisit. Baris tahap selalu 4 dengan urutan tetap; biaya/kualitas kosong memakai `Decimal("0")`/`0`. Stok rak dihitung dari saldo positif (`quantity - reject_count - transferred_count` untuk Inkubasi; `remaining_count` untuk Kumbung), diurutkan Inkubasi lalu Kumbung berdasarkan nama rak. Panen dihitung dari `HarvestRecord` bulan terpilih; rincian diurutkan `-harvest_date`, `-id`; rekap varietas diurutkan `-quantity_kg`, `variety__name`.

- [ ] **Step 4: Jalankan tes, pastikan PASS**

Run: `pytest reporting/tests/test_operational_report.py -q`
Expected: PASS semua.

- [ ] **Step 5: Commit**

```bash
git add reporting/operational.py reporting/tests/test_operational_report.py reporting/tests/conftest.py
git commit -m "feat(reporting): add operational summary domain"
```

---

### Task 2: Halaman rekap operasional, gating, dan navigasi

**Files:**
- Create: `reporting/operational_views.py`
- Create: `reporting/templates/reporting/operational_report.html`
- Create: `reporting/tests/test_operational_views.py`
- Modify: `reporting/urls.py`
- Modify: `tenancy/context_processors.py`
- Modify: `tenancy/templates/tenancy/partials/module_tabs.html`

**Interfaces:**
- Consumes: `build_operational_report(tenant, month_start)` dari Task 1; `tenant_roles_required`, `Membership`, `feature_enabled`, `parse_month`, `month_value`, `month_label`, `shift_month`.
- Produces:
  - URL name `operational-report` di path `operasional/` (prefix `/laporan/`).
  - `OPERATIONAL_REPORT_NOTE` (str) dan `OPERATIONAL_FORBIDDEN_MESSAGE = "Fitur Rekap Operasional belum aktif untuk tenant ini."`
  - `operational_report_required(view_func)` dan view `operational_report(request)`.
  - Context: `tenant`, `page_title`, `module="reporting"`, `report`, `summary` (alias report), `stage_rows`, `stock_rows`, `harvest_by_variety`, `harvest_details`, `month_start`, `month_label`, `month_value`, `current_month_value`, `previous_month_value`, `next_month_value`, `generated_at`, `report_note`.
  - `shell_context` key `operational_report_available: bool`; `NAV_ROUTE_MAP["reporting"] = "operational-report"`.

- [ ] **Step 1: Tulis tes view gagal**

Buat `reporting/tests/test_operational_views.py`:

```python
import re
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from core.periods import month_value
from production.models import HarvestRecord, Variety
from reporting.tests.helpers import ChainFactory
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db


def _without_modals(html):
    return re.sub(r"<dialog\b.*?</dialog>", "", html, flags=re.S)


def test_operational_report_roles_feature_gate_and_navigation(
    client, tenant, owner, make_member, features
):
    client.force_login(owner)
    response = client.get(reverse("operational-report"), {"month": "2026-12"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "Rekap Operasional" in html
    assert reverse("operational-report") in html
    assert reverse("operational-report-pdf") in html
    assert reverse("operational-report-excel") in html

    for role in (Membership.Role.ADMIN, Membership.Role.MANAGER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        assert client.get(reverse("operational-report")).status_code == 200
    for role in (Membership.Role.OPERATOR, Membership.Role.VIEWER):
        member = make_member(f"{role}@hifa", role)
        client.force_login(member)
        assert client.get(reverse("operational-report")).status_code == 403

    PlanFeature.objects.filter(feature=features["reporting"]).delete()
    client.force_login(owner)
    forbidden = client.get(reverse("operational-report"))
    assert forbidden.status_code == 403
    assert "Fitur Rekap Operasional" in forbidden.content.decode()


def test_operational_report_filter_tenant_isolation_and_ui(
    client, tenant, owner, other_tenant
):
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10), lot_number="LOT-DEC"
    )
    ChainFactory(tenant, owner).chain(
        process_date=date(2026, 11, 10), lot_number="LOT-NOV"
    )
    other_allocation = ChainFactory(other_tenant[0], other_tenant[1]).chain(
        process_date=date(2026, 12, 10),
        lot_number="LOT-OTHER",
        variety_name="Jamur Tenant Lain",
    )
    HarvestRecord.objects.create(
        tenant=other_tenant[0],
        variety=other_allocation.variety,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("9"),
    )
    client.force_login(owner)
    default = client.get(reverse("operational-report"))
    assert default.context["month_value"] == month_value(timezone.localdate())

    response = client.get(reverse("operational-report"), {"month": "2026-12"})
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["summary"].mixing_batch_count == 1
    assert f"?month=2026-11" in html
    assert f"?month=2027-01" in html
    assert "LOT-DEC" not in html  # rekap tidak menampilkan daftar lot
    assert "LOT-OTHER" not in html
    assert "Jamur Tenant Lain" not in html
    for text in ("Batch Mixing", "Baglog baik Inokulasi", "Stok baglog aktif",
                 "Panen bulan", "Rekap tahap produksi", "Stok baglog saat ini",
                 "Panen per varietas", "Rincian panen"):
        assert text in html
    assert "metric-card" not in html
    assert "rounded-2xl" not in html
    for forbidden in ("text-rose-", "bg-emerald-", "text-emerald-", "text-amber-", "bg-amber-", "text-[10px]", "text-[11px]"):
        assert forbidden not in html
    outside = _without_modals(html)
    assert outside.count("btn-primary") <= 1

    client.force_login(other_tenant[1])
    other = client.get(reverse("operational-report"), {"month": "2026-12"})
    other_html = other.content.decode()
    assert other.context["summary"].mixing_batch_count == 1
    assert other.context["summary"].harvest_kg == Decimal("9")
    assert "Jamur Tenant Lain" in other_html
    assert "Tiram Putih" not in other_html


def test_operational_report_empty_month_shows_empty_states(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("operational-report"), {"month": "2026-10"})
    html = response.content.decode()
    assert response.status_code == 200
    assert "Belum ada aktivitas produksi pada bulan ini." in html
    assert "Belum ada stok baglog di rak." in html
    assert "Belum ada catatan panen pada bulan ini." in html
```

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `pytest reporting/tests/test_operational_views.py -q`
Expected: FAIL karena URL/view/template belum ada.

- [ ] **Step 3: Implementasi view, URL, template, dan navigasi**

- `reporting/operational_views.py`: decorator `operational_report_required` (`@tenant_roles_required(*REPORT_ROLES)` + cek `feature_enabled(request.tenant, "reporting")`, 403 dengan `OPERATIONAL_FORBIDDEN_MESSAGE`), `_operational_report_context(request)`, `operational_report(request)` dengan `@require_GET`.
- Template HTML: extends `base.html`, load `number_format`, page header, `module_tabs` reporting, 4 metrik signal strip, filter bulan + tombol PDF/Excel/Cetak (`btn-primary` hanya Excel), tabel tahap (dengan empty state bila semua dokumen 0), tabel stok rak (header `Lokasi/Rak/Kapasitas/Lot aktif/Stok baglog/Sisa kapasitas`, sel kosong `—` bila kapasitas `None`), tabel panen per varietas, tabel rincian panen, catatan `report_note`, footer, dan CSS print `@media print` yang menyembunyikan chrome.
- `reporting/urls.py`: tambah `path("operasional/", views.operational_report, name="operational-report")` dengan import dari `operational_views`.
- `tenancy/context_processors.py`: `NAV_ROUTE_MAP["reporting"] = "operational-report"`; shell context unauthenticated `operational_report_available: False`; authenticated `operational_report_available = bool(tenant and feature_enabled(tenant, "reporting"))`; di `build_nav_groups` tambah item sidebar `Rekap Operasional` pada grup `laporan` bila fitur `reporting` punya `url_name`, aktif untuk `operational-report`, `operational-report-pdf`, `operational-report-excel`.
- `module_tabs.html`: pada cabang `reporting`, tambah tautan `Rekap Operasional` bila `operational_report_available`, aktif untuk ketiga route operasional.

- [ ] **Step 4: Jalankan tes, pastikan PASS**

Run: `pytest reporting/tests/test_operational_report.py reporting/tests/test_operational_views.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add reporting/operational_views.py reporting/templates/reporting/operational_report.html reporting/tests/test_operational_views.py reporting/urls.py tenancy/context_processors.py tenancy/templates/tenancy/partials/module_tabs.html
git commit -m "feat(reporting): add operational recap page and navigation"
```

---

### Task 3: Ekspor PDF dan Excel rekap operasional

**Files:**
- Modify: `reporting/operational_views.py`
- Create: `reporting/templates/reporting/operational_pdf.html`
- Modify: `reporting/urls.py`
- Modify: `reporting/tests/test_operational_views.py`

**Interfaces:**
- Consumes: `_operational_report_context(request)` dan `operational_report_required` dari Task 2; `core.excel` helpers.
- Produces:
  - View `operational_report_pdf(request)` dan `operational_report_excel(request)` dengan URL name `operational-report-pdf` (`operasional/pdf/`) dan `operational-report-excel` (`operasional/excel/`).
  - PDF `inline; filename="operasional-YYYY-MM.pdf"`, Excel attachment `operasional-YYYY-MM.xlsx` dengan lembar `Rekap Produksi`, `Stok Rak`, `Panen per Varietas`, `Rincian Panen`.

- [ ] **Step 1: Tulis tes ekspor gagal**

Tambahkan import `BytesIO`, `load_workbook`, `IncubationRack`, `IncubationRackLot`, dan `HarvestRecord` di bagian atas `reporting/tests/test_operational_views.py`, lalu tambahkan tes:

```python
def test_operational_report_pdf_export_and_gate(
    client, tenant, owner, make_member, features
):
    client.force_login(owner)
    response = client.get(reverse("operational-report-pdf"), {"month": "2026-12"})
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert 'inline; filename="operasional-2026-12.pdf"' in response["Content-Disposition"]

    operator = make_member("operator-export@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    assert client.get(reverse("operational-report-pdf")).status_code == 403
    assert client.get(reverse("operational-report-excel")).status_code == 403
    PlanFeature.objects.filter(feature=features["reporting"]).delete()
    client.force_login(owner)
    assert client.get(reverse("operational-report-pdf")).status_code == 403
    assert client.get(reverse("operational-report-excel")).status_code == 403


def test_operational_report_excel_export_contains_sheets_and_sanitized_text(
    client, tenant, owner
):
    allocation = ChainFactory(tenant, owner).chain(
        process_date=date(2026, 12, 10), variety_name="=SUM(1,1)"
    )
    rack = IncubationRack.objects.create(tenant=tenant, name="Rak XLS", capacity=10)
    IncubationRackLot.objects.create(
        tenant=tenant, rack=rack, inoculation_allocation=allocation,
        quantity=4, incubation_start=date(2026, 12, 11),
    )
    HarvestRecord.objects.create(
        tenant=tenant, variety=allocation.variety,
        harvest_date=date(2026, 12, 15), quantity_kg=Decimal("1.5"),
    )
    client.force_login(owner)
    response = client.get(reverse("operational-report-excel"), {"month": "2026-12"})
    assert response.status_code == 200
    assert response["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert 'attachment; filename="operasional-2026-12.xlsx"' in response["Content-Disposition"]
    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == ["Rekap Produksi", "Stok Rak", "Panen per Varietas", "Rincian Panen"]
    stages = workbook["Rekap Produksi"]
    assert [cell.value for cell in stages[1]] == ["Tahap", "Dokumen", "Qty Masuk", "Reject", "Qty Baik", "Total Biaya"]
    assert stages["A2"].value == "Mixing"
    assert stages["B2"].value == 1
    stock = workbook["Stok Rak"]
    assert stock["A2"].value == "Inkubasi"
    assert stock["B2"].value == "Rak XLS"
    assert stock["E2"].value == 4
    harvest = workbook["Panen per Varietas"]
    assert harvest["A2"].value == "'=SUM(1,1)"
    assert harvest["C2"].value == 1.5
    detail = workbook["Rincian Panen"]
    assert detail["B2"].value == "'=SUM(1,1)"
    assert detail["E2"].value == 1.5
```

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `pytest reporting/tests/test_operational_views.py -q`
Expected: FAIL karena URL `operational-report-pdf`/`operational-report-excel` belum ada.

- [ ] **Step 3: Implementasi ekspor**

- Template `operational_pdf.html`: dokumen HTML mandiri seperti `hpp_pdf.html` (A4 landscape, CSS cetak, header tenant/bulan, ringkasan, empat tabel, catatan). Render lewat `render_to_string`, WeasyPrint `HTML(...).write_pdf()`.
- View Excel: `Workbook()`, buat 4 sheet dengan `append_styled_header`, tulis baris `sanitize_excel_text(...)`, format angka (`#,##0` untuk hitungan, `#,##0.0000` untuk biaya/kg), lebar kolom, `freeze_panes` dari helper, `showGridLines = False`. Sel kapasitas kosong ditulis `""`.
- URL: tambah path `operasional/pdf/` dan `operasional/excel/`.
- Pastikan HTML rekap operasional sudah menautkan kedua URL.

- [ ] **Step 4: Jalankan tes, pastikan PASS**

Run: `pytest reporting/tests/test_operational_report.py reporting/tests/test_operational_views.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add reporting/operational_views.py reporting/templates/reporting/operational_pdf.html reporting/urls.py reporting/tests/test_operational_views.py
git commit -m "feat(reporting): add operational PDF and Excel exports"
```

---

### Task 4: Ekspor PDF dan Excel Laporan Penjualan

**Files:**
- Modify: `reporting/views.py`
- Modify: `reporting/urls.py`
- Modify: `reporting/templates/reporting/sales_report.html`
- Create: `reporting/templates/reporting/sales_pdf.html`
- Modify: `reporting/tests/test_sales_report.py`

**Interfaces:**
- Consumes: `_sales_report_context(request)`, `sales_report_required`, `build_sales_report` yang ada.
- Produces:
  - View `sales_report_pdf(request)` dan `sales_report_excel(request)` dengan URL name `sales-report-pdf` (`penjualan/pdf/`) dan `sales-report-excel` (`penjualan/excel/`).
  - PDF `inline; filename="penjualan-YYYY-MM.pdf"`, Excel attachment `penjualan-YYYY-MM.xlsx` dengan lembar `Ringkasan`, `Per Jenis Produk`, `Per Produk`, `Per Pelanggan`, `Tagihan`, `Late Cost`, `Pembayaran`, `Piutang`.

- [ ] **Step 1: Tulis tes ekspor gagal**

Perluas `test_sales_report_roles_and_feature_gate` agar operator/fitur nonaktif juga 403 untuk `sales-report-pdf` dan `sales-report-excel`. Tambahkan import `BytesIO` dan `load_workbook` di bagian atas `reporting/tests/test_sales_report.py`, lalu tambah tes baru:

```python
def test_sales_report_pdf_and_excel_exports(client, tenant, owner):
    month = date(2026, 12, 1)
    _period(tenant, owner, month)
    # Data cukup satu pelanggan dengan nama berawalan formula untuk uji sanitasi.
    customer = save_customer(tenant=tenant, user=owner, name="=SUM(1,1) Alpha")
    variety = _variety(tenant, "Tiram XLS")
    product = _product_with_price(tenant, owner, variety, amount="10000")
    _invoice, _line, _allocation = _sell(
        tenant, owner, customer=customer, variety=variety, product=product,
        invoice_date=month.replace(day=10), quantity="2", source_cost="100000",
    )
    client.force_login(owner)
    pdf = client.get(reverse("sales-report-pdf"), {"month": "2026-12"})
    assert pdf.status_code == 200
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert 'inline; filename="penjualan-2026-12.pdf"' in pdf["Content-Disposition"]

    excel = client.get(reverse("sales-report-excel"), {"month": "2026-12"})
    assert excel.status_code == 200
    assert excel["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert 'attachment; filename="penjualan-2026-12.xlsx"' in excel["Content-Disposition"]
    workbook = load_workbook(BytesIO(excel.content))
    assert workbook.sheetnames == [
        "Ringkasan", "Per Jenis Produk", "Per Produk", "Per Pelanggan",
        "Tagihan", "Late Cost", "Pembayaran", "Piutang",
    ]
    summary = workbook["Ringkasan"]
    assert summary["A2"].value == "Pendapatan bulan"
    assert summary["B2"].value == 20000
    customers = workbook["Per Pelanggan"]
    assert customers["A2"].value == "'=SUM(1,1) Alpha"
    invoices = workbook["Tagihan"]
    assert invoices["C2"].value == "'=SUM(1,1) Alpha"
```

- [ ] **Step 2: Jalankan tes, pastikan GAGAL**

Run: `pytest reporting/tests/test_sales_report.py -q`
Expected: FAIL karena URL/view ekspor belum ada.

- [ ] **Step 3: Implementasi ekspor penjualan**

- `reporting/views.py`: tambah `sales_report_pdf` dan `sales_report_excel` dengan dekorator `@sales_report_required` + `@require_GET`; PDF memakai `_sales_report_context`, `render_to_string("reporting/sales_pdf.html", ...)`, WeasyPrint; Excel membuat 8 sheet sesuai spesifikasi, semua teks pengguna lewat `sanitize_excel_text`, format angka qty `#,##0.0000`, uang `#,##0.00`, tanggal `DD-MM-YYYY`, `DD-MM-YYYY HH:MM`, lebar kolom, freeze/grid.
- `reporting/templates/reporting/sales_report.html`: tambah link PDF (`btn-secondary`) dan Excel (`btn-primary`) di samping tombol cetak.
- `reporting/templates/reporting/sales_pdf.html`: template PDF A4 landscape dengan ringkasan dan seluruh tabel laporan.
- `reporting/urls.py`: tambah `penjualan/pdf/` dan `penjualan/excel/`.

- [ ] **Step 4: Jalankan tes, pastikan PASS**

Run: `pytest reporting/tests/test_sales_report.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add reporting/views.py reporting/urls.py reporting/templates/reporting/sales_report.html reporting/templates/reporting/sales_pdf.html reporting/tests/test_sales_report.py
git commit -m "feat(reporting): add sales PDF and Excel exports"
```

---

### Task 5: Kartu hasil Kumbung di dashboard

**Files:**
- Create: `reporting/kumbung.py`
- Create: `reporting/tests/test_kumbung_cards.py`
- Create: `reporting/tests/test_kumbung_dashboard.py`
- Modify: `tenancy/views.py`
- Modify: `tenancy/templates/tenancy/dashboard.html`

**Interfaces:**
- Consumes: model `Kumbung`, `KumbungRack`, `KumbungRackLot`, `HarvestRecord`; `feature_enabled`, `ChainFactory`.
- Produces:
  - `KumbungVarietyRow(variety_name: str, active_baglog_count: int, total_baglog_count: int, harvest_kg: Decimal, kg_per_baglog: Decimal)`
  - `KumbungYieldCard(kumbung_id: int, kumbung_name: str, varieties: list[KumbungVarietyRow], active_baglog_count: int, total_baglog_count: int, harvest_kg: Decimal, kg_per_baglog: Decimal)`
  - `build_kumbung_cards(tenant) -> list[KumbungYieldCard]`
  - Dashboard context key `kumbung_cards_available: bool` dan `kumbung_cards: list[KumbungYieldCard]`.
  - Panel HTML `data-workspace-panel`, `data-panel-id="kumbung-yield"`, `data-panel-label="Hasil kumbung"`.

- [ ] **Step 1: Tulis tes domain kartu gagal**

Buat `reporting/tests/test_kumbung_cards.py`:

```python
from datetime import date
from decimal import Decimal

import pytest

from production.models import (
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
)
from reporting.kumbung import build_kumbung_cards
from reporting.tests.helpers import ChainFactory

pytestmark = pytest.mark.django_db


def _stock(tenant, owner, rack, variety_name, *, quantity, remaining):
    allocation = ChainFactory(tenant, owner).chain(
        baglog_count=quantity, variety_name=variety_name
    )
    incubation_rack, _ = IncubationRack.objects.get_or_create(
        tenant=tenant, name="Rak Inkubasi Kartu"
    )
    lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=incubation_rack,
        inoculation_allocation=allocation,
        quantity=quantity,
        incubation_start=date(2026, 1, 1),
    )
    rack_lot = KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        incubation_lot=lot,
        quantity=quantity,
        remaining_count=remaining,
    )
    return rack_lot, allocation.variety


def test_build_kumbung_cards_aggregates_racks_all_time_and_isolates_tenant(
    tenant, owner, other_tenant
):
    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung A")
    rack_one = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=100
    )
    rack_two = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 2", capacity=100
    )
    putih_one, putih = _stock(
        tenant, owner, rack_one, "Tiram Putih", quantity=80, remaining=50
    )
    putih_two, _ = _stock(
        tenant, owner, rack_two, "Tiram Putih", quantity=20, remaining=20
    )
    kuning, kuning_variety = _stock(
        tenant, owner, rack_one, "Tiram Kuning", quantity=40, remaining=40
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=putih,
        kumbung_rack=rack_one,
        harvest_date=date(2025, 11, 1),
        quantity_kg=Decimal("12.5"),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=putih,
        kumbung_rack=rack_two,
        harvest_date=date(2026, 12, 15),
        quantity_kg=Decimal("7.5"),
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=kuning_variety,
        kumbung_rack=rack_one,
        harvest_date=date(2026, 12, 16),
        quantity_kg=Decimal("2"),
    )

    inactive = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Nonaktif", is_active=False
    )
    inactive_rack = KumbungRack.objects.create(
        tenant=tenant, kumbung=inactive, name="Rak Mati", capacity=10
    )
    _stock(tenant, owner, inactive_rack, "Tiram Nonaktif", quantity=10, remaining=10)
    Kumbung.objects.create(tenant=other_tenant[0], name="Kumbung Tenant Lain")

    cards = build_kumbung_cards(tenant)

    assert [card.kumbung_name for card in cards] == ["Kumbung A"]
    card = cards[0]
    assert card.kumbung_id == kumbung.pk
    assert [(row.variety_name, row.active_baglog_count, row.total_baglog_count) for row in card.varieties] == [
        ("Tiram Kuning", 40, 40),
        ("Tiram Putih", 70, 100),
    ]
    assert card.varieties[0].harvest_kg == Decimal("2")
    assert card.varieties[0].kg_per_baglog == Decimal("0.05")
    assert card.varieties[1].harvest_kg == Decimal("20")
    assert card.varieties[1].kg_per_baglog == Decimal("0.2")
    assert card.active_baglog_count == 110
    assert card.total_baglog_count == 140
    assert card.harvest_kg == Decimal("22")
    assert card.kg_per_baglog == Decimal("22") / Decimal("140")
    assert putih_one.rack_id == rack_one.pk
    assert putih_two.rack_id == rack_two.pk
    assert kuning.rack_id == rack_one.pk


def test_build_kumbung_cards_keeps_empty_active_kumbung(tenant, other_tenant):
    Kumbung.objects.create(tenant=tenant, name="Kumbung Kosong")
    Kumbung.objects.create(tenant=tenant, name="Kumbung Mati", is_active=False)
    Kumbung.objects.create(tenant=other_tenant[0], name="Kumbung Lain")

    cards = build_kumbung_cards(tenant)

    assert len(cards) == 1
    assert cards[0].kumbung_name == "Kumbung Kosong"
    assert cards[0].varieties == []
    assert cards[0].active_baglog_count == 0
    assert cards[0].harvest_kg == Decimal("0")
    assert cards[0].kg_per_baglog == Decimal("0")
```

- [ ] **Step 2: Jalankan tes domain, pastikan GAGAL**

Run: `pytest reporting/tests/test_kumbung_cards.py -q`
Expected: FAIL karena modul `reporting.kumbung` belum ada.

- [ ] **Step 3: Tulis tes dashboard gagal**

Buat `reporting/tests/test_kumbung_dashboard.py`:

```python
from datetime import date
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.urls import reverse

from production.models import (
    HarvestRecord,
    IncubationRack,
    IncubationRackLot,
    Kumbung,
    KumbungRack,
    KumbungRackLot,
)
from reporting.tests.helpers import ChainFactory
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db


def _card_data(tenant, owner, name="Kumbung A"):
    kumbung = Kumbung.objects.create(tenant=tenant, name=name)
    rack = KumbungRack.objects.create(
        tenant=tenant, kumbung=kumbung, name="Rak 1", capacity=100
    )
    allocation = ChainFactory(tenant, owner).chain(baglog_count=100)
    incubation_rack = IncubationRack.objects.create(
        tenant=tenant, name="Rak Inkubasi Dashboard"
    )
    lot = IncubationRackLot.objects.create(
        tenant=tenant,
        rack=incubation_rack,
        inoculation_allocation=allocation,
        quantity=100,
        incubation_start=date(2026, 1, 1),
    )
    KumbungRackLot.objects.create(
        tenant=tenant,
        rack=rack,
        incubation_lot=lot,
        quantity=100,
        remaining_count=70,
    )
    HarvestRecord.objects.create(
        tenant=tenant,
        variety=allocation.variety,
        kumbung_rack=rack,
        harvest_date=date(2025, 12, 1),
        quantity_kg=Decimal("15"),
    )
    return kumbung


def test_dashboard_shows_kumbung_yield_panel_and_isolates_tenant(
    client, tenant, owner, other_tenant
):
    _card_data(tenant, owner)
    _card_data(other_tenant[0], other_tenant[1], name="Kumbung Tenant Lain")
    client.force_login(owner)

    response = client.get(reverse("dashboard"))
    html = response.content.decode()

    assert response.status_code == 200
    assert 'data-panel-id="kumbung-yield"' in html
    assert 'data-panel-label="Hasil kumbung"' in html
    assert "Kumbung A" in html
    assert "Tiram Putih" in html
    assert "Kumbung Tenant Lain" not in html
    assert reverse("production-kumbung-list") in html
    card = response.context["kumbung_cards"][0]
    assert card.kumbung_name == "Kumbung A"
    assert card.varieties[0].active_baglog_count == 70
    assert card.varieties[0].harvest_kg == Decimal("15")


def test_dashboard_kumbung_panel_requires_production_and_reporting(
    client, tenant, owner, features, plan
):
    _card_data(tenant, owner)
    client.force_login(owner)
    assert 'data-panel-id="kumbung-yield"' in client.get(reverse("dashboard")).content.decode()

    PlanFeature.objects.filter(feature=features["reporting"]).delete()
    cache.clear()
    assert 'data-panel-id="kumbung-yield"' not in client.get(reverse("dashboard")).content.decode()

    PlanFeature.objects.create(plan=plan, feature=features["reporting"])
    cache.clear()
    PlanFeature.objects.filter(feature=features["production-baglog"]).delete()
    cache.clear()
    assert 'data-panel-id="kumbung-yield"' not in client.get(reverse("dashboard")).content.decode()


def test_dashboard_kumbung_panel_empty_state(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert "Belum ada Kumbung aktif." in response.content.decode()
```

- [ ] **Step 4: Jalankan tes dashboard, pastikan GAGAL**

Run: `pytest reporting/tests/test_kumbung_dashboard.py -q`
Expected: FAIL karena panel belum dirender.

- [ ] **Step 5: Implementasi domain, dashboard, dan panel**

- `reporting/kumbung.py`: dataclass beku (`frozen=True`) dan `build_kumbung_cards(tenant)`. Query `Kumbung.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")`. Agregasi `KumbungRackLot` per `rack__kumbung_id` + varietas untuk `Sum("remaining_count")` dan `Sum("quantity")`, serta `HarvestRecord` tanpa filter tanggal per `kumbung_rack__kumbung_id` + varietas untuk `Sum("quantity_kg")`. Gabungkan varietas dari kedua sumber; urutkan nama varietas. Rata-rata varietas = `harvest_kg / total_baglog_count` atau `Decimal("0")`; total kartu dihitung dari penjumlahan lalu dibagi total baglog (bukan rata-rata dari rata-rata).
- `tenancy/views.py`: di `dashboard`, hitung `kumbung_cards_available = bool(production_available and feature_enabled(tenant, "reporting"))`; isi `kumbung_cards = build_kumbung_cards(tenant) if kumbung_cards_available else []` (import lokal); tambahkan keduanya ke context render.
- `tenancy/templates/tenancy/dashboard.html`: tambahkan panel `ledger-panel workspace-panel` dengan `id="hasil-kumbung"`, `data-workspace-panel`, `data-panel-id="kumbung-yield"`, `data-panel-label="Hasil kumbung"` sebelum panel aksi cepat, dibungkus `{% if kumbung_cards_available %}`. Isi panel memakai grid `grid gap-3 md:grid-cols-2` (utilitas yang sudah ada di CSS; **jangan menambah kelas CSS baru**), kartu `rounded-lg border border-line bg-surface-raised p-3`, tabel `table-wrap` + `data-table` dengan kolom `Varietas`, `Baglog aktif`, `Panen s/d kini`, `Rata-rata kg/baglog`, baris `Total`, catatan pembagi, tautan `Buka kumbung` ke `production-kumbung-list`. Kumbung tanpa varietas menampilkan `Belum ada baglog atau panen.`; daftar kartu kosong memakai partial `empty_state.html` dengan `Belum ada Kumbung aktif.`. Gunakan filter `angka_ringkas` untuk angka dan `kg` untuk satuan.

- [ ] **Step 6: Jalankan tes, pastikan PASS**

Run: `pytest reporting/tests/test_kumbung_cards.py reporting/tests/test_kumbung_dashboard.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add reporting/kumbung.py reporting/tests/test_kumbung_cards.py reporting/tests/test_kumbung_dashboard.py tenancy/views.py tenancy/templates/tenancy/dashboard.html
git commit -m "feat(reporting): add Kumbung yield cards to dashboard"
```

---

### Task 6: Dokumentasi dan verifikasi penuh

**Files:**
- Modify: `docs/LAPORAN.md`
- Modify: `docs/STATUS.md`

**Interfaces:**
- Consumes: seluruh implementasi Task 1–5.
- Produces: dokumentasi status dan cakupan laporan yang sesuai dengan perilaku aktual.

- [ ] **Step 1: Perbarui dokumentasi**

- `docs/LAPORAN.md` §2.2: hapus kalimat belum ada ekspor; catat `/laporan/penjualan/pdf/` dan `/laporan/penjualan/excel/`, isi lembar Excel, dan gating `sales`.
- `docs/LAPORAN.md` §2.3: ganti poin "Rekap operasional" agar merujuk `/laporan/operasional/` dengan fitur `reporting`, rincian tahap, stok rak snapshot, panen, dan ekspor PDF/Excel; tetap catat rekap Jamur Segar lengkap menunggu desain stok/HPP.
- `docs/LAPORAN.md` §3: catat gating `reporting` untuk rekap operasional dan `sales` untuk laporan penjualan/ekspornya.
- `docs/LAPORAN.md`: catat panel dashboard “Hasil kumbung” (satu kartu per Kumbung aktif, baglog aktif per varietas, total panen kumulatif, rata-rata kg/baglog dengan pembagi total baglog yang pernah masuk, gating `production-baglog` + `reporting`).
- `docs/STATUS.md`: tambah bagian ringkasan singkat implementasi rekap operasional + ekspor laporan penjualan + kartu hasil Kumbung di dashboard (fitur, route, isi, isolasi tenant, tes). Perbarui "Tahap berikutnya" item 6 agar bagian yang selesai ditandai dan mencatat sisa ekspor laporan keuangan/jamur segar.

- [ ] **Step 2: Verifikasi penuh**

Run dari root repo:

```bash
DJANGO_ENV_FILE="$PWD/.env" pytest -q
ruff check .
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python manage.py check
DJANGO_ENV_FILE="$PWD/.env" .venv/bin/python manage.py makemigrations --check --dry-run
npm run test:theme
npm run test:js
npm run build:css
git diff --exit-code -- static/css/app.css
```

Expected: semua lulus, `makemigrations` = `No changes detected`, dan tidak ada drift CSS.

- [ ] **Step 3: Commit dokumentasi**

```bash
git add docs/LAPORAN.md docs/STATUS.md
git commit -m "docs(reporting): document operational recap and exports"
```

---

## Self-Review

- **Spec coverage:** periode (§Aturan Bisnis), empat tahap, stok rak, panen, kartu hasil Kumbung, gating/role, navigasi, PDF/Excel operasional dan penjualan, sanitasi, pengujian, dan dokumentasi masing-masing tercakup Task 1–6.
- **Type consistency:** `build_operational_report`, `build_kumbung_cards`, dan nama dataclass/properti dipakai konsisten di Task 2–5; context kunci sama dengan template; URL name konsisten di view/template/tes.
- **Review focus:** isolasi tenant/bulan, formula injection, otorisasi, bulan kosong/stok snapshot, desimal/kapasitas kosong, serta kartu Kumbung (panen lintas bulan, denominator total baglog, baris total berbobot, empty state, gating ganda) punya tes di Task 1–5.
- **Proportion:** rencana berisi kontrak, tes, dan nilai yang ditetapkan; implementasi rinci diserahkan ke eksekutor.
