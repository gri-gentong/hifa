"""Tes resep bahan per tahapan Produksi Baglog (Logging & Inokulasi)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import (
    BaglogLogging,
    InoculationRun,
    StageMaterialRecipe,
    StageMaterialRecipeLine,
    StageMaterialRecipeVersion,
)
from production.services import (
    compute_stage_material_lines,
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
