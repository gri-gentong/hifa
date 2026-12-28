from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import BibitProduct, Variety
from reporting.tests.helpers import ChainFactory
from sales.forms import (
    CustomerForm,
    FulfillmentForm,
    PaymentForm,
    SalePriceForm,
    SalesOrderForm,
    SalesOrderLineForm,
    SalesOrderLineFormSet,
)
from sales.models import (
    Customer,
    SalesInvoice,
    SalesOrder,
    SalesPayment,
    SalesPrice,
    SalesProduct,
)
from sales.services import (
    confirm_sales_order,
    create_sales_order,
    resolve_baglog_product,
    resolve_bibit_product,
    resolve_material_product,
    save_baglog_price,
    save_sale_price,
)
from tenancy.form_fields import AngkaInput
from tenancy.models import PlanFeature

pytestmark = pytest.mark.django_db


def _variety(tenant, *, name=None, is_active=True):
    suffix = uuid4().hex[:8]
    return Variety.objects.create(
        tenant=tenant,
        name=name or f"Varietas {suffix}",
        code=f"v-{suffix}",
        is_active=is_active,
    )


def _product(tenant, variety, *, name=None, is_active=True):
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BAGLOG,
        name=name or variety.name,
        unit_label="baglog",
        variety=variety,
        is_active=is_active,
    )


def _customer(tenant, *, name=None, is_active=True):
    return Customer.objects.create(
        tenant=tenant,
        name=name or f"Pelanggan {uuid4().hex[:6]}",
        is_active=is_active,
    )


def _bibit_product(tenant):
    variety = _variety(tenant)
    bibit = BibitProduct.objects.get(
        tenant=tenant,
        variety=variety,
        filial=BibitProduct.Filial.F0,
    )
    return SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.BIBIT,
        name=f"Bibit {uuid4().hex[:6]}",
        unit_label="botol",
        bibit_product=bibit,
    )


def _line_formset_data(rows, *, total=None, prefix="lines"):
    total = len(rows) if total is None else total
    data = {
        f"{prefix}-TOTAL_FORMS": str(total),
        f"{prefix}-INITIAL_FORMS": "0",
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
    }
    for index, (product, quantity) in enumerate(rows):
        data[f"{prefix}-{index}-product"] = str(product.pk) if product else ""
        data[f"{prefix}-{index}-quantity"] = quantity
    return data


def _assert_styled(form):
    for name, field in form.fields.items():
        input_type = getattr(field.widget, "input_type", "")
        if input_type == "checkbox":
            assert "h-4 w-4 accent-brand-600" in field.widget.attrs.get("class", ""), name
        elif input_type != "hidden":
            assert "form-field" in field.widget.attrs.get("class", ""), name


def _order_with_reservation(tenant, owner, *, quantity="10", stock_count=100):
    variety = _variety(tenant)
    ChainFactory(tenant, owner).chain(
        process_date=timezone.localdate() - timedelta(days=10),
        baglog_count=stock_count,
        variety_name=variety.name,
    )
    product = resolve_baglog_product(tenant, variety, user=owner)
    save_sale_price(
        tenant=tenant,
        user=owner,
        product_id=product.pk,
        customer_id=None,
        price_per_unit=Decimal("10000"),
        effective_from=timezone.localdate() - timedelta(days=20),
    )
    customer = _customer(tenant, name=f"Pelanggan Order {uuid4().hex[:6]}")
    order = create_sales_order(
        tenant=tenant,
        customer_id=customer.pk,
        user=owner,
        order_date=timezone.localdate() - timedelta(days=1),
        note="",
        lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
    )
    confirm_sales_order(tenant=tenant, order_id=order.pk, user=owner)
    line = order.lines.get()
    return order, line


def _invoice(tenant, owner, *, total="100000", invoice_date=None):
    customer = _customer(tenant)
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


# ===== CustomerForm =====


def test_customer_form_fields_valid_data_and_no_save(tenant):
    form = CustomerForm(
        data={
            "name": "  Toko Jamur  ",
            "phone": "0812-3456",
            "email": "  Toko@Example.ID  ",
            "address": "Jalan Jamur 1",
            "note": "pelanggan tetap",
            "is_active": "on",
        },
        tenant=tenant,
    )

    assert set(form.fields) == {
        "name",
        "phone",
        "email",
        "address",
        "note",
        "is_active",
    }
    assert form.is_valid(), form.errors
    assert form.cleaned_data["name"] == "Toko Jamur"
    assert form.cleaned_data["email"] == "toko@example.id"
    assert form.cleaned_data["is_active"] is True
    assert Customer.objects.count() == 0
    _assert_styled(form)


def test_customer_form_requires_name_and_valid_email(tenant):
    blank_name = CustomerForm(data={"name": "   ", "email": "toko@example.id"}, tenant=tenant)
    assert not blank_name.is_valid()
    assert "name" in blank_name.errors

    invalid_email = CustomerForm(data={"name": "Toko", "email": "bukan-email"}, tenant=tenant)
    assert not invalid_email.is_valid()
    assert "email" in invalid_email.errors


def test_customer_form_rejects_duplicate_name_in_tenant(tenant, other_tenant):
    other_tenant, _ = other_tenant
    Customer.objects.create(tenant=tenant, name="Toko Utama")
    Customer.objects.create(tenant=other_tenant, name="Toko Lain")

    duplicate = CustomerForm(data={"name": "toko utama"}, tenant=tenant)
    assert not duplicate.is_valid()
    assert "name" in duplicate.errors

    other_tenant_name = CustomerForm(data={"name": "Toko Lain"}, tenant=tenant)
    assert other_tenant_name.is_valid(), other_tenant_name.errors


# ===== SalePriceForm =====


def _choice_values(field):
    values = []
    for value, label in field.choices:
        if isinstance(label, (list, tuple)):
            values.extend(option_value for option_value, _ in label)
        elif value:
            values.append(value)
    return values


def test_sale_price_form_parses_indonesian_decimal_and_exposes_cleaned_data(tenant):
    variety = _variety(tenant, name="Tiram Putih")
    customer = _customer(tenant, name="Toko A")
    product_value = f"baglog:{variety.pk}"
    form = SalePriceForm(
        data={
            "product": product_value,
            "customer": customer.pk,
            "price_per_unit": "1.500.000,50",
            "effective_from": "2026-12-20",
        },
        tenant=tenant,
    )

    assert isinstance(form.fields["price_per_unit"].widget, AngkaInput)
    assert form.is_valid(), form.errors
    assert form.cleaned_data["product"] == product_value
    assert form.cleaned_data["customer"] == customer
    assert form.cleaned_data["price_per_unit"] == Decimal("1500000.50")
    assert form.cleaned_data["effective_from"] == date(2026, 12, 20)
    assert SalesPrice.objects.count() == 0
    _assert_styled(form)


def test_sale_price_form_limits_active_products_and_customers_to_tenant(
    tenant, other_tenant, features, plan
):
    other_tenant, _ = other_tenant
    active_variety = _variety(tenant)
    inactive_variety = _variety(tenant, is_active=False)
    other_variety = _variety(other_tenant)
    active_bibit = BibitProduct.objects.get(
        tenant=tenant, variety=active_variety, filial=BibitProduct.Filial.F0
    )
    inactive_bibit = BibitProduct.objects.get(
        tenant=tenant, variety=inactive_variety, filial=BibitProduct.Filial.F0
    )
    other_bibit = BibitProduct.objects.get(
        tenant=other_tenant, variety=other_variety, filial=BibitProduct.Filial.F0
    )
    active_material = Material.objects.create(
        tenant=tenant,
        name="Bahan Aktif",
        unit=ensure_default_units(tenant)["kg"],
    )
    inactive_material = Material.objects.create(
        tenant=tenant,
        name="Bahan Mati",
        unit=ensure_default_units(tenant)["kg"],
        is_active=False,
    )
    other_material = Material.objects.create(
        tenant=other_tenant,
        name="Bahan Lain",
        unit=ensure_default_units(other_tenant)["kg"],
    )
    active_customer = _customer(tenant)
    inactive_customer = _customer(tenant, is_active=False)
    other_customer = _customer(other_tenant)

    form = SalePriceForm(tenant=tenant)
    values = _choice_values(form.fields["product"])
    assert f"baglog:{active_variety.pk}" in values
    assert f"baglog:{inactive_variety.pk}" not in values
    assert f"baglog:{other_variety.pk}" not in values
    assert f"bibit:{active_bibit.pk}" in values
    assert f"bibit:{inactive_bibit.pk}" not in values
    assert f"bibit:{other_bibit.pk}" not in values
    assert f"material:{active_material.pk}" in values
    assert f"material:{inactive_material.pk}" not in values
    assert f"material:{other_material.pk}" not in values
    assert list(form.fields["customer"].queryset) == [active_customer]
    for excluded in (inactive_customer, other_customer):
        assert excluded not in form.fields["customer"].queryset
    assert form["effective_from"].value() == timezone.localdate()

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    values = _choice_values(SalePriceForm(tenant=tenant).fields["product"])
    assert f"bibit:{active_bibit.pk}" not in values
    assert f"material:{active_material.pk}" in values

    features["stock"].is_active = False
    features["stock"].save(update_fields=["is_active"])
    values = _choice_values(SalePriceForm(tenant=tenant).fields["product"])
    assert f"material:{active_material.pk}" not in values


def test_sale_price_form_accepts_bibit_and_material_choices(tenant):
    variety = _variety(tenant)
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    material = Material.objects.create(
        tenant=tenant,
        name="Serbuk Gergaji",
        unit=ensure_default_units(tenant)["kg"],
    )
    for product_value in (f"bibit:{bibit.pk}", f"material:{material.pk}"):
        form = SalePriceForm(
            data={
                "product": product_value,
                "customer": "",
                "price_per_unit": "9.000",
                "effective_from": "2026-12-20",
            },
            tenant=tenant,
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["product"] == product_value


def test_sale_price_form_rejects_nonpositive_price_invalid_date_and_bad_product(
    tenant,
):
    variety = _variety(tenant)
    product_value = f"baglog:{variety.pk}"
    zero_price = SalePriceForm(
        data={
            "product": product_value,
            "customer": "",
            "price_per_unit": "0",
            "effective_from": "2026-12-20",
        },
        tenant=tenant,
    )
    assert not zero_price.is_valid()
    assert "price_per_unit" in zero_price.errors

    negative_price = SalePriceForm(
        data={
            "product": product_value,
            "customer": "",
            "price_per_unit": "-1.000",
            "effective_from": "2026-12-20",
        },
        tenant=tenant,
    )
    assert not negative_price.is_valid()
    assert "price_per_unit" in negative_price.errors

    bad_date = SalePriceForm(
        data={
            "product": product_value,
            "customer": "",
            "price_per_unit": "10.000",
            "effective_from": "2026-02-30",
        },
        tenant=tenant,
    )
    assert not bad_date.is_valid()
    assert "effective_from" in bad_date.errors

    bad_product = SalePriceForm(
        data={
            "product": "bibit:bukan-angka",
            "customer": "",
            "price_per_unit": "10.000",
            "effective_from": "2026-12-20",
        },
        tenant=tenant,
    )
    assert not bad_product.is_valid()
    assert "product" in bad_product.errors


def test_sale_price_form_rejects_duplicate_scope_and_date(tenant, owner):
    variety = _variety(tenant)
    customer = _customer(tenant)
    save_baglog_price(
        tenant=tenant,
        user=owner,
        variety_id=variety.pk,
        customer_id=customer.pk,
        price_per_unit=Decimal("10000"),
        effective_from=date(2026, 12, 20),
    )

    form = SalePriceForm(
        data={
            "product": f"baglog:{variety.pk}",
            "customer": customer.pk,
            "price_per_unit": "12.000",
            "effective_from": "2026-12-20",
        },
        tenant=tenant,
    )

    assert not form.is_valid()
    assert "effective_from" in form.errors


# ===== SalesOrderForm =====


def test_sales_order_form_limits_active_customers_and_defaults_date(
    tenant, other_tenant
):
    other_tenant, _ = other_tenant
    active = _customer(tenant)
    _customer(tenant, is_active=False)
    _customer(other_tenant)

    form = SalesOrderForm(tenant=tenant)

    assert list(form.fields["customer"].queryset) == [active]
    assert form["order_date"].value() == timezone.localdate()
    assert form.fields["order_date"].widget.input_type == "date"
    _assert_styled(form)

    bound = SalesOrderForm(
        data={
            "customer": active.pk,
            "order_date": timezone.localdate().isoformat(),
            "note": "  Kirim pagi  ",
        },
        tenant=tenant,
    )
    assert bound.is_valid(), bound.errors
    assert bound.cleaned_data["customer"] == active
    assert bound.cleaned_data["note"] == "Kirim pagi"
    assert SalesOrder.objects.count() == 0


def test_sales_order_form_rejects_future_date_and_manipulated_customer(
    tenant, other_tenant
):
    other_tenant, _ = other_tenant
    customer = _customer(tenant)
    other_customer = _customer(other_tenant)
    inactive = _customer(tenant, is_active=False)

    future = SalesOrderForm(
        data={
            "customer": customer.pk,
            "order_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
            "note": "",
        },
        tenant=tenant,
    )
    assert not future.is_valid()
    assert "order_date" in future.errors

    for invalid_customer in (other_customer, inactive):
        form = SalesOrderForm(
            data={
                "customer": invalid_customer.pk,
                "order_date": timezone.localdate().isoformat(),
                "note": "",
            },
            tenant=tenant,
        )
        assert not form.is_valid()
        assert "customer" in form.errors


# ===== SalesOrderLineForm / SalesOrderLineFormSet =====


def test_sales_order_line_form_lists_allowed_baglog_bibit_material_products(
    tenant, other_tenant, features, plan
):
    other_tenant, _ = other_tenant
    active_variety = _variety(tenant, name="Tiram Aktif")
    active_product = _product(tenant, active_variety, name="Baglog Tiram Aktif")
    inactive_product = _product(
        tenant, _variety(tenant, name="Tiram Nonaktif"), is_active=False
    )
    inactive_variety = _variety(tenant, name="Varietas Mati", is_active=False)
    inactive_master_product = _product(tenant, inactive_variety)
    other_product = _product(
        other_tenant, _variety(other_tenant, name="Tiram Lain")
    )

    active_bibit_variety = _variety(tenant, name="Bibit Aktif")
    active_bibit = BibitProduct.objects.get(
        tenant=tenant,
        variety=active_bibit_variety,
        filial=BibitProduct.Filial.F0,
    )
    active_bibit_product = resolve_bibit_product(tenant, active_bibit)
    inactive_bibit_variety = _variety(tenant, name="Bibit Mati")
    inactive_bibit = BibitProduct.objects.get(
        tenant=tenant,
        variety=inactive_bibit_variety,
        filial=BibitProduct.Filial.F0,
    )
    inactive_bibit.is_active = False
    inactive_bibit.save(update_fields=["is_active"])
    inactive_bibit_product = resolve_bibit_product(tenant, inactive_bibit)
    other_bibit_variety = _variety(other_tenant)
    other_bibit = BibitProduct.objects.get(
        tenant=other_tenant,
        variety=other_bibit_variety,
        filial=BibitProduct.Filial.F0,
    )
    other_bibit_product = resolve_bibit_product(other_tenant, other_bibit)

    active_material = Material.objects.create(
        tenant=tenant,
        name="Bahan Aktif",
        unit=ensure_default_units(tenant)["kg"],
    )
    active_material_product = resolve_material_product(tenant, active_material)
    inactive_material = Material.objects.create(
        tenant=tenant,
        name="Bahan Mati",
        unit=ensure_default_units(tenant)["kg"],
        is_active=False,
    )
    inactive_material_product = resolve_material_product(tenant, inactive_material)
    other_material = Material.objects.create(
        tenant=other_tenant,
        name="Bahan Lain",
        unit=ensure_default_units(other_tenant)["kg"],
    )
    other_material_product = resolve_material_product(other_tenant, other_material)
    mushroom_product = SalesProduct.objects.create(
        tenant=tenant,
        product_type=SalesProduct.ProductType.MUSHROOM,
        name="Jamur Segar",
        unit_label="kg",
    )

    form = SalesOrderLineForm(tenant=tenant)
    queryset = form.fields["product"].queryset

    assert set(queryset) == {
        active_product,
        active_bibit_product,
        active_material_product,
    }
    assert form.fields["product"].label_from_instance(active_product) == (
        "Baglog · Tiram Aktif · Baglog Tiram Aktif"
    )
    assert form.fields["product"].label_from_instance(active_bibit_product) == (
        f"Bibit · {active_bibit_product.name}"
    )
    assert form.fields["product"].label_from_instance(active_material_product) == (
        "Bahan baku · Bahan Aktif"
    )
    for excluded in (
        inactive_product,
        inactive_master_product,
        other_product,
        inactive_bibit_product,
        other_bibit_product,
        inactive_material_product,
        other_material_product,
        mushroom_product,
    ):
        assert excluded not in queryset
    _assert_styled(form)

    PlanFeature.objects.filter(
        plan=plan, feature=features["production-bibit"]
    ).delete()
    queryset = SalesOrderLineForm(tenant=tenant).fields["product"].queryset
    assert active_bibit_product not in queryset
    assert active_material_product in queryset
    assert active_product in queryset

    features["stock"].is_active = False
    features["stock"].save(update_fields=["is_active"])
    queryset = SalesOrderLineForm(tenant=tenant).fields["product"].queryset
    assert active_material_product not in queryset
    assert active_product in queryset


def test_sales_order_line_form_validates_integer_baglog_quantity(tenant):
    variety = _variety(tenant)
    product = _product(tenant, variety)

    valid = SalesOrderLineForm(
        data={"product": product.pk, "quantity": "1.500"},
        tenant=tenant,
    )
    assert valid.is_valid(), valid.errors
    assert valid.cleaned_data["quantity"] == Decimal("1500")
    assert valid.cleaned_row() == {"product_id": product.pk, "quantity": Decimal("1500")}

    fractional = SalesOrderLineForm(
        data={"product": product.pk, "quantity": "10,5"},
        tenant=tenant,
    )
    assert not fractional.is_valid()
    assert "bilangan bulat" in " ".join(fractional.errors["quantity"])

    for invalid in ("0", "-2"):
        form = SalesOrderLineForm(
            data={"product": product.pk, "quantity": invalid},
            tenant=tenant,
        )
        assert not form.is_valid()
        assert "quantity" in form.errors

    missing_quantity = SalesOrderLineForm(
        data={"product": product.pk, "quantity": ""},
        tenant=tenant,
    )
    assert not missing_quantity.is_valid()
    assert "quantity" in missing_quantity.errors


def test_sales_order_line_form_validates_bibit_and_material_quantities(tenant):
    variety = _variety(tenant, name="Bibit Kuantitas")
    bibit = BibitProduct.objects.get(
        tenant=tenant, variety=variety, filial=BibitProduct.Filial.F0
    )
    bibit_product = resolve_bibit_product(tenant, bibit)
    kg_material = Material.objects.create(
        tenant=tenant,
        name="Bahan Kg",
        unit=ensure_default_units(tenant)["kg"],
    )
    kg_product = resolve_material_product(tenant, kg_material)
    pcs_material = Material.objects.create(
        tenant=tenant,
        name="Bahan Pcs",
        unit=ensure_default_units(tenant)["pcs"],
    )
    pcs_product = resolve_material_product(tenant, pcs_material)

    valid_kg = SalesOrderLineForm(
        data={"product": kg_product.pk, "quantity": "2,5"},
        tenant=tenant,
    )
    assert valid_kg.is_valid(), valid_kg.errors
    assert valid_kg.cleaned_data["quantity"] == Decimal("2.5000")

    valid_bibit = SalesOrderLineForm(
        data={"product": bibit_product.pk, "quantity": "3"},
        tenant=tenant,
    )
    assert valid_bibit.is_valid(), valid_bibit.errors
    assert valid_bibit.cleaned_data["quantity"] == Decimal("3.0000")

    fractional_bibit = SalesOrderLineForm(
        data={"product": bibit_product.pk, "quantity": "2,5"},
        tenant=tenant,
    )
    assert not fractional_bibit.is_valid()
    assert "bilangan bulat" in " ".join(fractional_bibit.errors["quantity"])

    fractional_pcs = SalesOrderLineForm(
        data={"product": pcs_product.pk, "quantity": "1,5"},
        tenant=tenant,
    )
    assert not fractional_pcs.is_valid()
    assert "bilangan bulat" in " ".join(fractional_pcs.errors["quantity"])

    too_precise = SalesOrderLineForm(
        data={"product": kg_product.pk, "quantity": "1,23456"},
        tenant=tenant,
    )
    assert not too_precise.is_valid()
    assert "angka desimal" in " ".join(too_precise.errors["quantity"])


def test_order_line_formset_valid_with_empty_extra_row_and_cleaned_rows(tenant):
    product = _product(tenant, _variety(tenant))
    data = _line_formset_data([(product, "10"), (None, "")])

    formset = SalesOrderLineFormSet(data, tenant=tenant)

    assert formset.prefix == "lines"
    assert formset.is_valid(), formset.errors
    assert formset.cleaned_rows() == [
        {"product_id": product.pk, "quantity": Decimal("10")}
    ]


def test_order_line_formset_requires_at_least_one_filled_row(tenant):
    data = _line_formset_data([(None, "")])
    formset = SalesOrderLineFormSet(data, tenant=tenant)

    assert not formset.is_valid()
    assert "minimal satu baris" in " ".join(formset.non_form_errors()).lower()


def test_order_line_formset_rejects_duplicate_product_and_other_tenant_product(
    tenant, other_tenant
):
    other_tenant, _ = other_tenant
    product = _product(tenant, _variety(tenant))
    duplicate_data = _line_formset_data([(product, "10"), (product, "5")])
    duplicate_formset = SalesOrderLineFormSet(duplicate_data, tenant=tenant)

    assert not duplicate_formset.is_valid()
    assert "duplikat" in " ".join(
        duplicate_formset.forms[1].errors.get("product", [])
    ).lower()

    other_product = _product(
        other_tenant, _variety(other_tenant, name="Tiram Tenant Lain")
    )
    manipulated_data = _line_formset_data([(other_product, "10")])
    manipulated_formset = SalesOrderLineFormSet(manipulated_data, tenant=tenant)
    assert not manipulated_formset.is_valid()
    assert "product" in manipulated_formset.forms[0].errors


def test_order_line_formset_max_20_rows(tenant):
    product = _product(tenant, _variety(tenant))
    rows = [(product, "10")] + [(None, "") for _ in range(19)]
    twenty = SalesOrderLineFormSet(_line_formset_data(rows), tenant=tenant)
    assert twenty.is_valid(), twenty.errors

    rows_21 = rows + [(None, "")]
    twenty_one = SalesOrderLineFormSet(_line_formset_data(rows_21), tenant=tenant)
    assert not twenty_one.is_valid()
    assert "20" in " ".join(twenty_one.non_form_errors())


# ===== FulfillmentForm =====


def test_fulfillment_form_defaults_min_remaining_reserved_and_exposes_quantities(
    tenant, owner
):
    order, line = _order_with_reservation(
        tenant, owner, quantity="10", stock_count=4
    )
    form = FulfillmentForm(order=order, tenant=tenant)
    field_name = f"quantity_{line.pk}"

    assert form.fields[field_name].initial == Decimal("4")
    assert form["invoice_date"].value() == timezone.localdate()
    row = form.line_rows[0]
    assert row["line"] == line
    assert row["remaining"] == Decimal("10")
    assert row["reserved"] == Decimal("4")
    _assert_styled(form)

    bound = FulfillmentForm(
        data={
            field_name: "4",
            "invoice_date": timezone.localdate().isoformat(),
        },
        order=order,
        tenant=tenant,
    )
    assert bound.is_valid(), bound.errors
    assert bound.cleaned_data["quantities"] == {line.pk: Decimal("4")}
    assert bound.cleaned_data["invoice_date"] == timezone.localdate()
    assert SalesInvoice.objects.count() == 0


def test_fulfillment_form_validates_quantities_against_order_and_reservation(
    tenant, owner
):
    order, line = _order_with_reservation(
        tenant, owner, quantity="10", stock_count=4
    )
    field_name = f"quantity_{line.pk}"

    over_reserved = FulfillmentForm(
        data={field_name: "5", "invoice_date": timezone.localdate().isoformat()},
        order=order,
        tenant=tenant,
    )
    assert not over_reserved.is_valid()
    assert "reservasi aktif" in " ".join(over_reserved.errors[field_name]).lower()

    over_remaining_order, over_remaining_line = _order_with_reservation(
        tenant, owner, quantity="10", stock_count=100
    )
    over_remaining_field = f"quantity_{over_remaining_line.pk}"
    over_remaining = FulfillmentForm(
        data={
            over_remaining_field: "11",
            "invoice_date": timezone.localdate().isoformat(),
        },
        order=over_remaining_order,
        tenant=tenant,
    )
    assert not over_remaining.is_valid()
    assert "sisa pesanan" in " ".join(
        over_remaining.errors[over_remaining_field]
    ).lower()

    fractional = FulfillmentForm(
        data={
            over_remaining_field: "1,5",
            "invoice_date": timezone.localdate().isoformat(),
        },
        order=over_remaining_order,
        tenant=tenant,
    )
    assert not fractional.is_valid()
    assert "bilangan bulat" in " ".join(
        fractional.errors[over_remaining_field]
    ).lower()

    zero = FulfillmentForm(
        data={field_name: "0", "invoice_date": timezone.localdate().isoformat()},
        order=order,
        tenant=tenant,
    )
    assert not zero.is_valid()
    assert "minimal satu" in " ".join(zero.non_field_errors()).lower()


def test_fulfillment_form_validates_invoice_date_and_defaults_when_missing(
    tenant, owner
):
    order, line = _order_with_reservation(
        tenant, owner, quantity="10", stock_count=100
    )
    field_name = f"quantity_{line.pk}"

    before_order = FulfillmentForm(
        data={
            field_name: "4",
            "invoice_date": (
                timezone.localdate() - timedelta(days=2)
            ).isoformat(),
        },
        order=order,
        tenant=tenant,
    )
    assert not before_order.is_valid()
    assert "invoice_date" in before_order.errors
    assert "mendahului" in " ".join(before_order.errors["invoice_date"]).lower()

    future = FulfillmentForm(
        data={
            field_name: "4",
            "invoice_date": (
                timezone.localdate() + timedelta(days=1)
            ).isoformat(),
        },
        order=order,
        tenant=tenant,
    )
    assert not future.is_valid()
    assert "invoice_date" in future.errors
    assert "melebihi" in " ".join(future.errors["invoice_date"]).lower()

    missing_date = FulfillmentForm(
        data={field_name: "4"},
        order=order,
        tenant=tenant,
    )
    assert missing_date.is_valid(), missing_date.errors
    assert missing_date.cleaned_data["invoice_date"] == timezone.localdate()


# ===== PaymentForm =====


def test_payment_form_defaults_amount_to_remaining_and_parses_indonesian_decimal(
    tenant, owner
):
    invoice = _invoice(tenant, owner, total="100000")
    form = PaymentForm(invoice=invoice, tenant=tenant)

    assert form.fields["amount"].initial == Decimal("100000")
    assert form["payment_date"].value() == timezone.localdate()
    assert isinstance(form.fields["amount"].widget, AngkaInput)
    _assert_styled(form)

    bound = PaymentForm(
        data={
            "payment_date": timezone.localdate().isoformat(),
            "amount": "50.000,50",
            "reference": "  TRF-001  ",
            "note": "  cicilan  ",
        },
        invoice=invoice,
        tenant=tenant,
    )
    assert bound.is_valid(), bound.errors
    assert bound.cleaned_data["amount"] == Decimal("50000.50")
    assert bound.cleaned_data["reference"] == "TRF-001"
    assert bound.cleaned_data["note"] == "cicilan"
    assert SalesPayment.objects.count() == 0


def test_payment_form_default_uses_remaining_after_existing_payments(tenant, owner):
    invoice = _invoice(tenant, owner, total="100000")
    SalesPayment.objects.create(
        invoice=invoice,
        payment_date=invoice.invoice_date,
        amount=Decimal("40000"),
        created_by=owner,
    )

    form = PaymentForm(invoice=invoice, tenant=tenant)

    assert form.fields["amount"].initial == Decimal("60000")


def test_payment_form_validates_amount_and_dates(tenant, owner):
    invoice = _invoice(
        tenant,
        owner,
        total="100000",
        invoice_date=timezone.localdate() - timedelta(days=2),
    )

    too_much = PaymentForm(
        data={
            "payment_date": timezone.localdate().isoformat(),
            "amount": "100.000,01",
            "reference": "",
            "note": "",
        },
        invoice=invoice,
        tenant=tenant,
    )
    assert not too_much.is_valid()
    assert "melebihi sisa tagihan" in " ".join(
        too_much.errors["amount"]
    ).lower()

    for invalid_amount in ("0", "-5"):
        form = PaymentForm(
            data={
                "payment_date": timezone.localdate().isoformat(),
                "amount": invalid_amount,
                "reference": "",
                "note": "",
            },
            invoice=invoice,
            tenant=tenant,
        )
        assert not form.is_valid()
        assert "amount" in form.errors

    before_invoice = PaymentForm(
        data={
            "payment_date": (
                timezone.localdate() - timedelta(days=3)
            ).isoformat(),
            "amount": "10.000",
            "reference": "",
            "note": "",
        },
        invoice=invoice,
        tenant=tenant,
    )
    assert not before_invoice.is_valid()
    assert "payment_date" in before_invoice.errors
    assert "mendahului" in " ".join(
        before_invoice.errors["payment_date"]
    ).lower()

    future = PaymentForm(
        data={
            "payment_date": (
                timezone.localdate() + timedelta(days=1)
            ).isoformat(),
            "amount": "10.000",
            "reference": "",
            "note": "",
        },
        invoice=invoice,
        tenant=tenant,
    )
    assert not future.is_valid()
    assert "payment_date" in future.errors

    too_long_reference = PaymentForm(
        data={
            "payment_date": timezone.localdate().isoformat(),
            "amount": "10.000",
            "reference": "x" * 101,
            "note": "",
        },
        invoice=invoice,
        tenant=tenant,
    )
    assert not too_long_reference.is_valid()
    assert "reference" in too_long_reference.errors


def test_payment_form_defaults_payment_date_when_missing(tenant, owner):
    invoice = _invoice(
        tenant,
        owner,
        total="100000",
        invoice_date=timezone.localdate() - timedelta(days=2),
    )
    form = PaymentForm(
        data={
            "payment_date": "",
            "amount": "10.000",
            "reference": "",
            "note": "",
        },
        invoice=invoice,
        tenant=tenant,
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["payment_date"] == timezone.localdate()


def test_forms_do_not_persist_or_call_services_on_validation(tenant, owner):
    variety = _variety(tenant)
    product = resolve_baglog_product(tenant, variety, user=owner)
    _invoice(tenant, owner, total="100000")
    form = SalePriceForm(
        data={
            "product": f"baglog:{variety.pk}",
            "customer": "",
            "price_per_unit": "10.000",
            "effective_from": timezone.localdate().isoformat(),
        },
        tenant=tenant,
    )
    assert form.is_valid(), form.errors
    assert SalesPrice.objects.count() == 0
    assert product.sales_prices.count() == 0
