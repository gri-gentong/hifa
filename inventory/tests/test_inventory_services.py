from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from finance.models import Account, JournalEntry
from inventory.models import (
    Material,
    MaterialBalance,
    MaterialMovement,
    MaterialPurchase,
    MaterialPurchasePayment,
    Supplier,
)
from inventory.services import (
    allocate_extra_cost,
    create_purchase_draft,
    delete_purchase_draft,
    ensure_default_units,
    material_metrics,
    pay_purchase,
    post_material_movement,
    purchase_paid,
    purchase_remaining,
    purchase_total,
    receive_purchase,
)
from tenancy.models import PlanFeature, Tenant

pytestmark = pytest.mark.django_db


def _material(tenant, name, unit_code="kg"):
    unit = ensure_default_units(tenant)[unit_code]
    material = Material.objects.create(
        tenant=tenant, name=name, unit=unit, minimum_stock=Decimal("2")
    )
    MaterialBalance.objects.create(material=material)
    return material


def _disable_finance(tenant):
    plan = tenant.current_subscription.plan
    PlanFeature.objects.filter(plan=plan, feature__code="finance").delete()


def test_alokasi_biaya_tambahan_proporsional_dan_reminder_akhir():
    lines = [
        {"quantity": Decimal("10"), "unit_cost": Decimal("12000")},
        {"quantity": Decimal("5"), "unit_cost": Decimal("5000")},
    ]
    allocations = allocate_extra_cost(lines, Decimal("5000"))
    assert allocations[0]["subtotal"] == Decimal("120000")
    assert allocations[1]["subtotal"] == Decimal("25000")
    assert allocations[0]["extra_cost"] + allocations[1]["extra_cost"] == Decimal("5000")
    assert allocations[0]["effective_unit_cost"] == (
        Decimal("12000") + allocations[0]["extra_cost"] / Decimal("10")
    ).quantize(Decimal("0.00000001"))
    assert allocations[1]["effective_unit_cost"] == (
        Decimal("5000") + allocations[1]["extra_cost"] / Decimal("5")
    ).quantize(Decimal("0.00000001"))

    with pytest.raises(ValueError, match="tidak dapat dialokasikan"):
        allocate_extra_cost([{"quantity": Decimal("1"), "unit_cost": Decimal("0")}], Decimal("1"))
    with pytest.raises(ValueError, match="tidak boleh negatif"):
        allocate_extra_cost(lines, Decimal("-1"))


def test_workflow_pembelian_tanpa_keuangan_memakai_rata_rata_tertimbang(tenant, owner):
    _disable_finance(tenant)
    bahan_a = _material(tenant, "Serbuk Kayu")
    bahan_b = _material(tenant, "Bekatul", "kg")
    supplier = Supplier.objects.create(tenant=tenant, name="CV Media Jamur")

    opening = post_material_movement(
        tenant=tenant,
        material_id=bahan_a.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("10"),
        unit_cost=Decimal("10000"),
        note="Saldo awal",
        user=owner,
    )
    assert opening.finance_journal is None
    assert MaterialMovement.objects.get(pk=opening.pk).finance_journal is None
    bahan_a.refresh_from_db()
    assert bahan_a.current_stock == Decimal("10")
    assert bahan_a.balance.inventory_value == Decimal("100000")
    assert bahan_a.balance.average_unit_cost == Decimal("10000")
    assert bahan_a.unit_price == Decimal("10000")
    assert not Account.objects.filter(tenant=tenant).exists()

    purchase = create_purchase_draft(
        tenant=tenant,
        user=owner,
        purchase_date=opening.recorded_at.date(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CREDIT,
        extra_cost=Decimal("5000"),
        note="Pembelian awal",
        line_data=[
            {"material": bahan_a, "quantity": Decimal("10"), "unit_cost": Decimal("12000")},
            {"material": bahan_b, "quantity": Decimal("5"), "unit_cost": Decimal("5000")},
        ],
    )
    assert purchase.status == MaterialPurchase.Status.DRAFT
    assert purchase.reference.startswith("PB-")
    assert purchase_total(purchase) == Decimal("150000")
    assert bahan_a.current_stock == Decimal("10")
    assert bahan_b.current_stock == Decimal("0")

    purchase = receive_purchase(tenant=tenant, purchase_id=purchase.pk, user=owner)
    purchase.refresh_from_db()
    assert purchase.status == MaterialPurchase.Status.RECEIVED
    assert purchase.received_by == owner
    assert purchase.finance_journal is None
    assert purchase_total(purchase) == Decimal("150000")

    bahan_a.refresh_from_db()
    bahan_b.refresh_from_db()
    assert bahan_a.current_stock == Decimal("20")
    assert bahan_b.current_stock == Decimal("5")
    assert bahan_a.balance.inventory_value == (
        Decimal("100000")
        + purchase.lines.get(material=bahan_a).effective_unit_cost * Decimal("10")
    )
    assert bahan_b.balance.inventory_value == (
        purchase.lines.get(material=bahan_b).effective_unit_cost * Decimal("5")
    )
    assert (
        bahan_a.balance.inventory_value + bahan_b.balance.inventory_value
    ) == Decimal("100000") + purchase_total(purchase)
    assert MaterialMovement.objects.filter(
        tenant=tenant, kind=MaterialMovement.Kind.PURCHASE
    ).count() == 2
    assert material_metrics(tenant)["stock_value"] == sum(
        (
            bahan_a.balance.inventory_value,
            bahan_b.balance.inventory_value,
        ),
        Decimal("0"),
    )

    with pytest.raises(ValueError, match="Hanya draft"):
        delete_purchase_draft(tenant=tenant, purchase_id=purchase.pk)

    payment = pay_purchase(
        tenant=tenant,
        purchase_id=purchase.pk,
        user=owner,
        payment_date=purchase.received_date,
        amount=Decimal("50000"),
        reference="TRF-1",
        note="Cicilan pertama",
    )
    assert payment.finance_journal is None
    assert purchase_paid(purchase) == Decimal("50000")
    assert purchase_remaining(purchase) == Decimal("100000")

    with pytest.raises(ValueError, match="melebihi sisa utang"):
        pay_purchase(
            tenant=tenant,
            purchase_id=purchase.pk,
            user=owner,
            payment_date=purchase.received_date,
            amount=Decimal("100001"),
        )
    pay_purchase(
        tenant=tenant,
        purchase_id=purchase.pk,
        user=owner,
        payment_date=purchase.received_date,
        amount=Decimal("100000"),
    )
    assert MaterialPurchasePayment.objects.filter(purchase=purchase).count() == 2
    assert purchase_remaining(purchase) == Decimal("0")

    consumption = post_material_movement(
        tenant=tenant,
        material_id=bahan_a.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=Decimal("2"),
        note="Pemakaian produksi",
        user=owner,
    )
    assert consumption.finance_journal is None
    bahan_a.refresh_from_db()
    assert bahan_a.current_stock == Decimal("18")
    assert bahan_a.balance.inventory_value < Decimal("224137.94")

    with pytest.raises(ValueError, match="Stok tidak cukup"):
        post_material_movement(
            tenant=tenant,
            material_id=bahan_b.pk,
            kind=MaterialMovement.Kind.CONSUMPTION,
            quantity=Decimal("99"),
            user=owner,
        )
    with pytest.raises(ValidationError, match="append-only"):
        consumption.delete()
    post_material_movement(
        tenant=tenant,
        material_id=bahan_b.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=Decimal("5"),
        note="Habiskan sisa",
        user=owner,
    )
    with pytest.raises(ValueError, match="biaya"):
        post_material_movement(
            tenant=tenant,
            material_id=bahan_b.pk,
            kind=MaterialMovement.Kind.ADJUSTMENT_IN,
            quantity=Decimal("1"),
            unit_cost=None,
            user=owner,
        )


def test_mutasi_tunai_dan_pembayaran_ditangguhkan_saat_keuangan_nonaktif(tenant, owner):
    _disable_finance(tenant)
    bahan = _material(tenant, "Kapas")
    supplier = Supplier.objects.create(tenant=tenant, name="Toko Tani")
    purchase = create_purchase_draft(
        tenant=tenant,
        user=owner,
        purchase_date=__import__("django.utils.timezone", fromlist=["localdate"]).localdate(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CASH,
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": bahan, "quantity": Decimal("2"), "unit_cost": Decimal("3000")}
        ],
    )
    purchase = receive_purchase(tenant=tenant, purchase_id=purchase.pk, user=owner)
    assert purchase.finance_journal is None
    with pytest.raises(ValueError, match="Pembelian tunai"):
        pay_purchase(
            tenant=tenant,
            purchase_id=purchase.pk,
            user=owner,
            payment_date=purchase.received_date,
            amount=Decimal("1000"),
        )
    assert MaterialMovement.objects.filter(
        tenant=tenant, material=bahan, kind=MaterialMovement.Kind.PURCHASE
    ).exists()


def test_posting_keuangan_otomatis_owner_dan_non_owner(tenant, owner, make_member):
    manager = make_member("manajer@hifa", "manager")
    bahan = _material(tenant, "Serbuk Gergaji")
    supplier = Supplier.objects.create(tenant=tenant, name="Pemasok Utama")

    opening = post_material_movement(
        tenant=tenant,
        material_id=bahan.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("10"),
        unit_cost=Decimal("10000"),
        note="Awal",
        user=owner,
    )
    assert opening.finance_journal is not None
    assert opening.finance_journal.status == JournalEntry.Status.POSTED
    assert opening.finance_journal.source_key == f"material_opening:{opening.pk}"
    opening.refresh_from_db()
    assert opening.finance_journal_id is not None
    assert Account.objects.filter(tenant=tenant, code="1300").exists()
    assert Account.objects.filter(tenant=tenant, code="3290").exists()

    purchase = create_purchase_draft(
        tenant=tenant,
        user=owner,
        purchase_date=opening.recorded_at.date(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CREDIT,
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": bahan, "quantity": Decimal("5"), "unit_cost": Decimal("12000")}
        ],
    )
    purchase = receive_purchase(tenant=tenant, purchase_id=purchase.pk, user=owner)
    assert purchase.finance_journal is not None
    assert purchase.finance_journal.status == JournalEntry.Status.POSTED
    assert purchase.finance_journal.entry_type == JournalEntry.EntryType.PURCHASE
    assert purchase.finance_journal.party_name == "Pemasok Utama"
    debit_line = purchase.finance_journal.lines.get(debit__gt=0)
    credit_line = purchase.finance_journal.lines.get(credit__gt=0)
    assert debit_line.account.code == "1300"
    assert debit_line.debit == Decimal("60000")
    assert credit_line.account.code == "2100"
    assert credit_line.credit == Decimal("60000")

    payment = pay_purchase(
        tenant=tenant,
        purchase_id=purchase.pk,
        user=owner,
        payment_date=purchase.received_date,
        amount=Decimal("20000"),
    )
    assert payment.finance_journal is not None
    assert payment.finance_journal.status == JournalEntry.Status.POSTED
    assert payment.finance_journal.entry_type == JournalEntry.EntryType.PURCHASE_PAYMENT
    assert payment.finance_journal.lines.get(debit__gt=0).account.code == "2100"
    assert payment.finance_journal.lines.get(credit__gt=0).account.code == "1100"

    draft_purchase = create_purchase_draft(
        tenant=tenant,
        user=manager,
        purchase_date=opening.recorded_at.date(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CASH,
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": bahan, "quantity": Decimal("1"), "unit_cost": Decimal("15000")}
        ],
    )
    draft_purchase = receive_purchase(
        tenant=tenant, purchase_id=draft_purchase.pk, user=manager
    )
    assert draft_purchase.finance_journal.status == JournalEntry.Status.DRAFT
    assert draft_purchase.status == MaterialPurchase.Status.RECEIVED
    assert draft_purchase.finance_journal.lines.get(credit__gt=0).account.code == "1100"
    assert Material.objects.get(pk=bahan.pk).current_stock == Decimal("16")

    draft_credit = create_purchase_draft(
        tenant=tenant,
        user=manager,
        purchase_date=opening.recorded_at.date(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CREDIT,
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": bahan, "quantity": Decimal("1"), "unit_cost": Decimal("10000")}
        ],
    )
    draft_credit = receive_purchase(
        tenant=tenant, purchase_id=draft_credit.pk, user=manager
    )
    assert draft_credit.finance_journal.status == JournalEntry.Status.DRAFT
    draft_payment = pay_purchase(
        tenant=tenant,
        purchase_id=draft_credit.pk,
        user=manager,
        payment_date=draft_credit.received_date,
        amount=Decimal("10000"),
    )
    assert draft_payment.finance_journal.status == JournalEntry.Status.DRAFT


def test_receive_rollback_saat_jurnal_gagal(tenant, owner):
    bahan = _material(tenant, "Rollback Bahan")
    supplier = Supplier.objects.create(tenant=tenant, name="Pemasok Rollback")
    post_material_movement(
        tenant=tenant,
        material_id=bahan.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("1"),
        unit_cost=Decimal("1000"),
        user=owner,
    )
    Account.objects.filter(tenant=tenant, code="1300").update(is_active=False)
    purchase = create_purchase_draft(
        tenant=tenant,
        user=owner,
        purchase_date=__import__("django.utils.timezone", fromlist=["localdate"]).localdate(),
        supplier=supplier,
        payment_type=MaterialPurchase.PaymentType.CASH,
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": bahan, "quantity": Decimal("2"), "unit_cost": Decimal("5000")}
        ],
    )
    with pytest.raises(ValueError, match="Jurnal pembelian gagal dibuat"):
        receive_purchase(tenant=tenant, purchase_id=purchase.pk, user=owner)
    purchase.refresh_from_db()
    bahan.refresh_from_db()
    assert purchase.status == MaterialPurchase.Status.DRAFT
    assert bahan.current_stock == Decimal("1")
    assert not MaterialMovement.objects.filter(
        tenant=tenant, purchase_line__purchase=purchase
    ).exists()


def test_isolasi_tenant_pada_layanan(tenant, owner, plan):
    other = Tenant.objects.create(name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE)
    from tenancy.models import Membership, Subscription

    Membership.objects.create(user=owner, tenant=other, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=other, plan=plan, status=Subscription.Status.ACTIVE)
    _disable_finance(tenant)
    _disable_finance(other)
    bahan = _material(tenant, "Bahan Tenant Satu")
    bahan_lain = _material(other, "Bahan Tenant Dua")
    supplier = Supplier.objects.create(tenant=tenant, name="Pemasok Satu")

    with pytest.raises(ValueError, match="tidak ditemukan"):
        post_material_movement(
            tenant=other,
            material_id=bahan.pk,
            kind=MaterialMovement.Kind.ADJUSTMENT_IN,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            user=owner,
        )
    with pytest.raises(ValueError, match="tidak valid"):
        create_purchase_draft(
            tenant=other,
            user=owner,
            purchase_date=__import__("django.utils.timezone", fromlist=["localdate"]).localdate(),
            supplier=supplier,
            payment_type="cash",
            extra_cost=Decimal("0"),
            note="",
            line_data=[
                {"material": bahan, "quantity": Decimal("1"), "unit_cost": Decimal("1000")}
            ],
        )
    with pytest.raises(ValueError, match="tidak valid"):
        create_purchase_draft(
            tenant=tenant,
            user=owner,
            purchase_date=__import__("django.utils.timezone", fromlist=["localdate"]).localdate(),
            supplier=supplier,
            payment_type="cash",
            extra_cost=Decimal("0"),
            note="",
            line_data=[
                {
                    "material": bahan_lain,
                    "quantity": Decimal("1"),
                    "unit_cost": Decimal("1000"),
                }
            ],
        )
    purchase = create_purchase_draft(
        tenant=tenant,
        user=owner,
        purchase_date=__import__("django.utils.timezone", fromlist=["localdate"]).localdate(),
        supplier=supplier,
        payment_type="cash",
        extra_cost=Decimal("0"),
        note="",
        line_data=[
            {"material": bahan, "quantity": Decimal("1"), "unit_cost": Decimal("1000")}
        ],
    )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        receive_purchase(tenant=other, purchase_id=purchase.pk, user=owner)


def test_sale_movement_reduces_stock_at_average_cost_without_journal(tenant, owner):
    from pricing.models import PriceSnapshot

    material = _material(tenant, "Kayu Gergaji")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("100"),
        unit_cost=Decimal("10000"),
        note="Saldo awal",
        user=owner,
    )
    journals_before = JournalEntry.objects.filter(tenant=tenant).count()

    movement = post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.SALE,
        quantity=Decimal("10"),
        note="Penjualan SINV-1",
        user=owner,
    )

    balance = MaterialBalance.objects.get(material=material)
    assert balance.on_hand == Decimal("90.0000")
    assert balance.inventory_value == Decimal("900000.00000000")
    assert movement.kind == "sale"
    assert movement.quantity_delta == Decimal("-10.0000")
    assert movement.unit_cost == Decimal("10000")
    assert movement.finance_journal_id is None
    assert JournalEntry.objects.filter(tenant=tenant).count() == journals_before
    snapshot = PriceSnapshot.objects.get(
        tenant=tenant,
        source_type="material_movement",
        source_id=str(movement.pk),
    )
    assert snapshot.event_type == PriceSnapshot.EventType.SALE
    assert snapshot.price_role == PriceSnapshot.PriceRole.AVERAGE_COST


def test_sale_movement_allowed_for_inactive_material(tenant, owner):
    material = _material(tenant, "Bekatul")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("10"),
        unit_cost=Decimal("5000"),
        user=owner,
    )
    material.is_active = False
    material.save(update_fields=["is_active"])

    movement = post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.SALE,
        quantity=Decimal("4"),
        note="Penjualan material nonaktif",
        user=owner,
    )
    assert movement.quantity_delta == Decimal("-4.0000")

    with pytest.raises(ValueError, match="Material nonaktif tidak dapat menerima mutasi masuk."):
        post_material_movement(
            tenant=tenant,
            material_id=material.pk,
            kind=MaterialMovement.Kind.ADJUSTMENT_IN,
            quantity=Decimal("1"),
            unit_cost=Decimal("5000"),
            user=owner,
        )


def test_sale_movement_rejects_insufficient_stock(tenant, owner):
    material = _material(tenant, "Jagung")
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal("5"),
        unit_cost=Decimal("1000"),
        user=owner,
    )
    count_before = MaterialMovement.objects.filter(material=material).count()

    with pytest.raises(ValueError, match="Stok tidak cukup"):
        post_material_movement(
            tenant=tenant,
            material_id=material.pk,
            kind=MaterialMovement.Kind.SALE,
            quantity=Decimal("6"),
            user=owner,
        )

    balance = MaterialBalance.objects.get(material=material)
    assert balance.on_hand == Decimal("5.0000")
    assert MaterialMovement.objects.filter(material=material).count() == count_before


def test_material_metrics_uses_database_aggregates_and_counts_missing_balances(tenant):
    low = _material(tenant, "Stok Rendah")
    low.balance.on_hand = Decimal("1")
    low.balance.save(update_fields=["on_hand"])
    healthy = _material(tenant, "Stok Aman")
    healthy.balance.on_hand = Decimal("5")
    healthy.balance.save(update_fields=["on_hand"])
    unit = ensure_default_units(tenant)["kg"]
    Material.objects.create(
        tenant=tenant,
        name="Tanpa Saldo",
        unit=unit,
        minimum_stock=Decimal("2"),
    )

    with CaptureQueriesContext(connection) as queries:
        metrics = material_metrics(tenant)

    assert len(queries) == 2
    assert metrics["material_count"] == 3
    assert metrics["low_stock"] == 2
\n
