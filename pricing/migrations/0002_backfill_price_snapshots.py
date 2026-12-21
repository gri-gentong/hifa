from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations

ZERO = Decimal("0")
COST_SCALE = Decimal("0.00000001")

EVENT_BY_KIND = {
    "opening": "opening",
    "purchase": "purchase",
    "adjustment_in": "adjustment_in",
    "consumption": "consumption",
    "adjustment_out": "adjustment_out",
}
INBOUND = {"opening", "purchase", "adjustment_in"}


def backfill_snapshots(apps, schema_editor):
    PriceSnapshot = apps.get_model("pricing", "PriceSnapshot")
    ContentType = apps.get_model("contenttypes", "ContentType")
    MaterialMovement = apps.get_model("inventory", "MaterialMovement")
    Material = apps.get_model("inventory", "Material")

    content_type, _ = ContentType.objects.get_or_create(
        app_label="inventory", model="material"
    )

    movements = (
        MaterialMovement.objects.select_related("material", "material__unit")
        .order_by("material_id", "recorded_at", "id")
    )
    states = {}
    for movement in movements.iterator():
        material = movement.material
        state = states.setdefault(
            material.pk,
            {"on_hand": ZERO, "value": ZERO, "last_cost": ZERO},
        )
        quantity = abs(Decimal(movement.quantity_delta))
        unit_cost = Decimal(movement.unit_cost or 0)
        inbound = movement.kind in INBOUND
        previous_average = (
            (state["value"] / state["on_hand"]).quantize(
                COST_SCALE, rounding=ROUND_HALF_UP
            )
            if state["on_hand"] > ZERO
            else ZERO
        )
        if inbound:
            state["on_hand"] += quantity
            state["value"] += quantity * unit_cost
            state["last_cost"] = unit_cost
            event_type = EVENT_BY_KIND[movement.kind]
            price_role = "actual_cost"
            previous_amount = previous_average
            value_delta = quantity * unit_cost
        else:
            state["on_hand"] -= quantity
            if state["on_hand"] < ZERO:
                state["on_hand"] = ZERO
            state["value"] -= quantity * unit_cost
            if state["on_hand"] == ZERO or state["value"] < ZERO:
                state["value"] = ZERO
            event_type = EVENT_BY_KIND[movement.kind]
            price_role = "average_cost"
            previous_amount = unit_cost
            value_delta = -(quantity * unit_cost)
        average = (
            (state["value"] / state["on_hand"]).quantize(
                COST_SCALE, rounding=ROUND_HALF_UP
            )
            if state["on_hand"] > ZERO
            else ZERO
        )
        PriceSnapshot.objects.get_or_create(
            tenant_id=movement.tenant_id,
            source_key=f"material_movement:{movement.pk}",
            defaults={
                "content_type": content_type,
                "object_id": material.pk,
                "subject_name": material.name[:160],
                "category": "seed" if material.usage == "bibit" else "material",
                "price_role": price_role,
                "event_type": event_type,
                "amount": unit_cost,
                "previous_amount": previous_average
                if inbound
                else max(previous_amount, ZERO),
                "unit_label": material.unit.name[:40],
                "quantity_affected": quantity,
                "value_delta": value_delta,
                "average_unit_cost": average,
                "inventory_value": state["value"],
                "effective_at": movement.recorded_at,
                "recorded_at": movement.recorded_at,
                "source_module": "inventory",
                "source_type": "material_movement",
                "source_id": str(movement.pk),
                "reason": (movement.note or "")[:240],
                "finance_journal_id": movement.finance_journal_id,
                "created_by_id": movement.created_by_id,
            },
        )

    for material in Material.objects.select_related("unit").iterator():
        state = states.get(material.pk)
        last_cost = state["last_cost"] if state else ZERO
        reference = Decimal(material.unit_price or 0)
        if reference <= ZERO:
            continue
        if state is not None and reference == last_cost:
            continue
        if state is None:
            inventory_value = None
        else:
            inventory_value = state["value"]
        PriceSnapshot.objects.get_or_create(
            tenant_id=material.tenant_id,
            source_key=f"material_market_backfill:{material.pk}",
            defaults={
                "content_type": content_type,
                "object_id": material.pk,
                "subject_name": material.name[:160],
                "category": "seed" if material.usage == "bibit" else "material",
                "price_role": "market_price",
                "event_type": "market_change",
                "amount": reference,
                "previous_amount": last_cost,
                "unit_label": material.unit.name[:40],
                "quantity_affected": ZERO,
                "value_delta": ZERO,
                "average_unit_cost": (
                    (state["value"] / state["on_hand"]).quantize(
                        COST_SCALE, rounding=ROUND_HALF_UP
                    )
                    if state and state["on_hand"] > ZERO
                    else None
                ),
                "inventory_value": inventory_value,
                "effective_at": material.updated_at,
                "recorded_at": material.updated_at,
                "source_module": "inventory",
                "source_type": "material_market_backfill",
                "source_id": str(material.pk),
                "reason": "Harga acuan dari data material yang sudah ada",
                "created_by_id": None,
            },
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0005_backfill_adjustment_in_journals"),
        ("pricing", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(backfill_snapshots, noop_reverse),
    ]
