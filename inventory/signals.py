"""Sinyal inisialisasi satuan baku inventori per tenant."""

from django.db import connections

from .services import ensure_default_units


def seed_tenant_units(sender, instance, created, raw=False, **kwargs):
    """Siapkan delapan satuan baku saat tenant pertama kali dibuat."""
    if created and not raw:
        ensure_default_units(instance)


def seed_existing_tenant_units(sender, using=None, **kwargs):
    """Siapkan satuan baku untuk tenant lama setelah migrasi database."""
    from tenancy.models import Tenant

    from .models import UnitOfMeasure

    alias = using or "default"
    tables = set(connections[alias].introspection.table_names())
    if (
        Tenant._meta.db_table not in tables
        or UnitOfMeasure._meta.db_table not in tables
    ):
        return
    for tenant in Tenant.objects.using(alias).all().iterator():
        ensure_default_units(tenant)
