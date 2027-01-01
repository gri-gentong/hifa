import re
from decimal import Decimal
from pathlib import Path

import pytest
from django.urls import reverse
from django.utils import timezone

from inventory.models import (
    Material,
    MaterialPurchase,
    MaterialPurchasePayment,
    Supplier,
)
from inventory.services import ensure_default_units
from tenancy.models import Membership, Tenant

pytestmark = pytest.mark.django_db


def _unit(tenant):
    return ensure_default_units(tenant)["kg"]


def _material(tenant, name="Serbuk Kayu", **kwargs):
    return Material.objects.create(
        tenant=tenant,
        name=name,
        unit=_unit(tenant),
        minimum_stock=Decimal("2"),
        unit_price=Decimal("5000"),
        **kwargs,
    )


def test_halaman_inventori_dan_modal(client, tenant, owner):
    client.force_login(owner)
    material = _material(tenant)

    response = client.get(reverse("material-list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Persediaan Bahan" in html
    assert "filter-form" in html
    assert "Riwayat mutasi stok" in html
    assert material.name in html

    response = client.get(reverse("material-create"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Tambah Material" in html
    assert 'class="form-page"' in html
    assert 'data-angka="qty"' in html
    assert 'data-angka="tarif"' in html
    assert "Penggunaan" in html
    assert "Fase produksi" in html

    response = client.get(reverse("supplier-list"))
    assert response.status_code == 200
    assert "filter-form" in response.content.decode()
    assert "Tambah pemasok" in response.content.decode()

    response = client.get(reverse("material-purchases"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Pembelian Bahan" in html
    assert "filter-form" in html
    assert "Catat pembelian" in html
    form_response = client.get(reverse("material-purchase-create"))
    assert form_response.status_code == 200
    form_html = form_response.content.decode()
    assert 'class="form-page"' in form_html
    assert "data-line-repeater" in form_html
    assert "data-next-index" in form_html


def test_tombol_tambah_baris_pembelian_di_bawah_kiri_form_page(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("material-purchase-create"))
    assert response.status_code == 200
    html = response.content.decode()
    repeater = html.split("data-line-repeater", 1)[1]
    assert repeater.find("data-add-line") > repeater.find("data-repeater-rows")
    assert re.search(
        r'<div class="[^"]*\bjustify-start\b[^"]*"[^>]*>\s*'
        r"<button\b[^>]*\bdata-add-line\b",
        repeater,
    )


def test_filter_penggunaan_dan_fase_produksi_di_daftar_material(client, tenant, owner):
    client.force_login(owner)
    _material(
        tenant,
        "Sekam",
        usage=Material.Usage.BAGLOG,
        production_phase=Material.ProductionPhase.MIXING,
    )
    _material(
        tenant,
        "Bibit F1",
        usage=Material.Usage.BIBIT,
        production_phase=Material.ProductionPhase.INOCULATION,
    )
    _material(
        tenant,
        "Air",
        usage=Material.Usage.BOTH,
        production_phase=Material.ProductionPhase.ALL,
    )

    response = client.get(reverse("material-list"))
    html = response.content.decode()
    assert 'data-label="Material">Sekam</td>' in html
    assert 'data-label="Material">Bibit F1</td>' in html
    assert 'data-label="Material">Air</td>' in html
    assert "Mixing" in html
    assert "Inokulasi" in html
    assert "Semua Fase" in html

    by_usage = client.get(reverse("material-list"), {"penggunaan": "bibit"})
    html = by_usage.content.decode()
    assert 'data-label="Material">Bibit F1</td>' in html
    assert 'data-label="Material">Sekam</td>' not in html
    assert 'data-label="Material">Air</td>' not in html

    by_phase = client.get(reverse("material-list"), {"fase": "mixing"})
    html = by_phase.content.decode()
    assert 'data-label="Material">Sekam</td>' in html
    assert 'data-label="Material">Bibit F1</td>' not in html
    assert 'data-label="Material">Air</td>' not in html

    filtered = client.get(
        reverse("material-list"), {"penggunaan": "bibit", "fase": "inoculation"}
    ).content.decode()
    assert (
        reverse("material-export") + "?penggunaan=bibit&amp;fase=inoculation"
        in filtered
    )


def test_buat_material_pemasok_dan_pembelian_lewat_form(client, tenant, owner):
    client.force_login(owner)
    unit = _unit(tenant)
    response = client.post(
        reverse("material-create"),
        {
            "name": "Serbuk Gergaji",
            "kind": "raw",
            "usage": "both",
            "production_phase": "mixing",
            "unit": unit.pk,
            "minimum_stock": "1,5",
            "unit_price": "10.000",
            "opening_stock": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    material = Material.objects.get(tenant=tenant, name="Serbuk Gergaji")
    assert material.minimum_stock == Decimal("1.5")
    assert material.unit_price == Decimal("10000")
    assert material.usage == Material.Usage.BOTH
    assert material.production_phase == Material.ProductionPhase.MIXING

    # nama duplikat ditolak tanpa error 500
    response = client.post(
        reverse("material-create"),
        {
            "name": "serbuk gergaji",
            "kind": "raw",
            "usage": "baglog",
            "production_phase": "all",
            "unit": unit.pk,
            "minimum_stock": "0",
            "unit_price": "0",
            "opening_stock": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 200
    assert "Nama material sudah dipakai" in response.content.decode()

    response = client.post(
        reverse("supplier-create"),
        {
            "name": "CV Pemasok",
            "phone": "081234",
            "email": "pemasok@contoh.id",
            "address": "Bandung",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    supplier = Supplier.objects.get(tenant=tenant, name="CV Pemasok")

    # draft tidak valid membuka kembali modal dengan pesan kesalahan
    response = client.post(
        reverse("material-purchase-create"),
        {
            "purchase_date": timezone.localdate().isoformat(),
            "supplier": supplier.pk,
            "payment_type": "cash",
            "extra_cost": "0",
            "note": "",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert 'class="form-page"' in html
    assert "Tambahkan minimal satu baris" in html

    response = client.post(
        reverse("material-purchase-create"),
        {
            "purchase_date": timezone.localdate().isoformat(),
            "supplier": supplier.pk,
            "payment_type": "credit",
            "extra_cost": "1.000",
            "note": "Pembelian pertama",
            "lines-0-material": material.pk,
            "lines-0-quantity": "10",
            "lines-0-unit_cost": "5.000",
        },
    )
    assert response.status_code == 302
    purchase = MaterialPurchase.objects.get(tenant=tenant)
    assert purchase.status == MaterialPurchase.Status.DRAFT
    assert purchase.extra_cost == Decimal("1000")

    detail = client.get(reverse("material-purchase-detail", args=[purchase.pk]))
    assert detail.status_code == 200
    html = detail.content.decode()
    assert purchase.reference in html
    assert "Konfirmasi penerimaan" in html
    assert "Hapus draft" in html

    response = client.post(
        reverse("material-purchase-receive", args=[purchase.pk]),
        {"next": "list"},
    )
    assert response.status_code == 302
    purchase.refresh_from_db()
    assert purchase.status == MaterialPurchase.Status.RECEIVED
    material.refresh_from_db()
    assert material.current_stock == Decimal("10")
    assert b"berhasil" not in response.content  # redirect; pesan tampil di halaman tujuan

    # setelah diterima, modal pembayaran menyediakan pembelian kredit
    response = client.get(reverse("material-purchases"))
    html = response.content.decode()
    assert "Bayar utang" in html
    assert "payment-modal" in html

    response = client.post(
        reverse("material-purchase-pay"),
        {
            "purchase": purchase.pk,
            "payment_date": timezone.localdate().isoformat(),
            "amount": "10.000",
            "reference": "TRF-01",
            "note": "Cicilan",
            "origin": "list",
            "next": "list",
        },
    )
    assert response.status_code == 302
    assert MaterialPurchasePayment.objects.filter(purchase=purchase).count() == 1

    detail = client.get(reverse("material-purchase-detail", args=[purchase.pk]))
    assert detail.status_code == 200
    assert "TRF-01" in detail.content.decode()


def test_hak_akses_inventori_operator_dan_manajer(client, tenant, owner, make_member):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    material = _material(tenant, name="Bahan Operator")

    client.force_login(operator)
    assert client.get(reverse("material-list")).status_code == 200
    assert client.get(reverse("supplier-list")).status_code == 200
    assert client.get(reverse("material-purchases")).status_code == 200
    assert client.get(reverse("material-create")).status_code == 403
    assert client.get(reverse("supplier-create")).status_code == 403
    assert client.get(reverse("material-movement")).status_code == 403
    assert client.post(
        reverse("material-purchase-create"),
        {"purchase_date": timezone.localdate().isoformat()},
    ).status_code == 403
    assert client.post(reverse("material-purchase-pay"), {}).status_code == 403

    client.force_login(manager)
    assert client.get(reverse("material-create")).status_code == 200
    assert client.get(reverse("material-movement")).status_code == 200
    response = client.post(
        reverse("material-movement"),
        {
            "material": material.pk,
            "kind": "adjustment_in",
            "quantity": "3",
            "unit_cost": "4.000",
            "note": "Koreksi stok",
        },
    )
    assert response.status_code == 302
    material.refresh_from_db()
    assert material.current_stock == Decimal("3")
    response = client.post(
        reverse("supplier-create"),
        {"name": "Pemasok Manajer", "phone": "", "email": "", "address": "", "is_active": "on"},
    )
    assert response.status_code == 302


def test_fitur_persediaan_nonaktif_ditolak(client, tenant, owner, features):
    client.force_login(owner)
    assert client.get(reverse("material-list")).status_code == 200
    features["stock"].is_active = False
    features["stock"].save(update_fields=["is_active"])
    assert client.get(reverse("material-list")).status_code == 403
    assert client.get(reverse("supplier-list")).status_code == 403
    assert client.get(reverse("material-purchases")).status_code == 403


def test_isolasi_tenant_lewat_view(client, tenant, owner, make_member, plan):
    from tenancy.models import Subscription

    second = Tenant.objects.create(name="Tenant Kedua", slug="tenant-kedua", status=Tenant.Status.ACTIVE)
    second_owner = make_member("kedua@hifa", Membership.Role.OWNER, tenant=second)
    Subscription.objects.create(tenant=second, plan=plan, status=Subscription.Status.ACTIVE)
    material = _material(tenant, name="Material Rahasia")
    supplier = Supplier.objects.create(tenant=tenant, name="Pemasok Rahasia")
    purchase = MaterialPurchase.objects.create(
        tenant=tenant,
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CASH,
        purchase_date=timezone.localdate(),
        reference="PB-RAHASIA",
    )
    client.force_login(second_owner)
    response = client.get(reverse("material-list"))
    assert response.status_code == 200
    assert "Material Rahasia" not in response.content.decode()
    assert client.get(reverse("material-edit", args=[material.pk])).status_code == 404
    assert client.get(reverse("supplier-edit", args=[supplier.pk])).status_code == 404
    assert client.get(reverse("material-purchase-detail", args=[purchase.pk])).status_code == 404
    response = client.post(
        reverse("material-purchase-delete", args=[purchase.pk])
    )
    assert response.status_code == 302
    assert MaterialPurchase.objects.filter(pk=purchase.pk).exists()


def test_tabel_material_ringkas_dan_modal_detail_memuat_semua_informasi(
    client, tenant, owner
):
    client.force_login(owner)
    material = _material(
        tenant,
        name="Serbuk Kayu",
        usage=Material.Usage.BAGLOG,
        production_phase=Material.ProductionPhase.MIXING,
    )
    other = _material(tenant, name="Air")

    response = client.get(reverse("material-list"))
    html = response.content.decode()
    section = html.split("Daftar material", 1)[1].split("Riwayat mutasi stok", 1)[0]
    thead = section.split("<thead>", 1)[1].split("</thead>", 1)[0]

    assert re.findall(r"<th[^>]*>(.*?)</th>", thead) == [
        "Material",
        "Klasifikasi",
        "Stok",
        "Stok minimum",
        "Harga/unit",
        "Kondisi",
        "Aksi",
    ]
    assert f'data-modal-template="material-detail-{material.pk}"' in section
    assert f'id="material-detail-{material.pk}"' in section
    assert f'id="material-detail-{other.pk}"' in section

    dialog = section.split(
        f'<template id="material-detail-{material.pk}"', 1
    )[1].split("</template>", 1)[0]
    other_dialog = section.split(
        f'<template id="material-detail-{other.pk}"', 1
    )[1].split("</template>", 1)[0]
    assert "Serbuk Kayu" in dialog
    assert "Serbuk Kayu" not in other_dialog
    assert "Air" in other_dialog
    for label in (
        "Varietas",
        "Jenis Bibit",
        "Kategori",
        "Penggunaan",
        "Fase produksi",
        "Stok tersedia",
        "Stok minimum",
        "Harga per unit",
    ):
        assert label in dialog
    for value in ("Serbuk Kayu", "Bahan baku", "Baglog", "Mixing", "Kg", "5.000"):
        assert value in dialog
    assert 'data-label="Stok minimum">2 Kg</td>' in section
    assert 'data-label="Harga/unit">Rp 5.000</td>' in section
    assert 'class="row-menu__trigger material-stock-table__action-trigger"' in section
    assert "<span>Aksi</span>" in section
    assert "Riwayat harga" in section
    assert "Edit" in section
    assert "Koreksi harga" in section


def test_tabel_material_kosong_memakai_colspan_ringkas(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("material-list"))
    assert response.status_code == 200
    assert 'colspan="7"' in response.content.decode()


def test_operator_melihat_detail_tanpa_aksi_kelola_material(
    client, tenant, owner, make_member
):
    operator = make_member("operator-detail@hifa", Membership.Role.OPERATOR)
    material = _material(tenant, name="Bahan Detail")
    client.force_login(operator)
    html = client.get(reverse("material-list")).content.decode()
    section = html.split("Daftar material", 1)[1].split("Riwayat mutasi stok", 1)[0]

    assert f'data-modal-template="material-detail-{material.pk}"' in section
    assert "Riwayat harga" in section
    assert reverse("material-edit", args=[material.pk]) not in section
    assert reverse("material-price-correction", args=[material.pk]) not in section


def test_tampilan_ledger_inventori_pembelian_dan_pemasok(client, tenant, owner):
    client.force_login(owner)
    material = _material(tenant)
    supplier = Supplier.objects.create(tenant=tenant, name="CV Ledger")
    purchase = MaterialPurchase.objects.create(
        tenant=tenant,
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CASH,
        purchase_date=timezone.localdate(),
    )

    for name in ("material-list", "supplier-list", "material-purchases"):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert 'class="signal-strip' in html, name
        assert 'class="metric-card' not in html, name
        assert 'class="ledger-panel' in html, name
        assert 'class="status-badge' in html, name
        assert "ui-icon" in html, name

    materials_html = client.get(reverse("material-list")).content.decode()
    assert "text-right" in materials_html
    assert material.name in materials_html

    purchases_html = client.get(reverse("material-purchases")).content.decode()
    assert "font-mono" in purchases_html

    detail = client.get(reverse("material-purchase-detail", args=[purchase.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert 'class="signal-strip' in detail_html
    assert 'class="ledger-panel' in detail_html
    assert 'class="status-badge' in detail_html
    assert 'class="metric-card' not in detail_html


def test_workbench_inventori_filter_lanjutan_row_menu_dan_kartu_mobile(
    client, tenant, owner
):
    client.force_login(owner)
    material = _material(tenant, name="Bahan Workbench")
    purchase = MaterialPurchase.objects.create(
        tenant=tenant,
        reference="PO-WORKBENCH",
        payment_type=MaterialPurchase.PaymentType.CASH,
    )

    materials_html = client.get(reverse("material-list")).content.decode()
    assert "filter-form__search" in materials_html
    assert '<details class="filter-details"' in materials_html
    assert 'class="row-menu"' in materials_html
    assert "record-table" in materials_html
    assert 'data-label="Material"' in materials_html
    assert 'aria-label="Aksi material' in materials_html
    assert material.name in materials_html

    purchases_html = client.get(reverse("material-purchases")).content.decode()
    assert "filter-form__search" in purchases_html
    assert '<details class="filter-details"' in purchases_html
    assert 'class="row-menu"' in purchases_html
    assert "record-table" in purchases_html
    assert 'aria-label="Aksi pembelian' in purchases_html
    assert "PO-WORKBENCH" in purchases_html

    detail_html = client.get(
        reverse("material-purchase-detail", args=[purchase.pk])
    ).content.decode()
    assert "status-path" in detail_html
    assert "Draft" in detail_html and "Diterima" in detail_html
    assert "Dokumen terkait" in detail_html
    assert "Riwayat pembayaran" in detail_html

    css = (
        Path(__file__).resolve().parents[2] / "static/css/input.css"
    ).read_text(encoding="utf-8")
    for marker in (".filter-details", ".row-menu", ".record-table", ".status-path"):
        assert marker in css, marker


def test_movement_history_shows_sale_kind_label_and_filter(client, tenant, owner):
    from inventory.models import MaterialBalance, MaterialMovement
    from inventory.services import post_material_movement

    client.force_login(owner)
    material = _material(tenant, "Serbuk Uji Riwayat")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("20"),
        unit_cost=Decimal("4000"),
        note="Catatan awal unik",
        user=owner,
    )
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.SALE,
        quantity=Decimal("3"),
        note="Catatan penjualan unik",
        user=owner,
    )

    response = client.get(reverse("material-list"))
    assert response.status_code == 200
    assert "Penjualan" in response.content.decode()
    assert MaterialBalance.objects.get(material=material).on_hand == Decimal("17.0000")

    filtered = client.get(reverse("material-list"), {"movement_kind": "sale"})
    assert filtered.status_code == 200
    html = filtered.content.decode()
    assert "Catatan penjualan unik" in html
    assert "Catatan awal unik" not in html

def test_mutasi_stok_pesan_sebut_material_jenis_dan_saldo(client, tenant, make_member):
    manager = make_member("manajer-mutasi@hifa", Membership.Role.MANAGER)
    material = _material(tenant, name="Bahan Mutasi")
    client.force_login(manager)
    response = client.post(
        reverse("material-movement"),
        {
            "material": material.pk,
            "kind": "adjustment_in",
            "quantity": "3",
            "unit_cost": "4.000",
            "note": "Koreksi stok",
        },
        follow=True,
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Mutasi stok Bahan Mutasi berhasil dicatat" in html
    assert f"Penyesuaian masuk 3 {material.unit.name}" in html
    assert f"saldo sekarang 3 {material.unit.name}" in html
