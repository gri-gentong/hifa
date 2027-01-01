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