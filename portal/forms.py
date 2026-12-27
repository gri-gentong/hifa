"""Form Portal Mitra."""

from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from inventory.models import Supplier
from production.models import HarvestRecord
from sales.models import Customer
from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields
from tenancy.validators import validate_email_address

from .models import PartnerLink, PortalOffer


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


class OfferForm(forms.ModelForm):
    """Buat atau ubah penawaran dari catatan panen tenant sendiri."""

    field_spans = {
        "harvest": "full",
        "offered_quantity_kg": "half",
        "price_per_kg": "half",
        "available_from": "half",
        "available_until": "half",
        "notes": "full",
    }

    class Meta:
        model = PortalOffer
        fields = [
            "harvest",
            "offered_quantity_kg",
            "price_per_kg",
            "available_from",
            "available_until",
            "notes",
        ]

    harvest = forms.ModelChoiceField(
        label="Catatan panen",
        queryset=HarvestRecord.objects.none(),
        empty_label="Pilih catatan panen",
    )
    offered_quantity_kg = AngkaDecimalField(
        label="Kuantitas ditawarkan (kg)",
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        help_text="Tidak boleh melebihi kuantitas panen.",
    )
    price_per_kg = AngkaDecimalField(
        label="Harga per kg",
        min_value=Decimal("0.01"),
        max_digits=19,
        decimal_places=2,
        widget=AngkaInput(preset="uang", attrs={"placeholder": "0"}),
    )
    available_from = forms.DateField(
        label="Tersedia dari",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    available_until = forms.DateField(
        label="Tersedia sampai",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    notes = forms.CharField(
        label="Catatan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Opsional"}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        instance = kwargs.get("instance")
        if tenant is None and instance is not None and instance.pk:
            tenant = instance.tenant
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["harvest"].queryset = (
                HarvestRecord.objects.filter(tenant=tenant)
                .select_related("variety")
                .order_by("-harvest_date", "-id")
            )
        else:
            self.fields["harvest"].queryset = HarvestRecord.objects.none()
        self.fields["harvest"].error_messages.update(
            {"invalid_choice": "Catatan panen harus berasal dari tenant ini."}
        )
        if self.instance.pk:
            self.fields["harvest"].required = False
        if not self.is_bound and not self.instance.pk and tenant is not None:
            selected = self.initial.get("harvest")
            harvest = None
            if isinstance(selected, HarvestRecord):
                if selected.tenant_id == tenant.pk:
                    harvest = selected
            elif selected:
                try:
                    harvest = self.fields["harvest"].queryset.get(pk=selected)
                except (HarvestRecord.DoesNotExist, TypeError, ValueError):
                    harvest = None
            if harvest is not None and not self.initial.get("offered_quantity_kg"):
                self.initial["offered_quantity_kg"] = harvest.quantity_kg
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk and self.instance.harvest_id:
            harvest = cleaned.get("harvest")
            if harvest is None and "harvest" not in self._errors:
                cleaned["harvest"] = self.instance.harvest
            elif harvest is not None and harvest.pk != self.instance.harvest_id:
                self.add_error(
                    "harvest",
                    "Catatan panen tidak dapat diubah saat mengubah penawaran.",
                )
        return cleaned


class RequestForm(forms.Form):
    """Kirim permintaan buyer atas satu penawaran terbuka."""

    field_spans = {
        "quantity_kg": "half",
        "message": "full",
    }

    quantity_kg = AngkaDecimalField(
        label="Kuantitas permintaan (kg)",
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        help_text="Tidak boleh melebihi kuantitas penawaran.",
    )
    message = forms.CharField(
        label="Pesan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Opsional"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
