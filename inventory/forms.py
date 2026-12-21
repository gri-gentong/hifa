"""Form inventori: material, mutasi stok, pemasok, dan pembelian bahan."""

from decimal import Decimal

from django import forms
from django.utils import timezone

from core.angka import format_angka, format_rupiah
from tenancy.form_fields import AngkaDecimalField, AngkaInput
from tenancy.forms import style_fields

from .material_excel import MAX_FILE_SIZE
from .models import (
    Material,
    MaterialImportBatch,
    MaterialMovement,
    MaterialPurchase,
    Supplier,
    UnitOfMeasure,
)
from .services import standard_units_queryset

MAX_PURCHASE_LINES = 20


class MaterialImportForm(forms.Form):
    file = forms.FileField(
        label="File Excel (.xlsx)",
        widget=forms.ClearableFileInput(
            attrs={
                "accept": ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            }
        ),
        help_text="Gunakan template Hifa; ukuran maksimal 5 MB dan 1.000 baris.",
    )
    mode = forms.ChoiceField(
        label="Mode impor",
        choices=MaterialImportBatch.Mode.choices,
        initial=MaterialImportBatch.Mode.CREATE,
        help_text=(
            "Mode perbarui memperbarui bahan lama berdasarkan nama dan menambah bahan baru."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > MAX_FILE_SIZE:
            raise forms.ValidationError("Ukuran file maksimal 5 MB.")
        if not upload.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Format file harus .xlsx.")
        return upload


class SupplierForm(forms.ModelForm):
    field_spans = {
        "name": "half",
        "phone": "half",
        "email": "half",
        "address": "full",
        "is_active": "full",
    }

    email = forms.EmailField(label="Email", required=False, widget=forms.EmailInput())

    class Meta:
        model = Supplier
        fields = ["name", "phone", "email", "address", "is_active"]
        labels = {
            "name": "Nama pemasok",
            "phone": "Nomor telepon",
            "address": "Alamat",
            "is_active": "Pemasok aktif",
        }
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if self.tenant is not None:
            duplicate = Supplier.objects.filter(tenant=self.tenant, name__iexact=name)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    "Nama pemasok sudah dipakai pada tenant ini."
                )
        return name


class MaterialForm(forms.ModelForm):
    field_spans = {
        "name": "half",
        "kind": "half",
        "usage": "third",
        "production_phase": "third",
        "unit": "third",
        "minimum_stock": "quarter",
        "unit_price": "quarter",
        "opening_stock": "half",
        "is_active": "full",
    }

    minimum_stock = AngkaDecimalField(
        label="Stok minimum",
        required=False,
        min_value=0,
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        help_text="Dipakai sebagai penanda perlu restock.",
    )
    unit_price = AngkaDecimalField(
        label="Harga per unit",
        required=False,
        min_value=0,
        max_digits=19,
        decimal_places=4,
        widget=AngkaInput(preset="tarif", attrs={"placeholder": "0"}),
        help_text="Harga acuan; biaya aktual dihitung rata-rata saat mutasi masuk.",
    )
    opening_stock = AngkaDecimalField(
        label="Stok awal",
        required=False,
        min_value=0,
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        help_text=(
            "Opsional saat menambah material. Bila diisi, stok awal dicatat sebagai "
            "mutasi saldo awal dan otomatis membuat jurnal persediaan bila keuangan aktif."
        ),
    )

    class Meta:
        model = Material
        fields = [
            "name",
            "kind",
            "usage",
            "production_phase",
            "unit",
            "minimum_stock",
            "unit_price",
            "is_active",
        ]
        labels = {
            "name": "Nama material",
            "kind": "Kategori",
            "usage": "Penggunaan",
            "production_phase": "Fase produksi",
            "unit": "Satuan",
            "is_active": "Material aktif",
        }
        help_texts = {
            "usage": "Baglog, Bibit, atau Keduanya untuk produksi.",
            "production_phase": (
                "Tahap Produksi Baglog yang memakai bahan ini; pilih Semua Fase bila "
                "dipakai di lebih dari satu tahap."
            ),
        }

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style_fields(self)
        self.fields["unit"].queryset = (
            standard_units_queryset(tenant)
            if tenant
            else UnitOfMeasure.objects.none()
        )
        if not self.instance.pk:
            self.fields["opening_stock"].initial = Decimal("0")
            self.order_fields(
                [
                    "name",
                    "kind",
                    "usage",
                    "production_phase",
                    "unit",
                    "minimum_stock",
                    "unit_price",
                    "opening_stock",
                    "is_active",
                ]
            )
        else:
            self.fields.pop("opening_stock")
            self.field_spans = {
                **self.field_spans,
                "name": "two-thirds",
                "kind": "third",
                "minimum_stock": "half",
                "unit_price": "half",
            }

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if self.tenant is not None:
            duplicate = Material.objects.filter(tenant=self.tenant, name__iexact=name)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError("Nama material sudah dipakai pada tenant ini.")
        return name

    def clean(self):
        cleaned = super().clean()
        cleaned["minimum_stock"] = cleaned.get("minimum_stock") or Decimal("0")
        cleaned["unit_price"] = cleaned.get("unit_price") or Decimal("0")
        if "opening_stock" in self.fields:
            cleaned["opening_stock"] = cleaned.get("opening_stock") or Decimal("0")
        return cleaned


class MaterialPriceCorrectionForm(forms.Form):
    field_spans = {
        "movement": "full",
        "new_unit_cost": "half",
        "reason": "full",
    }

    movement = forms.ModelChoiceField(
        label="Mutasi masuk sumber",
        queryset=MaterialMovement.objects.none(),
        error_messages={"required": "Pilih mutasi masuk yang harganya akan dikoreksi."},
        help_text=(
            "Koreksi input/typo berlaku bila belum ada mutasi keluar setelah mutasi ini. "
            "Bila stok sudah terpakai, sistem otomatis memakai revaluasi persediaan berjalan."
        ),
    )
    new_unit_cost = AngkaDecimalField(
        label="Harga satuan baru",
        min_value=Decimal("0"),
        max_digits=27,
        decimal_places=8,
        widget=AngkaInput(preset="tarif", attrs={"placeholder": "0"}),
        help_text="Harga aktual yang seharusnya tercatat pada mutasi sumber.",
    )
    reason = forms.CharField(
        label="Alasan koreksi",
        max_length=240,
        error_messages={
            "required": "Alasan koreksi harga wajib diisi.",
        },
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "placeholder": "Contoh: salah ketik harga saldo awal seharusnya Rp180",
            }
        ),
    )

    def __init__(self, *args, tenant=None, material=None, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        queryset = MaterialMovement.objects.none()
        if tenant is not None and material is not None:
            queryset = (
                MaterialMovement.objects.filter(
                    tenant=tenant,
                    material=material,
                    kind__in=MaterialMovement.INBOUND_KINDS,
                )
                .select_related("purchase_line__purchase", "created_by")
                .order_by("-recorded_at", "-id")
            )
        self.fields["movement"].queryset = queryset
        self.fields["movement"].label_from_instance = (
            lambda movement: (
                f"{movement.get_kind_display()} · "
                f"{timezone.localtime(movement.recorded_at):%d/%m/%Y %H:%M} · "
                f"{format_angka(abs(movement.quantity_delta))} "
                f"{movement.material.unit.name} @ "
                f"{format_rupiah(movement.unit_cost)}"
            )
        )

    def clean_reason(self):
        reason = (self.cleaned_data.get("reason") or "").strip()
        if not reason:
            raise forms.ValidationError("Alasan koreksi harga wajib diisi.")
        return reason


class StockMovementForm(forms.Form):
    field_spans = {
        "material": "half",
        "kind": "half",
        "quantity": "half",
        "unit_cost": "half",
        "note": "full",
    }

    KIND_CHOICES = (
        (MaterialMovement.Kind.ADJUSTMENT_IN, "Penyesuaian masuk"),
        (MaterialMovement.Kind.ADJUSTMENT_OUT, "Penyesuaian keluar"),
        (MaterialMovement.Kind.CONSUMPTION, "Pemakaian"),
    )

    material = forms.ModelChoiceField(
        label="Material",
        queryset=Material.objects.none(),
        error_messages={"required": "Pilih material."},
    )
    kind = forms.ChoiceField(
        label="Jenis mutasi",
        choices=KIND_CHOICES,
        error_messages={"required": "Pilih jenis mutasi."},
    )
    quantity = AngkaDecimalField(
        label="Jumlah",
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
        help_text="Masukkan jumlah positif; arah mutasi mengikuti jenis mutasi.",
    )
    unit_cost = AngkaDecimalField(
        label="Biaya per unit (mutasi masuk)",
        required=False,
        min_value=0,
        max_digits=27,
        decimal_places=8,
        widget=AngkaInput(preset="tarif", attrs={"placeholder": "0"}),
        help_text=(
            "Wajib untuk penyesuaian masuk saat stok masih nol. Bila kosong dan stok ada, "
            "dipakai biaya rata-rata berjalan."
        ),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.fields["material"].queryset = (
            Material.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")
            if tenant
            else Material.objects.none()
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("kind") in {
            MaterialMovement.Kind.CONSUMPTION,
            MaterialMovement.Kind.ADJUSTMENT_OUT,
        }:
            cleaned["unit_cost"] = Decimal("0")
        return cleaned


class MaterialPurchaseForm(forms.Form):
    field_spans = {
        "purchase_date": "quarter",
        "supplier": "half",
        "payment_type": "quarter",
        "extra_cost": "third",
        "note": "two-thirds",
    }

    purchase_date = forms.DateField(
        label="Tanggal pembelian",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    supplier = forms.ModelChoiceField(
        label="Pemasok",
        queryset=Supplier.objects.none(),
        required=False,
        empty_label="Tanpa pemasok",
    )
    payment_type = forms.ChoiceField(
        label="Pembayaran",
        choices=(("", "Pilih tunai/kredit"), *MaterialPurchase.PaymentType.choices),
        help_text="Tunai mengurangi kas; kredit dicatat sebagai utang usaha.",
        error_messages={"required": "Pilih tunai atau kredit."},
    )
    extra_cost = AngkaDecimalField(
        label="Biaya tambahan pembelian",
        required=False,
        min_value=0,
        max_digits=19,
        decimal_places=4,
        widget=AngkaInput(preset="tarif", attrs={"placeholder": "0"}),
        help_text="Dialokasikan ke baris bahan menurut proporsi nilai pembelian.",
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.tenant = tenant
        self.fields["supplier"].queryset = (
            Supplier.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")
            if tenant
            else Supplier.objects.none()
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("extra_cost") is not None and cleaned["extra_cost"] < 0:
            self.add_error("extra_cost", "Biaya tambahan tidak boleh negatif.")
        cleaned["extra_cost"] = cleaned.get("extra_cost") or Decimal("0")
        return cleaned


class MaterialPurchaseLineForm(forms.Form):
    material = forms.ModelChoiceField(
        label="Material",
        queryset=Material.objects.none(),
        required=False,
    )
    quantity = AngkaDecimalField(
        label="Jumlah",
        required=False,
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
    )
    unit_cost = AngkaDecimalField(
        label="Harga aktual / satuan",
        required=False,
        min_value=0,
        max_digits=19,
        decimal_places=4,
        widget=AngkaInput(preset="tarif", attrs={"placeholder": "0"}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.fields["material"].queryset = (
            Material.objects.filter(tenant=tenant, is_active=True)
            .select_related("unit")
            .order_by("name", "id")
            if tenant
            else Material.objects.none()
        )

    def clean(self):
        cleaned = super().clean()
        present = any(
            cleaned.get(name) not in (None, "")
            for name in ("material", "quantity", "unit_cost")
        )
        if not present:
            return {}
        missing = [
            label
            for name, label in (
                ("material", "material"),
                ("quantity", "jumlah"),
                ("unit_cost", "harga"),
            )
            if cleaned.get(name) is None
        ]
        if missing:
            self.add_error(None, f"Lengkapi {', '.join(missing)} pada baris ini.")
        return cleaned


class MaterialPurchasePaymentForm(forms.Form):
    field_spans = {
        "purchase": "full",
        "payment_date": "half",
        "amount": "half",
        "reference": "half",
        "note": "full",
    }

    purchase = forms.ModelChoiceField(
        label="Pembelian kredit",
        queryset=MaterialPurchase.objects.none(),
        error_messages={"required": "Pilih pembelian kredit yang akan dibayar."},
    )
    payment_date = forms.DateField(
        label="Tanggal bayar",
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
        max_length=80,
        widget=forms.TextInput(attrs={"placeholder": "Nomor bukti / transfer"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.tenant = tenant
        self.fields["purchase"].queryset = (
            MaterialPurchase.objects.filter(
                tenant=tenant,
                status=MaterialPurchase.Status.RECEIVED,
                payment_type=MaterialPurchase.PaymentType.CREDIT,
            ).select_related("supplier")
            if tenant
            else MaterialPurchase.objects.none()
        )
        self.fields["purchase"].label_from_instance = (
            lambda purchase: (
                f"{purchase.reference or 'Pembelian #' + str(purchase.pk)} · "
                f"{purchase.supplier.name if purchase.supplier else 'Tanpa pemasok'}"
            )
        )

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError("Jumlah pembayaran harus lebih dari nol.")
        return amount
