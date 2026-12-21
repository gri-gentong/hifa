"""Form global untuk aksi harga pasar."""

from decimal import Decimal

from django import forms
from django.utils import timezone

from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields


class MarketPriceForm(forms.Form):
    field_spans = {
        "amount": "half",
        "effective_date": "half",
        "reason": "full",
    }

    amount = AngkaDecimalField(
        label="Harga pasar/acuan baru",
        min_value=Decimal("0"),
        max_digits=19,
        decimal_places=4,
        widget=AngkaInput(preset="tarif", attrs={"placeholder": "0"}),
        help_text=(
            "Disimpan sebagai snapshot harga pasar/acuan. Nilai persediaan dan "
            "biaya rata-rata tidak berubah."
        ),
    )
    effective_date = forms.DateField(
        label="Tanggal efektif",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    reason = forms.CharField(
        label="Alasan perubahan",
        max_length=240,
        error_messages={
            "required": "Alasan perubahan harga wajib diisi.",
        },
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "placeholder": "Contoh: harga pasar pemasok naik, atau referensi harga baru",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_reason(self):
        reason = (self.cleaned_data.get("reason") or "").strip()
        if not reason:
            raise forms.ValidationError("Alasan perubahan harga wajib diisi.")
        return reason
