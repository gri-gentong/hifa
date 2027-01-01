"""Tes helper locking tenant bersama."""

import pytest

from tenancy.services import lock_tenant, lock_tenant_by_id

pytestmark = pytest.mark.django_db


def test_lock_tenant_kembalikan_id_dan_objek(tenant):
    locked_id = lock_tenant(tenant)
    assert locked_id == tenant.pk
    locked = lock_tenant_by_id(tenant.pk)
    assert locked.pk == tenant.pk


def test_lock_tenant_pk_kosong_melempar(tenant):
    tenant.pk = None
    with pytest.raises(ValueError) as exc:
        lock_tenant(tenant)
    assert str(exc.value) == "Tenant wajib diisi."


def test_lock_tenant_by_id_kosong_melempar():
    with pytest.raises(ValueError) as exc:
        lock_tenant_by_id(None)
    assert str(exc.value) == "Tenant wajib diisi."