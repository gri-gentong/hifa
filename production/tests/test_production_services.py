from decimal import Decimal

import pytest
from django.db.models import Sum
from django.utils import timezone

from finance.models import Account, JournalLine
from inventory.models import Material, MaterialBalance, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from production.models import (
    BibitProduct,
    InoculationRun,
    MixingBatch,
    MixingRecipeVersion,
    Variety,
)
from production.services import (
    available_logging_queue,
    available_sterilization_queue,
    create_baglog_logging,
    create_inoculation_run,
    create_mixing_batch,
    create_mixing_recipe,
    create_sterilization_run,
    latest_mixing_recipe_versions,
    logging_materials,
    mixing_materials,
    phase_materials_queryset,
    production_metrics,
)
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db


def _material(tenant, name, **kwargs):
    unit = ensure_default_units(tenant)["kg"]
    values = {
        "usage": Material.Usage.BAGLOG,
        "production_phase": Material.ProductionPhase.ALL,
        "kind": Material.Kind.RAW,
    }
    values.update(kwargs)
    material = Material.objects.create(
        tenant=tenant,
        name=name,
        unit=unit,
        minimum_stock=Decimal("0"),
        **values,
    )
    MaterialBalance.objects.create(material=material)
    return material


def _stock(tenant, user, material, quantity, unit_cost):
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal(quantity),
        unit_cost=Decimal(unit_cost),
        note="Saldo awal pengujian",
        user=user,
    )


def test_filter_bahan_mengikuti_kontrak_tenant_aktif_penggunaan_dan_fase(tenant, other_tenant):
    other, _other_user = other_tenant
    mixing = _material(
        tenant,
        "Serbuk Mixing",
        production_phase=Material.ProductionPhase.MIXING,
        usage=Material.Usage.BAGLOG,
    )
    all_phase = _material(
        tenant,
        "Air Semua Fase",
        production_phase=Material.ProductionPhase.ALL,
        usage=Material.Usage.BOTH,
        kind=Material.Kind.SUPPORT,
    )
    _material(
        tenant,
        "Bibit Saja",
        production_phase=Material.ProductionPhase.INOCULATION,
        usage=Material.Usage.BIBIT,
    )
    _material(
        tenant,
        "Nonaktif",
        production_phase=Material.ProductionPhase.MIXING,
        is_active=False,
    )
    inoculation_phase = _material(
        tenant,
        "Fase Inokulasi",
        production_phase=Material.ProductionPhase.INOCULATION,
        usage=Material.Usage.BAGLOG,
    )
    _material(other, "Bahan Tenant Lain")

    mixing_result = list(mixing_materials(tenant))
    assert mixing_result == [all_phase, mixing]
    logging_result = list(logging_materials(tenant))
    assert logging_result == [all_phase]
    assert list(
        phase_materials_queryset(tenant, Material.ProductionPhase.INOCULATION)
    ) == [all_phase, inoculation_phase]
    inoc_result = list(
        phase_materials_queryset(
            tenant,
            Material.ProductionPhase.INOCULATION,
            kinds=(Material.Kind.SUPPORT,),
        )
    )
    assert inoc_result == [all_phase]


def test_alur_produksi_lengkap_mengonsumsi_stok_dan_mencatat_jurnal_wip(tenant, owner):
    serbuk = _material(
        tenant,
        "Serbuk Kayu",
        production_phase=Material.ProductionPhase.MIXING,
        usage=Material.Usage.BAGLOG,
    )
    dedak = _material(
        tenant,
        "Dedak",
        production_phase=Material.ProductionPhase.ALL,
        usage=Material.Usage.BOTH,
        kind=Material.Kind.SUPPORT,
    )
    plastik = _material(
        tenant,
        "Plastik Baglog",
        production_phase=Material.ProductionPhase.LOGGING,
        usage=Material.Usage.BAGLOG,
        kind=Material.Kind.PACKAGING,
    )
    kayu = _material(
        tenant,
        "Kayu Bakar",
        production_phase=Material.ProductionPhase.STERILIZATION,
        usage=Material.Usage.BAGLOG,
        kind=Material.Kind.ENERGY,
    )
    variety = Variety.objects.create(
        tenant=tenant, name="Tiram Putih", code="tiram-putih", incubation_days=30
    )
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F2
    ).material
    alkohol = _material(
        tenant,
        "Alkohol 70%",
        production_phase=Material.ProductionPhase.INOCULATION,
        usage=Material.Usage.BAGLOG,
        kind=Material.Kind.SUPPORT,
    )
    _stock(tenant, owner, serbuk, "10", "10000")
    _stock(tenant, owner, dedak, "10", "5000")
    _stock(tenant, owner, plastik, "100", "1000")
    _stock(tenant, owner, kayu, "50", "2000")
    _stock(tenant, owner, bibit, "10", "20000")
    _stock(tenant, owner, alkohol, "5", "10000")
    today = timezone.localdate()

    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=today,
        estimated_baglog_count=20,
        material_lines=[(serbuk, Decimal("2")), (dedak, Decimal("1"))],
        note="Batch awal",
    )
    assert batch.batch_number == f"MX-{today:%Y%m%d}-001"
    assert batch.material_cost == Decimal("25000.0000")
    assert batch.total_cost == Decimal("25000.0000")
    assert batch.estimated_cost_per_baglog == Decimal("1250.0000")
    serbuk.refresh_from_db()
    dedak.refresh_from_db()
    assert serbuk.current_stock == Decimal("8")
    assert serbuk.balance.inventory_value == Decimal("80000")
    assert dedak.current_stock == Decimal("9")
    assert dedak.balance.inventory_value == Decimal("45000")

    logging_record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=20,
        material_lines=[(plastik, Decimal("20"))],
        note="Logging awal",
    )
    assert logging_record.log_number == f"LG-{today:%Y%m%d}-001"
    assert logging_record.mixing_cost == Decimal("25000.0000")
    assert logging_record.material_cost == Decimal("20000.0000")
    assert logging_record.total_cost == Decimal("45000.0000")
    assert logging_record.cost_per_baglog == Decimal("2250.0000")
    plastik.refresh_from_db()
    assert plastik.current_stock == Decimal("80")
    queue = available_logging_queue(tenant)
    assert [(item["logging"].pk, item["remaining"]) for item in queue] == [
        (logging_record.pk, 20)
    ]

    run = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"logging": logging_record.pk, "loaded_count": 20}],
        reject_count=4,
        material_lines=[(kayu, Decimal("5"))],
        note="Sterilisasi awal",
    )
    assert run.run_number == f"ST-{today:%Y%m%d}-001"
    assert run.loaded_count == 20
    assert run.reject_count == 4
    assert run.good_count == 16
    assert run.input_cost == Decimal("45000.0000")
    assert run.material_cost == Decimal("10000.0000")
    assert run.total_cost == Decimal("55000.0000")
    assert run.reject_memo == Decimal("11000.0000")
    assert run.cost_per_baglog == Decimal("3437.5000")
    assert available_logging_queue(tenant) == []
    steril_queue = available_sterilization_queue(tenant)
    assert [(item["run"].pk, item["remaining"]) for item in steril_queue] == [
        (run.pk, 16)
    ]
    input_line = run.inputs.get()
    assert input_line.loaded_count == 20
    assert input_line.reject_count == 4
    assert input_line.good_count == 16
    assert input_line.input_cost == Decimal("45000.0000")

    inoculation = create_inoculation_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"run": run.pk, "baglog_count": 16}],
        allocations=[
            {
                "variety_id": variety.pk,
                "baglog_count": 16,
                "reject_count": 1,
                "seed_material_id": bibit.pk,
                "seed_quantity": Decimal("2"),
            }
        ],
        material_lines=[(alkohol, Decimal("1"))],
        note="Inokulasi awal",
    )
    assert inoculation.run_number == f"IN-{today:%Y%m%d}-001"
    assert inoculation.baglog_count == 16
    assert inoculation.reject_count == 1
    assert inoculation.good_count == 15
    assert inoculation.source_cost == Decimal("55000.0000")
    assert inoculation.seed_cost == Decimal("40000.0000")
    assert inoculation.material_cost == Decimal("10000.0000")
    assert inoculation.total_cost == Decimal("105000.0000")
    assert inoculation.reject_memo == Decimal("6562.5000")
    allocation = inoculation.allocations.get()
    assert allocation.lot_number.startswith(f"BGL-{today:%Y%m%d}-")
    assert allocation.variety == variety
    assert allocation.good_count == 15
    assert allocation.cost_per_baglog == Decimal("7000.0000")
    assert allocation.seed_material == bibit
    bibit.refresh_from_db()
    alkohol.refresh_from_db()
    assert bibit.current_stock == Decimal("8")
    assert alkohol.current_stock == Decimal("4")
    assert available_sterilization_queue(tenant) == []
    assert production_metrics(tenant) == {
        "mixing_count": 1,
        "logging_count": 1,
        "sterilization_count": 1,
        "inoculation_count": 1,
        "good_baglog_total": 15,
        "logging_remaining": 0,
        "sterilization_remaining": 0,
    }

    consumptions = MaterialMovement.objects.filter(
        tenant=tenant, kind=MaterialMovement.Kind.CONSUMPTION
    )
    assert consumptions.count() == 6
    assert all(item.finance_journal_id is not None for item in consumptions)
    wip_lines = JournalLine.objects.filter(
        entry__tenant=tenant,
        entry__entry_type="material_usage",
        account__code="1310",
    )
    assert wip_lines.aggregate(total=Sum("debit"))["total"] == Decimal("105000")
    inventory_lines = JournalLine.objects.filter(
        entry__tenant=tenant,
        entry__entry_type="material_usage",
        account__code="1300",
    )
    assert inventory_lines.aggregate(total=Sum("credit"))["total"] == Decimal("105000")
    assert InoculationRun.objects.get(pk=inoculation.pk) == inoculation


def test_mixing_memakai_biaya_rata_rata_tertimbang(tenant, owner):
    material = _material(
        tenant, "Serbuk Campur", production_phase=Material.ProductionPhase.MIXING
    )
    _stock(tenant, owner, material, "10", "10000")
    _stock(tenant, owner, material, "10", "12000")
    material.refresh_from_db()
    assert material.current_stock == Decimal("20")
    assert material.balance.average_unit_cost == Decimal("11000")

    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        estimated_baglog_count=10,
        material_lines=[(material, Decimal("5"))],
    )
    assert batch.material_cost == Decimal("55000.0000")
    assert batch.estimated_cost_per_baglog == Decimal("5500.0000")
    material.refresh_from_db()
    assert material.current_stock == Decimal("15")
    assert material.balance.inventory_value == Decimal("165000")
    assert material.balance.average_unit_cost == Decimal("11000")


def test_validasi_stok_gagal_dan_rollback_jurnal_atomik(tenant, owner):
    material = _material(
        tenant, "Bahan Validasi", production_phase=Material.ProductionPhase.MIXING
    )
    _stock(tenant, owner, material, "10", "10000")
    today = timezone.localdate()

    with pytest.raises(ValueError, match="tidak mencukupi"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            estimated_baglog_count=5,
            material_lines=[(material, Decimal("11"))],
        )
    with pytest.raises(ValueError, match="hanya boleh dipilih satu kali"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            estimated_baglog_count=5,
            material_lines=[(material, Decimal("1")), (material, Decimal("1"))],
        )
    with pytest.raises(ValueError, match="minimal satu bahan"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            estimated_baglog_count=5,
            material_lines=[],
        )
    assert not MixingBatch.objects.filter(tenant=tenant).exists()
    material.refresh_from_db()
    assert material.current_stock == Decimal("10")

    Account.objects.filter(tenant=tenant, code="1310").update(is_active=False)
    with pytest.raises(ValueError, match="Jurnal pemakaian bahan gagal dibuat"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            estimated_baglog_count=5,
            material_lines=[(material, Decimal("2"))],
        )
    assert not MixingBatch.objects.filter(tenant=tenant).exists()
    assert not MaterialMovement.objects.filter(
        tenant=tenant, material=material, kind=MaterialMovement.Kind.CONSUMPTION
    ).exists()
    material.refresh_from_db()
    assert material.current_stock == Decimal("10")
    assert material.balance.inventory_value == Decimal("100000")


def test_validasi_tahap_dan_isolasi_tenant(tenant, owner, other_tenant):
    other, other_user = other_tenant
    material = _material(
        tenant, "Bahan Utama", production_phase=Material.ProductionPhase.ALL
    )
    inactive = _material(
        tenant,
        "Bahan Nonaktif",
        production_phase=Material.ProductionPhase.MIXING,
        is_active=False,
    )
    other_material = _material(
        other, "Bahan Lain", production_phase=Material.ProductionPhase.ALL
    )
    _stock(tenant, owner, material, "10", "10000")
    _stock(other, other_user, other_material, "10", "10000")
    today = timezone.localdate()

    with pytest.raises(ValueError, match="tidak tersedia"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            estimated_baglog_count=5,
            material_lines=[(inactive, Decimal("1"))],
        )
    with pytest.raises(ValueError, match="tidak tersedia"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            estimated_baglog_count=5,
            material_lines=[(other_material, Decimal("1"))],
        )

    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=today,
        estimated_baglog_count=10,
        material_lines=[(material, Decimal("1"))],
    )
    with pytest.raises(ValueError, match="tidak tersedia"):
        create_baglog_logging(
            tenant=other,
            user=other_user,
            process_date=today,
            mixing_batch_id=batch.pk,
            baglog_count=5,
            material_lines=[],
        )
    logging_record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=5,
        material_lines=[],
    )
    second_logging = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=5,
        material_lines=[],
    )
    with pytest.raises(ValueError, match="sisa batch Mixing"):
        create_baglog_logging(
            tenant=tenant,
            user=owner,
            process_date=today,
            mixing_batch_id=batch.pk,
            baglog_count=1,
            material_lines=[],
        )
    assert second_logging.mixing_cost + logging_record.mixing_cost == batch.total_cost
    assert available_logging_queue(other) == []

    with pytest.raises(ValueError, match="tidak tersedia"):
        create_sterilization_run(
            tenant=other,
            user=other_user,
            process_date=today,
            source_lines=[{"logging": logging_record.pk, "loaded_count": 5}],
            reject_count=0,
        )
    with pytest.raises(ValueError, match="lebih kecil"):
        create_sterilization_run(
            tenant=tenant,
            user=owner,
            process_date=today,
            source_lines=[{"logging": logging_record.pk, "loaded_count": 5}],
            reject_count=5,
        )
    run = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"logging": logging_record.pk, "loaded_count": 5}],
        reject_count=1,
    )
    with pytest.raises(ValueError, match="tidak tersedia"):
        create_sterilization_run(
            tenant=tenant,
            user=owner,
            process_date=today,
            source_lines=[{"logging": logging_record.pk, "loaded_count": 5}],
            reject_count=0,
        )
    assert available_sterilization_queue(other) == []

    variety = Variety.objects.create(tenant=tenant, name="Tiram", code="tiram")
    other_variety = Variety.objects.create(
        tenant=other, name="Tiram Lain", code="tiram-lain"
    )
    seed = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F2
    ).material
    _stock(tenant, owner, seed, "5", "20000")

    with pytest.raises(ValueError, match="tidak tersedia"):
        create_inoculation_run(
            tenant=other,
            user=other_user,
            process_date=today,
            source_lines=[{"run": run.pk, "baglog_count": 4}],
            allocations=[
                {
                    "variety_id": other_variety.pk,
                    "baglog_count": 4,
                    "reject_count": 0,
                    "seed_material_id": seed.pk,
                    "seed_quantity": Decimal("1"),
                }
            ],
        )
    with pytest.raises(ValueError, match="tidak aktif"):
        create_inoculation_run(
            tenant=tenant,
            user=owner,
            process_date=today,
            source_lines=[{"run": run.pk, "baglog_count": 4}],
            allocations=[
                {
                    "variety_id": other_variety.pk,
                    "baglog_count": 4,
                    "reject_count": 0,
                    "seed_material_id": seed.pk,
                    "seed_quantity": Decimal("1"),
                }
            ],
        )
    with pytest.raises(ValueError, match="Total alokasi"):
        create_inoculation_run(
            tenant=tenant,
            user=owner,
            process_date=today,
            source_lines=[{"run": run.pk, "baglog_count": 4}],
            allocations=[
                {
                    "variety_id": variety.pk,
                    "baglog_count": 3,
                    "reject_count": 0,
                    "seed_material_id": seed.pk,
                    "seed_quantity": Decimal("1"),
                }
            ],
        )
    with pytest.raises(ValueError, match="hanya boleh dialokasikan satu kali"):
        create_inoculation_run(
            tenant=tenant,
            user=owner,
            process_date=today,
            source_lines=[{"run": run.pk, "baglog_count": 4}],
            allocations=[
                {
                    "variety_id": variety.pk,
                    "baglog_count": 2,
                    "reject_count": 0,
                    "seed_material_id": seed.pk,
                    "seed_quantity": Decimal("1"),
                },
                {
                    "variety_id": variety.pk,
                    "baglog_count": 2,
                    "reject_count": 0,
                    "seed_material_id": seed.pk,
                    "seed_quantity": Decimal("1"),
                },
            ],
        )


def test_produksi_tetap_berjalan_tanpa_fitur_keuangan(tenant, owner):
    PlanFeature.objects.filter(
        plan=tenant.current_subscription.plan, feature__code="finance"
    ).delete()
    material = _material(
        tenant, "Tanpa Jurnal", production_phase=Material.ProductionPhase.MIXING
    )
    _stock(tenant, owner, material, "10", "10000")
    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        estimated_baglog_count=10,
        material_lines=[(material, Decimal("2"))],
    )
    movement = MaterialMovement.objects.get(
        tenant=tenant,
        material=material,
        kind=MaterialMovement.Kind.CONSUMPTION,
    )
    assert batch.material_cost == Decimal("20000.0000")
    assert movement.finance_journal is None
    assert not Account.objects.filter(tenant=tenant).exists()


def test_variety_validasi_duplikat_dan_kode(tenant):
    from production.forms import VarietyForm

    form = VarietyForm(
        data={"name": "Jamur Kuping", "code": "", "incubation_days": "21", "is_active": "on"},
        tenant=tenant,
    )
    assert form.is_valid(), form.errors
    variety = form.save(commit=False)
    variety.tenant = tenant
    variety.save()
    assert variety.code == "jamur-kuping"

    duplicate = VarietyForm(
        data={"name": "jamur kuping", "code": "baru", "incubation_days": "", "is_active": "on"},
        tenant=tenant,
    )
    assert not duplicate.is_valid()
    assert "Nama jenis jamur sudah dipakai" in duplicate.errors["name"][0]

    duplicate_code = VarietyForm(
        data={"name": "Jamur Lain", "code": "JAMUR-KUPING", "incubation_days": "", "is_active": "on"},
        tenant=tenant,
    )
    assert not duplicate_code.is_valid()
    assert "Kode jenis jamur sudah dipakai" in duplicate_code.errors["code"][0]
    with pytest.raises(ValueError):
        Variety(tenant=tenant, name=" ", code="tanpa-nama").save()


def test_fifo_parsial_reject_proporsional_dan_dua_alokasi(tenant, owner):
    serbuk = _material(
        tenant, "Serbuk FIFO", production_phase=Material.ProductionPhase.MIXING
    )
    kayu = _material(
        tenant,
        "Kayu FIFO",
        production_phase=Material.ProductionPhase.STERILIZATION,
        kind=Material.Kind.ENERGY,
    )
    variety_a = Variety.objects.create(tenant=tenant, name="Tiram A", code="tiram-a")
    variety_b = Variety.objects.create(tenant=tenant, name="Tiram B", code="tiram-b")
    bibit_a = BibitProduct.objects.get(
        tenant=tenant, variety=variety_a, filial=BibitProduct.Filial.F2
    ).material
    bibit_b = BibitProduct.objects.get(
        tenant=tenant, variety=variety_b, filial=BibitProduct.Filial.F2
    ).material
    _stock(tenant, owner, serbuk, "100", "10000")
    _stock(tenant, owner, kayu, "100", "1000")
    _stock(tenant, owner, bibit_a, "100", "5000")
    _stock(tenant, owner, bibit_b, "100", "5000")
    today = timezone.localdate()

    first_batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=today,
        estimated_baglog_count=10,
        material_lines=[(serbuk, Decimal("2"))],
    )
    first_log = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=first_batch.pk,
        baglog_count=10,
        material_lines=[],
    )
    second_batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=today,
        estimated_baglog_count=10,
        material_lines=[(serbuk, Decimal("1"))],
    )
    second_log = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=second_batch.pk,
        baglog_count=10,
        material_lines=[],
    )
    assert first_log.cost_per_baglog == Decimal("2000.0000")
    assert second_log.cost_per_baglog == Decimal("1000.0000")
    assert [item["logging"].pk for item in available_logging_queue(tenant)] == [
        first_log.pk,
        second_log.pk,
    ]

    run = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[
            {"logging": first_log.pk, "loaded_count": 6},
            {"logging": second_log.pk, "loaded_count": 4},
        ],
        reject_count=3,
        material_lines=[(kayu, Decimal("2"))],
    )
    inputs = list(run.inputs.order_by("id"))
    assert [(item.logging_id, item.loaded_count, item.good_count) for item in inputs] == [
        (first_log.pk, 6, 4),
        (second_log.pk, 4, 3),
    ]
    assert [item.reject_count for item in inputs] == [2, 1]
    assert [item.input_cost for item in inputs] == [
        Decimal("12000.0000"),
        Decimal("4000.0000"),
    ]
    queue = available_logging_queue(tenant)
    assert [(item["logging"].pk, item["remaining"]) for item in queue] == [
        (first_log.pk, 4),
        (second_log.pk, 6),
    ]

    partial = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"logging": second_log.pk, "loaded_count": 2}],
        reject_count=0,
        material_lines=[],
    )
    assert partial.cost_per_baglog == Decimal("1000.0000")
    assert [
        (item["logging"].pk, item["remaining"])
        for item in available_logging_queue(tenant)
    ] == [(first_log.pk, 4), (second_log.pk, 4)]

    inoculation = create_inoculation_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"run": run.pk, "baglog_count": 7}],
        allocations=[
            {
                "variety_id": variety_a.pk,
                "baglog_count": 4,
                "reject_count": 1,
                "seed_material_id": bibit_a.pk,
                "seed_quantity": Decimal("2"),
            },
            {
                "variety_id": variety_b.pk,
                "baglog_count": 3,
                "reject_count": 0,
                "seed_material_id": bibit_b.pk,
                "seed_quantity": Decimal("2"),
            },
        ],
    )
    allocations = list(inoculation.allocations.order_by("id"))
    assert [item.variety_id for item in allocations] == [variety_a.pk, variety_b.pk]
    assert [item.good_count for item in allocations] == [3, 3]
    assert len({item.lot_number for item in allocations}) == 2
    assert all(
        item.lot_number.startswith(f"BGL-{today:%Y%m%d}-") for item in allocations
    )
    assert sum(item.total_cost for item in allocations) == inoculation.total_cost
    assert [
        (item["run"].pk, item["remaining"])
        for item in available_sterilization_queue(tenant)
    ] == [(partial.pk, 2)]
    bibit_a.refresh_from_db()
    bibit_b.refresh_from_db()
    assert bibit_a.current_stock == Decimal("98")
    assert bibit_b.current_stock == Decimal("98")


def test_resep_mixing_menyimpan_versi_bahan_estimasi_dan_isolasi_tenant(
    tenant, owner, other_tenant
):
    serbuk = _material(
        tenant, "Serbuk Resep", production_phase=Material.ProductionPhase.MIXING
    )
    dedak = _material(
        tenant, "Dedak Resep", production_phase=Material.ProductionPhase.ALL
    )
    other, other_user = other_tenant
    other_material = _material(
        other, "Bahan Tenant Lain", production_phase=Material.ProductionPhase.ALL
    )

    with pytest.raises(ValueError, match="minimal satu bahan"):
        create_mixing_recipe(
            tenant=tenant,
            user=owner,
            name="Resep Kosong",
            standard_baglog_count=35,
            reference_material=serbuk,
            material_lines=[],
        )
    with pytest.raises(ValueError, match="tidak tersedia"):
        create_mixing_recipe(
            tenant=tenant,
            user=owner,
            name="Resep Lintas Tenant",
            standard_baglog_count=35,
            reference_material=other_material,
            material_lines=[(other_material, Decimal("1"))],
        )
    with pytest.raises(ValueError, match="Bahan acuan harus termasuk"):
        create_mixing_recipe(
            tenant=tenant,
            user=owner,
            name="Resep Acuan Salah",
            standard_baglog_count=35,
            reference_material=dedak,
            material_lines=[(serbuk, Decimal("2"))],
        )

    recipe = create_mixing_recipe(
        tenant=tenant,
        user=owner,
        name="Resep Standar",
        standard_baglog_count=35,
        reference_material=serbuk,
        material_lines=[(serbuk, Decimal("2")), (dedak, Decimal("1"))],
    )
    version = recipe.versions.get()
    assert recipe.created_by == owner
    assert version.version == 1
    assert version.standard_baglog_count == 35
    assert version.reference_material == serbuk
    assert {
        (line.material_id, line.quantity) for line in version.lines.all()
    } == {
        (serbuk.pk, Decimal("2.0000")),
        (dedak.pk, Decimal("1.0000")),
    }
    with pytest.raises(ValueError, match="sudah digunakan"):
        create_mixing_recipe(
            tenant=tenant,
            user=owner,
            name="resep standar",
            standard_baglog_count=35,
            reference_material=serbuk,
            material_lines=[(serbuk, Decimal("2"))],
        )

    other_recipe = create_mixing_recipe(
        tenant=other,
        user=other_user,
        name="Resep Standar",
        standard_baglog_count=20,
        reference_material=other_material,
        material_lines=[(other_material, Decimal("1"))],
    )
    assert list(latest_mixing_recipe_versions(tenant)) == [version]
    assert list(latest_mixing_recipe_versions(other)) == [other_recipe.versions.get()]
    assert list(latest_mixing_recipe_versions(None)) == []

    second_version = MixingRecipeVersion.objects.create(
        recipe=recipe,
        version=2,
        standard_baglog_count=40,
        reference_material=serbuk,
        created_by=owner,
    )
    assert list(latest_mixing_recipe_versions(tenant)) == [second_version]

    _stock(tenant, owner, serbuk, "10", "3000")
    _stock(tenant, owner, dedak, "10", "1000")
    today = timezone.localdate()
    with pytest.raises(ValueError, match="Bahan acuan resep wajib disertakan"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            recipe_version_id=version.pk,
            material_lines=[(dedak, Decimal("1"))],
        )
    with pytest.raises(ValueError, match="tidak tersedia"):
        create_mixing_batch(
            tenant=other,
            user=other_user,
            process_date=today,
            recipe_version_id=version.pk,
            material_lines=[(other_material, Decimal("1"))],
        )
    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=today,
        recipe_version_id=version.pk,
        material_lines=[(serbuk, Decimal("4")), (dedak, Decimal("2"))],
        note="Memakai resep",
    )
    assert batch.recipe_version == version
    assert batch.estimated_baglog_count == 70
    assert batch.material_cost == Decimal("14000.0000")
    assert batch.estimated_cost_per_baglog == Decimal("200.0000")
    serbuk.refresh_from_db()
    dedak.refresh_from_db()
    assert serbuk.current_stock == Decimal("6")
    assert dedak.current_stock == Decimal("8")

    recipe.is_active = False
    recipe.save(update_fields=["is_active"])
    with pytest.raises(ValueError, match="tidak tersedia"):
        create_mixing_batch(
            tenant=tenant,
            user=owner,
            process_date=today,
            recipe_version_id=version.pk,
            material_lines=[(serbuk, Decimal("1"))],
        )



def test_mixing_batch_dapat_dipecah_ke_beberapa_logging_dengan_alokasi_biaya(
    tenant, owner
):
    serbuk = _material(
        tenant, "Serbuk Split", production_phase=Material.ProductionPhase.MIXING,
        usage=Material.Usage.BAGLOG,
    )
    _stock(tenant, owner, serbuk, "10", "10000")
    today = timezone.localdate()
    batch = create_mixing_batch(
        tenant=tenant, user=owner, process_date=today,
        estimated_baglog_count=100, material_lines=[(serbuk, Decimal("10"))],
    )
    initial_stock = serbuk.current_stock
    first = create_baglog_logging(
        tenant=tenant, user=owner, process_date=today, mixing_batch_id=batch.pk,
        baglog_count=40, material_lines=[],
    )
    second = create_baglog_logging(
        tenant=tenant, user=owner, process_date=today, mixing_batch_id=batch.pk,
        baglog_count=60, material_lines=[],
    )
    assert first.mixing_cost == Decimal("40000.0000")
    assert second.mixing_cost == Decimal("60000.0000")
    assert first.mixing_cost + second.mixing_cost == batch.total_cost
    assert batch.logging_records.count() == 2
    serbuk.refresh_from_db()
    assert serbuk.current_stock == initial_stock
    with pytest.raises(ValueError, match="melebihi sisa"):
        create_baglog_logging(
            tenant=tenant, user=owner, process_date=today, mixing_batch_id=batch.pk,
            baglog_count=1, material_lines=[],
        )

def test_mixing_batch_tetap_dibuat_untuk_tenant_seed_tahun_sebelumnya(tenant, owner):
    """Regresi bug mixing: ledger seed tahun sebelumnya + pemicu belum siap.

    create_mixing_batch memanggil ensure_ledger; dulu gagal dengan
    "Jurnal pemakaian bahan gagal dibuat: Rentang mapping tumpang tindih...".
    """
    from datetime import date as date_cls

    from finance.models import AccountMapping
    from finance.services import initialize_tenant

    initialize_tenant(tenant, user=owner, start_date=date_cls(2026, 6, 1))

    material = _material(
        tenant,
        "Bahan Mixing Seed Lama",
        production_phase=Material.ProductionPhase.MIXING,
    )
    # Stok dibuat langsung tanpa jalur finance agar pemicu persis alur pengguna:
    # ledger ter-seed tahun sebelumnya, konsumsi mixing memicu ensure_ledger.
    MaterialBalance.objects.filter(material=material).update(
        on_hand=Decimal("10"),
        average_unit_cost=Decimal("10000"),
        inventory_value=Decimal("100000"),
    )
    batch = create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        estimated_baglog_count=10,
        material_lines=[(material, Decimal("2"))],
    )
    assert batch.material_cost == Decimal("20000.0000")
    movement = MaterialMovement.objects.get(
        tenant=tenant,
        material=material,
        kind=MaterialMovement.Kind.CONSUMPTION,
    )
    assert movement.finance_journal_id is not None
    keys = list(
        AccountMapping.objects.filter(tenant=tenant).values_list("key", flat=True)
    )
    assert len(keys) == len(set(keys))
