from django.db import migrations


def add_botol_units(apps, schema_editor):
    Tenant = apps.get_model("tenancy", "Tenant")
    Unit = apps.get_model("inventory", "UnitOfMeasure")
    using = schema_editor.connection.alias
    for tenant in Tenant.objects.using(using).iterator():
        Unit.objects.using(using).update_or_create(
            tenant_id=tenant.pk,
            code="botol",
            defaults={"name": "Botol", "is_active": True},
        )


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0006_alter_materialmovement_kind"),
    ]

    operations = [
        migrations.RunPython(add_botol_units, migrations.RunPython.noop),
    ]
