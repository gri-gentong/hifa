"""Form Portal Mitra."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from tenancy.forms import style_fields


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
