"""Adapter subjek harga bawaan Hifa: material, bibit, dan jenis jamur."""

from decimal import Decimal

from .models import PriceSnapshot
from .registry import SubjectAdapter, register_adapter


def _material_category(material):
    if material.usage == "bibit":
        return PriceSnapshot.Category.SEED
    return PriceSnapshot.Category.MATERIAL


def _material_inventory_context(material):
    from inventory.models import MaterialBalance

    balance = MaterialBalance.objects.filter(material_id=material.pk).first()
    if balance is None:
        return Decimal("0"), Decimal("0")
    return balance.average_unit_cost, balance.inventory_value


def _material_set_reference_price(material, price):
    value = Decimal(price).quantize(Decimal("0.0001"))
    material.unit_price = value
    material.save(update_fields=["unit_price", "updated_at"])
    return value


def _variety_reference_price(variety):
    amount = (
        PriceSnapshot.objects.filter(
            tenant_id=variety.tenant_id,
            content_type__app_label="production",
            content_type__model="variety",
            object_id=variety.pk,
            price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
        )
        .order_by("-effective_at", "-id")
        .values_list("amount", flat=True)
        .first()
    )
    return amount if amount is not None else Decimal("0")


MATERIAL_ADAPTER = SubjectAdapter(
    key="inventory.material",
    label="Material",
    feature_code="stock-material",
    module="inventory",
    back_url_name="material-list",
    get_tenant_id=lambda material: material.tenant_id,
    get_name=lambda material: material.name,
    get_unit_label=lambda material: material.unit.name,
    get_category=_material_category,
    get_reference_price=lambda material: material.unit_price,
    set_reference_price=_material_set_reference_price,
    get_inventory_context=_material_inventory_context,
)

VARIETY_ADAPTER = SubjectAdapter(
    key="production.variety",
    label="Jenis Jamur",
    feature_code="production-baglog",
    module="production",
    back_url_name="production-variety-list",
    get_tenant_id=lambda variety: variety.tenant_id,
    get_name=lambda variety: variety.name,
    get_unit_label=lambda variety: "Kg",
    get_category=lambda variety: PriceSnapshot.Category.MUSHROOM,
    get_reference_price=_variety_reference_price,
)


def register_default_adapters():
    register_adapter(MATERIAL_ADAPTER)
    register_adapter(VARIETY_ADAPTER)
