from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units, post_material_movement
from production.models import (
    BaglogLogging,
    InoculationAllocation,
    InoculationRun,
    MixingBatch,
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


def _production_materials(tenant, owner):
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
    bibit = _material(
        tenant,
        "Bibit F1",
        production_phase=Material.ProductionPhase.INOCULATION,
        usage=Material.Usage.BOTH,
        kind=Material.Kind.OTHER,
    )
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
    assert "Kelola jenis jamur" in html

    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert reverse("production-dashboard") in html
    assert "Produksi baglog" in html


def test_alur_lengkap_lewat_view_dan_modal_gagal_terbuka_kembali(client, tenant, owner):
    client.force_login(owner)
    items = _production_materials(tenant, owner)
    today = timezone.localdate()

    for url_name, text in (
        ("production-mixing", "Mixing Baglog"),
        ("production-logging", "Logging Baglog"),
        ("production-sterilization", "Sterilisasi Baglog"),
        ("production-inoculation", "Inokulasi Baglog"),
    ):
        response = client.get(reverse(url_name))
        assert response.status_code == 200
        html = response.content.decode()
        assert text in html
        assert "filter-form" in html
        assert "data-line-repeater" in html
        assert 'data-angka="int"' in html or 'data-angka="qty"' in html

    # Mixing tidak valid membuka kembali modal dan menampilkan pesan galat.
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
    assert 'data-open-on-load="true"' in html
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

    variety = Variety.objects.create(
        tenant=tenant, name="Tiram Putih", code="tiram-putih", incubation_days=30
    )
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
    assert 'data-open-on-load="true"' in html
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
    response = client.get(reverse("production-variety-list"))
    assert response.status_code == 200
    assert "Jenis Jamur" in response.content.decode()

    response = client.post(
        reverse("production-variety-create"),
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
        reverse("production-variety-create"),
        {
            "name": "jamur kuping",
            "code": "lain",
            "incubation_days": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 200
    assert "Nama jenis jamur sudah dipakai" in response.content.decode()

    response = client.get(reverse("production-variety-create"))
    assert response.status_code == 200
    assert "Tambah Jenis Jamur" in response.content.decode()
    response = client.get(reverse("production-variety-edit", args=[variety.pk]))
    assert response.status_code == 200
    assert "Ubah Jenis Jamur" in response.content.decode()

    response = client.post(
        reverse("production-variety-edit", args=[variety.pk]),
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

    response = client.get(reverse("production-variety-list"), {"q": "kuping"})
    assert response.status_code == 200
    assert "Jamur Kuping" in response.content.decode()
    response = client.get(reverse("production-variety-list"), {"status": "inactive"})
    assert response.status_code == 200
    assert "Jamur Kuping" not in response.content.decode()

    other, other_owner = other_tenant
    client.force_login(other_owner)
    response = client.get(reverse("production-variety-list"))
    assert response.status_code == 200
    assert "Jamur Kuping" not in response.content.decode()
    assert client.get(reverse("production-variety-edit", args=[variety.pk])).status_code == 404


def test_isolasi_data_tenant_lain_lewat_view_dan_post(client, tenant, owner, other_tenant):
    client.force_login(owner)
    items = _production_materials(tenant, owner)
    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        estimated_baglog_count=10,
        material_lines=[(items["serbuk"], Decimal("1"))],
        note="Rahasia tenant",
    )
    variety = Variety.objects.create(tenant=tenant, name="Tiram Rahasia", code="rahasia")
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
    other_items = _production_materials(other, other_owner)
    other_variety = Variety.objects.create(tenant=other, name="Jamur Tenant Lain", code="tenant-lain")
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
    assert client.get(reverse("production-variety-list")).status_code == 200
    assert client.get(reverse("production-variety-create")).status_code == 403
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
            reverse("production-variety-create"),
            {"name": "Tidak Boleh", "code": "", "is_active": "on"},
        ).status_code
        == 403
    )

    client.force_login(manager)
    response = client.post(
        reverse("production-variety-create"),
        {"name": "Tiram Manajer", "code": "", "is_active": "on"},
    )
    assert response.status_code == 302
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
        "production-variety-list",
    ):
        assert client.get(reverse(url_name)).status_code == 403
    assert client.get(reverse("production-variety-create")).status_code == 403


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
