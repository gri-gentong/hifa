from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from finance.models import AccountingPeriod, JournalEntry
from inventory.models import (
    Material,
    MaterialBalance,
    MaterialMovement,
    MaterialPurchase,
    Supplier,
)
from inventory.services import (
    correct_material_input_price,
    create_purchase_draft,
    ensure_default_units,
    post_material_movement,
    preview_material_price_correction,
    receive_purchase,
)
from pricing.models import PriceSnapshot
from pricing.services import (
    latest_market_price,
    price_history,
    record_market_price_change,
    record_price_snapshot,
)
from production.models import Variety

pytestmark = pytest.mark.django_db


def _material(tenant, name="Tali Rafia", *, unit_code="kg", unit_price=Decimal("0")):
    unit = ensure_default_units(tenant)[unit_code]
    material = Material.objects.create(
        tenant=tenant,
        name=name,
        unit=unit,
        minimum_stock=Decimal("1"),
        unit_price=unit_price,
    )
    MaterialBalance.objects.create(material=material)
    return material


def _opening(tenant, material, owner, quantity="10", cost="10000"):
    return post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal(quantity),
        unit_cost=Decimal(cost),
        note="Saldo awal bahan",
        user=owner,
    )


def test_snapshot_mutasi_dan_idempotensi_source_key(tenant, owner):
    material = _material(tenant, "Serbuk Gergaji")
    opening = _opening(tenant, material, owner, quantity="10", cost="10000")

    actual = PriceSnapshot.objects.get(
        tenant=tenant, source_key=f"material_movement:{opening.pk}"
    )
    assert actual.subject == material
    assert actual.event_type == PriceSnapshot.EventType.OPENING
    assert actual.price_role == PriceSnapshot.PriceRole.ACTUAL_COST
    assert actual.amount == Decimal("10000")
    assert actual.quantity_affected == Decimal("10")
    assert actual.inventory_value == Decimal("100000")
    assert actual.average_unit_cost == Decimal("10000")
    assert actual.finance_journal_id == opening.finance_journal_id

    market = PriceSnapshot.objects.get(
        tenant=tenant, source_key=f"material_market_auto:{opening.pk}"
    )
    assert market.price_role == PriceSnapshot.PriceRole.MARKET_PRICE
    assert market.event_type == PriceSnapshot.EventType.MARKET_CHANGE
    assert market.amount == Decimal("10000")
    material.refresh_from_db()
    assert material.unit_price == Decimal("10000")

    duplicate = record_price_snapshot(
        tenant=tenant,
        subject=material,
        price_role=PriceSnapshot.PriceRole.ACTUAL_COST,
        event_type=PriceSnapshot.EventType.OPENING,
        amount=Decimal("999"),
        source_key=f"material_movement:{opening.pk}",
    )
    assert duplicate.pk == actual.pk
    assert PriceSnapshot.objects.filter(tenant=tenant).count() == 2


def test_snapshot_append_only_dan_isolasi_tenant(tenant, other_tenant, owner):
    material = _material(tenant, "Kapas")
    _opening(tenant, material, owner)
    snapshot = PriceSnapshot.objects.get(tenant=tenant, source_key__startswith="material_movement:")
    snapshot.amount = Decimal("1")
    with pytest.raises(ValidationError, match="append-only"):
        snapshot.save()
    with pytest.raises(ValidationError, match="append-only"):
        snapshot.delete()

    other, other_owner = other_tenant
    with pytest.raises(ValueError, match="tenant aktif"):
        record_price_snapshot(
            tenant=other,
            subject=material,
            price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
            event_type=PriceSnapshot.EventType.MARKET_CHANGE,
            amount=Decimal("100"),
        )
    with pytest.raises(ValueError, match="tenant aktif"):
        price_history(material, tenant=other)
    with pytest.raises(ValueError, match="tenant aktif"):
        record_market_price_change(
            tenant=other,
            subject=material,
            amount=Decimal("200"),
            reason="Coba lintas tenant",
            user=other_owner,
        )


def test_harga_pasar_jamur_dan_material_tanpa_mengubah_persediaan(tenant, owner):
    material = _material(tenant, "Tali Rafia", unit_price=Decimal("180"))
    _opening(tenant, material, owner, quantity="6", cost="180")
    before = MaterialBalance.objects.get(material=material)
    before_value = before.inventory_value
    before_average = before.average_unit_cost

    snapshot = record_market_price_change(
        tenant=tenant,
        subject=material,
        amount=Decimal("250"),
        reason="Harga pasar pemasok naik",
        user=owner,
    )
    material.refresh_from_db()
    before.refresh_from_db()
    assert snapshot.event_type == PriceSnapshot.EventType.MARKET_CHANGE
    assert snapshot.price_role == PriceSnapshot.PriceRole.MARKET_PRICE
    assert snapshot.previous_amount == Decimal("180")
    assert snapshot.amount == Decimal("250")
    assert material.unit_price == Decimal("250")
    assert before.inventory_value == before_value
    assert before.average_unit_cost == before_average
    assert snapshot.finance_journal is None

    with pytest.raises(ValueError, match="Alasan"):
        record_market_price_change(
            tenant=tenant,
            subject=material,
            amount=Decimal("300"),
            reason="  ",
            user=owner,
        )
    with pytest.raises(ValueError, match="sama"):
        record_market_price_change(
            tenant=tenant,
            subject=material,
            amount=Decimal("250"),
            reason="Tetap",
            user=owner,
        )

    variety = Variety.objects.create(tenant=tenant, name="Tiram Putih", code="tiram-putih")
    assert latest_market_price(variety, tenant=tenant) == Decimal("0")
    variety_snapshot = record_market_price_change(
        tenant=tenant,
        subject=variety,
        amount=Decimal("15000"),
        reason="Harga pasar jamur segar",
        user=owner,
    )
    assert variety_snapshot.category == PriceSnapshot.Category.MUSHROOM
    assert variety_snapshot.unit_label == "Kg"
    assert latest_market_price(variety, tenant=tenant) == Decimal("15000")
    assert list(price_history(variety, tenant=tenant)) == [variety_snapshot]


def test_koreksi_input_typo_saldo_awal_dan_jurnal_penyesuaian(tenant, owner):
    material = _material(tenant, "Tali Rafia")
    opening = _opening(tenant, material, owner, quantity="3000", cost="18000")
    opening_journal = opening.finance_journal
    balance = MaterialBalance.objects.get(material=material)
    balance_before = balance.inventory_value

    with pytest.raises(ValueError, match="Alasan"):
        correct_material_input_price(
            tenant=tenant,
            movement_id=opening.pk,
            new_unit_cost=Decimal("180"),
            reason=" ",
            user=owner,
        )

    plan = preview_material_price_correction(
        tenant=tenant, movement_id=opening.pk, new_unit_cost=Decimal("180")
    )
    assert plan["mode"] == "input_correction"
    assert plan["value_before"] == Decimal("54000000")
    assert plan["value_after"] == Decimal("540000")
    assert plan["value_delta"] == Decimal("-53460000")
    assert plan["contra_account_code"] == "3290"
    balance.refresh_from_db()
    assert balance.inventory_value == balance_before

    result = correct_material_input_price(
        tenant=tenant,
        movement_id=opening.pk,
        new_unit_cost=Decimal("180"),
        reason="Salah ketik harga saldo awal",
        user=owner,
    )
    material.refresh_from_db()
    balance.refresh_from_db()
    opening.refresh_from_db()
    assert result["mode"] == "input_correction"
    assert material.unit_price == Decimal("180")
    assert balance.on_hand == Decimal("3000")
    assert balance.inventory_value == Decimal("540000")
    assert balance.average_unit_cost == Decimal("180")
    # Mutasi sumber dan jurnal lama tidak diubah.
    assert opening.unit_cost == Decimal("18000")
    opening_journal.refresh_from_db()
    assert opening_journal.status == JournalEntry.Status.POSTED
    correction = result["journal"]
    assert correction.pk != opening_journal.pk
    assert correction.entry_type == JournalEntry.EntryType.ADJUSTMENT
    assert correction.lines.get(debit__gt=0).account.code == "3290"
    assert correction.lines.get(debit__gt=0).debit == Decimal("53460000")
    assert correction.lines.get(credit__gt=0).account.code == "1300"
    assert correction.lines.get(credit__gt=0).credit == Decimal("53460000")
    snapshot = result["snapshot"]
    assert snapshot.event_type == PriceSnapshot.EventType.INPUT_CORRECTION
    assert snapshot.price_role == PriceSnapshot.PriceRole.ACTUAL_COST
    assert snapshot.amount == Decimal("180")
    assert snapshot.previous_amount == Decimal("18000")
    assert snapshot.finance_journal_id == correction.pk
    assert snapshot.correction_of_id is not None


def test_koreksi_tali_rafia_melengkapi_jurnal_penyesuaian_masuk(tenant, owner):
    material = _material(tenant, "Tali Rafia")
    opening = _opening(tenant, material, owner, quantity="3000", cost="18000")
    adjustment = post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.ADJUSTMENT_IN,
        quantity=Decimal("3000"),
        unit_cost=Decimal("180"),
        note="Penyesuaian masuk",
        user=owner,
    )
    assert adjustment.finance_journal is not None
    assert adjustment.finance_journal.lines.get(debit__gt=0).account.code == "1300"
    assert adjustment.finance_journal.lines.get(debit__gt=0).debit == Decimal("540000")
    assert adjustment.finance_journal.lines.get(credit__gt=0).account.code == "6190"

    result = correct_material_input_price(
        tenant=tenant,
        movement_id=opening.pk,
        new_unit_cost=Decimal("180"),
        reason="Salah input harga saldo awal Tali Rafia",
        user=owner,
    )
    balance = MaterialBalance.objects.get(material=material)
    assert balance.on_hand == Decimal("6000")
    assert balance.average_unit_cost == Decimal("180")
    assert balance.inventory_value == Decimal("1080000")
    assert result["value_delta"] == Decimal("-53460000")
    # Total buku besar: persediaan 1.080.000, ekuitas saldo awal bersih 540.000.
    inventory_net = Decimal("0")
    equity_net = Decimal("0")
    for entry in JournalEntry.objects.filter(
        tenant=tenant, status=JournalEntry.Status.POSTED
    ).prefetch_related("lines__account"):
        for line in entry.lines.all():
            if line.account.code == "1300":
                inventory_net += line.debit - line.credit
            elif line.account.code == "3290":
                equity_net += line.credit - line.debit
    assert inventory_net == Decimal("1080000")
    assert equity_net == Decimal("540000")


def test_koreksi_pembelian_kredit_dan_non_owner_draft(tenant, owner, make_member):
    manager = make_member("manajer@hifa", "manager")
    material = _material(tenant, "Sekam")
    supplier = Supplier.objects.create(tenant=tenant, name="Pemasok")
    purchase = create_purchase_draft(
        tenant=tenant,
        user=owner,
        purchase_date=timezone.localdate(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CREDIT,
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": material, "quantity": Decimal("5"), "unit_cost": Decimal("10000")}
        ],
    )
    purchase = receive_purchase(tenant=tenant, purchase_id=purchase.pk, user=owner)
    movement = MaterialMovement.objects.get(
        tenant=tenant, purchase_line__purchase=purchase
    )
    snapshot = PriceSnapshot.objects.get(
        tenant=tenant,
        source_key=f"material_movement:{movement.pk}",
        source_type="material_movement",
    )
    assert snapshot.finance_journal_id == purchase.finance_journal_id

    result = correct_material_input_price(
        tenant=tenant,
        movement_id=movement.pk,
        new_unit_cost=Decimal("12000"),
        reason="Harga faktur salah ketik",
        user=manager,
    )
    journal = result["journal"]
    assert journal.status == JournalEntry.Status.DRAFT
    assert journal.lines.get(debit__gt=0).account.code == "1300"
    assert journal.lines.get(debit__gt=0).debit == Decimal("10000")
    assert journal.lines.get(credit__gt=0).account.code == "2100"
    assert journal.lines.get(credit__gt=0).credit == Decimal("10000")
    balance = MaterialBalance.objects.get(material=material)
    assert balance.inventory_value == Decimal("60000")
    assert balance.average_unit_cost == Decimal("12000")
    material.refresh_from_db()
    assert material.unit_price == Decimal("12000")


def test_koreksi_setelah_stok_terpakai_menjadi_revaluasi_tanpa_ubah_biaya_histori(
    tenant, owner
):
    material = _material(tenant, "Bibit F2")
    opening = _opening(tenant, material, owner, quantity="10", cost="10000")
    consumption = post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=Decimal("4"),
        note="Pemakaian produksi",
        user=owner,
    )
    original_consumption_cost = consumption.unit_cost
    plan = preview_material_price_correction(
        tenant=tenant, movement_id=opening.pk, new_unit_cost=Decimal("12000")
    )
    assert plan["mode"] == "revaluation"
    assert plan["value_delta"] == Decimal("12000")
    assert plan["contra_account_code"] == "6190"

    result = correct_material_input_price(
        tenant=tenant,
        movement_id=opening.pk,
        new_unit_cost=Decimal("12000"),
        reason="Revaluasi stok tersisa",
        user=owner,
    )
    consumption.refresh_from_db()
    balance = MaterialBalance.objects.get(material=material)
    assert consumption.unit_cost == original_consumption_cost
    assert balance.on_hand == Decimal("6")
    assert balance.average_unit_cost == Decimal("12000")
    assert balance.inventory_value == Decimal("72000")
    journal = result["journal"]
    assert journal.lines.get(debit__gt=0).account.code == "1300"
    assert journal.lines.get(debit__gt=0).debit == Decimal("12000")
    assert journal.lines.get(credit__gt=0).account.code == "6190"
    assert result["snapshot"].event_type == PriceSnapshot.EventType.REVALUATION
    assert result["snapshot"].price_role == PriceSnapshot.PriceRole.AVERAGE_COST


def test_revaluasi_stok_habis_dan_periode_tertutup_ditolak(tenant, owner):
    material = _material(tenant, "Bahan Habis")
    opening = _opening(tenant, material, owner, quantity="5", cost="10000")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=Decimal("5"),
        user=owner,
    )
    with pytest.raises(ValueError, match="Stok material sudah habis"):
        correct_material_input_price(
            tenant=tenant,
            movement_id=opening.pk,
            new_unit_cost=Decimal("12000"),
            reason="Tidak bisa",
            user=owner,
        )

    other_material = _material(tenant, "Periode Tertutup")
    other_opening = _opening(tenant, other_material, owner, quantity="2", cost="1000")
    today = timezone.localdate()
    AccountingPeriod.objects.filter(
        tenant=tenant, period__year=today.year, period__month=today.month
    ).update(status=AccountingPeriod.Status.CLOSED)
    balance = MaterialBalance.objects.get(material=other_material)
    value_before = balance.inventory_value
    with pytest.raises(ValueError):
        correct_material_input_price(
            tenant=tenant,
            movement_id=other_opening.pk,
            new_unit_cost=Decimal("2000"),
            reason="Koreksi saat tutup buku",
            user=owner,
        )
    balance.refresh_from_db()
    assert balance.inventory_value == value_before
    assert not PriceSnapshot.objects.filter(
        tenant=tenant,
        event_type=PriceSnapshot.EventType.INPUT_CORRECTION,
        source_id=str(other_opening.pk),
    ).exists()


def test_registry_adapter_subjek_harga_bawaan_terdaftar():
    from pricing.registry import adapter_by_key

    assert adapter_by_key("inventory.material") is not None
    assert adapter_by_key("production.variety") is not None
    assert adapter_by_key("inventory.material").feature_code == "stock-material"
    assert adapter_by_key("production.variety").feature_code == "production-baglog"
