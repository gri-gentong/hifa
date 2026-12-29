from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from finance.models import AccountingPeriod, JournalEntry
from inventory.models import Material, MaterialMovement, UnitOfMeasure
from inventory.services import ensure_default_units, post_material_movement
from production.models import (
    BaglogLogging,
    BibitBatch,
    BibitProduct,
    BibitRejectEntry,
    MixingBatch,
    SterilizationRun,
    Variety,
)
from production.services import (
    cancel_bibit_batch,
    complete_bibit_batch,
    create_bibit_batch,
    create_bibit_recipe,
    create_inoculation_run,
    record_bibit_reject,
    start_bibit_batch,
)
from tenancy.models import TenantAuditLog

pytestmark = pytest.mark.django_db


def _bibit_material(tenant, name, *, phase=Material.ProductionPhase.MIXING, usage=Material.Usage.BIBIT):
    unit = ensure_default_units(tenant)["botol"]
    material = Material.objects.create(
        tenant=tenant,
        name=name,
        kind=Material.Kind.SUPPORT,
        usage=usage,
        production_phase=phase,
        unit=unit,
    )
    return material


def _stock(tenant, user, material, qty, cost):
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        note="Saldo awal pengujian",
        user=user,
    )


def _variety(tenant, name="Tiram Putih"):
    return Variety.objects.create(tenant=tenant, name=name, code=name.lower().replace(" ", "-"))


def test_provisioning_variety_membuat_tiga_produk_dan_material_botol(tenant):
    variety = _variety(tenant)
    products = list(BibitProduct.objects.filter(tenant=tenant, variety=variety).order_by("filial"))
    assert [p.filial for p in products] == [
        BibitProduct.Filial.F0,
        BibitProduct.Filial.F1,
        BibitProduct.Filial.F2,
    ]
    botol = UnitOfMeasure.objects.get(tenant=tenant, code="botol")
    for product in products:
        material = product.material
        assert material.name == f"Bibit Tiram Putih {product.filial}"
        assert material.unit_id == botol.pk
        assert material.usage == Material.Usage.BIBIT
        assert material.production_phase == Material.ProductionPhase.INOCULATION
        assert material.current_stock == Decimal("0")


def test_draft_tidak_mengubah_stok_dan_mulai_mengonsumsi_ke_wip_bibit(tenant, owner):
    variety = _variety(tenant)
    products = {p.filial: p for p in BibitProduct.objects.filter(tenant=tenant, variety=variety)}
    _stock(tenant, owner, products["F0"].material, "10", "1000")
    media = _bibit_material(tenant, "Media Bibit", phase=Material.ProductionPhase.MIXING)
    _stock(tenant, owner, media, "10", "5000")

    batch = create_bibit_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        variety_id=variety.pk,
        target_filial=BibitProduct.Filial.F1,
        source_quantity=Decimal("2"),
        bottle_count=20,
        material_lines=[(media, Decimal("1"), Material.ProductionPhase.MIXING)],
        note="Draft F1",
    )
    assert batch.status == BibitBatch.Status.DRAFT
    assert batch.batch_number.startswith("BB-")
    assert batch.source_product_id == products["F0"].pk
    assert batch.output_product_id == products["F1"].pk
    assert products["F0"].material.current_stock == Decimal("10")
    assert media.current_stock == Decimal("10")
    assert not MaterialMovement.objects.filter(tenant=tenant, kind=MaterialMovement.Kind.CONSUMPTION).exists()

    batch = start_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)
    assert batch.status == BibitBatch.Status.RUNNING
    assert batch.started_at is not None
    products["F0"].material.refresh_from_db()
    media.refresh_from_db()
    assert products["F0"].material.current_stock == Decimal("8")
    assert media.current_stock == Decimal("9")
    assert batch.source_cost == Decimal("2000.0000")
    assert batch.material_cost == Decimal("5000.0000")
    assert batch.total_cost == Decimal("7000.0000")
    consumption = MaterialMovement.objects.filter(
        tenant=tenant, kind=MaterialMovement.Kind.CONSUMPTION
    ).order_by("id")
    assert consumption.count() == 2
    for movement in consumption:
        journal = movement.finance_journal
        assert journal is not None
        assert journal.entry_type == JournalEntry.EntryType.MATERIAL_USAGE
        debit = journal.lines.select_related("account").get(debit__gt=0)
        credit = journal.lines.select_related("account").get(credit__gt=0)
        assert debit.account.code == "1311"
        assert credit.account.code == "1300"

    with pytest.raises(ValueError):
        start_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)


def test_selesai_inkubasi_menghitung_hpp_dan_output_f1(tenant, owner):
    variety = _variety(tenant)
    products = {p.filial: p for p in BibitProduct.objects.filter(tenant=tenant, variety=variety)}
    _stock(tenant, owner, products["F0"].material, "5", "2000")
    media = _bibit_material(tenant, "Media F1", phase=Material.ProductionPhase.MIXING)
    _stock(tenant, owner, media, "10", "3000")
    batch = create_bibit_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        variety_id=variety.pk,
        target_filial=BibitProduct.Filial.F1,
        source_quantity=Decimal("1"),
        bottle_count=10,
        material_lines=[(media, Decimal("2"), Material.ProductionPhase.MIXING)],
    )
    start_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)
    batch.refresh_from_db()
    assert batch.total_cost == Decimal("8000.0000")

    record_bibit_reject(
        tenant=tenant, batch_id=batch.pk,
        stage=BibitRejectEntry.Stage.STERILIZATION, quantity=1, user=owner,
    )
    record_bibit_reject(
        tenant=tenant, batch_id=batch.pk,
        stage=BibitRejectEntry.Stage.INCUBATION, quantity=1, user=owner,
    )
    batch = complete_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)
    assert batch.status == BibitBatch.Status.COMPLETED
    assert batch.completed_at is not None
    assert batch.good_count == 8
    assert batch.cost_per_bottle == Decimal("1000.0000")
    assert batch.reject_memo == Decimal("2000.0000")
    f1 = products["F1"].material
    f1.refresh_from_db()
    assert f1.current_stock == Decimal("8")
    assert f1.balance.inventory_value == Decimal("8000")
    output = MaterialMovement.objects.get(
        tenant=tenant, material=f1, kind=MaterialMovement.Kind.PRODUCTION_IN
    )
    assert output.quantity_delta == Decimal("8")
    assert output.unit_cost == Decimal("1000")
    assert batch.output_movement_id == output.pk
    journal = output.finance_journal
    assert journal is not None
    assert journal.entry_type == JournalEntry.EntryType.PRODUCTION_BIBIT
    debit = journal.lines.select_related("account").get(debit__gt=0)
    credit = journal.lines.select_related("account").get(credit__gt=0)
    assert debit.account.code == "1300"
    assert credit.account.code == "1311"

    with pytest.raises(ValueError):
        complete_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)


def test_selesai_tanpa_bibit_baik_write_off_tanpa_output_stok(tenant, owner):
    variety = _variety(tenant)
    products = {p.filial: p for p in BibitProduct.objects.filter(tenant=tenant, variety=variety)}
    _stock(tenant, owner, products["F0"].material, "5", "2000")
    batch = create_bibit_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        variety_id=variety.pk,
        target_filial=BibitProduct.Filial.F1,
        source_quantity=Decimal("1"),
        bottle_count=5,
    )
    start_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)
    batch.refresh_from_db()
    record_bibit_reject(
        tenant=tenant, batch_id=batch.pk,
        stage=BibitRejectEntry.Stage.STERILIZATION, quantity=2, user=owner,
    )
    record_bibit_reject(
        tenant=tenant, batch_id=batch.pk,
        stage=BibitRejectEntry.Stage.INOCULATION, quantity=2, user=owner,
    )
    record_bibit_reject(
        tenant=tenant, batch_id=batch.pk,
        stage=BibitRejectEntry.Stage.INCUBATION, quantity=1, user=owner,
    )
    batch = complete_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)
    assert batch.status == BibitBatch.Status.COMPLETED
    assert batch.good_count == 0
    assert batch.cost_per_bottle == Decimal("0")
    assert batch.write_off_value == Decimal("2000.0000")
    assert batch.output_movement_id is None
    products["F1"].material.refresh_from_db()
    assert products["F1"].material.current_stock == Decimal("0")
    assert not MaterialMovement.objects.filter(
        tenant=tenant, kind=MaterialMovement.Kind.PRODUCTION_IN
    ).exists()
    journal = batch.write_off_journal
    assert journal is not None
    debit = journal.lines.select_related("account").get(debit__gt=0)
    credit = journal.lines.select_related("account").get(credit__gt=0)
    assert debit.account.code == "6180"
    assert credit.account.code == "1311"


def test_pembatalan_berjalan_write_off_tanpa_pengembalian_stok_dan_validasi_periode(tenant, owner):
    variety = _variety(tenant)
    products = {p.filial: p for p in BibitProduct.objects.filter(tenant=tenant, variety=variety)}
    _stock(tenant, owner, products["F0"].material, "5", "4000")
    batch = create_bibit_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        variety_id=variety.pk,
        target_filial=BibitProduct.Filial.F1,
        source_quantity=Decimal("2"),
        bottle_count=10,
    )
    start_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk)
    movement_count = MaterialMovement.objects.filter(tenant=tenant).count()
    with pytest.raises(ValueError):
        cancel_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk, reason="")
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.RUNNING

    AccountingPeriod.objects.filter(
        tenant=tenant,
        period__year=timezone.localdate().year,
        period__month=timezone.localdate().month,
    ).update(status=AccountingPeriod.Status.CLOSED)
    with pytest.raises(ValueError):
        cancel_bibit_batch(
            tenant=tenant, user=owner, batch_id=batch.pk, reason="Kontaminasi berat"
        )
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.RUNNING
    assert batch.write_off_journal_id is None

    AccountingPeriod.objects.filter(
        tenant=tenant,
        period__year=timezone.localdate().year,
        period__month=timezone.localdate().month,
    ).update(status=AccountingPeriod.Status.OPEN)
    batch = cancel_bibit_batch(
        tenant=tenant, user=owner, batch_id=batch.pk, reason="Kontaminasi berat"
    )
    assert batch.status == BibitBatch.Status.CANCELLED
    assert batch.cancelled_at is not None
    assert batch.cancelled_by_id == owner.pk
    assert batch.cancel_reason == "Kontaminasi berat"
    assert batch.write_off_value == Decimal("8000.0000")
    assert MaterialMovement.objects.filter(tenant=tenant).count() == movement_count
    products["F0"].material.refresh_from_db()
    assert products["F0"].material.current_stock == Decimal("3")
    journal = batch.write_off_journal
    assert journal is not None
    debit = journal.lines.select_related("account").get(debit__gt=0)
    credit = journal.lines.select_related("account").get(credit__gt=0)
    assert debit.account.code == "6180"
    assert credit.account.code == "1311"
    audit = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="production.bibitbatch",
        object_id=str(batch.pk),
        action=TenantAuditLog.Action.UPDATE,
    ).latest("id")
    assert audit.after["status"] == BibitBatch.Status.CANCELLED
    assert audit.after["cancel_reason"] == "Kontaminasi berat"
    assert audit.after["cancelled_by"] == owner.pk
    with pytest.raises(ValueError):
        cancel_bibit_batch(tenant=tenant, user=owner, batch_id=batch.pk, reason="Lagi")


def test_inokulasi_baglog_hanya_menerima_f2_varietas_sama(tenant, owner):
    variety = _variety(tenant, "Tiram Putih")
    other_variety = _variety(tenant, "Tiram Coklat")
    products = {p.filial: p for p in BibitProduct.objects.filter(tenant=tenant, variety=variety)}
    other_products = {
        p.filial: p for p in BibitProduct.objects.filter(tenant=tenant, variety=other_variety)
    }
    for product in [*products.values(), *other_products.values()]:
        _stock(tenant, owner, product.material, "10", "1000")
    # Siapkan antrean sterilisasi sederhana dengan satu lot.
    mixing = MixingBatch.objects.create(
        tenant=tenant,
        batch_number="MX-TEST-001",
        process_date=timezone.localdate(),
        estimated_baglog_count=20,
        material_cost=Decimal("10000"),
        total_cost=Decimal("10000"),
        estimated_cost_per_baglog=Decimal("500"),
    )
    BaglogLogging.objects.create(
        tenant=tenant,
        log_number="LG-TEST-001",
        process_date=timezone.localdate(),
        mixing_batch=mixing,
        baglog_count=20,
        mixing_cost=Decimal("10000"),
        material_cost=Decimal("0"),
        total_cost=Decimal("10000"),
        cost_per_baglog=Decimal("500"),
    )
    run = SterilizationRun.objects.create(
        tenant=tenant,
        run_number="ST-TEST-001",
        process_date=timezone.localdate(),
        loaded_count=20,
        reject_count=0,
        good_count=20,
        input_cost=Decimal("10000"),
        material_cost=Decimal("0"),
        total_cost=Decimal("10000"),
        reject_memo=Decimal("0"),
        cost_per_baglog=Decimal("500"),
    )
    # Source record for available_sterilization_queue needs no InoculationSource; remaining = good_count.

    def _run_with(seed_material, variety_obj, target_count=2):
        return create_inoculation_run(
            tenant=tenant,
            user=owner,
            process_date=timezone.localdate(),
            source_lines=[{"run": run.pk, "baglog_count": target_count}],
            allocations=[
                {
                    "variety_id": variety_obj.pk,
                    "baglog_count": target_count,
                    "reject_count": 0,
                    "seed_material_id": seed_material.pk,
                    "seed_quantity": Decimal("1"),
                }
            ],
        )

    with pytest.raises(ValueError):
        _run_with(products["F0"].material, variety)
    with pytest.raises(ValueError):
        _run_with(products["F1"].material, variety)
    with pytest.raises(ValueError):
        _run_with(other_products["F2"].material, variety)
    created = _run_with(products["F2"].material, variety)
    assert created.good_count == 2

def test_satu_batch_memakai_satu_resep_dan_mencatat_tanggal_inkubasi(tenant, owner):
    variety = _variety(tenant)
    products = {
        product.filial: product
        for product in BibitProduct.objects.filter(tenant=tenant, variety=variety)
    }
    _stock(tenant, owner, products["F0"].material, "5", "2000")
    media = _bibit_material(tenant, "Media Resep", phase=Material.ProductionPhase.MIXING)
    _stock(tenant, owner, media, "10", "3000")
    recipe = create_bibit_recipe(
        tenant=tenant,
        user=owner,
        name="Resep Bibit Standar",
        material_lines=[{
            "phase": Material.ProductionPhase.MIXING,
            "material": media,
            "quantity": Decimal("2"),
        }],
    )
    batch = create_bibit_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        variety_id=variety.pk,
        recipe_id=recipe.pk,
        target_filial=BibitProduct.Filial.F1,
        source_quantity=Decimal("1"),
        bottle_count=10,
    )
    assert batch.recipe_id == recipe.pk
    assert list(batch.materials.values_list("material_id", flat=True)) == [media.pk]

    start_date = timezone.localdate() - timedelta(days=8)
    batch = start_bibit_batch(
        tenant=tenant, user=owner, batch_id=batch.pk, incubation_start=start_date
    )
    assert batch.incubation_start == start_date

    with pytest.raises(ValueError, match="sebelum tanggal mulai"):
        complete_bibit_batch(
            tenant=tenant, user=owner, batch_id=batch.pk,
            incubation_end=start_date - timedelta(days=1),
        )

    end_date = start_date + timedelta(days=12)
    batch = complete_bibit_batch(
        tenant=tenant, user=owner, batch_id=batch.pk, incubation_end=end_date
    )
    assert batch.incubation_start == start_date
    assert batch.incubation_end == end_date

