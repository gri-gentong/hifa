"""Form Portal Mitra."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from inventory.models import Supplier
from sales.models import Customer
from tenancy.forms import style_fields
from tenancy.validators import validate_email_address

from .models import PartnerLink


class PartnerRegistrationForm(forms.Form):
    """Buat akun portal baru dengan nama tampilan dan kata sandi."""

    field_spans = {
        "display_name": "full",
        "password1": "half",
        "password2": "half",
    }

    display_name = forms.CharField(
        label="Nama tampilan",
        max_length=150,
        widget=forms.TextInput(
            attrs={"autocomplete": "name", "placeholder": "Nama Anda"}
        ),
    )
    password1 = forms.CharField(
        label="Kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Minimal 8 karakter dan tidak mudah ditebak.",
    )
    password2 = forms.CharField(
        label="Ulangi kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, email=None, **kwargs):
        self.email = email
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_display_name(self):
        display_name = (self.cleaned_data.get("display_name") or "").strip()
        if not display_name:
            raise forms.ValidationError("Nama tampilan wajib diisi.")
        return display_name

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Kedua kata sandi tidak sama.")
        if password1:
            candidate = get_user_model()(email=self.email or "")
            try:
                validate_password(password1, candidate)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned

    def save(self, *, email=None):
        address = (email or self.email or "").strip().lower()
        if not address:
            raise ValueError("Email wajib diisi.")
        return get_user_model().objects.create_user(
            email=address,
            password=self.cleaned_data["password1"],
        )


class PartnerInviteForm(forms.Form):
    """Undang satu email untuk menautkan pelanggan atau pemasok tenant aktif."""

    field_spans = {
        "role": "half",
        "email": "half",
        "customer": "full",
        "supplier": "full",
    }

    role = forms.ChoiceField(
        label="Peran mitra",
        choices=PartnerLink.Role.choices,
    )
    email = forms.CharField(
        label="Email mitra",
        max_length=254,
        validators=[validate_email_address],
        widget=forms.EmailInput(
            attrs={"autocomplete": "email", "placeholder": "nama@perusahaan.id"}
        ),
    )
    customer = forms.ModelChoiceField(
        label="Pelanggan",
        queryset=Customer.objects.none(),
        required=False,
        empty_label="Pilih pelanggan",
    )
    supplier = forms.ModelChoiceField(
        label="Pemasok",
        queryset=Supplier.objects.none(),
        required=False,
        empty_label="Pilih pemasok",
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["customer"].queryset = Customer.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
            self.fields["supplier"].queryset = Supplier.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
        self.fields["customer"].error_messages.update(
            {"invalid_choice": "Pelanggan harus berasal dari tenant ini dan aktif."}
        )
        self.fields["supplier"].error_messages.update(
            {"invalid_choice": "Pemasok harus berasal dari tenant ini dan aktif."}
        )
        style_fields(self)

    def clean_email(self):
        return (self.cleaned_data.get("email") or "").strip().lower()

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        customer = cleaned.get("customer")
        supplier = cleaned.get("supplier")
        if role == PartnerLink.Role.BUYER:
            if customer is None:
                self.add_error("customer", "Pelanggan wajib dipilih untuk peran pembeli.")
            if supplier is not None:
                self.add_error("supplier", "Peran pembeli tidak boleh memilih pemasok.")
        elif role == PartnerLink.Role.SUPPLIER:
            if supplier is None:
                self.add_error("supplier", "Pemasok wajib dipilih untuk peran pemasok.")
            if customer is not None:
                self.add_error("customer", "Peran pemasok tidak boleh memilih pelanggan.")
        elif role and role not in PartnerLink.Role.values:
            self.add_error("role", "Peran mitra tidak valid.")

        if self.tenant is not None:
            if customer is not None and customer.tenant_id != self.tenant.pk:
                self.add_error("customer", "Pelanggan harus berasal dari tenant ini.")
            if supplier is not None and supplier.tenant_id != self.tenant.pk:
                self.add_error("supplier", "Pemasok harus berasal dari tenant ini.")
        return cleaned
