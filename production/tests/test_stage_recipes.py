"""Tes resep bahan per tahapan Produksi Baglog (Logging & Inokulasi)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material, MaterialMovement, UnitOfMeasure
from inventory.services import ensure_default_units, post_material_movement
from production.models import (
    BaglogLogging,
    BaglogLoggingMaterial,
    BibitProduct,
    InoculationRun,
    InoculationRunMaterial,
    StageMaterialRecipe,
    StageMaterialRecipeLine,
    StageMaterialRecipeVersion,
    Variety,
)
from production.services import (
    compute_stage_material_lines,
    create_baglog_logging,
    create_inoculation_run,
    create_mixing_batch,
    create_stage_recipe,
    create_sterilization_run,
    latest_stage_recipe_versions,
    stage_material_candidates,
)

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
    return material


def test_stage_resep_hanya_logging_dan_inokulasi(tenant, owner):
    with pytest.raises(IntegrityError), transaction.atomic():
        StageMaterialRecipe.objects.create(
            tenant=tenant, stage="sterilization", name="Salah"
        )


def test_nama_resep_unik_per_stage_per_tenant(tenant, owner):
    StageMaterialRecipe.objects.create(
        tenant=tenant, stage="logging", name="Resep A"
    )
    StageMaterialRecipe.objects.create(
        tenant=tenant, stage="inoculation", name="Resep A"
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        StageMaterialRecipe.objects.create(
            tenant=tenant, stage="logging", name="Resep A"
        )


def test_baris_resep_wajib_material_same_tenant(tenant, owner, other_tenant):
    other, _user = other_tenant
    bahan_lain = _material(other, "Bahan Tenant Lain")
    recipe = StageMaterialRecipe.objects.create(
        tenant=tenant, stage="logging", name="Resep A"
    )
    version = StageMaterialRecipeVersion.objects.create(
        recipe=recipe, version=1, standard_baglog_count=100
    )
    with pytest.raises(ValueError):
        StageMaterialRecipeLine.objects.create(
            version=version, material=bahan_lain, quantity=Decimal("1")
        )


def test_baris_resep_wajib_material_aktif(tenant, owner):
    bahan = _material(tenant, "Bahan Nonaktif", is_active=False)
    recipe = StageMaterialRecipe.objects.create(
        tenant=tenant, stage="logging", name="Resep A"
    )
    version = StageMaterialRecipeVersion.objects.create(
        recipe=recipe, version=1, standard_baglog_count=100
    )
    with pytest.raises(ValueError):
        StageMaterialRecipeLine.objects.create(
            version=version, material=bahan, quantity=Decimal("1")
        )


def test_standard_baglog_harus_positif(tenant, owner):
    recipe = StageMaterialRecipe.objects.create(
        tenant=tenant, stage="logging", name="Resep A"
    )
    version = StageMaterialRecipeVersion(
        recipe=recipe, version=1, standard_baglog_count=0
    )
    with pytest.raises(ValidationError):
        version.full_clean()


def test_baris_kuantitas_harus_positif(tenant, owner):
    bahan = _material(tenant, "Bahan A")
    recipe = StageMaterialRecipe.objects.create(
        tenant=tenant, stage="inoculation", name="Resep B"
    )
    version = StageMaterialRecipeVersion.objects.create(
        recipe=recipe, version=1, standard_baglog_count=100
    )
    line = StageMaterialRecipeLine(version=version, material=bahan, quantity=Decimal("0"))
    with pytest.raises(ValidationError):
        line.full_clean()


def test_referensi_resep_pada_catatan_lama_nullable(tenant, owner):
    from django.db.models.deletion import SET_NULL

    for model in (BaglogLogging, InoculationRun):
        field = model._meta.get_field("recipe_version")
        assert field.null is True
        assert field.remote_field.on_delete is SET_NULL

def _resep_dengan_versi(tenant, stage="logging", standard=100, baris=(("Bahan A", "2"),), nama=None):
    recipe = StageMaterialRecipe.objects.create(
        tenant=tenant, stage=stage, name=nama or f"Resep {stage}"
    )
    version = StageMaterialRecipeVersion.objects.create(
        recipe=recipe, version=1, standard_baglog_count=standard
    )
    for nama_bahan, takaran in baris:
        StageMaterialRecipeLine.objects.create(
            version=version, material=_material(tenant, nama_bahan), quantity=Decimal(takaran)
        )
    return version


def test_skala_dua_kali_lipat(tenant):
    version = _resep_dengan_versi(tenant, standard=100, baris=(("Bahan A", "2"),))
    lines = compute_stage_material_lines(version, 200)
    assert [(m.name, q) for m, q in lines] == [("Bahan A", Decimal("4.0000"))]


def test_skala_pecahan(tenant):
    version = _resep_dengan_versi(tenant, standard=100, baris=(("Bahan A", "2"),))
    lines = compute_stage_material_lines(version, 150)
    assert lines[0][1] == Decimal("3")


def test_hasil_skala_dikuantisasi_4_desimal(tenant):
    version = _resep_dengan_versi(tenant, standard=3, baris=(("Bahan A", "1"),))
    lines = compute_stage_material_lines(version, 10)
    assert lines[0][1] == Decimal("3.3333")


def test_baris_membulat_ke_nol_ditolak(tenant):
    version = _resep_dengan_versi(
        tenant, standard=1000, baris=(("Bahan A", "0.001"),)
    )
    with pytest.raises(ValueError, match="membulat ke 0"):
        compute_stage_material_lines(version, 1)


def test_baglog_nonpositif_ditolak(tenant):
    version = _resep_dengan_versi(tenant)
    with pytest.raises(ValueError):
        compute_stage_material_lines(version, 0)


def test_jenis_version_salah_ditolak(tenant):
    with pytest.raises(TypeError):
        compute_stage_material_lines(object(), 100)


def test_latest_versi_hanya_resep_aktif_dan_terbaru(tenant, owner):
    aktif = StageMaterialRecipe.objects.create(
        tenant=tenant, stage="logging", name="Aktif"
    )
    StageMaterialRecipeVersion.objects.create(
        recipe=aktif, version=1, standard_baglog_count=100
    )
    StageMaterialRecipeVersion.objects.create(
        recipe=aktif, version=2, standard_baglog_count=100
    )
    nonaktif = StageMaterialRecipe.objects.create(
        tenant=tenant, stage="logging", name="Nonaktif", is_active=False
    )
    StageMaterialRecipeVersion.objects.create(
        recipe=nonaktif, version=1, standard_baglog_count=100
    )
    versions = latest_stage_recipe_versions(tenant, "logging")
    assert [v.recipe.name for v in versions] == ["Aktif"]
    assert versions[0].version == 2


def test_kandidat_bahan_per_stage(tenant):
    bahan_all = _material(tenant, "Bahan Semua Fase")
    bahan_logging = _material(
        tenant, "Bahan Logging", production_phase=Material.ProductionPhase.LOGGING
    )
    bahan_inoc = _material(
        tenant, "Bahan Inok", production_phase=Material.ProductionPhase.INOCULATION
    )
    ids_logging = {m.pk for m in stage_material_candidates(tenant, "logging")}
    assert bahan_all.pk in ids_logging
    assert bahan_logging.pk in ids_logging
    assert bahan_inoc.pk not in ids_logging
    ids_inoc = {m.pk for m in stage_material_candidates(tenant, "inoculation")}
    assert bahan_inoc.pk in ids_inoc
    assert bahan_logging.pk not in ids_inoc


def test_kandidat_stage_tak_dikenal(tenant):
    with pytest.raises(ValueError):
        stage_material_candidates(tenant, "sterilization")

def _stok(tenant, owner, material, quantity, unit_cost):
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal(quantity),
        unit_cost=Decimal(unit_cost),
        note="Saldo awal pengujian",
        user=owner,
    )


def _batch_mixing(tenant, owner, bahan, jumlah="2", estimasi=20):
    return create_mixing_batch(
        tenant=tenant,
        user=owner,
        process_date=timezone.localdate(),
        estimated_baglog_count=estimasi,
        material_lines=[(bahan, Decimal(jumlah))],
    )


def test_logging_dengan_resep_tanpa_baris_mengonsumsi_terkala(tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)

    version = _resep_dengan_versi(tenant, standard=100, baris=(("Plastik Resep", "2"),))
    plastik = Material.objects.get(name="Plastik Resep")
    _stok(tenant, owner, plastik, "200", "1000")

    record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=20,
        material_lines=[],
        recipe_version=version,
    )
    line = BaglogLoggingMaterial.objects.get(logging=record)
    assert line.quantity == Decimal("0.4000")  # 2 × 20/100
    assert record.recipe_version_id == version.pk
    plastik.refresh_from_db()
    assert plastik.current_stock == Decimal("199.6")


def test_logging_resep_dengan_baris_manual_baris_dipakai(tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    version = _resep_dengan_versi(tenant, standard=100, baris=(("Plastik Resep", "2"),))
    plastik = Material.objects.get(name="Plastik Resep")
    _stok(tenant, owner, plastik, "200", "1000")

    record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=20,
        material_lines=[(plastik, Decimal("1"))],
        recipe_version=version,
    )
    assert BaglogLoggingMaterial.objects.get(logging=record).quantity == Decimal("1")
    assert record.recipe_version_id == version.pk


def test_logging_tanpa_resep_perilaku_lama(tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    plastik = _material(
        tenant,
        "Plastik",
        production_phase=Material.ProductionPhase.LOGGING,
        kind=Material.Kind.PACKAGING,
    )
    _stok(tenant, owner, plastik, "100", "1000")

    record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=20,
        material_lines=[(plastik, Decimal("20"))],
    )
    assert record.recipe_version_id is None
    assert BaglogLoggingMaterial.objects.get(logging=record).quantity == Decimal("20")


def test_resep_stage_salah_ditolak(tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    version_inoc = _resep_dengan_versi(
        tenant, stage="inoculation", nama="Resep Inok", baris=(("Alkohol Resep", "1"),)
    )
    with pytest.raises(ValueError, match="Inokulasi"):
        create_baglog_logging(
            tenant=tenant,
            user=owner,
            process_date=today,
            mixing_batch_id=batch.pk,
            baglog_count=20,
            material_lines=[],
            recipe_version=version_inoc,
        )


def test_resep_nonaktif_ditolak(tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    version = _resep_dengan_versi(tenant, baris=(("Plastik Resep", "2"),))
    version.recipe.is_active = False
    version.recipe.save(update_fields=["is_active"])
    with pytest.raises(ValueError, match="tidak aktif"):
        create_baglog_logging(
            tenant=tenant,
            user=owner,
            process_date=today,
            mixing_batch_id=batch.pk,
            baglog_count=20,
            material_lines=[],
            recipe_version=version,
        )


def test_baris_skala_nol_membuat_rekaman_gagal(tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    version = _resep_dengan_versi(
        tenant, standard=1000, baris=(("Plastik Resep", "0.001"),)
    )
    plastik = Material.objects.get(name="Plastik Resep")
    _stok(tenant, owner, plastik, "10", "1000")
    with pytest.raises(ValueError, match="membulat ke 0"):
        create_baglog_logging(
            tenant=tenant,
            user=owner,
            process_date=today,
            mixing_batch_id=batch.pk,
            baglog_count=1,
            material_lines=[],
            recipe_version=version,
        )
    assert not BaglogLogging.objects.filter(tenant=tenant).exists()


def _rantai_inokulasi(tenant, owner):
    """Mixing → Logging → Sterilisasi; kembalikan (run_steril, variety, bibit, alkohol)."""
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    plastik = _material(
        tenant, "Plastik", production_phase=Material.ProductionPhase.LOGGING,
        kind=Material.Kind.PACKAGING,
    )
    kayu = _material(
        tenant, "Kayu", production_phase=Material.ProductionPhase.STERILIZATION,
        kind=Material.Kind.ENERGY,
    )
    alcohol = _material(
        tenant, "Alkohol", production_phase=Material.ProductionPhase.INOCULATION,
        kind=Material.Kind.SUPPORT,
    )
    _stok(tenant, owner, serbuk, "10", "10000")
    _stok(tenant, owner, plastik, "100", "1000")
    _stok(tenant, owner, kayu, "50", "2000")
    variety = Variety.objects.create(
        tenant=tenant, name="Tiram Putih", code="tiram-putih", incubation_days=30
    )
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F2
    ).material
    _stok(tenant, owner, bibit, "10", "20000")
    _stok(tenant, owner, alcohol, "5", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    logging_record = create_baglog_logging(
        tenant=tenant,
        user=owner,
        process_date=today,
        mixing_batch_id=batch.pk,
        baglog_count=20,
        material_lines=[(plastik, Decimal("20"))],
    )
    run = create_sterilization_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"logging": logging_record.pk, "loaded_count": 20}],
        reject_count=4,
        material_lines=[(kayu, Decimal("5"))],
    )
    return run, variety, bibit, alcohol


def test_inokulasi_dengan_resep_basis_total_alokasi(tenant, owner):
    today = timezone.localdate()
    run, variety, bibit, _alcohol = _rantai_inokulasi(tenant, owner)
    variety2 = Variety.objects.create(
        tenant=tenant, name="Tiram Abu", code="tiram-abu", incubation_days=30
    )
    bibit2 = BibitProduct.objects.get(
        tenant=tenant, variety=variety2, filial=BibitProduct.Filial.F2
    ).material
    _stok(tenant, owner, bibit2, "10", "20000")

    version = _resep_dengan_versi(
        tenant, stage="inoculation", standard=80, baris=(("Alkohol Resep", "4"),),
        nama="Resep Inok",
    )
    alkohol_resep = Material.objects.get(name="Alkohol Resep")
    _stok(tenant, owner, alkohol_resep, "10", "10000")

    inoculation = create_inoculation_run(
        tenant=tenant,
        user=owner,
        process_date=today,
        source_lines=[{"run": run.pk, "baglog_count": 16}],
        allocations=[
            {
                "variety_id": variety.pk,
                "baglog_count": 10,
                "reject_count": 0,
                "seed_material_id": bibit.pk,
                "seed_quantity": Decimal("1"),
            },
            {
                "variety_id": variety2.pk,
                "baglog_count": 6,
                "reject_count": 0,
                "seed_material_id": bibit2.pk,
                "seed_quantity": Decimal("1"),
            },
        ],
        material_lines=[],
        recipe_version=version,
    )
    # basis = total alokasi 10 + 6 = 16 → 4 × 16/80 = 0.8
    line = InoculationRunMaterial.objects.get(run=inoculation)
    assert line.quantity == Decimal("0.8000")
    assert inoculation.recipe_version_id == version.pk
    alkohol_resep.refresh_from_db()
    assert alkohol_resep.current_stock == Decimal("9.2")

def test_form_logging_menawarkan_resep_stage_logging(client, tenant, owner):
    _resep_dengan_versi(tenant, stage="logging", nama="Resep Log Unik", baris=(("Plastik Resep", "2"),))
    _resep_dengan_versi(
        tenant, stage="inoculation", nama="Resep Inok Unik", baris=(("Alkohol Resep", "1"),)
    )
    client.force_login(owner)
    html = client.get(reverse("production-logging-create")).content.decode()
    assert 'id="stage-recipe-data"' in html
    assert "data-stage-recipe-form" in html
    assert "Resep Log Unik" in html
    assert "Resep Inok Unik" not in html


def test_form_inokulasi_menawarkan_resep_stage_inokulasi(client, tenant, owner):
    _resep_dengan_versi(tenant, stage="logging", nama="Resep Log Unik", baris=(("Plastik Resep", "2"),))
    _resep_dengan_versi(
        tenant, stage="inoculation", nama="Resep Inok Unik", baris=(("Alkohol Resep", "1"),)
    )
    client.force_login(owner)
    html = client.get(reverse("production-inoculation-create")).content.decode()
    assert 'id="stage-recipe-data"' in html
    assert "Resep Inok Unik" in html
    assert "Resep Log Unik" not in html


def test_post_logging_dengan_resep_tanpa_baris(client, tenant, owner):
    today = timezone.localdate()
    serbuk = _material(tenant, "Serbuk", production_phase=Material.ProductionPhase.MIXING)
    _stok(tenant, owner, serbuk, "10", "10000")
    batch = _batch_mixing(tenant, owner, serbuk)
    version = _resep_dengan_versi(tenant, standard=100, baris=(("Plastik Resep", "2"),))
    plastik = Material.objects.get(name="Plastik Resep")
    _stok(tenant, owner, plastik, "200", "1000")
    client.force_login(owner)
    response = client.post(
        reverse("production-logging-create"),
        {
            "process_date": today.isoformat(),
            "mixing_batch": batch.pk,
            "baglog_count": "20",
            "recipe_version": version.pk,
        },
        follow=True,
    )
    assert response.status_code == 200
    record = BaglogLogging.objects.get(tenant=tenant)
    assert record.recipe_version_id == version.pk
    assert BaglogLoggingMaterial.objects.get(logging=record).quantity == Decimal("0.4000")


def test_post_inokulasi_dengan_resep_tanpa_baris(client, tenant, owner):
    run, variety, bibit, _alcohol = _rantai_inokulasi(tenant, owner)
    variety2 = Variety.objects.create(
        tenant=tenant, name="Tiram Abu", code="tiram-abu", incubation_days=30
    )
    bibit2 = BibitProduct.objects.get(
        tenant=tenant, variety=variety2, filial=BibitProduct.Filial.F2
    ).material
    _stok(tenant, owner, bibit2, "10", "20000")
    version = _resep_dengan_versi(
        tenant, stage="inoculation", standard=80, baris=(("Alkohol Resep", "4"),),
        nama="Resep Inok",
    )
    alkohol_resep = Material.objects.get(name="Alkohol Resep")
    _stok(tenant, owner, alkohol_resep, "10", "10000")
    client.force_login(owner)
    response = client.post(
        reverse("production-inoculation-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "note": "",
            "recipe_version": version.pk,
            "sources-0-run": run.pk,
            "sources-0-baglog_count": "16",
            "alloc-0-variety": variety.pk,
            "alloc-0-baglog_count": "10",
            "alloc-0-reject_count": "0",
            "alloc-0-seed_material": bibit.pk,
            "alloc-0-seed_quantity": "1",
            "alloc-1-variety": variety2.pk,
            "alloc-1-baglog_count": "6",
            "alloc-1-reject_count": "0",
            "alloc-1-seed_material": bibit2.pk,
            "alloc-1-seed_quantity": "1",
        },
        follow=True,
    )
    assert response.status_code == 200
    inoculation = InoculationRun.objects.get(tenant=tenant)
    assert inoculation.recipe_version_id == version.pk
    line = InoculationRunMaterial.objects.get(run=inoculation)
    assert line.quantity == Decimal("0.8000")

def _payload_resep(nama="Resep Baru", standard="100", bahan="Bahan Resep", takaran="2"):
    return {
        "name": nama,
        "standard_baglog_count": standard,
        "recipe-lines-0-material": Material.objects.get(name=bahan).pk,
        "recipe-lines-0-quantity": takaran,
    }


def test_halaman_resep_bahan_hanya_manager(client, tenant, owner, make_member):
    from tenancy.models import Membership

    viewer = make_member("viewer-resep@hifa", Membership.Role.VIEWER)
    client.force_login(viewer)
    assert client.get(reverse("production-stage-recipes")).status_code == 403
    client.force_login(owner)
    assert client.get(reverse("production-stage-recipes")).status_code == 200


def test_tab_hanya_tampil_saat_fitur_stage_aktif(client, tenant, owner):
    from tenancy.models import PlanFeature

    PlanFeature.objects.filter(
        plan=tenant.current_subscription.plan, feature__code="mixing"
    ).delete()
    client.force_login(owner)
    html = client.get(reverse("production-stage-recipes")).content.decode()
    assert "?tab=mixing" not in html
    assert "?tab=logging" in html
    assert "?tab=inoculation" in html


def test_crud_resep_stage_logging(client, tenant, owner):
    _material(tenant, "Bahan Resep")
    client.force_login(owner)
    url = reverse("production-stage-recipe-create", kwargs={"stage": "logging"})
    response = client.post(url, _payload_resep(), follow=True)
    assert response.status_code == 200
    recipe = StageMaterialRecipe.objects.get(
        tenant=tenant, stage="logging", name="Resep Baru"
    )
    version = recipe.versions.get()
    assert version.version == 1
    assert version.standard_baglog_count == 100
    line = version.lines.get()
    assert line.quantity == Decimal("2")

    # Nama duplikat pada stage sama ditolak.
    client.post(url, _payload_resep(standard="200", takaran="3"), follow=True)
    assert recipe.versions.count() == 1

    # Versi baru dengan takaran berbeda.
    url_v = reverse(
        "production-stage-recipe-version",
        kwargs={"stage": "logging", "recipe_id": recipe.pk},
    )
    client.post(url_v, _payload_resep(standard="200", takaran="3"), follow=True)
    assert recipe.versions.count() == 2
    assert recipe.versions.order_by("-version").first().standard_baglog_count == 200

    # Toggle aktif/nonaktif.
    toggle_url = reverse(
        "production-stage-recipe-toggle",
        kwargs={"stage": "logging", "recipe_id": recipe.pk},
    )
    client.post(toggle_url, follow=True)
    recipe.refresh_from_db()
    assert recipe.is_active is False


def test_tulis_resep_stage_salah_ditolak(client, tenant, owner):
    _material(tenant, "Bahan Resep")
    client.force_login(owner)
    url = reverse("production-stage-recipe-create", kwargs={"stage": "logging"})
    client.post(url, _payload_resep(), follow=True)
    recipe = StageMaterialRecipe.objects.get(tenant=tenant, stage="logging")
    url_salah = reverse(
        "production-stage-recipe-version",
        kwargs={"stage": "inoculation", "recipe_id": recipe.pk},
    )
    assert client.get(url_salah).status_code == 404
    assert client.post(url_salah, _payload_resep()).status_code == 404


def test_viewer_toggle_403(client, tenant, owner, make_member):
    from tenancy.models import Membership

    _material(tenant, "Bahan Resep")
    client.force_login(owner)
    url = reverse("production-stage-recipe-create", kwargs={"stage": "logging"})
    client.post(url, _payload_resep(), follow=True)
    recipe = StageMaterialRecipe.objects.get(tenant=tenant, stage="logging")
    viewer = make_member("viewer-toggle@hifa", Membership.Role.VIEWER)
    client.force_login(viewer)
    toggle_url = reverse(
        "production-stage-recipe-toggle",
        kwargs={"stage": "logging", "recipe_id": recipe.pk},
    )
    assert client.post(toggle_url).status_code == 403


def test_nav_resep_bahan_di_grup_pengaturan(client, tenant, owner):
    client.force_login(owner)
    html = client.get(reverse("dashboard")).content.decode()
    assert "Resep Bahan" in html
    assert reverse("production-stage-recipes").strip("/") in html


def test_halaman_mixing_menaut_ke_pengaturan_baru(client, tenant, owner):
    client.force_login(owner)
    html = client.get(reverse("production-mixing")).content.decode()
    assert reverse("production-stage-recipes").strip("/") in html

@pytest.mark.django_db(transaction=True)
def test_create_stage_recipe_lock_tenant_hanya_dalam_transaksi():
    """Regresi C1: lock_tenant (select_for_update) wajib berada dalam atomic.

    Di PostgreSQL, select_for_update di luar transaksi melempar
    TransactionManagementError. pytest-django normal membungkus setiap tes
    dengan transaksi sehingga kelas bug ini tak terlihat; tes ini berjalan
    tanpa pembungkus (transaction=True) dan membersihkan datanya sendiri.
    """
    from tenancy.models import Tenant

    tenant = Tenant.objects.create(
        name="Txn Resep", slug="txn-resep-atomic", status=Tenant.Status.ACTIVE
    )
    try:
        unit = ensure_default_units(tenant)["kg"]
        material = Material.objects.create(
            tenant=tenant,
            name="Bahan Txn",
            unit=unit,
            minimum_stock=Decimal("0"),
            usage=Material.Usage.BAGLOG,
            production_phase=Material.ProductionPhase.LOGGING,
            kind=Material.Kind.RAW,
        )
        recipe = create_stage_recipe(
            tenant=tenant,
            stage="logging",
            name="Resep Txn",
            standard_baglog_count=100,
            material_lines=[(material, Decimal("2"))],
        )
        assert recipe.pk is not None
        assert recipe.versions.count() == 1
    finally:
        StageMaterialRecipeLine.objects.filter(
            version__recipe__tenant=tenant
        ).delete()
        StageMaterialRecipeVersion.objects.filter(recipe__tenant=tenant).delete()
        StageMaterialRecipe.objects.filter(tenant=tenant).delete()
        Material.objects.filter(tenant=tenant).delete()
        UnitOfMeasure.objects.filter(tenant=tenant).delete()
        tenant.delete()
