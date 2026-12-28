from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from finance.models import JournalEntry
from inventory.models import Material, MaterialMovement
from inventory.services import ensure_default_units
from production.harvest_forms import HarvestRecordForm
from production.models import HarvestRecord, Variety
from sales.models import SalesOrder
from tenancy.models import Feature, Membership, PlanFeature

pytestmark = pytest.mark.django_db


def _variety(tenant, name="Tiram Putih"):
    return Variety.objects.create(
        tenant=tenant,
        name=name,
        code=name.lower().replace(" ", "-"),
    )


def _enable_harvest(plan, *, code="mushroom-harvest", name="Catatan Panen", parent=None):
    feature, _ = Feature.objects.get_or_create(
        code=code,
        defaults={"name": name, "is_active": True, "sort_order": 42},
    )
    feature.name = name
    feature.is_active = True
    feature.parent = parent
    feature.save(update_fields=["name", "is_active", "parent"])
    PlanFeature.objects.get_or_create(plan=plan, feature=feature)
    cache.clear()
    return feature


def _payload(variety, **overrides):
    data = {
        "harvest_date": timezone.localdate().isoformat(),
        "variety": variety.pk,
        "quantity_kg": "12,5",
        "grade": "A",
        "notes": "Panen pagi",
    }
    data.update(overrides)
    return data


def test_form_menolak_kuantitas_tidak_positif_dan_varietas_tenant_lain(
    tenant, other_tenant
):
    other, _user = other_tenant
    variety = _variety(tenant)
    foreign = _variety(other, "Jamur Kuping")

    for quantity in ("0", "-1"):
        form = HarvestRecordForm(
            tenant=tenant,
            data=_payload(variety, quantity_kg=quantity),
        )
        assert not form.is_valid()
        assert "quantity_kg" in form.errors

    form = HarvestRecordForm(
        tenant=tenant,
        data=_payload(foreign),
    )
    assert not form.is_valid()
    assert "variety" in form.errors

    form = HarvestRecordForm(tenant=tenant, data=_payload(variety))
    assert form.is_valid(), form.errors
    record = form.save()
    assert record.tenant == tenant
    assert record.variety == variety
    assert record.quantity_kg == Decimal("12.5")

    field = HarvestRecord._meta.get_field("quantity_kg")
    assert field.max_digits == 15
    assert field.decimal_places == 4

    invalid = HarvestRecord(tenant=tenant, variety=foreign, quantity_kg=Decimal("1"))
    with pytest.raises(ValidationError):
        invalid.full_clean()
    with pytest.raises(ValueError):
        invalid.save()
    with pytest.raises(IntegrityError), transaction.atomic():
        HarvestRecord.objects.create(
            tenant=tenant, variety=variety, quantity_kg=Decimal("0")
        )


def test_akses_fitur_dan_peran_tulis_catatan_panen(
    client, tenant, owner, plan, make_member
):
    variety = _variety(tenant)
    operator = make_member("operator-panen@hifa", Membership.Role.OPERATOR)
    manager = make_member("manajer-panen@hifa", Membership.Role.MANAGER)
    admin = make_member("admin-panen@hifa", Membership.Role.ADMIN)
    viewer = make_member("pembaca-panen@hifa", Membership.Role.VIEWER)

    feature = _enable_harvest(plan)

    # Fitur aktif: pembaca dan operator boleh melihat daftar, tidak boleh menulis.
    for user in (operator, viewer):
        client.force_login(user)
        assert client.get(reverse("production-harvest-list")).status_code == 200
        assert client.get(reverse("production-harvest-create")).status_code == 403
        assert client.post(
            reverse("production-harvest-create"), _payload(variety)
        ).status_code == 403

    # Manajer, admin, dan pemilik boleh menulis.
    client.force_login(manager)
    assert client.post(
        reverse("production-harvest-create"),
        _payload(variety, notes="Dicatat manajer"),
    ).status_code == 302
    record = HarvestRecord.objects.get(tenant=tenant, notes="Dicatat manajer")
    assert record.recorded_by == manager

    client.force_login(admin)
    assert client.post(
        reverse("production-harvest-update", args=[record.pk]),
        _payload(variety, notes="Diubah admin"),
    ).status_code == 302
    record.refresh_from_db()
    assert record.recorded_by == manager
    assert record.notes == "Diubah admin"

    client.force_login(owner)
    assert client.post(
        reverse("production-harvest-create"),
        _payload(variety, notes="Dicatat pemilik"),
    ).status_code == 302
    assert HarvestRecord.objects.filter(tenant=tenant, notes="Dicatat pemilik").exists()

    # Fitur dimatikan menolak baca dan tulis.
    feature.is_active = False
    feature.save(update_fields=["is_active"])
    cache.clear()
    client.force_login(owner)
    assert client.get(reverse("production-harvest-list")).status_code == 403
    assert client.post(
        reverse("production-harvest-create"), _payload(variety)
    ).status_code == 403
    assert client.get(
        reverse("production-harvest-update", args=[record.pk])
    ).status_code == 403


def test_anggota_nonaktif_ditolak_dan_daftar_hanya_tenant_sendiri(
    client, tenant, owner, plan, other_tenant
):
    _enable_harvest(plan)
    variety = _variety(tenant)
    other, other_owner = other_tenant
    other_variety = _variety(other, "Jamur Lain")
    own = HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        quantity_kg=Decimal("7.25"),
        notes="Panen sendiri",
        recorded_by=owner,
    )
    foreign = HarvestRecord.objects.create(
        tenant=other,
        variety=other_variety,
        quantity_kg=Decimal("9"),
        notes="Panen tenant lain",
        recorded_by=other_owner,
    )

    client.force_login(owner)
    response = client.get(reverse("production-harvest-list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Catatan Panen" in html
    assert "Panen sendiri" in html
    assert "Panen tenant lain" not in html
    assert reverse("production-harvest-update", args=[own.pk]) in html
    assert reverse("production-harvest-update", args=[foreign.pk]) not in html

    # ID tenant lain ditolak.
    assert client.get(
        reverse("production-harvest-update", args=[foreign.pk])
    ).status_code == 404
    assert client.post(
        reverse("production-harvest-update", args=[foreign.pk]),
        _payload(variety, notes="Tidak boleh"),
    ).status_code == 404
    foreign.refresh_from_db()
    assert foreign.notes == "Panen tenant lain"

    # Bukan anggota aktif tidak boleh membaca.
    outsider = make_inactive_member(tenant)
    client.force_login(outsider)
    assert client.get(reverse("production-harvest-list")).status_code == 403


def make_inactive_member(tenant):
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.create_user(
        email="nonaktif-panen@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(
        user=user,
        tenant=tenant,
        role=Membership.Role.OWNER,
        is_active=False,
    )
    return user


def test_update_view_menolak_ubah_field_terkunci_saat_penawaran_terbuka(
    client, tenant, owner, plan
):
    from portal.offers import create_offer, publish_offer

    _enable_harvest(plan)
    variety = _variety(tenant)
    other_variety = _variety(tenant, "Jamur Kuping")
    record = HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        quantity_kg=Decimal("12.5"),
        grade="A",
        notes="Awal",
        recorded_by=owner,
    )
    offer = create_offer(
        tenant=tenant,
        harvest=record,
        offered_quantity_kg=Decimal("5"),
        price_per_kg=Decimal("10000"),
        actor=owner,
    )
    publish_offer(offer, actor=owner)

    original_date = record.harvest_date
    other_date = original_date - timedelta(days=1)
    client.force_login(owner)
    url = reverse("production-harvest-update", args=[record.pk])

    locked = client.post(
        url,
        _payload(
            other_variety,
            harvest_date=other_date.isoformat(),
            quantity_kg="20",
            grade="B",
            notes="Tidak boleh tersimpan",
        ),
    )
    assert locked.status_code == 200
    form = locked.context["form"]
    assert set(form.errors) == {"harvest_date", "variety", "quantity_kg"}
    record.refresh_from_db()
    assert record.harvest_date == original_date
    assert record.variety_id == variety.pk
    assert record.quantity_kg == Decimal("12.5")
    assert record.notes == "Awal"

    editable = client.post(
        url,
        _payload(
            variety,
            harvest_date=original_date.isoformat(),
            quantity_kg="12,5",
            grade="B",
            notes="Catatan revisi",
        ),
    )
    assert editable.status_code == 302
    record.refresh_from_db()
    assert record.harvest_date == original_date
    assert record.variety_id == variety.pk
    assert record.quantity_kg == Decimal("12.5")
    assert record.grade == "B"
    assert record.notes == "Catatan revisi"


def test_update_view_post_berjalan_di_dalam_transaksi(
    client, tenant, owner, plan, monkeypatch
):
    _enable_harvest(plan)
    variety = _variety(tenant)
    record = HarvestRecord.objects.create(
        tenant=tenant,
        variety=variety,
        quantity_kg=Decimal("9"),
        recorded_by=owner,
    )
    original_is_valid = HarvestRecordForm.is_valid
    observed = {}
    baseline_savepoints = len(connection.savepoint_ids)

    def spy_is_valid(self):
        observed["savepoint_depth"] = len(connection.savepoint_ids)
        return original_is_valid(self)

    monkeypatch.setattr(HarvestRecordForm, "is_valid", spy_is_valid)
    client.force_login(owner)
    response = client.post(
        reverse("production-harvest-update", args=[record.pk]),
        _payload(variety, notes="Dalam transaksi"),
    )
    assert response.status_code == 302
    assert observed["savepoint_depth"] > baseline_savepoints


def test_daftar_tambah_ubah_lewat_view_tanpa_mutasi_stok_atau_jurnal(
    client, tenant, owner, plan
):
    _enable_harvest(plan)
    variety = _variety(tenant)
    unit = ensure_default_units(tenant)["kg"]
    material = Material.objects.create(
        tenant=tenant,
        name="Serbuk Kayu",
        unit=unit,
        minimum_stock=Decimal("0"),
    )
    before = {
        "movements": MaterialMovement.objects.filter(tenant=tenant).count(),
        "journals": JournalEntry.objects.filter(tenant=tenant).count(),
        "orders": SalesOrder.objects.filter(tenant=tenant).count(),
        "stock": material.current_stock,
    }

    client.force_login(owner)
    response = client.post(
        reverse("production-harvest-create"),
        _payload(variety, quantity_kg="15,75", notes="Panen lewat form"),
    )
    assert response.status_code == 302
    record = HarvestRecord.objects.get(tenant=tenant)
    assert record.quantity_kg == Decimal("15.75")
    assert record.grade == "A"
    assert record.recorded_by == owner

    response = client.post(
        reverse("production-harvest-update", args=[record.pk]),
        _payload(variety, quantity_kg="20", grade="B", notes="Revisi panen"),
    )
    assert response.status_code == 302
    record.refresh_from_db()
    assert record.quantity_kg == Decimal("20")
    assert record.grade == "B"
    assert record.notes == "Revisi panen"
    assert record.recorded_by == owner

    # Form GET tersedia untuk tambah dan ubah.
    assert client.get(reverse("production-harvest-create")).status_code == 200
    assert client.get(
        reverse("production-harvest-update", args=[record.pk])
    ).status_code == 200

    # Input tidak valid mengembalikan form tanpa menyimpan.
    response = client.post(
        reverse("production-harvest-create"),
        _payload(variety, quantity_kg="0"),
    )
    assert response.status_code == 200
    assert "Catatan panen" in response.content.decode()
    assert HarvestRecord.objects.filter(tenant=tenant).count() == 1

    material.refresh_from_db()
    assert MaterialMovement.objects.filter(tenant=tenant).count() == before["movements"]
    assert JournalEntry.objects.filter(tenant=tenant).count() == before["journals"]
    assert SalesOrder.objects.filter(tenant=tenant).count() == before["orders"]
    assert material.current_stock == before["stock"]


def test_navigasi_catatan_panen_di_grup_produksi(client, tenant, owner, plan):
    _enable_harvest(plan)
    client.force_login(owner)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    sidebar = (
        response.content.decode()
        .split('<aside id="app-sidebar"', 1)[1]
        .split("</aside>", 1)[0]
    )
    assert "Catatan Panen" in sidebar
    assert f'href="{reverse("production-harvest-list")}"' in sidebar
    assert 'data-nav-group="produksi"' in sidebar
