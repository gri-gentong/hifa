import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units, post_material_movement
from production.models import (
    BaglogLogging,
    BibitProduct,
    InoculationAllocation,
    InoculationRun,
    Kumbung,
    MixingBatch,
    MixingRecipe,
    MixingRecipeVersion,
    SterilizationRun,
    Variety,
)
from production.services import (
    create_baglog_logging,
    create_inoculation_run,
    create_mixing_batch,
    create_sterilization_run,
)
from tenancy.models import Membership, Subscription

pytestmark = pytest.mark.django_db


def _material(tenant, name, **kwargs):
    unit = ensure_default_units(tenant)["kg"]
    values = {
        "usage": Material.Usage.BAGLOG,
        "production_phase": Material.ProductionPhase.ALL,
        "kind": Material.Kind.RAW,
    }
    values.update(kwargs)
    return Material.objects.create(
        tenant=tenant,
        name=name,
        unit=unit,
        minimum_stock=Decimal("0"),
        **values,
    )


def _stock(tenant, user, material, quantity="10", unit_cost="10000"):
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind="opening",
        quantity=Decimal(quantity),
        unit_cost=Decimal(unit_cost),
        note="Saldo awal pengujian",
        user=user,
    )


def _production_materials(tenant, owner, variety_name="Tiram Putih"):
    serbuk = _material(
        tenant,
        "Serbuk Kayu",
        production_phase=Material.ProductionPhase.MIXING,
    )
    plastik = _material(
        tenant,
        "Plastik Baglog",
        production_phase=Material.ProductionPhase.LOGGING,
        kind=Material.Kind.PACKAGING,
    )
    kayu = _material(
        tenant,
        "Kayu Bakar",
        production_phase=Material.ProductionPhase.STERILIZATION,
        kind=Material.Kind.ENERGY,
    )
    variety = Variety.objects.create(
        tenant=tenant,
        name=variety_name,
        code=variety_name.lower().replace(" ", "-"),
        incubation_days=30,
    )
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F2
    ).material
    alkohol = _material(
        tenant,
        "Alkohol 70%",
        production_phase=Material.ProductionPhase.INOCULATION,
        kind=Material.Kind.SUPPORT,
    )
    _stock(tenant, owner, serbuk, "10", "10000")
    _stock(tenant, owner, plastik, "100", "1000")
    _stock(tenant, owner, kayu, "50", "2000")
    _stock(tenant, owner, bibit, "10", "20000")
    _stock(tenant, owner, alkohol, "5", "10000")
    return {
        "serbuk": serbuk,
        "plastik": plastik,
        "kayu": kayu,
        "bibit": bibit,
        "alkohol": alkohol,
        "variety": variety,
    }


def test_dashboard_dan_modul_tabs_produksi(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("production-dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Produksi Baglog" in html
    assert "module-tabs" in html
    assert "Mixing" in html
    assert "Logging" in html
    assert "Sterilisasi" in html
    assert "Inokulasi" in html
    assert "Tahap 5 · Inkubasi" in html
    assert "Tahap 6 · Budidaya" in html
    assert reverse("production-incubation-racks") in html
    assert reverse("production-kumbung-list") in html
    assert "Kelola jenis jamur" in html

    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert reverse("production-dashboard") in html
    assert "Produksi baglog" in html


def test_modal_tambah_rak_inkubasi_memakai_field_yang_benar(client, tenant, owner):
    client.force_login(owner)

    response = client.get(reverse("production-incubation-racks"))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-modal-open="incubation-rack-modal"' in html
    assert f'action="{reverse("production-incubation-rack-create")}"' in html
    assert 'id="incubation-rack-name" name="name" required maxlength="80"' in html
    assert 'id="incubation-rack-capacity" name="capacity" type="number" min="1" step="1"' in html


def test_modal_tambah_kumbung_dan_rak_memakai_action_terpisah(client, tenant, owner):
    kumbung = Kumbung.objects.create(tenant=tenant, name="Kumbung Utara")
    client.force_login(owner)

    response = client.get(reverse("production-kumbung-list"))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-modal-open="kumbung-create-modal"' in html
    assert f'action="{reverse("production-kumbung-create")}"' in html
    assert f'data-modal-template="kumbung-rack-template-{kumbung.pk}"' in html
    assert f'id="kumbung-rack-template-{kumbung.pk}"' in html
    assert f'action="{reverse("production-kumbung-rack-create", args=[kumbung.pk])}"' in html
    assert f'Lokasi Kumbung: {kumbung.name}' in html
    assert 'name="capacity" type="number" min="1" step="1" required' in html


def _assert_add_line_buttons_at_bottom_left(html):
    blocks = html.split("data-line-repeater")[1:]
    assert blocks
    for block in blocks:
        rows_at = block.find("data-repeater-rows")
        add_at = block.find("data-add-line")
        assert rows_at != -1
        assert add_at > rows_at
        assert re.search(
            r'<div class="[^"]*\bjustify-start\b[^"]*"[^>]*>\s*'
            r"<button\b[^>]*\bdata-add-line\b",
            block,
        )


def test_tombol_tambah_baris_repeater_di_bawah_kiri_form_page(client, tenant, owner):
    client.force_login(owner)
    cases = (
        ("production-mixing", "production-mixing-create"),
        ("production-logging", "production-logging-create"),
        ("production-sterilization", "production-sterilization-create"),
        ("production-inoculation", "production-inoculation-create"),
        ("production-bibit", "production-bibit-recipe-create"),
    )
    for list_name, form_name in cases:
        response = client.get(reverse(list_name))
        assert response.status_code == 200
        html = response.content.decode()
        if form_name:
            response = client.get(reverse(form_name))
            assert response.status_code == 200
            html = response.content.decode()
            assert 'class="form-page"' in html
        _assert_add_line_buttons_at_bottom_left(html)


def test_dropdown_bahan_dalam_repeater_ditandai_unik_dan_utilitas_global_dimuat(
    client, tenant, owner
):
    client.force_login(owner)
    checks = {
        "production-mixing-recipe-create": ("recipe-lines-0-material",),
        "production-mixing-create": ("lines-0-material",),
        "production-logging-create": ("lines-0-material",),
        "production-sterilization-create": ("sources-0-logging", "lines-0-material"),
        "production-inoculation-create": (
            "sources-0-run",
            "alloc-0-variety",
            "alloc-0-seed_material",
            "lines-0-material",
        ),
        "production-bibit-recipe-create": ("recipe-lines-0-material",),
    }
    for url_name, names in checks.items():
        response = client.get(reverse(url_name))
        assert response.status_code == 200
        html = response.content.decode()
        assert "js/repeater-options.js" in html
        for name in names:
            tag = re.search(
                rf'<select\b[^>]*\bname="{re.escape(name)}"[^>]*>', html
            )
            assert tag, (url_name, name)
            assert "data-unique-select" in tag.group(0), (url_name, name)


def test_sidebar_produksi_baglog_tanpa_submenu_tahap(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("production-dashboard"))
    assert response.status_code == 200
    sidebar = (
        response.content.decode()
        .split('<aside id="app-sidebar"', 1)[1]
        .split("</aside>", 1)[0]
    )
    assert f'href="{reverse("production-dashboard")}"' in sidebar
    assert 'class="nav-group"' not in sidebar
    for url_name in (
        "production-mixing",
        "production-logging",
        "production-sterilization",
        "production-inoculation",
    ):
        assert f'href="{reverse(url_name)}"' not in sidebar


def test_alur_lengkap_lewat_view_dan_modal_gagal_terbuka_kembali(client, tenant, owner):
    client.force_login(owner)
    items = _production_materials(tenant, owner)
    today = timezone.localdate()

    for url_name, text, form_name in (
        ("production-mixing", "Mixing Baglog", "production-mixing-create"),
        ("production-logging", "Logging Baglog", "production-logging-create"),
        ("production-sterilization", "Sterilisasi Baglog", "production-sterilization-create"),
        ("production-inoculation", "Inokulasi Baglog", "production-inoculation-create"),
    ):
        response = client.get(reverse(url_name))
        assert response.status_code == 200
        html = response.content.decode()
        assert text in html
        assert "filter-form" in html
        if form_name:
            form_response = client.get(reverse(form_name))
            assert form_response.status_code == 200
            form_html = form_response.content.decode()
            assert 'class="form-page"' in form_html
            assert "data-line-repeater" in form_html
            assert 'data-angka="int"' in form_html or 'data-angka="qty"' in form_html
        else:
            assert "data-line-repeater" in html
            assert 'data-angka="int"' in html or 'data-angka="qty"' in html

    # Mixing tidak valid kembali ke Form Page dan menampilkan pesan galat.
    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "estimated_baglog_count": "20",
            "note": "",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert 'class="form-page"' in html
    assert "Tambahkan minimal satu bahan" in html

    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "estimated_baglog_count": "20",
            "note": "Batch pertama",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "2",
        },
    )
    assert response.status_code == 302
    batch = MixingBatch.objects.get(tenant=tenant)
    assert batch.material_cost == Decimal("20000.0000")

    response = client.get(reverse("production-mixing"), {"q": batch.batch_number})
    assert response.status_code == 200
    html = response.content.decode()
    assert batch.batch_number in html
    assert "Batch pertama" in html

    response = client.post(
        reverse("production-logging-create"),
        {
            "mixing_batch": batch.pk,
            "process_date": today.isoformat(),
            "baglog_count": "20",
            "note": "Logging pertama",
            "lines-0-material": items["plastik"].pk,
            "lines-0-quantity": "20",
        },
    )
    assert response.status_code == 302
    logging_record = BaglogLogging.objects.get(tenant=tenant)
    assert logging_record.total_cost == Decimal("40000.0000")

    response = client.get(reverse("production-sterilization"))
    assert response.status_code == 200
    assert logging_record.log_number in response.content.decode()

    response = client.post(
        reverse("production-sterilization-create"),
        {
            "process_date": today.isoformat(),
            "reject_count": "4",
            "note": "Sterilisasi pertama",
            "sources-0-logging": logging_record.pk,
            "sources-0-loaded_count": "20",
            "lines-0-material": items["kayu"].pk,
            "lines-0-quantity": "5",
        },
    )
    assert response.status_code == 302
    run = SterilizationRun.objects.get(tenant=tenant)
    assert run.good_count == 16
    assert run.total_cost == Decimal("50000.0000")

    variety = items["variety"]
    response = client.post(
        reverse("production-inoculation-create"),
        {
            "process_date": today.isoformat(),
            "note": "Inokulasi pertama",
            "sources-0-run": run.pk,
            "sources-0-baglog_count": "16",
            "alloc-0-variety": variety.pk,
            "alloc-0-baglog_count": "16",
            "alloc-0-reject_count": "1",
            "alloc-0-seed_material": items["bibit"].pk,
            "alloc-0-seed_quantity": "2",
            "lines-0-material": items["alkohol"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert response.status_code == 302
    inoculation = InoculationRun.objects.get(tenant=tenant)
    allocation = InoculationAllocation.objects.get(run=inoculation)
    assert allocation.good_count == 15
    assert allocation.variety == variety

    response = client.get(reverse("production-inoculation"))
    assert response.status_code == 200
    html = response.content.decode()
    assert inoculation.run_number in html
    assert allocation.lot_number in html
    assert "Tiram Putih" in html

    for url_name in (
        "production-logging",
        "production-sterilization",
        "production-inoculation",
        "production-dashboard",
    ):
        assert client.get(reverse(url_name)).status_code == 200

    response = client.get(reverse("production-dashboard"))
    html = response.content.decode()
    assert 'class="pipeline-board"' in html
    assert 'class="trace-rail"' in html
    assert allocation.lot_number in html
    for stage in ("mixing", "logging", "sterilization", "inoculation", "lot"):
        assert f'data-trace-stage="{stage}"' in html


def test_validasi_stok_dan_sumber_gagal_tanpa_error_500(client, tenant, owner):
    client.force_login(owner)
    items = _production_materials(tenant, owner)
    today = timezone.localdate()

    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "estimated_baglog_count": "20",
            "note": "",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "99",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert 'class="form-page"' in html
    assert "tidak mencukupi" in html
    assert not MixingBatch.objects.filter(tenant=tenant).exists()

    response = client.post(
        reverse("production-sterilization-create"),
        {
            "process_date": today.isoformat(),
            "reject_count": "0",
            "note": "",
        },
    )
    assert response.status_code == 200
    assert "Pilih minimal satu lot Logging" in response.content.decode()

    response = client.post(
        reverse("production-inoculation-create"),
        {
            "process_date": today.isoformat(),
            "note": "",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Pilih minimal satu lot Sterilisasi" in html
    assert "Tambahkan minimal satu alokasi jenis jamur" in html


def test_jenis_jamur_crud_validasi_dan_isolasi_tenant(client, tenant, owner, other_tenant):
    client.force_login(owner)
    response = client.get(reverse("business-settings"))
    assert response.status_code == 200
    assert "Jenis Jamur" in response.content.decode()

    response = client.post(
        reverse("business-variety-create"),
        {
            "name": "Jamur Kuping",
            "code": "",
            "incubation_days": "21",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    variety = Variety.objects.get(tenant=tenant, name="Jamur Kuping")
    assert variety.code == "jamur-kuping"

    response = client.post(
        reverse("business-variety-create"),
        {
            "name": "jamur kuping",
            "code": "lain",
            "incubation_days": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 200
    assert "Nama jenis jamur sudah dipakai" in response.content.decode()

    response = client.get(reverse("business-variety-create"))
    assert response.status_code == 200
    assert "Tambah Jenis Jamur" in response.content.decode()
    response = client.get(reverse("business-variety-edit", args=[variety.pk]))
    assert response.status_code == 200
    assert "Ubah Jenis Jamur" in response.content.decode()

    response = client.post(
        reverse("business-variety-edit", args=[variety.pk]),
        {
            "name": "Jamur Kuping",
            "code": "kuping",
            "incubation_days": "25",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    variety.refresh_from_db()
    assert variety.code == "kuping"
    assert variety.incubation_days == 25

    response = client.get(reverse("business-settings"), {"q": "kuping"})
    assert response.status_code == 200
    assert "Jamur Kuping" in response.content.decode()
    response = client.get(reverse("business-settings"), {"status": "inactive"})
    assert response.status_code == 200
    assert "Jamur Kuping" not in response.content.decode()

    other, other_owner = other_tenant
    client.force_login(other_owner)
    response = client.get(reverse("business-settings"))
    assert response.status_code == 200
    assert "Jamur Kuping" not in response.content.decode()
    assert client.get(reverse("business-variety-edit", args=[variety.pk])).status_code == 404


def test_isolasi_data_tenant_lain_lewat_view_dan_post(client, tenant, owner, other_tenant):
    client.force_login(owner)
    items = _production_materials(tenant, owner, variety_name="Tiram Rahasia")
    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        estimated_baglog_count=10,
        material_lines=[(items["serbuk"], Decimal("1"))],
        note="Rahasia tenant",
    )
    variety = items["variety"]
    today = timezone.localdate()
    logging_record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=10,
        material_lines=[(items["plastik"], Decimal("10"))],
        note="Logging rahasia tenant",
    )
    sterilization_run = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"logging": logging_record.pk, "loaded_count": 6}],
        reject_count=1,
        material_lines=[(items["kayu"], Decimal("2"))],
        note="Sterilisasi rahasia tenant",
    )
    inoculation_run = create_inoculation_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"run": sterilization_run.pk, "baglog_count": 5}],
        allocations=[
            {
                "variety_id": variety.pk,
                "baglog_count": 5,
                "reject_count": 1,
                "seed_material_id": items["bibit"].pk,
                "seed_quantity": Decimal("1"),
            }
        ],
        material_lines=[(items["alkohol"], Decimal("1"))],
        note="Inokulasi rahasia tenant",
    )
    lot_number = inoculation_run.allocations.get().lot_number

    other, other_owner = other_tenant
    other_items = _production_materials(other, other_owner, variety_name="Jamur Tenant Lain")
    other_variety = other_items["variety"]
    client.force_login(other_owner)

    response = client.get(reverse("production-dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert lot_number not in html
    assert "Tiram Rahasia" not in html

    response = client.get(reverse("production-mixing"))
    assert response.status_code == 200
    html = response.content.decode()
    assert batch.batch_number not in html
    assert "Rahasia tenant" not in html

    response = client.get(reverse("production-logging"))
    assert response.status_code == 200
    html = response.content.decode()
    assert logging_record.log_number not in html
    assert "Logging rahasia tenant" not in html

    response = client.get(reverse("production-sterilization"))
    assert response.status_code == 200
    html = response.content.decode()
    assert sterilization_run.run_number not in html
    assert logging_record.log_number not in html
    assert "Sterilisasi rahasia tenant" not in html

    response = client.get(reverse("production-inoculation"))
    assert response.status_code == 200
    html = response.content.decode()
    assert inoculation_run.run_number not in html
    assert lot_number not in html
    assert sterilization_run.run_number not in html
    assert "Inokulasi rahasia tenant" not in html

    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "estimated_baglog_count": "5",
            "note": "",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert response.status_code == 200
    assert not MixingBatch.objects.filter(tenant=other).exists()

    response = client.post(
        reverse("production-logging-create"),
        {
            "mixing_batch": batch.pk,
            "process_date": today.isoformat(),
            "baglog_count": "5",
            "note": "",
        },
    )
    assert response.status_code == 200
    assert not BaglogLogging.objects.filter(tenant=other).exists()

    response = client.post(
        reverse("production-sterilization-create"),
        {
            "process_date": today.isoformat(),
            "reject_count": "0",
            "note": "",
            "sources-0-logging": logging_record.pk,
            "sources-0-loaded_count": "1",
        },
    )
    assert response.status_code == 200
    assert not SterilizationRun.objects.filter(tenant=other).exists()

    response = client.post(
        reverse("production-inoculation-create"),
        {
            "process_date": today.isoformat(),
            "note": "",
            "sources-0-run": sterilization_run.pk,
            "sources-0-baglog_count": "1",
            "alloc-0-variety": other_variety.pk,
            "alloc-0-baglog_count": "1",
            "alloc-0-reject_count": "0",
            "alloc-0-seed_material": other_items["bibit"].pk,
            "alloc-0-seed_quantity": "1",
        },
    )
    assert response.status_code == 200
    assert not InoculationRun.objects.filter(tenant=other).exists()

    response = client.post(
        reverse("production-inoculation-create"),
        {
            "process_date": today.isoformat(),
            "note": "",
            "alloc-0-variety": variety.pk,
        },
    )
    assert response.status_code == 200
    assert not InoculationRun.objects.filter(tenant=other).exists()


def test_peran_dan_fitur_produksi_bertahap(client, tenant, owner, make_member, features):
    operator = make_member("operator-produksi@hifa", Membership.Role.OPERATOR)
    manager = make_member("manajer-produksi@hifa", Membership.Role.MANAGER)
    items = _production_materials(tenant, owner)
    today = timezone.localdate()

    client.force_login(operator)
    assert client.get(reverse("production-dashboard")).status_code == 200
    assert client.get(reverse("production-mixing")).status_code == 200
    assert client.get(reverse("production-logging")).status_code == 200
    assert client.get(reverse("production-sterilization")).status_code == 200
    assert client.get(reverse("production-inoculation")).status_code == 200
    assert client.get(reverse("business-settings")).status_code == 403
    assert client.get(reverse("business-variety-create")).status_code == 403
    assert (
        client.post(
            reverse("production-mixing-create"),
            {
                "process_date": today.isoformat(),
                "estimated_baglog_count": "5",
                "lines-0-material": items["serbuk"].pk,
                "lines-0-quantity": "1",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            reverse("business-variety-create"),
            {"name": "Tidak Boleh", "code": "", "is_active": "on"},
        ).status_code
        == 403
    )

    client.force_login(manager)
    response = client.post(
        reverse("business-variety-create"),
        {"name": "Tiram Manajer", "code": "", "is_active": "on"},
    )
    assert response.status_code == 403
    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "estimated_baglog_count": "5",
            "note": "",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert response.status_code == 302
    assert MixingBatch.objects.filter(tenant=tenant).count() == 1

    # Subfitur Mixing dimatikan: halaman Mixing tertolak, tahap lain tetap terbuka.
    client.force_login(owner)
    features["mixing"].is_active = False
    features["mixing"].save(update_fields=["is_active"])
    assert client.get(reverse("production-dashboard")).status_code == 200
    assert client.get(reverse("production-mixing")).status_code == 403
    assert client.get(reverse("production-logging")).status_code == 200
    html = client.get(reverse("production-dashboard")).content.decode()
    assert "Mixing" not in html.split("module-tabs")[1].split("</nav>")[0]

    # Fitur induk dimatikan: seluruh modul produksi tertolak.
    features["production-baglog"].is_active = False
    features["production-baglog"].save(update_fields=["is_active"])
    for url_name in (
        "production-dashboard",
        "production-mixing",
        "production-logging",
        "production-sterilization",
        "production-inoculation",
    ):
        assert client.get(reverse(url_name)).status_code == 403
    assert client.get(reverse("business-settings")).status_code == 200
    assert client.get(reverse("business-variety-create")).status_code == 200


def test_tenant_tanpa_langganan_produksi_tidak_bisa_diakses(client, tenant, owner):
    Subscription.objects.filter(tenant=tenant).update(status=Subscription.Status.CANCELLED)
    client.force_login(owner)
    assert client.get(reverse("production-dashboard")).status_code == 403


def test_batch_tenant_lain_dan_sumber_tidak_tampil_di_pilihan(client, tenant, owner, other_tenant):
    other, other_owner = other_tenant
    other_items = _production_materials(other, other_owner)
    client.force_login(owner)
    items = _production_materials(tenant, owner)
    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "estimated_baglog_count": "5",
            "note": "",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert response.status_code == 302
    batch = MixingBatch.objects.get(tenant=tenant)
    response = client.get(reverse("production-logging"))
    html = response.content.decode()
    assert batch.batch_number in html
    assert "Bahan Tenant Lain" not in html

    other_batch = create_mixing_batch(
        tenant=other,
        user=other_owner,
        process_date=timezone.localdate() - timedelta(days=1),
        estimated_baglog_count=5,
        material_lines=[(other_items["serbuk"], Decimal("1"))],
    )
    response = client.get(reverse("production-logging"))
    assert other_batch.batch_number not in response.content.decode()
    assert other_batch not in response.context["form"].fields["mixing_batch"].queryset


def test_resep_mixing_lewat_view_dipilih_dan_menghitung_estimasi_batch(
    client, tenant, owner
):
    items = _production_materials(tenant, owner)
    today = timezone.localdate()
    client.force_login(owner)

    page = client.get(reverse("production-mixing"))
    assert page.status_code == 200
    html = page.content.decode()
    assert reverse("production-stage-recipes").strip("/") in html
    recipe_page = client.get(reverse("production-mixing-recipe-create"))
    assert recipe_page.status_code == 200
    recipe_html = recipe_page.content.decode()
    assert 'class="form-page"' in recipe_html
    assert "data-line-repeater" in recipe_html
    batch_page = client.get(reverse("production-mixing-create"))
    batch_html = batch_page.content.decode()
    assert 'id="mixing-recipe-data"' in batch_html
    assert 'name="recipe_version"' in batch_html
    assert "data-mixing-recipe-form" in batch_html

    response = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Tiram",
            "standard_baglog_count": "30",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "3",
        },
    )
    assert response.status_code == 302
    recipe = MixingRecipe.objects.get(tenant=tenant, name="Resep Tiram")
    version = MixingRecipeVersion.objects.get(recipe=recipe, version=1)
    assert version.standard_baglog_count == 30
    assert version.reference_material == items["serbuk"]
    assert version.lines.get().quantity == Decimal("3.0000")

    page = client.get(reverse("production-mixing"))
    assert page.status_code == 200
    html = page.content.decode()
    assert "Resep Tiram" in html
    assert "v1" in html
    assert page.context["recipe_versions_data"] == [
        {
            "id": version.pk,
            "name": "Resep Tiram",
            "version": 1,
            "reference_material_id": items["serbuk"].pk,
            "standard_baglog_count": 30,
            "lines": [
                {
                    "material_id": items["serbuk"].pk,
                    "quantity": "3.0000",
                }
            ],
        }
    ]
    assert list(page.context["form"].fields["recipe_version"].queryset) == [version]

    manual_error = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "recipe_version": "",
            "estimated_baglog_count": "",
            "note": "",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert manual_error.status_code == 200
    assert "Isi estimasi jumlah baglog untuk mode manual." in manual_error.content.decode()
    assert not MixingBatch.objects.filter(tenant=tenant).exists()

    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "recipe_version": str(version.pk),
            "estimated_baglog_count": "",
            "note": "Batch dari resep",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "5",
        },
    )
    assert response.status_code == 302
    batch = MixingBatch.objects.get(tenant=tenant)
    assert batch.recipe_version == version
    assert batch.estimated_baglog_count == 50
    assert batch.material_cost == Decimal("50000.0000")
    assert batch.estimated_cost_per_baglog == Decimal("1000.0000")
    assert batch.note == "Batch dari resep"

    page = client.get(reverse("production-mixing"))
    html = page.content.decode()
    assert batch.batch_number in html
    assert "Batch dari resep" in html
    assert "Resep Tiram" in html
    assert "v1" in html

    manual = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "recipe_version": "",
            "estimated_baglog_count": "12",
            "note": "Batch manual",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert manual.status_code == 302
    manual_batch = MixingBatch.objects.get(tenant=tenant, note="Batch manual")
    assert manual_batch.recipe_version is None
    assert manual_batch.estimated_baglog_count == 12
    assert "Manual (tanpa resep)" in client.get(reverse("production-mixing")).content.decode()


def test_resep_mixing_validasi_isolasi_peran_dan_fitur(
    client, tenant, owner, other_tenant, make_member, features
):
    items = _production_materials(tenant, owner)
    other, other_owner = other_tenant
    other_items = _production_materials(other, other_owner)
    client.force_login(owner)

    response = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Lintas Tenant",
            "standard_baglog_count": "30",
            "reference_material": other_items["serbuk"].pk,
            "recipe-lines-0-material": other_items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert 'class="form-page"' in html
    assert "Bahan tidak tersedia untuk resep Mixing tenant ini." in html
    assert not MixingRecipe.objects.filter(tenant=tenant).exists()

    dedak = _material(
        tenant, "Dedak Campur", production_phase=Material.ProductionPhase.ALL
    )
    response = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Tanpa Acuan",
            "standard_baglog_count": "30",
            "reference_material": dedak.pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert response.status_code == 200
    assert "Bahan acuan harus termasuk dalam daftar bahan resep." in response.content.decode()
    assert not MixingRecipe.objects.filter(tenant=tenant).exists()

    response = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Rahasia Tenant",
            "standard_baglog_count": "30",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert response.status_code == 302
    recipe = MixingRecipe.objects.get(tenant=tenant)
    version = recipe.versions.get()

    duplicate = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "resep rahasia tenant",
            "standard_baglog_count": "30",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert duplicate.status_code == 200
    assert "Nama resep ini sudah digunakan pada tenant ini." in duplicate.content.decode()
    assert MixingRecipe.objects.filter(tenant=tenant).count() == 1

    bad_line = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Bahan Salah Tahap",
            "standard_baglog_count": "30",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["plastik"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert bad_line.status_code == 200
    assert "Bahan tidak tersedia untuk tahap produksi tenant ini." in bad_line.content.decode()
    assert not MixingRecipe.objects.filter(
        tenant=tenant, name="Resep Bahan Salah Tahap"
    ).exists()

    operator = make_member("operator-resep@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    forbidden = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Operator",
            "standard_baglog_count": "30",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert forbidden.status_code == 403
    assert not MixingRecipe.objects.filter(name="Resep Operator").exists()

    manager = make_member("manajer-resep@hifa", Membership.Role.MANAGER)
    client.force_login(manager)
    allowed = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Manajer",
            "standard_baglog_count": "20",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert allowed.status_code == 302
    assert MixingRecipe.objects.filter(tenant=tenant, name="Resep Manajer").exists()

    client.logout()
    client.force_login(other_owner)
    other_page = client.get(reverse("production-mixing"))
    assert other_page.status_code == 200
    other_html = other_page.content.decode()
    assert "Resep Rahasia Tenant" not in other_html
    assert "Resep Manajer" not in other_html
    assert "Bahan Tenant Lain" not in other_html
    assert list(other_page.context["form"].fields["recipe_version"].queryset) == []

    today = timezone.localdate()
    cross_recipe = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "recipe_version": str(version.pk),
            "note": "Lintas tenant",
            "lines-0-material": other_items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert cross_recipe.status_code == 200
    assert "Resep tidak tersedia untuk tenant ini." in cross_recipe.content.decode()
    assert not MixingBatch.objects.filter(tenant=other).exists()

    client.force_login(owner)
    features["mixing"].is_active = False
    features["mixing"].save(update_fields=["is_active"])
    assert client.get(reverse("production-mixing")).status_code == 403
    denied = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Fitur Mati",
            "standard_baglog_count": "20",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert denied.status_code == 403


def test_resep_mixing_dapat_dinonaktifkan_dan_batch_memakai_bahan_resep(
    client, tenant, owner, other_tenant, make_member
):
    items = _production_materials(tenant, owner)
    today = timezone.localdate()
    client.force_login(owner)
    response = client.post(
        reverse("production-mixing-recipe-create"),
        {
            "name": "Resep Otomatis",
            "standard_baglog_count": "20",
            "reference_material": items["serbuk"].pk,
            "recipe-lines-0-material": items["serbuk"].pk,
            "recipe-lines-0-quantity": "2",
        },
    )
    assert response.status_code == 302
    recipe = MixingRecipe.objects.get(tenant=tenant, name="Resep Otomatis")
    version = recipe.versions.get()

    # Tanpa baris bahan yang dikirim, server memakai komposisi resep.
    response = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "recipe_version": str(version.pk),
            "note": "Bahan dari resep",
        },
    )
    assert response.status_code == 302
    batch = MixingBatch.objects.get(tenant=tenant)
    assert batch.recipe_version == version
    assert batch.estimated_baglog_count == 20
    assert batch.materials.get().material == items["serbuk"]
    assert batch.materials.get().quantity == Decimal("2.0000")
    assert batch.material_cost == Decimal("20000.0000")

    response = client.post(
        reverse("production-mixing-recipe-toggle", args=[recipe.pk])
    )
    assert response.status_code == 302
    recipe.refresh_from_db()
    assert recipe.is_active is False
    page = client.get(reverse("production-mixing"))
    html = page.content.decode()
    assert "Nonaktif" in html
    assert "Aktifkan" in html
    assert list(page.context["form"].fields["recipe_version"].queryset) == []

    inactive_batch = client.post(
        reverse("production-mixing-create"),
        {
            "process_date": today.isoformat(),
            "recipe_version": str(version.pk),
            "note": "Resep nonaktif",
            "lines-0-material": items["serbuk"].pk,
            "lines-0-quantity": "1",
        },
    )
    assert inactive_batch.status_code == 200
    assert "Resep tidak tersedia untuk tenant ini." in inactive_batch.content.decode()
    assert MixingBatch.objects.filter(tenant=tenant).count() == 1

    response = client.post(
        reverse("production-mixing-recipe-toggle", args=[recipe.pk])
    )
    assert response.status_code == 302
    recipe.refresh_from_db()
    assert recipe.is_active is True
    page = client.get(reverse("production-mixing"))
    assert list(page.context["form"].fields["recipe_version"].queryset) == [version]

    operator = make_member("operator-toggle@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)
    assert (
        client.post(
            reverse("production-mixing-recipe-toggle", args=[recipe.pk])
        ).status_code
        == 403
    )
    recipe.refresh_from_db()
    assert recipe.is_active is True

    other, other_owner = other_tenant
    client.logout()
    client.force_login(other_owner)
    assert (
        client.post(
            reverse("production-mixing-recipe-toggle", args=[recipe.pk])
        ).status_code
        == 404
    )
    recipe.refresh_from_db()
    assert recipe.is_active is True
    assert not MixingRecipe.objects.filter(tenant=other).exists()


def test_operator_mode_tahap_terblokir_dan_jejak_batch(client, tenant, owner):
    client.force_login(owner)
    items = _production_materials(tenant, owner, variety_name="Tiram Operator")
    variety = items["variety"]
    today = timezone.localdate()
    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=today,
        estimated_baglog_count=10,
        material_lines=[(items["serbuk"], Decimal("1"))],
    )
    logging_record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=10,
        material_lines=[(items["plastik"], Decimal("10"))],
    )
    sterilization_run = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"logging": logging_record.pk, "loaded_count": 6}],
        reject_count=1,
        material_lines=[(items["kayu"], Decimal("2"))],
    )
    create_inoculation_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"run": sterilization_run.pk, "baglog_count": 5}],
        allocations=[
            {
                "variety_id": variety.pk,
                "baglog_count": 5,
                "reject_count": 1,
                "seed_material_id": items["bibit"].pk,
                "seed_quantity": Decimal("1"),
            }
        ],
        material_lines=[(items["alkohol"], Decimal("1"))],
    )

    standard = client.get(reverse("production-dashboard")).content.decode()
    assert 'data-operator-mode="false"' in standard
    assert 'class="operator-mode"' not in standard
    assert "?mode=operator" in standard
    assert "?mode=standard" in standard
    assert "pipeline-lane--blocked" in standard
    assert 'data-blocked="true"' in standard

    operator_html = client.get(
        reverse("production-dashboard"), {"mode": "operator"}
    ).content.decode()
    assert 'data-operator-mode="true"' in operator_html
    assert "operator-mode" in operator_html
    assert "?mode=standard" in operator_html
    assert "data-trace-reject" in operator_html
    assert "data-trace-consumption" in operator_html
    assert "data-trace-audit-href" in operator_html
    assert "Konsumsi bahan" in operator_html
