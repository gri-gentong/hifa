from decimal import Decimal

import pytest
from django.core.management import call_command
from django.urls import reverse

from inventory.models import Material, MaterialBalance, UnitOfMeasure
from inventory.services import ensure_default_units, standard_units_queryset
from tenancy.models import Tenant

pytestmark = pytest.mark.django_db

EXPECTED_UNIT_LABELS = [
    "Kg",
    "Pcs",
    "Pack",
    "Liter",
    "Sak",
    "Paket",
    "Tabung",
    "Meter",
    "Botol",
]
EXPECTED_UNIT_CODES = ["kg", "pcs", "pack", "liter", "sak", "paket", "tabung", "meter", "botol"]


def test_tenant_baru_otomatis_mendapat_sembilan_satuan_baku():
    first = Tenant.objects.create(
        name="Tenant Satu", slug="tenant-satu", status=Tenant.Status.ACTIVE
    )
    second = Tenant.objects.create(
        name="Tenant Dua", slug="tenant-dua", status=Tenant.Status.ACTIVE
    )

    for tenant in (first, second):
        rows = list(
            UnitOfMeasure.objects.filter(tenant=tenant)
            .order_by("id")
            .values_list("code", "name", "is_active")
        )
        assert rows == [
            (code, label, True)
            for code, label in zip(EXPECTED_UNIT_CODES, EXPECTED_UNIT_LABELS, strict=True)
        ]
        assert [str(unit) for unit in standard_units_queryset(tenant)] == EXPECTED_UNIT_LABELS

    assert not set(
        UnitOfMeasure.objects.filter(tenant=first).values_list("pk", flat=True)
    ) & set(UnitOfMeasure.objects.filter(tenant=second).values_list("pk", flat=True))


def test_ensure_default_units_idempoten_dan_membersihkan_satuan_lama(tenant):
    ensure_default_units(tenant)
    unreferenced = UnitOfMeasure.objects.create(
        tenant=tenant, code="g", name="Gram", is_active=True
    )
    referenced = UnitOfMeasure.objects.create(
        tenant=tenant, code="karung", name="Karung", is_active=True
    )
    Material.objects.create(tenant=tenant, name="Bahan Lama", unit=referenced)
    kg = UnitOfMeasure.objects.get(tenant=tenant, code="kg")
    kg.name = "Kilogram"
    kg.is_active = False
    kg.save(update_fields=["name", "is_active"])

    first = ensure_default_units(tenant)
    second = ensure_default_units(tenant)

    assert list(first) == EXPECTED_UNIT_CODES
    assert list(second) == EXPECTED_UNIT_CODES
    assert not UnitOfMeasure.objects.filter(pk=unreferenced.pk).exists()
    referenced.refresh_from_db()
    assert referenced.is_active is False
    kg.refresh_from_db()
    assert kg.name == "Kg"
    assert kg.is_active is True
    assert [
        unit.name
        for unit in standard_units_queryset(tenant)
    ] == EXPECTED_UNIT_LABELS


def test_migrasi_dan_sinyal_post_migrate_menyiapkan_satuan_tenant_lama(tenant):
    UnitOfMeasure.objects.filter(tenant=tenant).delete()
    assert UnitOfMeasure.objects.filter(tenant=tenant).count() == 0

    call_command("migrate", verbosity=0, interactive=False)

    rows = list(
        UnitOfMeasure.objects.filter(tenant=tenant)
        .order_by("id")
        .values_list("code", "name", "is_active")
    )
    assert rows == [
        (code, label, True)
        for code, label in zip(EXPECTED_UNIT_CODES, EXPECTED_UNIT_LABELS, strict=True)
    ]


def test_form_material_hanya_menawarkan_sembilan_satuan_dan_isolasi_tenant(
    client, tenant, owner
):
    client.force_login(owner)
    other = Tenant.objects.create(
        name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE
    )
    other_unit = UnitOfMeasure.objects.get(tenant=other, code="kg")
    legacy = UnitOfMeasure.objects.create(tenant=tenant, code="g", name="Gram")

    page = client.get(reverse("material-create"))
    assert page.status_code == 200
    form = page.context["form"]
    assert [unit.name for unit in form.fields["unit"].queryset] == EXPECTED_UNIT_LABELS
    assert not UnitOfMeasure.objects.filter(pk=legacy.pk).exists()
    html = page.content.decode()
    assert "Gram" not in html

    response = client.post(
        reverse("material-create"),
        {
            "name": "Bahan Tenant Asing",
            "kind": "raw",
            "usage": "baglog",
            "production_phase": "all",
            "unit": other_unit.pk,
            "minimum_stock": "0",
            "unit_price": "0",
            "opening_stock": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 200
    assert "unit" in response.context["form"].errors
    assert not Material.objects.filter(tenant=tenant, name="Bahan Tenant Asing").exists()

    # Bahan dengan satuan baku dari tenant sendiri tetap bisa disimpan.
    standard_unit = UnitOfMeasure.objects.get(tenant=tenant, code="tabung")
    response = client.post(
        reverse("material-create"),
        {
            "name": "Bahan Tabung",
            "kind": "raw",
            "usage": "baglog",
            "production_phase": "all",
            "unit": standard_unit.pk,
            "minimum_stock": "0",
            "unit_price": "0",
            "opening_stock": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    material = Material.objects.get(tenant=tenant, name="Bahan Tabung")
    assert material.unit.name == "Tabung"
    assert MaterialBalance.objects.filter(material=material).exists()
    assert Decimal("0") == material.minimum_stock
