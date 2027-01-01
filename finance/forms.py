"""Form keuangan inti: akun COA, jurnal umum, saldo awal, dan pembalik."""

from calendar import monthrange

from django import forms
from django.utils import timezone

from tenancy.forms import style_fields

from .models import Account


class AccountForm(forms.ModelForm):
    field_spans = {
        "name": "half",
        "report_group": "half",
        "is_active": "full",
    }

    class Meta:
        model = Account
        fields = ["name", "report_group", "is_active"]
        labels = {
            "name": "Nama akun",
            "report_group": "Grup laporan",
            "is_active": "Akun aktif",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.fields["report_group"].required = True
        allowed = self.instance.REPORT_GROUPS_BY_TYPE.get(self.instance.account_type, set())
        self.fields["report_group"].choices = [
            (value, label)
            for value, label in self.fields["report_group"].choices
            if value in allowed
        ]

    def clean_report_group(self):
        group = self.cleaned_data["report_group"]
        allowed = self.instance.REPORT_GROUPS_BY_TYPE.get(self.instance.account_type, set())
        if group not in allowed:
            raise forms.ValidationError("Grup laporan tidak cocok dengan tipe akun.")
        return group


class JournalForm(forms.Form):
    field_spans = {
        "date": "half",
        "description": "full",
    }

    date = forms.DateField(
        label="Tanggal",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    description = forms.CharField(
        label="Keterangan",
        max_length=255,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Uraian transaksi"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        if not self.is_bound:
            self.fields["date"].initial = timezone.localdate()


class OpeningForm(forms.Form):
    field_spans = {
        "cutover_date": "half",
        "notes": "full",
    }

    cutover_date = forms.DateField(
        label="Tanggal cutover",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    notes = forms.CharField(
        label="Catatan",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Catatan cutover (opsional)"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        if not self.is_bound and not self.initial.get("cutover_date"):
            today = timezone.localdate()
            first_of_month = today.replace(day=1)
            previous_month_end = first_of_month - timezone.timedelta(days=1)
            self.initial["cutover_date"] = previous_month_end

    def clean_cutover_date(self):
        value = self.cleaned_data["cutover_date"]
        last_day = monthrange(value.year, value.month)[1]
        if value.day != last_day:
            raise forms.ValidationError("Tanggal cutover harus akhir bulan.")
        return value


class ReverseForm(forms.Form):
    field_spans = {
        "date": "half",
        "reason": "full",
    }

    date = forms.DateField(
        label="Tanggal pembalik",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    reason = forms.CharField(
        label="Alasan",
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Alasan jurnal pembalik"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        if not self.is_bound:
            self.fields["date"].initial = timezone.localdate()
