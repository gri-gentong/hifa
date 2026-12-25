from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from finance.models import AccountingPeriod, JournalEntry
from finance.services import close_period, initialize_tenant
from production.models import (
    BaglogLogging,
    InoculationAllocation,
    InoculationRun,
    InoculationRunSource,
    MixingBatch,
    ProductionOverheadPeriod,
    SterilizationInput,
    SterilizationRun,
    Variety,
)
from reporting.tests.helpers import ChainFactory
from sales.costs import invoice_cost_status, invoice_snapshot_totals, invoice_totals
from sales.models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesLateCost,
    SalesOrder,
    SalesReservation,
    SalesReservationMovement,
)
from sales.products import require_supported_adapter
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    fulfill_sales_order,
    invoice_balance,
    invoice_payment_status,
    invoice_queryset,
    order_line_progress,
    receivable_queryset,
    record_sales_payment,
    resolve_baglog_product,
    save_customer,
    save_sale_price,
)

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")


def _set_finance(features, active):
    features["finance"].is_active = active
    features["finance"].save(update_fields=["is_active"])


def _setup_finance(tenant, owner):
    initialize_tenant(
        tenant,
        user=owner,
        start_date=date(timezone.localdate().year, 1, 1),
    )


def _customer(tenant, owner, *, name=None, is_active=True):
    return save_customer(
        tenant=tenant,
        user=owner,
        name=name or f"Pelanggan {uuid4().hex[:6]}",
        is_active=is_active,
    )


def _variety(tenant, *, name=None, is_active=True):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=is_active,
    )


def _chain(
    tenant,
    owner,
    *,
    process_date=None,
    baglog_count=100,
    variety_name=None,
    lot_number=None,
    source_cost="100000",
):
    return ChainFactory(tenant, owner).chain(
        process_date=process_date or timezone.localdate() - timedelta(days=10),
        baglog_count=baglog_count,
        source_cost=source_cost,
        variety_name=variety_name or f"Tiram {uuid4().hex[:6]}",
        lot_number=lot_number or f"LOT-{uuid4().hex[:8]}",
    )


def _lot(
    tenant,
    owner,
    variety,
    *,
    process_date=None,
    baglog_count=100,
    lot_number=None,
    source_cost="100000",
):
    return _chain(
        tenant,
        owner,
        process_date=process_date,
        baglog_count=baglog_count,
        variety_name=variety.name,
        lot_number=lot_number,
        source_cost=source_cost,
    )


def _product_with_price(
    tenant,
    owner,
    variety,
    *,
    amount="10000",
    effective_from=None,
    customer=None,
):
    product = resolve_baglog_product(tenant, variety, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=customer.pk if customer else None,
        price_per_unit=Decimal(amount),
        effective_from=effective_from or timezone.localdate() - timedelta(days=20),
    )
    return product


def _create_order(
    tenant,
    owner,
    customer,
    product,
    *,
    quantity="10",
    order_date=None,
):
    return create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=order_date or timezone.localdate(),
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
    )


def _two_month_lot(
    tenant,
    owner,
    variety,
    *,
    month_a,
    month_b,
    baglog_count=100,
    source_cost="100000",
    lot_number=None,
):
    factory = ChainFactory(tenant, owner)
    material = factory.material(f"Bibit Uji {uuid4().hex[:8]}")
    half = baglog_count // 2
    loggings = []
    for month in (month_a, month_b):
        suffix = uuid4().hex[:8]
        process_date = month.replace(day=5)
        batch = MixingBatch.objects.create(
            tenant=tenant,
            batch_number=f"MX-{suffix}",
            process_date=process_date,
            estimated_baglog_count=half,
            created_by=owner,
        )
        logging = BaglogLogging.objects.create(
            tenant=tenant,
            log_number=f"LG-{suffix}",
            process_date=process_date,
            mixing_batch=batch,
            baglog_count=half,
            created_by=owner,
        )
        loggings.append(logging)

    sterilization = SterilizationRun.objects.create(
        tenant=tenant,
        run_number=f"ST-{uuid4().hex[:8]}",
        process_date=month_b.replace(day=5),
        loaded_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        created_by=owner,
    )
    total_cost = Decimal(source_cost)
    for logging in loggings:
        SterilizationInput.objects.create(
            run=sterilization,
            logging=logging,
            loaded_count=half,
            reject_count=0,
            good_count=half,
            source_cost_per_baglog=total_cost / Decimal(baglog_count),
            input_cost=total_cost / Decimal(2),
        )
    run = InoculationRun.objects.create(
        tenant=tenant,
        run_number=f"IN-{uuid4().hex[:8]}",
        process_date=month_b.replace(day=5),
        baglog_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        source_cost=total_cost,
        seed_cost=Decimal("0"),
        material_cost=Decimal("0"),
        total_cost=total_cost,
        reject_memo=Decimal("0"),
        created_by=owner,
    )
    InoculationRunSource.objects.create(
        run=run,
        sterilization_run=sterilization,
        baglog_count=baglog_count,
        cost_per_baglog=total_cost / Decimal(baglog_count),
        source_cost=total_cost,
    )
    return InoculationAllocation.objects.create(
        run=run,
        variety=variety,
        lot_number=lot_number or f"BGL-{uuid4().hex[:8]}",
        baglog_count=baglog_count,
        reject_count=0,
        good_count=baglog_count,
        seed_material=material,
        seed_quantity=Decimal("1"),
        seed_unit_cost=Decimal("0"),
        seed_cost=Decimal("0"),
        source_cost=total_cost,
        material_cost=Decimal("0"),
        total_cost=total_cost,
        cost_per_baglog=total_cost / Decimal(baglog_count),
        reject_memo=Decimal("0"),
    )


def _fulfilled_invoice(
    tenant,
    owner,
    *,
    quantity="3",
    price="10000",
    customer=None,
    customer_name=None,
    variety=None,
    order_date=None,
    source_cost="10000",
):
    today = timezone.localdate()
    variety = variety or _variety(tenant)
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=100,
        lot_number=f"LOT-{uuid4().hex[:8]}",
        source_cost=source_cost,
    )
    product = _product_with_price(tenant, owner, variety, amount=price)
    customer = customer or _customer(tenant, owner, name=customer_name)
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity=quantity,
        order_date=order_date or today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={order.lines.get().pk: Decimal(quantity)},
    )
    return invoice, order, product, customer


def _direct_invoice(tenant, owner, customer, *, invoice_date=None, total="1000"):
    invoice_date = invoice_date or timezone.localdate()
    order = SalesOrder.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=invoice_date,
        created_by=owner,
    )
    return SalesInvoice.objects.create(
        tenant=tenant,
        order=order,
        customer=customer,
        invoice_date=invoice_date,
        total=Decimal(total),
        created_by=owner,
    )


def _reservation_balances(order):
    return {
        reservation.pk: sum(
            (movement.quantity_delta for movement in reservation.movements.all()),
            ZERO,
        )
        for reservation in SalesReservation.objects.filter(order_line__order=order)
    }


def _stock_available(tenant, product):
    adapter = require_supported_adapter(product)
    return {
        row.source.pk: row.available
        for row in adapter.stock_rows(tenant, product)
    }


def _journal_lines_by_code(entry):
    return {
        line.account.code: line
        for line in entry.lines.select_related("account")
    }


def test_fulfill_sales_order_partial_then_full_fifo_snapshots(
    tenant, owner, features
):
    _set_finance(features, False)
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram FIFO Fulfill")
    earlier = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=20),
        baglog_count=30,
        lot_number="LOT-EARLY-F",
        source_cost="30000",
    )
    later = _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=50,
        lot_number="LOT-LATE-F",
        source_cost="50000",
    )
    product = _product_with_price(tenant, owner, variety, amount="10000")
    customer = _customer(tenant, owner, name="Pembeli Fulfill")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="60",
        order_date=today - timedelta(days=5),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()

    invoice1 = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={str(line.pk): "20"},
    )

    assert invoice1.invoice_number == f"INV-{today:%Y%m%d}-0001"
    assert invoice1.invoice_date == today
    assert invoice1.order_id == order.pk
    assert invoice1.customer_id == customer.pk
    assert invoice1.total == Decimal("200000.00")
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.PARTIAL

    lines1 = list(invoice1.lines.select_related("allocation", "product"))
    assert len(lines1) == 1
    first_line = lines1[0]
    assert first_line.order_line_id == line.pk
    assert first_line.product_id == product.pk
    assert first_line.product_type == "baglog"
    assert first_line.product_name == product.name
    assert first_line.unit_label == "baglog"
    assert first_line.unit_price == Decimal("10000.00")
    assert first_line.quantity == Decimal("20.0000")
    assert first_line.line_total == Decimal("200000.00")
    assert first_line.allocation_id == earlier.pk
    assert first_line.material_id is None
    assert first_line.unit_cost == Decimal("1000.00000000")
    assert first_line.cost_total == Decimal("20000.0000")
    assert first_line.cost_status == "provisional"
    assert first_line.cost_finalized_at is None
    assert invoice1.total == sum((item.line_total for item in lines1), ZERO)

    early_reservation = SalesReservation.objects.get(
        order_line=line, allocation=earlier
    )
    early_movements = list(early_reservation.movements.order_by("id"))
    assert early_movements[-1].quantity_delta == Decimal("-20.0000")
    assert invoice1.invoice_number in early_movements[-1].note
    assert early_movements[-1].created_by_id == owner.pk

    progress = order_line_progress(line)
    assert progress["fulfilled"] == Decimal("20.0000")
    assert progress["reserved"] == Decimal("40.0000")

    invoice2 = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={line.pk: Decimal("40")},
    )

    assert invoice2.invoice_number == f"INV-{today:%Y%m%d}-0002"
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.FULFILLED
    lines2 = list(invoice2.lines.order_by("id"))
    assert [(item.allocation_id, item.quantity) for item in lines2] == [
        (earlier.pk, Decimal("10.0000")),
        (later.pk, Decimal("30.0000")),
    ]
    assert [item.line_total for item in lines2] == [
        Decimal("100000.00"),
        Decimal("300000.00"),
    ]
    assert invoice2.total == Decimal("400000.00")
    assert invoice2.total == sum((item.line_total for item in lines2), ZERO)

    for reservation in SalesReservation.objects.filter(order_line=line):
        balance = sum(
            (movement.quantity_delta for movement in reservation.movements.all()),
            ZERO,
        )
        assert balance == ZERO
    assert _stock_available(tenant, product) == {later.pk: Decimal("20.0000")}


def test_fulfill_sales_order_rejects_invalid_status_and_quantities(
    tenant, owner, features
):
    _set_finance(features, False)
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Validasi Fulfill")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=50,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Validasi Fulfill")

    for status in (
        SalesOrder.Status.SUBMITTED,
        SalesOrder.Status.FULFILLED,
        SalesOrder.Status.REJECTED,
        SalesOrder.Status.CANCELLED,
    ):
        other = _create_order(tenant, owner, customer, product, quantity="5")
        other.status = status
        other.save(update_fields=["status", "updated_at"])
        with pytest.raises(ValueError, match="approved"):
            fulfill_sales_order(
                tenant=tenant,
                order_id=other.pk,
                user=owner,
                quantities={other.lines.get().pk: 1},
            )

    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="10",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    foreign_order = _create_order(
        tenant, owner, customer, product, quantity="5", order_date=today - timedelta(days=1)
    )
    foreign_line = foreign_order.lines.get()

    with pytest.raises(ValueError, match="tidak ditemukan"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={foreign_line.pk: 1},
        )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={999999: 1},
        )
    with pytest.raises(ValueError, match="negatif"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: "-1"},
        )
    with pytest.raises(ValueError, match="bilangan bulat"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: "1.5"},
        )
    with pytest.raises(ValueError, match="bilangan bulat"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: "1.99999"},
        )
    with pytest.raises(ValueError, match="bilangan bulat"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: "2.00001"},
        )
    with pytest.raises(ValueError, match="melebihi sisa"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: "11"},
        )
    with pytest.raises(ValueError, match="lebih besar dari nol"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: 0},
        )
    with pytest.raises(ValueError, match="lebih besar dari nol"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={},
        )
    with pytest.raises(ValueError, match="tidak valid"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities=[line.pk],
        )

    limited_variety = _variety(tenant, name="Tiram Reservasi Terbatas")
    _lot(
        tenant,
        owner,
        limited_variety,
        process_date=today - timedelta(days=10),
        baglog_count=5,
    )
    limited_product = _product_with_price(tenant, owner, limited_variety)
    limited_order = _create_order(
        tenant,
        owner,
        customer,
        limited_product,
        quantity="10",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=limited_order.pk, user=owner)
    limited_line = limited_order.lines.get()
    with pytest.raises(ValueError, match="reservasi aktif"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=limited_order.pk,
            user=owner,
            quantities={limited_line.pk: "8"},
        )

    assert not SalesInvoice.objects.filter(tenant=tenant).exists()
    progress = order_line_progress(line)
    assert progress["fulfilled"] == ZERO
    assert progress["reserved"] == Decimal("10.0000")


def test_fulfill_sales_order_backdate_validation_rolls_back_fully(
    tenant, owner, features
):
    _set_finance(features, False)
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Backdate")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=5),
        baglog_count=10,
        lot_number="LOT-BD-EARLY",
    )
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=1),
        baglog_count=20,
        lot_number="LOT-BD-LATE",
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Backdate")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="30",
        order_date=today - timedelta(days=10),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    balances_before = _reservation_balances(order)
    stock_before = _stock_available(tenant, product)
    movement_count_before = SalesReservationMovement.objects.filter(
        reservation__order_line=line
    ).count()

    with pytest.raises(ValueError, match="tanggal pesanan"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: 30},
            invoice_date=today - timedelta(days=11),
        )
    with pytest.raises(ValueError, match="melebihi hari ini"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: 30},
            invoice_date=today + timedelta(days=1),
        )
    with pytest.raises(ValueError, match="tanggal proses inokulasi"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: 30},
            invoice_date=today - timedelta(days=3),
        )

    assert not SalesInvoice.objects.filter(order=order).exists()
    assert SalesInvoiceLine.objects.filter(order_line=line).count() == 0
    assert (
        SalesReservationMovement.objects.filter(
            reservation__order_line=line
        ).count()
        == movement_count_before
    )
    assert _reservation_balances(order) == balances_before
    assert _stock_available(tenant, product) == stock_before
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.APPROVED


def test_fulfill_cost_snapshot_precision_8_and_4_decimals(
    tenant, owner, features
):
    _set_finance(features, False)
    today = timezone.localdate()
    variety = _variety(tenant, name="Tiram Presisi HPP")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=3,
        source_cost="100000",
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Presisi")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="2",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={order.lines.get().pk: 2},
    )

    line = invoice.lines.get()
    assert line.unit_cost == Decimal("33333.33333333")
    assert line.unit_cost.as_tuple().exponent == -8
    assert line.cost_total == Decimal("66666.6667")
    assert line.cost_total.as_tuple().exponent == -4
    assert line.cost_status == "provisional"
    assert line.cost_finalized_at is None


def test_fulfill_two_month_lot_cost_status_provisional_until_all_final(
    tenant, owner, features
):
    _set_finance(features, False)
    today = timezone.localdate()
    current_month = today.replace(day=1)
    month_a = (current_month - timedelta(days=1)).replace(day=1)
    month_b = current_month
    # Keep both source months in the past relative to today.
    month_b = (month_b - timedelta(days=1)).replace(day=1)
    month_a = (month_b - timedelta(days=1)).replace(day=1)

    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=month_a,
        status=ProductionOverheadPeriod.Status.FINAL,
        rate_per_baglog=Decimal("0"),
        finalized_by=owner,
    )
    ProductionOverheadPeriod.objects.create(
        tenant=tenant,
        period=month_b,
        status=ProductionOverheadPeriod.Status.DRAFT,
        created_by=owner,
    )

    variety_draft = _variety(tenant, name="Tiram Dua Bulan Draft")
    _two_month_lot(
        tenant,
        owner,
        variety_draft,
        month_a=month_a,
        month_b=month_b,
        baglog_count=100,
        source_cost="100000",
        lot_number="LOT-2M-DRAFT",
    )
    product_draft = _product_with_price(tenant, owner, variety_draft)
    customer = _customer(tenant, owner, name="Pembeli Dua Bulan")
    order_draft = _create_order(
        tenant,
        owner,
        customer,
        product_draft,
        quantity="10",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order_draft.pk, user=owner)
    invoice_draft = fulfill_sales_order(
        tenant=tenant,
        order_id=order_draft.pk,
        user=owner,
        quantities={order_draft.lines.get().pk: 10},
    )
    draft_line = invoice_draft.lines.get()
    assert draft_line.unit_cost == Decimal("1000.00000000")
    assert draft_line.cost_total == Decimal("10000.0000")
    assert draft_line.cost_status == "provisional"
    assert draft_line.cost_finalized_at is None

    period_b = ProductionOverheadPeriod.objects.get(tenant=tenant, period=month_b)
    period_b.status = ProductionOverheadPeriod.Status.FINAL
    period_b.finalized_by = owner
    period_b.save()

    variety_final = _variety(tenant, name="Tiram Dua Bulan Final")
    _two_month_lot(
        tenant,
        owner,
        variety_final,
        month_a=month_a,
        month_b=month_b,
        baglog_count=100,
        source_cost="100000",
        lot_number="LOT-2M-FINAL",
    )
    product_final = _product_with_price(tenant, owner, variety_final)
    customer_final = _customer(tenant, owner, name="Pembeli Dua Bulan Final")
    order_final = _create_order(
        tenant,
        owner,
        customer_final,
        product_final,
        quantity="10",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order_final.pk, user=owner)
    invoice_final = fulfill_sales_order(
        tenant=tenant,
        order_id=order_final.pk,
        user=owner,
        quantities={order_final.lines.get().pk: 10},
    )
    final_line = invoice_final.lines.get()
    assert final_line.unit_cost == Decimal("1000.00000000")
    assert final_line.cost_total == Decimal("10000.0000")
    assert final_line.cost_status == "final"
    assert final_line.cost_finalized_at is not None


def test_invoice_cost_totals_helpers_snapshot_and_status(tenant, owner, features):
    _set_finance(features, False)
    invoice, _, _, _ = _fulfilled_invoice(
        tenant, owner, quantity="2", price="5000", source_cost="10000"
    )
    line = invoice.lines.get()

    snapshot = invoice_snapshot_totals(invoice)
    assert snapshot == {
        "revenue": invoice.total,
        "cost": line.cost_total,
        "margin": invoice.total - line.cost_total,
    }
    totals = invoice_totals(invoice)
    assert totals["revenue"] == invoice.total
    assert totals["snapshot_cost"] == line.cost_total
    assert totals["late_cost"] == ZERO
    assert totals["cogs"] == line.cost_total
    assert totals["margin"] == invoice.total - line.cost_total
    assert totals["cost_status"] == "provisional"
    assert invoice_cost_status(invoice) == "provisional"

    SalesLateCost.objects.create(
        tenant=tenant,
        invoice_line=line,
        amount=Decimal("500.0000"),
        unit_cost_before=line.unit_cost,
        unit_cost_after=line.unit_cost,
        created_by=owner,
    )
    with_late = invoice_totals(invoice)
    assert with_late["snapshot_cost"] == line.cost_total
    assert with_late["late_cost"] == Decimal("500.0000")
    assert with_late["cogs"] == line.cost_total + Decimal("500.0000")
    assert with_late["margin"] == invoice.total - line.cost_total - Decimal("500.0000")

    line.cost_status = "final"
    line.cost_finalized_at = timezone.now()
    line.save(update_fields=["cost_status", "cost_finalized_at"])
    assert invoice_totals(invoice)["cost_status"] == "final"
    assert invoice_cost_status(invoice) == "final"


def test_fulfill_posts_sales_invoice_journal_grouped_and_rounded(
    tenant, owner, features
):
    today = timezone.localdate()
    _setup_finance(tenant, owner)
    variety = _variety(tenant, name="Tiram Jurnal Fulfill")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=20),
        baglog_count=1,
        lot_number="LOT-J1",
        source_cost="100000",
    )
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=10),
        baglog_count=3,
        lot_number="LOT-J2",
        source_cost="100000",
    )
    product = _product_with_price(tenant, owner, variety, amount="10000")
    customer = _customer(tenant, owner, name="Pembeli Jurnal Fulfill")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="3",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    invoice = fulfill_sales_order(
        tenant=tenant,
        order_id=order.pk,
        user=owner,
        quantities={order.lines.get().pk: 3},
    )

    assert invoice.total == Decimal("30000.00")
    lines = list(invoice.lines.order_by("id"))
    assert [item.cost_total for item in lines] == [
        Decimal("100000.0000"),
        Decimal("66666.6667"),
    ]
    entry = JournalEntry.objects.get(
        tenant=tenant, source_key=f"sales_invoice:{invoice.pk}"
    )
    assert entry.status == JournalEntry.Status.POSTED
    assert entry.source_type == "sales_invoice"
    assert entry.party_id == str(customer.pk)
    assert entry.party_name == "Pembeli Jurnal Fulfill"
    by_code = _journal_lines_by_code(entry)
    assert by_code["1200"].debit == Decimal("30000.00")
    assert by_code["4100"].credit == Decimal("30000.00")
    assert by_code["5100"].debit == Decimal("166666.67")
    assert by_code["1320"].credit == Decimal("166666.67")
    assert entry.total_debit == entry.total_credit


def test_fulfill_rolls_back_fully_when_posting_fails(tenant, owner, features):
    today = timezone.localdate()
    _setup_finance(tenant, owner)
    variety = _variety(tenant, name="Tiram Jurnal Gagal")
    _lot(
        tenant,
        owner,
        variety,
        process_date=today - timedelta(days=5),
        baglog_count=10,
    )
    product = _product_with_price(tenant, owner, variety)
    customer = _customer(tenant, owner, name="Pembeli Jurnal Gagal")
    order = _create_order(
        tenant,
        owner,
        customer,
        product,
        quantity="5",
        order_date=today - timedelta(days=1),
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    balances_before = _reservation_balances(order)
    stock_before = _stock_available(tenant, product)
    movement_count_before = SalesReservationMovement.objects.filter(
        reservation__order_line=line
    ).count()

    period = AccountingPeriod.objects.get(
        tenant=tenant, period=date(today.year, today.month, 1)
    )
    close_period(period, user=owner)

    with pytest.raises(ValueError, match="Jurnal penjualan gagal dibuat"):
        fulfill_sales_order(
            tenant=tenant,
            order_id=order.pk,
            user=owner,
            quantities={line.pk: 5},
        )

    assert not SalesInvoice.objects.filter(order=order).exists()
    assert SalesInvoiceLine.objects.filter(order_line=line).count() == 0
    assert (
        SalesReservationMovement.objects.filter(
            reservation__order_line=line
        ).count()
        == movement_count_before
    )
    assert _reservation_balances(order) == balances_before
    assert _stock_available(tenant, product) == stock_before
    order.refresh_from_db()
    assert order.status == SalesOrder.Status.APPROVED
    assert not JournalEntry.objects.filter(
        tenant=tenant, source_type="sales_invoice"
    ).exists()


def test_fulfill_and_payment_without_finance_feature_create_no_journal(
    tenant, owner, features
):
    _set_finance(features, False)
    today = timezone.localdate()
    invoice, _, _, _ = _fulfilled_invoice(tenant, owner, quantity="2", price="10000")

    assert not JournalEntry.objects.filter(tenant=tenant).exists()

    payment = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice.pk,
        user=owner,
        payment_date=today,
        amount="5000",
    )
    assert payment.pk
    assert not JournalEntry.objects.filter(tenant=tenant).exists()


def test_record_sales_payment_validations_balance_and_status_labels(
    tenant, owner, features, other_tenant
):
    other_tenant, other_owner = other_tenant
    _set_finance(features, False)
    today = timezone.localdate()
    invoice, _, _, _ = _fulfilled_invoice(
        tenant,
        owner,
        quantity="3",
        price="10000",
        customer_name="Pembeli Bayar",
    )
    assert invoice.total == Decimal("30000.00")
    assert invoice_balance(invoice) == Decimal("30000.00")
    status = invoice_payment_status(invoice)
    assert status["status"] == "unpaid"
    assert status["label"] == "Belum dibayar"

    payment1 = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice.pk,
        user=owner,
        payment_date=today,
        amount="10000",
        reference=" TRF-1 ",
        note=" cicilan ",
    )
    assert payment1.amount == Decimal("10000.00")
    assert payment1.payment_date == today
    assert payment1.reference == "TRF-1"
    assert payment1.note == "cicilan"
    assert payment1.created_by_id == owner.pk
    assert invoice_balance(invoice) == Decimal("20000.00")
    status = invoice_payment_status(invoice)
    assert status["status"] == "partial"
    assert status["label"] == "Dibayar sebagian"

    with pytest.raises(ValueError, match="lebih dari 0"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today,
            amount="0",
        )
    with pytest.raises(ValueError, match="lebih dari 0"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today,
            amount="-5",
        )
    with pytest.raises(ValueError, match="melebihi sisa"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today,
            amount="20000.01",
        )
    with pytest.raises(ValueError, match="mendahului tanggal tagihan"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today - timedelta(days=1),
            amount="1000",
        )
    with pytest.raises(ValueError, match="melebihi hari ini"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today + timedelta(days=1),
            amount="1000",
        )

    other_customer = Customer.objects.create(
        tenant=other_tenant,
        name="Pelanggan Luar Bayar",
        created_by=other_owner,
    )
    other_invoice = _direct_invoice(
        other_tenant, other_owner, other_customer, total="1000"
    )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=other_invoice.pk,
            user=owner,
            payment_date=today,
            amount="100",
        )
    with pytest.raises(ValueError, match="tidak ditemukan"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=999999,
            user=owner,
            payment_date=today,
            amount="100",
        )

    assert invoice.payments.count() == 1
    assert invoice_balance(invoice) == Decimal("20000.00")

    payment2 = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice.pk,
        user=owner,
        payment_date=today,
        amount=Decimal("20000"),
    )
    assert payment2.amount == Decimal("20000.00")
    assert invoice_balance(invoice) == ZERO
    status = invoice_payment_status(invoice)
    assert status["status"] == "paid"
    assert status["label"] == "Lunas"

    with pytest.raises(ValueError, match="melebihi sisa"):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today,
            amount="1",
        )


def test_record_sales_payment_posts_journal_and_rolls_back_on_error(
    tenant, owner, features
):
    today = timezone.localdate()
    _setup_finance(tenant, owner)
    invoice, _, _, customer = _fulfilled_invoice(
        tenant,
        owner,
        quantity="3",
        price="10000",
        customer_name="Pembeli Jurnal Bayar",
    )
    payment = record_sales_payment(
        tenant=tenant,
        invoice_id=invoice.pk,
        user=owner,
        payment_date=today,
        amount="10000",
        reference="TRF",
    )

    entry = JournalEntry.objects.get(
        tenant=tenant, source_key=f"sales_payment:{payment.pk}"
    )
    assert entry.status == JournalEntry.Status.POSTED
    assert entry.source_type == "sales_payment"
    assert entry.party_id == str(customer.pk)
    assert entry.party_name == "Pembeli Jurnal Bayar"
    by_code = _journal_lines_by_code(entry)
    assert by_code["1100"].debit == Decimal("10000.00")
    assert by_code["1200"].credit == Decimal("10000.00")
    assert entry.total_debit == entry.total_credit == Decimal("10000.00")

    period = AccountingPeriod.objects.get(
        tenant=tenant, period=date(today.year, today.month, 1)
    )
    close_period(period, user=owner)
    payment_count_before = invoice.payments.count()
    journal_count_before = JournalEntry.objects.filter(tenant=tenant).count()

    with pytest.raises(
        ValueError, match="Jurnal pembayaran penjualan gagal dibuat"
    ):
        record_sales_payment(
            tenant=tenant,
            invoice_id=invoice.pk,
            user=owner,
            payment_date=today,
            amount="5000",
        )

    assert invoice.payments.count() == payment_count_before
    assert JournalEntry.objects.filter(tenant=tenant).count() == journal_count_before
    assert invoice_balance(invoice) == Decimal("20000.00")


def test_invoice_and_receivable_querysets_filter_and_isolate_tenant(
    tenant, owner, features, other_tenant
):
    other_tenant, other_owner = other_tenant
    _set_finance(features, False)
    today = timezone.localdate()
    customer_a = _customer(tenant, owner, name="Pelanggan Alpha")
    customer_b = _customer(tenant, owner, name="Pelanggan Beta")

    inv_prov, _, _, _ = _fulfilled_invoice(
        tenant,
        owner,
        quantity="2",
        price="5000",
        customer=customer_a,
        order_date=today - timedelta(days=2),
    )
    inv_partial = _direct_invoice(
        tenant,
        owner,
        customer_b,
        invoice_date=today - timedelta(days=1),
        total="5000",
    )
    record_sales_payment(
        tenant=tenant,
        invoice_id=inv_partial.pk,
        user=owner,
        payment_date=today,
        amount="2000",
    )
    inv_paid = _direct_invoice(
        tenant,
        owner,
        customer_a,
        invoice_date=today - timedelta(days=2),
        total="3000",
    )
    record_sales_payment(
        tenant=tenant,
        invoice_id=inv_paid.pk,
        user=owner,
        payment_date=today,
        amount="3000",
    )
    inv_unpaid = _direct_invoice(
        tenant,
        owner,
        customer_b,
        invoice_date=today - timedelta(days=3),
        total="4000",
    )
    other_customer = Customer.objects.create(
        tenant=other_tenant,
        name="Pelanggan Luar Query",
        created_by=other_owner,
    )
    other_invoice = _direct_invoice(
        other_tenant, other_owner, other_customer, total="1000"
    )

    queryset = invoice_queryset(tenant)
    assert [item.pk for item in queryset] == [
        inv_prov.pk,
        inv_partial.pk,
        inv_paid.pk,
        inv_unpaid.pk,
    ]
    first = list(queryset)[0]
    assert "payments" in first._prefetched_objects_cache
    assert "lines" in first._prefetched_objects_cache
    assert other_invoice.pk not in {item.pk for item in queryset}

    assert [item.pk for item in invoice_queryset(
        tenant, payment_status="unpaid"
    )] == [inv_prov.pk, inv_unpaid.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, payment_status="partial"
    )] == [inv_partial.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, payment_status="paid"
    )] == [inv_paid.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, customer_id=customer_b.pk
    )] == [inv_partial.pk, inv_unpaid.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, search=inv_prov.invoice_number
    )] == [inv_prov.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, search="pelanggan alpha"
    )] == [inv_prov.pk, inv_paid.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, search=inv_unpaid.order.order_number
    )] == [inv_unpaid.pk]
    assert [item.pk for item in invoice_queryset(
        tenant, cost_status="provisional"
    )] == [inv_prov.pk]

    line = inv_prov.lines.get()
    line.cost_status = "final"
    line.cost_finalized_at = timezone.now()
    line.save(update_fields=["cost_status", "cost_finalized_at"])
    assert list(invoice_queryset(tenant, cost_status="provisional")) == []
    assert [item.pk for item in invoice_queryset(
        tenant, cost_status="final"
    )] == [inv_prov.pk]

    assert [item.pk for item in receivable_queryset(tenant)] == [
        inv_prov.pk,
        inv_partial.pk,
        inv_unpaid.pk,
    ]
    assert [item.pk for item in receivable_queryset(
        tenant, customer_id=customer_b.pk
    )] == [inv_partial.pk, inv_unpaid.pk]
    assert [item.pk for item in receivable_queryset(
        tenant, search="pelanggan alpha"
    )] == [inv_prov.pk]
    assert [item.pk for item in receivable_queryset(
        tenant, status="partial"
    )] == [inv_partial.pk]
    assert [item.pk for item in receivable_queryset(
        tenant, payment_status="unpaid"
    )] == [inv_prov.pk, inv_unpaid.pk]
    assert list(receivable_queryset(tenant, status="paid")) == []
    assert list(receivable_queryset(None)) == []
    assert list(invoice_queryset(None)) == []

    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as queries:
        filtered = list(invoice_queryset(tenant, payment_status="partial"))
    assert [item.pk for item in filtered] == [inv_partial.pk]
    assert len(queries) == 3
    with CaptureQueriesContext(connection) as queries:
        receivable = list(receivable_queryset(tenant))
    assert [item.pk for item in receivable] == [
        inv_prov.pk,
        inv_partial.pk,
        inv_unpaid.pk,
    ]
    assert len(queries) == 3
