import importlib
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection

from inventory.models import UnitOfMeasure

pytestmark = pytest.mark.django_db


def _add_botol_units():
    module = importlib.import_module("inventory.migrations.0007_add_botol_unit")
    module.add_botol_units(apps, SimpleNamespace(connection=connection))


def test_backfill_migrasi_menambahkan_satuan_botol_idempoten(tenant):
    UnitOfMeasure.objects.filter(tenant=tenant, code="botol").delete()

    _add_botol_units()
    unit = UnitOfMeasure.objects.get(tenant=tenant, code="botol")
    assert unit.name == "Botol"
    assert unit.is_active is True

    UnitOfMeasure.objects.filter(pk=unit.pk).update(name="Botol Lama", is_active=False)
    _add_botol_units()
    unit.refresh_from_db()
    assert unit.name == "Botol"
    assert unit.is_active is True
    assert UnitOfMeasure.objects.filter(tenant=tenant, code="botol").count() == 1
