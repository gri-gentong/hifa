import time
from decimal import Decimal
from io import BytesIO
from unittest import mock

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from finance.models import Account, FinanceSetting
from inventory.material_excel import (
    EXPORT_HEADERS,
    HEADERS,
    confirm_import,
    sign_preview,
)
from inventory.models import (
    Material,
    MaterialBalance,
    MaterialImportBatch,
    MaterialMovement,
    UnitOfMeasure,
)
from inventory.services import ensure_default_units, post_material_movement
from tenancy.models import Feature, Membership, PlanFeature

pytestmark = pytest.mark.django_db

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _workbook_bytes(rows, *, headers=None, sheet_title="Bahan"):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    sheet.append(list(headers or HEADERS))
    for row in rows:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _upload(content=None, *, name="bahan.xlsx", rows=None, headers=None):
    if content is None:
        content = _workbook_bytes(rows or [], headers=headers)
    return SimpleUploadedFile(name, content, content_type=XLSX_MIME)


def _preview(client, rows=None, *, mode="create", name="bahan.xlsx", headers=None, content=None):
    return client.post(
        reverse("material-import"),
        {"file": _upload(content, name=name, rows=rows, headers=headers), "mode": mode},
    )


def _material(tenant, name, *, unit_code="kg", **kwargs):
    unit = ensure_default_units(tenant)[unit_code]
    material = Material.objects.create(
        tenant=tenant, name=name, unit=unit, **kwargs
    )
    MaterialBalance.objects.create(material=material)
    return material


def test_template_dan_konvensi_halaman_impor(client, tenant, owner):
    client.force_login(owner)
    materials = client.get(reverse("material-list"))
    assert materials.status_code == 200
    materials_html = materials.content.decode()
    assert reverse("material-import") in materials_html
    assert reverse("material-export") in materials_html
    assert "Impor Excel" in materials_html
    assert "Ekspor Excel" in materials_html
    assert "impor data bahan dari Excel" in materials_html

    page = client.get(reverse("material-import"))
    assert page.status_code == 200
    html = page.content.decode()
    assert 'class="page-header"' in html
    assert "module-tabs" in html
    assert reverse("material-import-template") in html
    assert "Pratinjau impor" not in html
    assert "empty-state" in html
    assert "Belum ada riwayat impor" in html
    assert html.count('class="btn-primary"') == 1
    assert "data-no-modal" in html

    template = client.get(reverse("material-import-template"))
    assert template.status_code == 200
    assert template["Content-Type"] == XLSX_MIME
    assert 'filename="template-impor-bahan-hifa.xlsx"' in template["Content-Disposition"]
    workbook = load_workbook(BytesIO(template.content))
    assert workbook.sheetnames == ["Bahan", "Referensi", "Petunjuk"]
    sheet = workbook["Bahan"]
    assert [cell.value for cell in sheet[1]] == HEADERS
    assert sheet.freeze_panes == "A2"
    assert len(sheet.data_validations.dataValidation) == 5
    for name in (
        "KategoriMaterial",
        "PenggunaanMaterial",
        "FaseProduksi",
        "SatuanAktif",
        "StatusAktif",
    ):
        assert name in workbook.defined_names
    reference_rows = list(workbook["Referensi"].iter_rows(min_row=2, values_only=True))
    assert "Bahan baku" in [row[0] for row in reference_rows]
    assert {"Baglog", "Bibit", "Keduanya"} <= {row[1] for row in reference_rows}
    assert {"Mixing", "Logging", "Sterilisasi", "Inokulasi", "Semua Fase"} <= {
        row[2] for row in reference_rows
    }
    assert [row[3] for row in reference_rows if row[3]] == [
        "Kg",
        "Pcs",
        "Pack",
        "Liter",
        "Sak",
        "Paket",
        "Tabung",
        "Meter",
        "Botol",
    ]
    assert "Ya" in [row[4] for row in reference_rows]


def test_pratinjau_dan_konfirmasi_membuat_bahan_saldo_awal_dan_jurnal(
    client, tenant, owner
):
    client.force_login(owner)
    response = _preview(
        client,
        [
            ["Serbuk Kayu", "Bahan baku", "Baglog", "Semua Fase", "kg", "2", "5.000", "100", "Ya"],
            ["Bekatul", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 2500, 0, "Tidak"],
        ],
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Pratinjau impor" in html
    assert "Serbuk Kayu" in html
    assert "Bekatul" in html
    assert "Impor 2 bahan" in html
    assert "import-confirm-modal" in html
    assert "Unduh laporan error" not in html
    before_dialog = html.split("<dialog", 1)[0]
    assert before_dialog.count('class="btn-primary"') == 1
    assert "Unggah ulang" in html
    assert Material.objects.filter(tenant=tenant).count() == 0
    assert MaterialMovement.objects.count() == 0
    assert MaterialImportBatch.objects.count() == 0
    # Preflight buku besar tidak boleh meninggalkan data saat pratinjau.
    assert Account.objects.filter(tenant=tenant).count() == 0
    assert FinanceSetting.objects.filter(tenant=tenant).count() == 0
    assert list(
        UnitOfMeasure.objects.filter(tenant=tenant)
        .order_by("id")
        .values_list("code", flat=True)
    ) == ["kg", "pcs", "pack", "liter", "sak", "paket", "tabung", "meter", "botol"]
    assert MaterialBalance.objects.count() == 0

    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    assert confirm.url == reverse("material-list")
    assert "material_import_token" not in client.session

    serbuk = Material.objects.get(tenant=tenant, name="Serbuk Kayu")
    assert serbuk.minimum_stock == Decimal("2")
    assert serbuk.unit_price == Decimal("5000")
    assert serbuk.usage == Material.Usage.BAGLOG
    assert serbuk.production_phase == Material.ProductionPhase.ALL
    assert serbuk.current_stock == Decimal("100")
    assert serbuk.balance.inventory_value == Decimal("500000")
    movement = MaterialMovement.objects.get(tenant=tenant, material=serbuk)
    assert movement.kind == MaterialMovement.Kind.OPENING
    assert movement.note == "Impor saldo awal dari Excel"
    assert movement.finance_journal is not None
    assert Account.objects.filter(tenant=tenant).count() == 44
    assert UnitOfMeasure.objects.filter(tenant=tenant).count() == 9

    bekatul = Material.objects.get(tenant=tenant, name="Bekatul")
    assert bekatul.is_active is False
    assert bekatul.current_stock == Decimal("0")
    assert MaterialMovement.objects.filter(material=bekatul).count() == 0

    batch = MaterialImportBatch.objects.get(tenant=tenant)
    assert batch.imported_by == owner
    assert batch.file_name == "bahan.xlsx"
    assert batch.mode == MaterialImportBatch.Mode.CREATE
    assert batch.total_rows == 2
    assert batch.created_count == 2
    assert batch.updated_count == 0

    history_page = client.get(reverse("material-import"))
    assert "bahan.xlsx" in history_page.content.decode()
    assert "Belum ada riwayat impor" not in history_page.content.decode()


def test_pratinjau_menolak_baris_bermasalah_dan_konfirmasi_diblokir(
    client, tenant, owner
):
    client.force_login(owner)
    _material(tenant, "Serbuk Kayu")
    response = _preview(
        client,
        [
            ["Serbuk Kayu", "Bahan baku", "Baglog", "Semua Fase", "kg", 1, 1000, 0, "Ya"],
            ["Valid Baru", "Bahan baku", "Baglog", "Semua Fase", "kg", 1, 1000, 0, "Ya"],
            ["Satuan Salah", "Bahan baku", "tidak-ada", 1, 1000, 0, "Ya"],
            ["Angka Salah", "Bahan baku", "Baglog", "Semua Fase", "kg", "-5", "abc", 0, "Ya"],
            ["Duplikat", "Bahan baku", "Baglog", "Semua Fase", "kg", 1, 1000, 0, "Ya"],
            ["Duplikat", "Bahan baku", "Baglog", "Semua Fase", "kg", 2, 2000, 0, "Ya"],
        ],
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Nama material sudah ada di tenant ini." in html
    assert "Satuan tidak aktif atau bukan milik tenant ini." in html
    assert "Stok Minimum tidak boleh negatif." in html
    assert "Harga per Unit harus berupa angka nol atau lebih." in html
    assert "Nama material duplikat dalam file" in html
    assert "Unduh laporan error" in html
    assert "import-confirm-modal" not in html
    assert Material.objects.filter(tenant=tenant).count() == 1
    assert html.count('class="btn-primary"') == 1

    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    assert confirm.url == reverse("material-import")
    assert Material.objects.filter(tenant=tenant).count() == 1
    assert MaterialImportBatch.objects.count() == 0
    assert "material_import_token" not in client.session


def test_pratinjau_menolak_header_file_dan_ukuran_tidak_valid(client, tenant, owner):
    client.force_login(owner)
    wrong_header = _preview(client, [["A", "B"]], headers=["Nama", "Kategori"])
    assert wrong_header.status_code == 200
    html = wrong_header.content.decode()
    assert "Header kolom tidak sesuai template" in html
    assert "Pratinjau impor" not in html

    wrong_ext = _preview(client, [], name="bahan.csv")
    assert "Format file harus .xlsx." in wrong_ext.content.decode()

    empty = _preview(client, [])
    assert "File tidak memiliki baris bahan untuk diimpor." in empty.content.decode()

    broken = _preview(client, content=b"bukan file excel")
    assert "File Excel tidak dapat dibaca." in broken.content.decode()

    oversized = client.post(
        reverse("material-import"),
        {
            "file": SimpleUploadedFile(
                "besar.xlsx", b"0" * (5 * 1024 * 1024 + 1), content_type=XLSX_MIME
            ),
            "mode": "create",
        },
    )
    assert "Ukuran file maksimal 5 MB." in oversized.content.decode()


def test_mode_perbarui_bahan_lama_dan_aturan_stok_satuan(client, tenant, owner):
    client.force_login(owner)
    existing = _material(
        tenant, "Serbuk Kayu", minimum_stock=Decimal("1"), unit_price=Decimal("1000")
    )
    ensure_default_units(tenant)["pcs"]
    response = _preview(
        client,
        [
            ["Serbuk Kayu", "Kemasan", "Baglog", "Logging", "kg", "3", "2.500", 0, "Tidak"],
            ["Kapur", "Bahan pendukung", "Keduanya", "Semua Fase", "kg", 1, 500, 5, "Ya"],
        ],
        mode="upsert",
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Diperbarui" in html
    assert "Baru" in html
    assert "Impor 2 bahan" in html

    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    existing.refresh_from_db()
    assert existing.kind == Material.Kind.PACKAGING
    assert existing.usage == Material.Usage.BAGLOG
    assert existing.production_phase == Material.ProductionPhase.LOGGING
    assert existing.minimum_stock == Decimal("3")
    assert existing.unit_price == Decimal("2500")
    assert existing.is_active is False
    assert existing.current_stock == Decimal("0")
    kapur = Material.objects.get(tenant=tenant, name="Kapur")
    assert kapur.usage == Material.Usage.BOTH
    assert kapur.production_phase == Material.ProductionPhase.ALL
    assert kapur.current_stock == Decimal("5")
    batch = MaterialImportBatch.objects.get(tenant=tenant)
    assert batch.mode == MaterialImportBatch.Mode.UPSERT
    assert batch.created_count == 1
    assert batch.updated_count == 1

    # Stok awal untuk bahan lama ditolak.
    opening_existing = _preview(
        client,
        [["Serbuk Kayu", "Kemasan", "Baglog", "Logging", "kg", 3, 2500, 1, "Tidak"]],
        mode="upsert",
    )
    assert (
        "Stok Awal hanya untuk material baru"
        in opening_existing.content.decode()
    )

    # Satuan bahan lama yang sudah bermutasi tidak boleh diubah.
    MaterialMovement.objects.create(
        tenant=tenant,
        material=existing,
        kind=MaterialMovement.Kind.ADJUSTMENT_IN,
        quantity_delta=Decimal("1"),
        unit_cost=Decimal("1"),
        note="uji",
    )
    unit_change = _preview(
        client,
        [["Serbuk Kayu", "Kemasan", "Baglog", "Logging", "pcs", 3, 2500, 0, "Ya"]],
        mode="upsert",
    )
    assert (
        "Satuan tidak dapat diubah karena material sudah memiliki mutasi stok."
        in unit_change.content.decode()
    )


def test_token_pratinjau_kedaluwarsa_atau_bukan_milik_tenant(client, tenant, owner):
    client.force_login(owner)
    row = {
        "row_number": 2,
        "name": "Bahan Token",
        "kind": "raw",
        "kind_label": "Bahan baku",
        "usage": "baglog",
        "usage_label": "Baglog",
        "production_phase": "all",
        "production_phase_label": "Semua Fase",
        "unit_id": ensure_default_units(tenant)["kg"].pk,
        "unit_label": "kg",
        "minimum_stock": "0",
        "unit_price": "0",
        "opening_qty": "0",
        "is_active": True,
        "action": "create",
        "errors": [],
    }
    token = sign_preview([row], tenant, owner, "create", "bahan.xlsx")
    with mock.patch(
        "django.core.signing.time.time", return_value=time.time() - 4000
    ):
        stale_token = sign_preview([row], tenant, owner, "create", "bahan.xlsx")
    with pytest.raises(ValueError, match="kedaluwarsa"):
        confirm_import(stale_token, tenant, owner)

    unauthorized = client.post(reverse("material-import-confirm"))
    assert unauthorized.status_code == 302
    assert Material.objects.filter(tenant=tenant).count() == 0

    other = _material_with_other_tenant()
    with pytest.raises(ValueError, match="tidak sesuai tenant"):
        confirm_import(token, other, owner)


def _material_with_other_tenant():
    from django.contrib.auth import get_user_model

    from tenancy.models import Plan, Subscription, Tenant

    user = get_user_model().objects.create_user(
        email="lain@hifa", password="rahasia-kuat-123"
    )
    tenant = Tenant.objects.create(
        name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE, email=user.email
    )
    Membership.objects.create(user=user, tenant=tenant, role=Membership.Role.OWNER)
    plan = Plan.objects.first()
    Subscription.objects.create(tenant=tenant, plan=plan, status=Subscription.Status.ACTIVE)
    return tenant


def test_ekspor_excel_filter_dan_laporan_error_aman_formula(client, tenant, owner):
    client.force_login(owner)
    ensure_default_units(tenant)
    dangerous = "=HYPERLINK(\"http://contoh.id\",\"klik\")"
    _material(tenant, dangerous, minimum_stock=Decimal("1"), unit_price=Decimal("1000"))
    serbuk = _material(
        tenant, "Serbuk Gergaji", minimum_stock=Decimal("2"), unit_price=Decimal("5000")
    )
    post_material_movement(
        tenant=tenant,
        material_id=serbuk.pk,
        kind=MaterialMovement.Kind.ADJUSTMENT_IN,
        quantity=Decimal("10"),
        unit_cost=Decimal("5000"),
        user=owner,
    )

    exported = client.get(reverse("material-export"))
    assert exported.status_code == 200
    assert exported["Content-Type"] == XLSX_MIME
    workbook = load_workbook(BytesIO(exported.content))
    sheet = workbook.active
    assert [cell.value for cell in sheet[1]] == EXPORT_HEADERS
    names = [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)]
    assert "'" + dangerous in names
    assert "Serbuk Gergaji" in names
    serbuk_row = next(
        row
        for row in sheet.iter_rows(min_row=2, values_only=True)
        if row[0] == "Serbuk Gergaji"
    )
    assert serbuk_row[4] == "Kg"
    assert serbuk_row[7] == 10
    assert serbuk_row[8] == 50000
    assert serbuk_row[9] == "Ya"
    assert serbuk_row[2] == "Baglog"
    assert serbuk_row[3] == "Semua Fase"

    filtered = client.get(reverse("material-export"), {"q": "Serbuk"})
    filtered_sheet = load_workbook(BytesIO(filtered.content)).active
    filtered_names = [
        row[0] for row in filtered_sheet.iter_rows(min_row=2, values_only=True)
    ]
    assert filtered_names == ["Serbuk Gergaji"]

    low_stock = client.get(reverse("material-export"), {"stock": "low"})
    low_sheet = load_workbook(BytesIO(low_stock.content)).active
    assert [row[0] for row in low_sheet.iter_rows(min_row=2, values_only=True)] == [
        "'" + dangerous
    ]

    preview = _preview(
        client,
        [
            ["Serbuk Gergaji", "Bahan baku", "Baglog", "Semua Fase", "kg", 1, 1000, 0, "Ya"],
            ["=2+2", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 0, 0, "Ya"],
        ],
    )
    assert preview.status_code == 200
    report = client.get(reverse("material-import-error"))
    assert report.status_code == 200
    assert report["Content-Type"] == XLSX_MIME
    report_sheet = load_workbook(BytesIO(report.content)).active
    headers = [cell.value for cell in report_sheet[1]]
    assert headers == ["Baris", *HEADERS, "Status", "Error"]
    report_rows = list(report_sheet.iter_rows(min_row=2, values_only=True))
    assert report_rows[0][0] == 2
    assert report_rows[0][1] == "Serbuk Gergaji"
    assert report_rows[0][10] == "Error"
    assert "Nama material sudah ada di tenant ini." in report_rows[0][11]
    assert report_rows[1][1] == "'=2+2"
    assert report_rows[1][10] == "Baru"


def test_hak_akses_feature_gating_dan_impor_tanpa_keuangan(
    client, tenant, owner, make_member
):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    operator_list = client.get(reverse("material-list")).content.decode()
    assert reverse("material-export") in operator_list
    assert reverse("material-import") not in operator_list
    assert client.get(reverse("material-import")).status_code == 403
    assert client.get(reverse("material-export")).status_code == 200
    assert client.get(reverse("material-import-template")).status_code == 200
    assert _preview(client, []).status_code == 403
    assert client.post(reverse("material-import-confirm")).status_code == 403

    client.force_login(owner)
    assert client.get(reverse("material-import")).status_code == 200

    plan = tenant.current_subscription.plan
    PlanFeature.objects.filter(plan=plan, feature__code="finance").delete()
    cache.clear()
    response = _preview(
        client,
        [["Bahan Tanpa Jurnal", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 1000, 5, "Ya"]],
    )
    assert response.status_code == 200
    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    material = Material.objects.get(tenant=tenant, name="Bahan Tanpa Jurnal")
    movement = MaterialMovement.objects.get(tenant=tenant, material=material)
    assert movement.finance_journal is None
    assert not Account.objects.filter(tenant=tenant).exists()

    Feature.objects.filter(code="stock-material").update(is_active=False)
    cache.clear()
    assert client.get(reverse("material-import")).status_code == 403
    assert client.get(reverse("material-export")).status_code == 403
    assert client.get(reverse("material-import-template")).status_code == 403


def test_format_angka_lokal_batas_dan_stok_awal_bahan_nonaktif(client, tenant, owner):
    client.force_login(owner)
    response = _preview(
        client,
        [
            [
                "Bahan Desimal",
                "bahan baku",
                "Baglog",
                "Semua Fase",
                "KG",
                "1.234,5",
                "12.500,25",
                "0,5",
                "",
            ],
            ["Nonaktif Berstok", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 1000, 1, "Tidak"],
            ["Aktif Salah", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 1000, 0, "Mungkin"],
            ["Angka Besar", "Bahan baku", "Baglog", "Semua Fase", "kg", "1" * 12, 0, 0, "Ya"],
            ["Desimal Panjang", "Bahan baku", "Baglog", "Semua Fase", "kg", "1,12345", 0, 0, "Ya"],
            ["Bool Salah", "Bahan baku", "Baglog", "Semua Fase", "kg", True, 0, 0, "Ya"],
            [None, "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 0, 0, "Ya"],
        ],
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Material nonaktif tidak dapat memiliki Stok Awal." in html
    assert "Material Aktif harus Ya atau Tidak." in html
    assert "Stok Minimum melebihi batas 15 digit dan 4 angka desimal." in html
    assert "Desimal Panjang melebihi" not in html
    assert "Stok Minimum harus berupa angka nol atau lebih." in html
    assert "Nama material wajib diisi." in html
    # Baris valid tetap diparse dengan format Indonesia dan aktif default Ya.
    assert "Bahan Desimal" in html
    assert "Rp 12.500" in html
    assert "12.500,25" not in html

    # Pastikan parsing angka lokal dan aktif default tersimpan saat hanya satu baris valid.
    ok = _preview(
        client,
        [["Bahan Desimal", "bahan baku", "Baglog", "Semua Fase", "KG", "1.234,5", "12.500,25", "0,5", ""]],
    )
    assert "Impor 1 bahan" in ok.content.decode()
    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    material = Material.objects.get(tenant=tenant, name="Bahan Desimal")
    assert material.kind == Material.Kind.RAW
    assert material.minimum_stock == Decimal("1234.5000")
    assert material.unit_price == Decimal("12500.2500")
    assert material.is_active is True
    assert material.current_stock == Decimal("0.5000")


def test_unit_boleh_diubah_di_mode_upsert_bila_belum_ada_mutasi(client, tenant, owner):
    client.force_login(owner)
    existing = _material(tenant, "Bahan Lama")
    ensure_default_units(tenant)
    response = _preview(
        client,
        [["Bahan Lama", "Kemasan", "Baglog", "Logging", "pcs", 2, 1000, 0, "Ya"]],
        mode="upsert",
    )
    assert response.status_code == 200
    assert "Impor 1 bahan" in response.content.decode()
    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    existing.refresh_from_db()
    assert existing.unit.code == "pcs"
    assert existing.kind == Material.Kind.PACKAGING


def test_konfirmasi_atomik_rollback_semua_bila_satu_baris_gagal(tenant, owner):
    from inventory import material_excel

    ensure_default_units(tenant)
    payload_rows = material_excel.preview_workbook(
        _upload(
            rows=[
                ["Baris Pertama", "Bahan baku", "Baglog", "Semua Fase", "kg", 1, 1000, 0, "Ya"],
                ["Baris Kedua", "Bahan baku", "Baglog", "Semua Fase", "kg", 1, 1000, 5, "Ya"],
            ]
        ),
        tenant,
        mode="create",
        user=owner,
    )
    token = material_excel.sign_preview(payload_rows, tenant, owner, "create", "bahan.xlsx")
    with mock.patch(
        "inventory.material_excel.post_material_movement",
        side_effect=ValueError("gagal uji mutasi"),
    ):
        with pytest.raises(ValueError, match="Baris 3"):
            confirm_import(token, tenant, owner)
    assert Material.objects.filter(tenant=tenant).count() == 0
    assert MaterialBalance.objects.count() == 0
    assert MaterialMovement.objects.count() == 0
    assert MaterialImportBatch.objects.count() == 0


def test_preflight_buku_besar_tidak_siap_menandai_baris_error(
    client, tenant, owner, monkeypatch
):
    client.force_login(owner)
    monkeypatch.setattr(
        "finance.posting.material_opening_setup_error",
        lambda *args, **kwargs: "Buku besar belum siap: COA rusak.",
    )
    response = _preview(
        client, [["Bahan Gagal", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 1000, 2, "Ya"]]
    )
    html = response.content.decode()
    assert "Buku besar belum siap: COA rusak." in html
    assert "Unduh laporan error" in html
    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    assert Material.objects.filter(tenant=tenant).count() == 0


def test_batas_seribu_baris_dan_sepuluh_riwayat_impor(client, tenant, owner):
    client.force_login(owner)
    too_many = _preview(
        client,
        [
            [f"Bahan {index}", "Bahan baku", "Baglog", "Semua Fase", "kg", 0, 0, 0, "Ya"]
            for index in range(1001)
        ],
    )
    assert "File melebihi batas maksimal 1.000 baris data." in too_many.content.decode()

    for index in range(12):
        MaterialImportBatch.objects.create(
            tenant=tenant,
            imported_by=owner,
            file_name=f"impor-{index:02d}.xlsx",
            total_rows=1,
            created_count=1,
        )
    page = client.get(reverse("material-import"))
    html = page.content.decode()
    assert "impor-11.xlsx" in html
    assert "impor-02.xlsx" in html
    assert "impor-01.xlsx" not in html
    assert "impor-00.xlsx" not in html


def test_penggunaan_dan_fase_produksi_divalidasi_serta_berdefault(
    client, tenant, owner
):
    client.force_login(owner)
    invalid = _preview(
        client,
        [
            ["Penggunaan Salah", "Bahan baku", "lainnya", "Semua Fase", "kg", 0, 0, 0, "Ya"],
            ["Fase Salah", "Bahan baku", "Baglog", "pengeringan", "kg", 0, 0, 0, "Ya"],
        ],
    )
    html = invalid.content.decode()
    assert "Penggunaan tidak dikenal" in html
    assert "Fase Produksi tidak dikenal" in html
    assert "Unduh laporan error" in html
    assert Material.objects.filter(tenant=tenant).count() == 0

    response = _preview(
        client,
        [
            ["Bibit PDA", "Bahan baku", "Bibit", "Inokulasi", "kg", 0, 1000, 0, "Ya"],
            ["Serbuk Default", "Bahan baku", "", "", "kg", 0, 1000, 0, "Ya"],
            ["Kode Baku", "Bahan baku", "both", "sterilization", "kg", 0, 1000, 0, "Ya"],
        ],
    )
    assert response.status_code == 200
    assert "Impor 3 bahan" in response.content.decode()
    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    bibit = Material.objects.get(tenant=tenant, name="Bibit PDA")
    assert bibit.usage == Material.Usage.BIBIT
    assert bibit.production_phase == Material.ProductionPhase.INOCULATION
    default = Material.objects.get(tenant=tenant, name="Serbuk Default")
    assert default.usage == Material.Usage.BAGLOG
    assert default.production_phase == Material.ProductionPhase.ALL
    kode = Material.objects.get(tenant=tenant, name="Kode Baku")
    assert kode.usage == Material.Usage.BOTH
    assert kode.production_phase == Material.ProductionPhase.STERILIZATION


def test_token_pratinjau_lama_tanpa_penggunaan_dan_fase_memakai_default(
    tenant, owner
):
    unit = ensure_default_units(tenant)["kg"]
    row = {
        "row_number": 2,
        "name": "Bahan Lama",
        "kind": "raw",
        "kind_label": "Bahan baku",
        "unit_id": unit.pk,
        "unit_code": "kg",
        "unit_label": "kg",
        "minimum_stock": "0",
        "unit_price": "0",
        "opening_qty": "0",
        "is_active": True,
        "action": "create",
        "errors": [],
    }
    token = sign_preview([row], tenant, owner, "create", "lama.xlsx")
    confirm_import(token, tenant, owner)
    material = Material.objects.get(tenant=tenant, name="Bahan Lama")
    assert material.usage == Material.Usage.BAGLOG
    assert material.production_phase == Material.ProductionPhase.ALL


def test_ekspor_menghormati_filter_penggunaan_dan_fase(client, tenant, owner):
    client.force_login(owner)
    ensure_default_units(tenant)
    _material(tenant, "Serbuk Kayu")
    _material(
        tenant,
        "Bibit F2",
        usage=Material.Usage.BIBIT,
        production_phase=Material.ProductionPhase.INOCULATION,
    )
    _material(
        tenant,
        "Air",
        usage=Material.Usage.BOTH,
        production_phase=Material.ProductionPhase.ALL,
    )
    response = client.get(
        reverse("material-export"),
        {"penggunaan": "bibit", "fase": "inoculation"},
    )
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content)).active
    assert [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)] == [
        "Bibit F2"
    ]


def test_impor_hanya_menerima_sembilan_satuan_baku(client, tenant, owner):
    client.force_login(owner)
    UnitOfMeasure.objects.create(tenant=tenant, code="g", name="Gram")
    response = _preview(
        client,
        [
            ["Lama Gram", "Bahan baku", "Baglog", "Semua Fase", "g", 0, 0, 0, "Ya"],
            ["Lama Gram Nama", "Bahan baku", "Baglog", "Semua Fase", "Gram", 0, 0, 0, "Ya"],
            ["Lama Kilogram", "Bahan baku", "Baglog", "Semua Fase", "Kilogram", 0, 0, 0, "Ya"],
            ["Baku Label", "Bahan baku", "Baglog", "Semua Fase", "Kg", 0, 0, 0, "Ya"],
            ["Baku Tabung", "Bahan baku", "Baglog", "Semua Fase", "tabung", 0, 0, 0, "Ya"],
        ],
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert html.count("Satuan tidak aktif atau bukan milik tenant ini.") == 3
    summary = response.context["preview_summary"]
    assert summary["total"] == 5
    assert summary["valid_count"] == 2
    assert summary["error_count"] == 3

    valid = _preview(
        client,
        [
            ["Baku Label", "Bahan baku", "Baglog", "Semua Fase", "Kg", 0, 0, 0, "Ya"],
            ["Baku Tabung", "Bahan baku", "Baglog", "Semua Fase", "tabung", 0, 0, 0, "Ya"],
        ],
    )
    assert valid.status_code == 200
    assert "Impor 2 bahan" in valid.content.decode()
    confirm = client.post(reverse("material-import-confirm"))
    assert confirm.status_code == 302
    assert set(Material.objects.filter(tenant=tenant).values_list("name", flat=True)) == {
        "Baku Label",
        "Baku Tabung",
    }
    assert Material.objects.get(tenant=tenant, name="Baku Label").unit.name == "Kg"
    assert Material.objects.get(tenant=tenant, name="Baku Tabung").unit.name == "Tabung"
