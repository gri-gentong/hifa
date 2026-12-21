from decimal import Decimal

from django.db import migrations


def backfill_adjustment_in_journals(apps, schema_editor):
    """Lengkapi jurnal penyesuaian masuk lama yang belum memiliki jurnal."""
    from django.utils import timezone

    from finance.posting import post_material_adjustment_in
    from inventory.models import MaterialMovement
    from tenancy.services import feature_enabled

    movements = (
        MaterialMovement.objects.filter(
            kind="adjustment_in", finance_journal__isnull=True
        )
        .select_related("tenant", "material", "created_by")
        .order_by("tenant_id", "recorded_at", "id")
    )
    for movement in movements.iterator():
        if not feature_enabled(movement.tenant, "finance"):
            continue
        total = abs(Decimal(movement.quantity_delta)) * Decimal(movement.unit_cost or 0)
        try:
            journal = post_material_adjustment_in(
                tenant=movement.tenant,
                movement_id=movement.pk,
                material_name=movement.material.name,
                date_value=timezone.localdate(movement.recorded_at),
                total=total,
                note=movement.note,
                user=movement.created_by,
            )
        except ValueError:
            continue
        if journal is not None:
            MaterialMovement.objects.filter(pk=movement.pk).update(
                finance_journal=journal
            )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0004_standard_units"),
        ("finance", "0002_alter_accountmapping_key_and_more"),
    ]

    operations = [
        migrations.RunPython(
            backfill_adjustment_in_journals, noop_reverse
        ),
    ]
