"""Form modul Penjualan: pelanggan, harga jual, pesanan, pemenuhan, dan pembayaran."""

from decimal import Decimal

from django import forms
from django.forms import BaseFormSet, formset_factory
from django.utils import timezone

from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields
from tenancy.validators import validate_email_address

from .models import Customer, SalesPrice, SalesProduct
from .products import require_supported_adapter
from .services import (
    invoice_balance,
    order_line_progress,
    parse_sales_product_choice,
    price_product_choices,
)

ZERO = Decimal("0")


def _mark_unique_select(field):
    """Aktifkan penyaringan opsi unik global untuk select baris repeater."""
    field.widget.attrs["data-unique-select"] = "true"


def _product_label(product):
    variety_name = product.variety.name if product.variety_id else ""
    if variety_name and product.name and product.name != variety_name:
        return f"{variety_name} · {product.name}"
    return product.name or variety_name


class CustomerForm(forms.ModelForm):
    """Form master pelanggan; penyimpanan dilakukan lewat `save_customer`."""

    field_spans = {
        "name": "half",
        "phone": "half",
        "email": "half",
        "is_active": "half",
        "address": "full",
        "note": "full",
    }

    email = forms.CharField(
        label="Email",
        required=False,
        max_length=254,
        validators=[validate_email_address],
        widget=forms.EmailInput(
            attrs={"autocomplete": "email", "placeholder": "nama@contoh.id"}
        ),
    )

    class Meta:
        model = Customer
        fields = ["name", "phone", "email", "address", "note", "is_active"]
        labels = {
            "name": "Nama pelanggan",
            "phone": "Nomor telepon",
            "email": "Email",
            "address": "Alamat",
            "note": "Catatan",
            "is_active": "Pelanggan aktif",
        }
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Nama pelanggan wajib diisi.")
        if self.tenant is not None:
            duplicate = Customer.objects.filter(tenant=self.tenant, name__iexact=name)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    "Nama pelanggan sudah digunakan pada tenant ini."
                )
        return name

    def clean_email(self):
        return (self.cleaned_data.get("email") or "").strip().lower()


class SalePriceForm(forms.Form):
    """Form harga jual produk; view memanggil `save_sale_price`."""

    field_spans = {
        "product": "half",
        "customer": "half",
        "price_per_unit": "half",
        "effective_from": "half",
    }

    product = forms.ChoiceField(
        label="Produk",
        choices=[],
        error_messages={"invalid_choice": "Produk tidak tersedia untuk tenant ini."},
    )
    customer = forms.ModelChoiceField(
        label="Pelanggan",
        queryset=Customer.objects.none(),
        required=False,
        empty_label="Harga dasar (semua pelanggan)",
        error_messages={"invalid_choice": "Pelanggan tidak tersedia untuk tenant ini."},
    )
    price_per_unit = AngkaDecimalField(
        label="Harga per satuan",
        min_value=Decimal("0.01"),
        max_digits=19,
        decimal_places=2,
        widget=AngkaInput(preset="uang", attrs={"placeholder": "0"}),
    )
    effective_from = forms.DateField(
        label="Berlaku mulai",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        choices = [("", "Pilih produk")]
        if tenant is not None:
            choices.extend(price_product_choices(tenant))
            self.fields["customer"].queryset = Customer.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
        self.fields["product"].choices = choices
        style_fields(self)

    def clean_product(self):
        value = (self.cleaned_data.get("product") or "").strip()
        try:
            parse_sales_product_choice(value)
        except ValueError as error:
            raise forms.ValidationError(str(error)) from None
        return value

    def clean_price_per_unit(self):
        price = self.cleaned_data.get("price_per_unit")
        if price is None or price <= ZERO:
            raise forms.ValidationError("Harga jual harus lebih dari 0.")
        return price

    def clean(self):
        cleaned = super().clean()
        product_value = cleaned.get("product")
        customer = cleaned.get("customer")
        effective_from = cleaned.get("effective_from")
        if (
            self.tenant is not None
            and product_value
            and effective_from is not None
        ):
            try:
                product_type, pk = parse_sales_product_choice(product_value)
            except ValueError:
                product_type = None
                pk = None
            lookup = {
                SalesProduct.ProductType.BAGLOG: {"variety_id": pk},
                SalesProduct.ProductType.BIBIT: {"bibit_product_id": pk},
                SalesProduct.ProductType.MATERIAL: {"material_id": pk},
            }.get(product_type)
            if lookup is not None:
                product = SalesProduct.objects.filter(
                    tenant=self.tenant,
                    product_type=product_type,
                    **lookup,
                ).first()
                if product is not None:
                    duplicate = SalesPrice.objects.filter(
                        tenant=self.tenant,
                        product=product,
                        customer=customer,
                        effective_from=effective_from,
                    )
                    if duplicate.exists():
                        self.add_error(
                            "effective_from",
                            "Harga jual untuk cakupan dan tanggal tersebut sudah ada.",
                        )
        return cleaned


class SalesOrderForm(forms.Form):
    """Form induk pesanan; baris dikelola `SalesOrderLineFormSet`."""

    field_spans = {
        "customer": "half",
        "order_date": "half",
        "note": "full",
    }

    customer = forms.ModelChoiceField(
        label="Pelanggan",
        queryset=Customer.objects.none(),
        empty_label="Pilih pelanggan",
        error_messages={"invalid_choice": "Pelanggan tidak tersedia untuk tenant ini."},
    )
    order_date = forms.DateField(
        label="Tanggal pesanan",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    note = forms.CharField(
        label="Catatan",
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["customer"].queryset = Customer.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
        style_fields(self)

    def clean_order_date(self):
        order_date = self.cleaned_data.get("order_date")
        if order_date is not None and order_date > timezone.localdate():
            raise forms.ValidationError(
                "Tanggal pesanan tidak boleh melebihi hari ini."
            )
        return order_date

    def clean_note(self):
        return (self.cleaned_data.get("note") or "").strip()


class SalesOrderLineForm(forms.Form):
    """Satu baris pesanan berisi produk baglog dan kuantitas bulat."""

    product = forms.ModelChoiceField(
        label="Produk",
        queryset=SalesProduct.objects.none(),
        required=False,
        empty_label="Pilih varietas",
        error_messages={
            "invalid_choice": "Produk tidak tersedia untuk pesanan tenant ini."
        },
    )
    quantity = AngkaDecimalField(
        label="Jumlah",
        required=False,
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["product"].queryset = (
                SalesProduct.objects.filter(
                    tenant=tenant,
                    product_type=SalesProduct.ProductType.BAGLOG,
                    is_active=True,
                    variety__isnull=False,
                    variety__is_active=True,
                )
                .select_related("variety")
                .order_by("variety__name", "name", "id")
            )
        self.fields["product"].label_from_instance = _product_label
        _mark_unique_select(self.fields["product"])
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        product = cleaned.get("product")
        quantity = cleaned.get("quantity")
        if product is None and quantity is None:
            return {}
        if product is None:
            self.add_error("product", "Pilih produk pada baris ini.")
        if quantity is None:
            self.add_error("quantity", "Isi jumlah pada baris ini.")
        if product is not None and quantity is not None:
            try:
                adapter = require_supported_adapter(product)
                cleaned["quantity"] = adapter.validate_quantity(product, quantity)
            except ValueError as error:
                self.add_error("quantity", str(error))
        return cleaned

    def cleaned_row(self):
        data = getattr(self, "cleaned_data", {}) or {}
        product = data.get("product")
        quantity = data.get("quantity")
        if product is None or quantity is None:
            return None
        return {"product_id": product.pk, "quantity": quantity}


class BaseSalesOrderLineFormSet(BaseFormSet):
    """Formset baris pesanan: maksimal 20, tanpa produk duplikat, minimal satu."""

    default_error_messages = {
        "too_many_forms": "Pesanan maksimal memiliki %(num)d baris.",
    }

    def __init__(self, *args, tenant=None, **kwargs):
        self.tenant = tenant
        kwargs.setdefault("prefix", "lines")
        form_kwargs = dict(kwargs.get("form_kwargs") or {})
        form_kwargs.setdefault("tenant", tenant)
        kwargs["form_kwargs"] = form_kwargs
        super().__init__(*args, **kwargs)

    def clean(self):
        super().clean()
        seen = {}
        for form in self.forms:
            if not hasattr(form, "cleaned_data"):
                continue
            product = form.cleaned_data.get("product")
            if product is not None:
                if product.pk in seen:
                    form.add_error(
                        "product",
                        "Produk duplikat tidak boleh ada dalam satu pesanan.",
                    )
                else:
                    seen[product.pk] = form
        if not any(form.cleaned_data for form in self.forms) and not any(
            form.errors for form in self.forms
        ):
            raise forms.ValidationError(
                "Pesanan wajib memiliki minimal satu baris terisi."
            )

    def cleaned_rows(self):
        if not self.is_valid():
            return []
        rows = []
        for form in self.forms:
            row = form.cleaned_row()
            if row is not None:
                rows.append(row)
        return rows


SalesOrderLineFormSet = formset_factory(
    SalesOrderLineForm,
    formset=BaseSalesOrderLineFormSet,
    extra=1,
    max_num=20,
    validate_max=True,
    can_delete=False,
)


class FulfillmentForm(forms.Form):
    """Form pemenuhan pesanan: jumlah per baris dan tanggal tagihan."""

    field_spans = {"invoice_date": "half"}

    invoice_date = forms.DateField(
        label="Tanggal tagihan",
        required=False,
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, order=None, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.order = order
        self.tenant = tenant
        self.lines = []
        self.line_rows = []
        if order is not None:
            self.lines = list(
                order.lines.select_related(
                    "product__variety",
                    "product__bibit_product",
                    "product__material",
                ).order_by("id")
            )
            for line in self.lines:
                progress = order_line_progress(line)
                remaining = max(progress["ordered"] - progress["fulfilled"], ZERO)
                reserved = max(progress["reserved"], ZERO)
                default = max(min(remaining, reserved), ZERO)
                field_name = self.quantity_field_name(line)
                self.fields[field_name] = AngkaDecimalField(
                    label=f"Jumlah {line.product_name}",
                    required=False,
                    min_value=ZERO,
                    max_digits=15,
                    decimal_places=4,
                    initial=default,
                    widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
                )
                self.line_rows.append(
                    {
                        "line": line,
                        "field_name": field_name,
                        "remaining": remaining,
                        "reserved": reserved,
                        "default": default,
                        "progress": progress,
                    }
                )
        style_fields(self)
        for row in self.line_rows:
            row["field"] = self[row["field_name"]]

    @staticmethod
    def quantity_field_name(line):
        return f"quantity_{line.pk}"

    def clean_invoice_date(self):
        invoice_date = self.cleaned_data.get("invoice_date")
        if invoice_date is None:
            invoice_date = timezone.localdate()
        if self.order is not None and invoice_date < self.order.order_date:
            raise forms.ValidationError(
                "Tanggal tagihan tidak boleh mendahului tanggal pesanan."
            )
        if invoice_date > timezone.localdate():
            raise forms.ValidationError(
                "Tanggal tagihan tidak boleh melebihi hari ini."
            )
        return invoice_date

    def clean(self):
        cleaned = super().clean()
        if self.order is None:
            raise forms.ValidationError("Pesanan wajib diisi.")
        quantities = {}
        for row in self.line_rows:
            line = row["line"]
            field_name = row["field_name"]
            quantity = cleaned.get(field_name)
            if quantity is None:
                quantity = ZERO
            if quantity > ZERO:
                try:
                    adapter = require_supported_adapter(line.product)
                    quantity = adapter.validate_quantity(line.product, quantity)
                except ValueError as error:
                    self.add_error(field_name, str(error))
                    quantities[line.pk] = quantity
                    continue
                if quantity > row["remaining"]:
                    self.add_error(
                        field_name,
                        "Jumlah pemenuhan melebihi sisa pesanan.",
                    )
                if quantity > row["reserved"]:
                    self.add_error(
                        field_name,
                        "Jumlah pemenuhan melebihi reservasi aktif.",
                    )
            quantities[line.pk] = quantity
        cleaned["quantities"] = quantities
        if not self.errors and not any(value > ZERO for value in quantities.values()):
            raise forms.ValidationError("Isi minimal satu jumlah pemenuhan.")
        return cleaned


class PaymentForm(forms.Form):
    """Form pembayaran tagihan; view memanggil `record_sales_payment`."""

    field_spans = {
        "payment_date": "half",
        "amount": "half",
        "reference": "full",
        "note": "full",
    }

    payment_date = forms.DateField(
        label="Tanggal bayar",
        required=False,
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    amount = AngkaDecimalField(
        label="Jumlah dibayar",
        min_value=Decimal("0.01"),
        max_digits=19,
        decimal_places=2,
        widget=AngkaInput(preset="uang", attrs={"placeholder": "0"}),
    )
    reference = forms.CharField(
        label="Referensi pembayaran",
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"placeholder": "Nomor bukti / transfer"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, invoice=None, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.invoice = invoice
        self.tenant = tenant
        if invoice is not None:
            self.fields["amount"].initial = invoice_balance(invoice)
        style_fields(self)

    def clean_payment_date(self):
        payment_date = self.cleaned_data.get("payment_date")
        if payment_date is None:
            payment_date = timezone.localdate()
        if self.invoice is not None and payment_date < self.invoice.invoice_date:
            raise forms.ValidationError(
                "Tanggal pembayaran tidak boleh mendahului tanggal tagihan."
            )
        if payment_date > timezone.localdate():
            raise forms.ValidationError(
                "Tanggal pembayaran tidak boleh melebihi hari ini."
            )
        return payment_date

    def clean_amount(self):
        amount = self.cleaned_data.get("amount")
        if amount is None or amount <= ZERO:
            raise forms.ValidationError(
                "Jumlah pembayaran harus lebih dari 0."
            )
        if self.invoice is not None and amount > invoice_balance(self.invoice):
            raise forms.ValidationError(
                "Nominal pembayaran melebihi sisa tagihan."
            )
        return amount

    def clean_reference(self):
        return (self.cleaned_data.get("reference") or "").strip()

    def clean_note(self):
        return (self.cleaned_data.get("note") or "").strip()
