from django.db import migrations

STANDARD_UNITS = (
    ("kg", "Kg"),
    ("pcs", "Pcs"),
    ("pack", "Pack"),
    ("liter", "Liter"),
    ("sak", "Sak"),
    ("paket", "Paket"),
    ("tabung", "Tabung"),
    ("meter", "Meter"),
)
STANDARD_CODES = tuple(code for code, _ in STANDARD_UNITS)


def normalize_units(apps, schema_editor):
    Tenant = apps.get_model("tenancy", "Tenant")
    Unit = apps.get_model("inventory", "UnitOfMeasure")
    Material = apps.get_model("inventory", "Material")
    using = schema_editor.connection.alias
    for tenant in Tenant.objects.using(using).iterator():
        tenant_units = Unit.objects.using(using).filter(tenant_id=tenant.pk)
        legacy_liter = tenant_units.filter(code="l").first()
        if legacy_liter is not None:
            standard_liter = tenant_units.filter(code="liter").first()
            if standard_liter is None:
                legacy_liter.code = "liter"
                legacy_liter.name = "Liter"
                legacy_liter.is_active = True
                legacy_liter.save(update_fields=["code", "name", "is_active"])
            else:
                Material.objects.using(using).filter(
                    tenant_id=tenant.pk, unit_id=legacy_liter.pk
                ).update(unit_id=standard_liter.pk)
                legacy_liter.is_active = False
                legacy_liter.save(update_fields=["is_active"])
        for code, name in STANDARD_UNITS:
            Unit.objects.using(using).update_or_create(
                tenant_id=tenant.pk,
                code=code,
                defaults={"name": name, "is_active": True},
            )
        for legacy in tenant_units.exclude(code__in=STANDARD_CODES):
            if Material.objects.using(using).filter(
                tenant_id=tenant.pk, unit_id=legacy.pk
            ).exists():
                if legacy.is_active:
                    legacy.is_active = False
                    legacy.save(update_fields=["is_active"])
            else:
                legacy.delete()


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0003_material_usage_phase"),
    ]

    operations = [
        migrations.RunPython(normalize_units, migrations.RunPython.noop),
    ]
