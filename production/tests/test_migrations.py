import importlib
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection

from inventory.models import Material, MaterialBalance, UnitOfMeasure
from production.models import BibitProduct, Variety

pytestmark = pytest.mark.django_db


def _backfill_bibit_products():
    module = importlib.import_module(
        "production.migrations.0003_bibitproduct_bibitbatch_bibitbatchmaterial_and_more"
    )
    module.backfill_bibit_products(apps, SimpleNamespace(connection=connection))


def test_backfill_migrasi_membuat_katalog_dan_material_bibit_varietas_lama(tenant):
    Variety.objects.bulk_create(
        [Variety(tenant=tenant, name="Jamur Lama", code="jamur-lama")]
    )
    variety = Variety.objects.get(tenant=tenant, code="jamur-lama")
    UnitOfMeasure.objects.filter(tenant=tenant, code="botol").delete()
    assert not BibitProduct.objects.filter(tenant=tenant, variety=variety).exists()

    _backfill_bibit_products()
    _backfill_bibit_products()

    botol = UnitOfMeasure.objects.get(tenant=tenant, code="botol")
    products = list(
        BibitProduct.objects.filter(tenant=tenant, variety=variety).order_by("filial")
    )
    assert [product.filial for product in products] == ["F0", "F1", "F2"]
    assert all(product.is_active for product in products)
    for product in products:
        material = product.material
        assert material.name == f"Bibit Jamur Lama {product.filial}"
        assert material.unit_id == botol.pk
        assert material.usage == Material.Usage.BIBIT
        assert material.production_phase == Material.ProductionPhase.INOCULATION
        assert material.is_active is True
        assert MaterialBalance.objects.filter(material=material).exists()
    assert Material.objects.filter(tenant=tenant, name__startswith="Bibit Jamur Lama").count() == 3
