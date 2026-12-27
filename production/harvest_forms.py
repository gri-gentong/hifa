"""Form catatan panen jamur segar tenant."""

from decimal import Decimal

from django import forms
from django.utils import timezone

from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields

from .models import HarvestRecord, Variety


class HarvestRecordForm(forms.ModelForm):
    """Catat atau ubah satu catatan panen tanpa menyentuh stok dan jurnal."""

    field_spans = {
        "harvest_date": "half",
        "variety": "half",
        "quantity_kg": "half",
        "grade": "half",
        "notes": "full",
    }

    harvest_date = forms.DateField(
        label="Tanggal panen",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    quantity_kg = AngkaDecimalField(
        label="Kuantitas (kg)",
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        help_text="Hanya catatan panen; tidak mengubah stok bahan, HPP, atau jurnal.",
    )

    class Meta:
        model = HarvestRecord
        fields = ["harvest_date", "variety", "quantity_kg", "grade", "notes"]
        labels = {
            "harvest_date": "Tanggal panen",
            "variety": "Jenis jamur",
            "quantity_kg": "Kuantitas (kg)",
            "grade": "Grade",
            "notes": "Catatan",
        }
        widgets = {
            "grade": forms.TextInput(attrs={"placeholder": "Opsional, mis. A"}),
            "notes": forms.Textarea(attrs={"rows": 3, "placeholder": "Opsional"}),
        }

    def __init__(self, *args, tenant=None, **kwargs):
        instance = kwargs.get("instance")
        if tenant is None and instance is not None and instance.pk:
            tenant = instance.tenant
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["variety"].queryset = Variety.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
            if not self.instance.pk:
                self.instance.tenant = tenant
        else:
            self.fields["variety"].queryset = Variety.objects.none()
        self.fields["variety"].empty_label = "Pilih jenis jamur"
        self.fields["variety"].error_messages.update(
            {
                "invalid_choice": "Jenis jamur tidak tersedia untuk tenant ini.",
            }
        )
        if not self.is_bound and not self.instance.pk:
            self.fields["harvest_date"].initial = timezone.localdate()
        style_fields(self)

    def clean_quantity_kg(self):
        quantity = self.cleaned_data.get("quantity_kg")
        if quantity is None or quantity <= 0:
            raise forms.ValidationError("Kuantitas harus lebih besar dari nol.")
        return quantity

    def clean_variety(self):
        variety = self.cleaned_data.get("variety")
        if (
            variety is not None
            and self.tenant is not None
            and variety.tenant_id != self.tenant.pk
        ):
            raise forms.ValidationError("Jenis jamur harus berasal dari tenant ini.")
        return variety

    def clean(self):
        cleaned = super().clean()
        if self.instance is not None and self.instance.pk:
            from portal.models import PortalOffer

            if self.instance.portal_offers.filter(
                status=PortalOffer.Status.OPEN
            ).exists():
                locked_fields = {
                    "harvest_date": (
                        "Tanggal panen tidak dapat diubah saat penawaran masih terbuka."
                    ),
                    "variety": (
                        "Jenis jamur tidak dapat diubah saat penawaran masih terbuka."
                    ),
                    "quantity_kg": (
                        "Kuantitas tidak dapat diubah saat penawaran masih terbuka."
                    ),
                }
                for field_name, message in locked_fields.items():
                    if field_name in self.changed_data:
                        self.add_error(field_name, message)
        return cleaned
