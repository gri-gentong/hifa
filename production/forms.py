"""Form Produksi Baglog: Mixing, Logging, Sterilisasi, Inokulasi, dan jenis jamur."""

from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import F, Q, Sum
from django.utils import timezone
from django.utils.text import slugify

from inventory.models import Material
from tenancy.form_fields import AngkaDecimalField, AngkaInput, AngkaIntegerField
from tenancy.forms import style_fields

from .models import (
    BaglogLogging,
    BibitRecipe,
    MixingBatch,
    MixingRecipe,
    MixingRecipeVersion,
    ProductionOverheadItem,
    StageMaterialRecipe,
    StageMaterialRecipeVersion,
    SterilizationRun,
    Variety,
)
from .services import (
    active_bibit_recipes,
    bibit_seed_materials,
    latest_mixing_recipe_versions,
    latest_stage_recipe_versions,
    mixing_materials,
    phase_materials_queryset,
    validate_variety_code,
)


def _mark_unique_select(field):
    """Aktifkan penyaringan opsi unik global untuk select baris repeater."""
    field.widget.attrs["data-unique-select"] = "true"


class MaterialLineForm(forms.Form):
    """Satu baris pemakaian bahan pada form tahap produksi."""

    material = forms.ModelChoiceField(
        label="Bahan",
        queryset=Material.objects.none(),
        required=False,
        error_messages={
            "invalid_choice": "Bahan tidak tersedia untuk tahap produksi tenant ini."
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

    def __init__(self, *args, tenant=None, phase=None, kinds=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.phase = phase
        self.fields["material"].queryset = phase_materials_queryset(
            tenant, phase, kinds=kinds
        )
        self.fields["material"].label_from_instance = (
            lambda material: f"{material.name} ({material.unit.name})"
        )
        _mark_unique_select(self.fields["material"])
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        material = cleaned.get("material")
        quantity = cleaned.get("quantity")
        if material is None and quantity is None:
            return {}
        if material is None:
            self.add_error("material", "Pilih bahan pada baris ini.")
        if quantity is None:
            self.add_error("quantity", "Isi jumlah bahan pada baris ini.")
        elif quantity <= 0:
            self.add_error("quantity", "Jumlah bahan harus lebih besar dari nol.")
        return cleaned

    def cleaned_row(self):
        data = self.cleaned_data
        if not data or not data.get("material"):
            return None
        return {"material": data["material"], "quantity": data["quantity"]}


class MixingRecipeForm(forms.Form):
    field_spans = {
        "name": "half",
        "standard_baglog_count": "half",
        "reference_material": "full",
    }

    name = forms.CharField(
        label="Nama resep",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Contoh: Resep Standar Tiram"}),
    )
    standard_baglog_count = AngkaIntegerField(
        label="Jumlah baglog standar",
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
        help_text="Jumlah baglog yang dihasilkan dari takaran bahan acuan pada resep ini.",
    )
    reference_material = forms.ModelChoiceField(
        label="Bahan acuan",
        queryset=Material.objects.none(),
        empty_label="Pilih bahan acuan",
        error_messages={
            "invalid_choice": "Bahan tidak tersedia untuk resep Mixing tenant ini."
        },
        help_text="Takaran bahan ini dipakai sebagai dasar perhitungan estimasi baglog.",
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.fields["reference_material"].queryset = mixing_materials(tenant)
        self.fields["reference_material"].label_from_instance = (
            lambda material: f"{material.name} ({material.unit.name})"
        )
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if self.tenant is not None and MixingRecipe.objects.filter(
            tenant=self.tenant, name__iexact=name
        ).exists():
            raise forms.ValidationError(
                "Nama resep ini sudah digunakan pada tenant ini."
            )
        return name


class MixingForm(forms.Form):
    field_spans = {
        "process_date": "half",
        "recipe_version": "half",
        "estimated_baglog_count": "half",
        "note": "full",
    }

    process_date = forms.DateField(
        label="Tanggal proses",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    recipe_version = forms.ModelChoiceField(
        label="Resep",
        queryset=MixingRecipeVersion.objects.none(),
        required=False,
        empty_label="Tanpa resep (manual)",
        error_messages={"invalid_choice": "Resep tidak tersedia untuk tenant ini."},
        help_text="Pilih resep agar bahan dan estimasi baglog terisi otomatis dari takaran standar.",
    )
    estimated_baglog_count = AngkaIntegerField(
        label="Estimasi jumlah baglog",
        required=False,
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
        help_text="Wajib saat manual; dihitung otomatis dari bahan acuan bila memilih resep.",
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        versions = latest_mixing_recipe_versions(tenant)
        self.recipe_versions = versions
        self.fields["recipe_version"].queryset = (
            MixingRecipeVersion.objects.filter(pk__in=[item.pk for item in versions])
            .select_related("recipe")
            .order_by("recipe__name", "-version")
        )
        self.fields["recipe_version"].label_from_instance = (
            lambda version: (
                f"{version.recipe.name} (v{version.version}) · "
                f"standar {version.standard_baglog_count} baglog"
            )
        )
        self.fields["recipe_version"].widget.attrs.update(
            {"data-mixing-recipe-select": "true"}
        )
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        if (
            cleaned.get("recipe_version") is None
            and cleaned.get("estimated_baglog_count") is None
        ):
            self.add_error(
                "estimated_baglog_count",
                "Isi estimasi jumlah baglog untuk mode manual.",
            )
        return cleaned


class StageRecipeForm(forms.Form):
    """Form nama + takaran standar resep bahan tahapan."""

    field_spans = {
        "name": "half",
        "standard_baglog_count": "half",
    }

    name = forms.CharField(
        label="Nama resep",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Contoh: Resep Standar Logging"}),
    )
    standard_baglog_count = AngkaIntegerField(
        label="Jumlah baglog standar",
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
        help_text="Jumlah baglog acuan takaran bahan pada resep ini.",
    )

    def __init__(self, *args, tenant=None, stage=None, validate_name=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.stage = stage
        self.validate_name = validate_name
        if not validate_name:
            self.fields["name"].required = False
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if self.validate_name and self.tenant is not None and self.stage:
            if StageMaterialRecipe.objects.filter(
                tenant=self.tenant, stage=self.stage, name__iexact=name
            ).exists():
                raise forms.ValidationError(
                    "Nama resep ini sudah digunakan pada tahapan ini."
                )
        return name


class LoggingForm(forms.Form):
    field_spans = {
        "process_date": "half",
        "mixing_batch": "full",
        "baglog_count": "half",
        "recipe_version": "full",
        "note": "full",
    }

    recipe_version = forms.ModelChoiceField(
        label="Resep bahan",
        queryset=StageMaterialRecipeVersion.objects.none(),
        required=False,
        empty_label="Tanpa resep (isi manual)",
        widget=forms.Select(attrs={"data-stage-recipe-select": "true"}),
    )

    process_date = forms.DateField(
        label="Tanggal proses",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    mixing_batch = forms.ModelChoiceField(
        label="Batch Mixing",
        queryset=MixingBatch.objects.none(),
        empty_label="Pilih batch Mixing",
    )
    baglog_count = AngkaIntegerField(
        label="Jumlah baglog jadi",
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            self.fields["mixing_batch"].queryset = (
                MixingBatch.objects.filter(tenant=tenant)
                .annotate(logged_count=Sum("logging_records__baglog_count"))
                .filter(Q(logged_count__isnull=True) | Q(logged_count__lt=F("estimated_baglog_count")))
                .order_by("-process_date", "-id")
            )
        self.fields["mixing_batch"].label_from_instance = (
            lambda batch: (
                f"{batch.batch_number} · {batch.process_date:%d %b %Y} · "
                f"sisa {batch.estimated_baglog_count - (batch.logged_count or 0)} dari "
                f"{batch.estimated_baglog_count} baglog"
            )
        )
        if tenant is not None:
            versions = latest_stage_recipe_versions(tenant, "logging")
            self.recipe_versions = versions
            self.fields["recipe_version"].queryset = (
                StageMaterialRecipeVersion.objects.filter(
                    pk__in=[item.pk for item in versions]
                )
                .select_related("recipe")
                .order_by("recipe__name", "-version")
            )
        self.fields["recipe_version"].label_from_instance = (
            lambda version: (
                f"{version.recipe.name} v{version.version} · "
                f"standar {version.standard_baglog_count} baglog"
            )
        )
        style_fields(self)


class LoggingSourceLineForm(forms.Form):
    """Satu lot Logging yang dimuat ke run Sterilisasi."""

    logging = forms.ModelChoiceField(
        label="Lot Logging",
        queryset=BaglogLogging.objects.none(),
        required=False,
        empty_label="Pilih lot Logging",
    )
    loaded_count = AngkaIntegerField(
        label="Jumlah dimuat",
        required=False,
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
    )

    def __init__(self, *args, tenant=None, queue=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.queue = list(queue or [])
        self.remaining = {
            item["logging"].pk: item["remaining"] for item in self.queue
        }
        ids = list(self.remaining)
        self.fields["logging"].queryset = (
            BaglogLogging.objects.filter(tenant=tenant, pk__in=ids)
            if tenant is not None
            else BaglogLogging.objects.none()
        )
        self.fields["logging"].label_from_instance = (
            lambda record: (
                f"{record.log_number} · {record.process_date:%d %b %Y} · "
                f"sisa {self.remaining.get(record.pk, 0)} baglog"
            )
        )
        _mark_unique_select(self.fields["logging"])
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        logging = cleaned.get("logging")
        quantity = cleaned.get("loaded_count")
        if logging is None and quantity is None:
            return {}
        if logging is None:
            self.add_error("logging", "Pilih lot Logging pada baris ini.")
        if quantity is None:
            self.add_error("loaded_count", "Isi jumlah dimuat pada baris ini.")
        return cleaned

    def cleaned_row(self):
        data = self.cleaned_data
        if not data:
            return None
        return {"logging": data["logging"].pk, "loaded_count": data["loaded_count"]}


class InoculationSourceLineForm(forms.Form):
    """Satu lot Sterilisasi yang dipakai pada run Inokulasi."""

    run = forms.ModelChoiceField(
        label="Lot Sterilisasi",
        queryset=SterilizationRun.objects.none(),
        required=False,
        empty_label="Pilih lot Sterilisasi",
    )
    baglog_count = AngkaIntegerField(
        label="Jumlah baglog",
        required=False,
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
    )

    def __init__(self, *args, tenant=None, queue=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        self.queue = list(queue or [])
        self.remaining = {item["run"].pk: item["remaining"] for item in self.queue}
        ids = list(self.remaining)
        self.fields["run"].queryset = (
            SterilizationRun.objects.filter(tenant=tenant, pk__in=ids)
            if tenant is not None
            else SterilizationRun.objects.none()
        )
        self.fields["run"].label_from_instance = (
            lambda record: (
                f"{record.run_number} · {record.process_date:%d %b %Y} · "
                f"sisa {self.remaining.get(record.pk, 0)} baglog baik"
            )
        )
        _mark_unique_select(self.fields["run"])
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        run = cleaned.get("run")
        quantity = cleaned.get("baglog_count")
        if run is None and quantity is None:
            return {}
        if run is None:
            self.add_error("run", "Pilih lot Sterilisasi pada baris ini.")
        if quantity is None:
            self.add_error("baglog_count", "Isi jumlah baglog pada baris ini.")
        return cleaned

    def cleaned_row(self):
        data = self.cleaned_data
        if not data:
            return None
        return {"run": data["run"].pk, "baglog_count": data["baglog_count"]}


class SterilizationForm(forms.Form):
    field_spans = {
        "process_date": "half",
        "reject_count": "half",
        "note": "full",
    }

    process_date = forms.DateField(
        label="Tanggal proses",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    reject_count = AngkaIntegerField(
        label="Jumlah reject",
        required=False,
        min_value=0,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
        help_text="Baglog reject dibagi proporsional ke lot Logging yang dimuat.",
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        if not self.is_bound:
            self.fields["reject_count"].initial = 0

    def clean_reject_count(self):
        return self.cleaned_data.get("reject_count") or 0


class InoculationForm(forms.Form):
    field_spans = {
        "process_date": "half",
        "recipe_version": "full",
        "note": "full",
    }

    process_date = forms.DateField(
        label="Tanggal proses",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    recipe_version = forms.ModelChoiceField(
        label="Resep bahan",
        queryset=StageMaterialRecipeVersion.objects.none(),
        required=False,
        empty_label="Tanpa resep (isi manual)",
        widget=forms.Select(attrs={"data-stage-recipe-select": "true"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        if tenant is not None:
            versions = latest_stage_recipe_versions(tenant, "inoculation")
            self.recipe_versions = versions
            self.fields["recipe_version"].queryset = (
                StageMaterialRecipeVersion.objects.filter(
                    pk__in=[item.pk for item in versions]
                )
                .select_related("recipe")
                .order_by("recipe__name", "-version")
            )
        self.fields["recipe_version"].label_from_instance = (
            lambda version: (
                f"{version.recipe.name} v{version.version} · "
                f"standar {version.standard_baglog_count} baglog"
            )
        )
        style_fields(self)


class AllocationLineForm(forms.Form):
    """Alokasi satu jenis jamur beserta bahan bibit pada Inokulasi."""

    variety = forms.ModelChoiceField(
        label="Jenis jamur",
        queryset=Variety.objects.none(),
        required=False,
        empty_label="Pilih jenis jamur",
    )
    baglog_count = AngkaIntegerField(
        label="Jumlah baglog",
        required=False,
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
    )
    reject_count = AngkaIntegerField(
        label="Reject",
        required=False,
        min_value=0,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
    )
    seed_material = forms.ModelChoiceField(
        label="Bahan bibit",
        queryset=Material.objects.none(),
        required=False,
        empty_label="Pilih bahan bibit",
    )
    seed_quantity = AngkaDecimalField(
        label="Jumlah bibit",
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
            self.fields["variety"].queryset = Variety.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
        self.fields["seed_material"].queryset = bibit_seed_materials(tenant)
        self.fields["seed_material"].label_from_instance = (
            lambda material: f"{material.name} ({material.unit.name})"
        )
        _mark_unique_select(self.fields["variety"])
        _mark_unique_select(self.fields["seed_material"])
        style_fields(self)
        if not self.is_bound:
            self.fields["reject_count"].initial = 0

    def clean(self):
        cleaned = super().clean()
        values = [
            cleaned.get("variety"),
            cleaned.get("baglog_count"),
            cleaned.get("reject_count"),
            cleaned.get("seed_material"),
            cleaned.get("seed_quantity"),
        ]
        if not cleaned.get("variety") and not any(values):
            return {}
        if cleaned.get("variety") is None:
            self.add_error("variety", "Pilih jenis jamur pada baris ini.")
        if cleaned.get("baglog_count") is None:
            self.add_error("baglog_count", "Isi jumlah baglog pada baris ini.")
        if cleaned.get("seed_material") is None:
            self.add_error("seed_material", "Pilih bahan bibit pada baris ini.")
        if cleaned.get("seed_quantity") is None:
            self.add_error("seed_quantity", "Isi jumlah bibit pada baris ini.")
        reject = cleaned.get("reject_count") or 0
        cleaned["reject_count"] = reject
        count = cleaned.get("baglog_count")
        if count is not None and reject >= count:
            self.add_error(
                "reject_count", "Jumlah reject harus lebih kecil dari jumlah baglog."
            )
        return cleaned

    def cleaned_row(self):
        data = self.cleaned_data
        if not data or not data.get("variety"):
            return None
        return {
            "variety_id": data["variety"].pk,
            "baglog_count": data["baglog_count"],
            "reject_count": data.get("reject_count") or 0,
            "seed_material_id": data["seed_material"].pk,
            "seed_quantity": data["seed_quantity"],
        }


class VarietyForm(forms.ModelForm):
    field_spans = {
        "name": "half",
        "code": "half",
        "incubation_days": "half",
        "is_active": "half",
    }

    incubation_days = forms.IntegerField(
        label="Masa inkubasi (hari)",
        required=False,
        min_value=0,
        max_value=365,
        widget=forms.NumberInput(attrs={"placeholder": "Opsional"}),
    )

    class Meta:
        model = Variety
        fields = ["name", "code", "incubation_days", "is_active"]
        labels = {
            "name": "Nama jenis jamur",
            "code": "Kode",
            "incubation_days": "Masa inkubasi (hari)",
            "is_active": "Jenis jamur aktif",
        }
        help_texts = {
            "name": "Contoh: Tiram Putih, Tiram Coklat, Jamur Kuping.",
            "code": "Kode unik singkat pada tenant; boleh dikosongkan untuk dibuat otomatis.",
            "incubation_days": "Opsional, dipakai sebagai acuan masa inkubasi.",
            "is_active": "Jenis nonaktif tidak muncul saat membuat Inokulasi baru.",
        }

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        # Kode boleh kosong dan dibuat otomatis dari nama pada clean_code.
        self.fields["code"].required = False
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if self.tenant is not None:
            duplicate = Variety.objects.filter(tenant=self.tenant, name__iexact=name)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError("Nama jenis jamur sudah dipakai pada tenant ini.")
        return name

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().lower()
        if not code:
            code = slugify(self.cleaned_data.get("name") or "")
        if not code:
            raise forms.ValidationError("Kode jenis jamur wajib diisi.")
        try:
            return validate_variety_code(
                self.tenant, code, exclude_pk=self.instance.pk
            )
        except ValidationError as error:
            raise forms.ValidationError(error.messages) from error


# ===== Produksi Bibit =====


class BibitRecipeForm(forms.Form):
    name = forms.CharField(
        label="Nama resep",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Contoh: Resep Bibit Tiram"}),
    )

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant
        style_fields(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if self.tenant is not None and BibitRecipe.objects.filter(
            tenant=self.tenant, name__iexact=name
        ).exists():
            raise forms.ValidationError("Nama resep bibit sudah digunakan pada tenant ini.")
        return name


class BibitBatchForm(forms.Form):
    field_spans = {
        "process_date": "half",
        "variety": "half",
        "recipe": "half",
        "target_filial": "half",
        "source_quantity": "half",
        "bottle_count": "half",
        "note": "full",
    }

    process_date = forms.DateField(
        label="Tanggal proses",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    variety = forms.ModelChoiceField(
        label="Jenis jamur",
        queryset=Variety.objects.none(),
        empty_label="Pilih jenis jamur",
    )
    recipe = forms.ModelChoiceField(
        label="Resep Persiapan Bahan",
        queryset=BibitRecipe.objects.none(),
        empty_label="Pilih satu resep",
        error_messages={"invalid_choice": "Resep tidak tersedia untuk tenant ini."},
    )
    target_filial = forms.ChoiceField(
        label="Target filial",
        choices=(("F1", "F1 (dari F0)"), ("F2", "F2 (dari F1)")),
    )
    source_quantity = AngkaDecimalField(
        label="Jumlah bibit induk",
        min_value=Decimal("0.0001"),
        max_digits=15,
        decimal_places=4,
        widget=AngkaInput(preset="qty", attrs={"placeholder": "0"}),
    )
    bottle_count = AngkaIntegerField(
        label="Jumlah botol",
        min_value=1,
        widget=AngkaInput(preset="int", attrs={"placeholder": "0"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        if tenant is not None:
            self.fields["variety"].queryset = Variety.objects.filter(
                tenant=tenant, is_active=True
            ).order_by("name", "id")
            self.fields["recipe"].queryset = active_bibit_recipes(tenant)
        self.fields["recipe"].label_from_instance = lambda recipe: recipe.name
        style_fields(self)


class BibitMaterialLineForm(forms.Form):
    """Satu baris bahan Produksi Bibit beserta fasenya."""

    phase = forms.ChoiceField(
        label="Fase",
        required=False,
        choices=(
            ("", "Pilih fase"),
            (Material.ProductionPhase.MIXING, "Persiapan Bahan · Mixing"),
            (Material.ProductionPhase.LOGGING, "Persiapan Bahan · Pengisian Botol"),
            (Material.ProductionPhase.STERILIZATION, "Sterilisasi"),
            (Material.ProductionPhase.INOCULATION, "Inokulasi"),
        ),
    )
    material = forms.ModelChoiceField(
        label="Bahan",
        queryset=Material.objects.none(),
        required=False,
        error_messages={
            "invalid_choice": "Bahan tidak tersedia untuk Produksi Bibit tenant ini."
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
        from .services import bibit_input_materials

        self.tenant = tenant
        self.fields["material"].queryset = bibit_input_materials(tenant)
        self.fields["material"].label_from_instance = (
            lambda material: f"{material.name} ({material.unit.name})"
        )
        _mark_unique_select(self.fields["material"])
        style_fields(self)

    def clean(self):
        cleaned = super().clean()
        material = cleaned.get("material")
        quantity = cleaned.get("quantity")
        phase = cleaned.get("phase")
        if material is None and quantity is None and not phase:
            return {}
        if not phase:
            self.add_error("phase", "Pilih fase bahan pada baris ini.")
        if material is None:
            self.add_error("material", "Pilih bahan pada baris ini.")
        if quantity is None:
            self.add_error("quantity", "Isi jumlah bahan pada baris ini.")
        elif quantity <= 0:
            self.add_error("quantity", "Jumlah bahan harus lebih besar dari nol.")
        return cleaned

    def cleaned_row(self):
        data = self.cleaned_data
        if not data or not data.get("material"):
            return None
        return {
            "phase": data.get("phase"),
            "material": data["material"],
            "quantity": data["quantity"],
        }


class BibitStartForm(forms.Form):
    incubation_start = forms.DateField(
        label="Tanggal mulai inkubasi",
        required=False,
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )


class BibitCompleteForm(forms.Form):
    """Form penyelesaian batch; reject dicatat melalui ledger per kejadian."""

    incubation_end = forms.DateField(
        label="Tanggal selesai inkubasi", initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class BibitRunningEditForm(forms.Form):
    """Ubah tanggal dan catatan; reject tidak dapat diedit ulang."""

    field_spans = {"process_date": "half", "note": "full"}
    process_date = forms.DateField(
        label="Tanggal proses",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    note = forms.CharField(label="Catatan", required=False, max_length=240)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class BibitCancelForm(forms.Form):
    reason = forms.CharField(
        label="Alasan pembatalan",
        max_length=240,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Contoh: kontaminasi berat"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class ProductionOverheadItemForm(forms.Form):
    """Satu baris biaya overhead bulanan dengan input angka Indonesia."""

    field_spans = {
        "category": "half",
        "amount": "half",
        "description": "full",
    }

    category = forms.ChoiceField(
        label="Kategori",
        choices=ProductionOverheadItem.Category.choices,
    )
    description = forms.CharField(
        label="Keterangan",
        max_length=180,
        widget=forms.TextInput(
            attrs={"placeholder": "Contoh: Sewa kumbung bulanan"}
        ),
    )
    amount = AngkaDecimalField(
        label="Jumlah",
        min_value=Decimal("0.01"),
        max_digits=19,
        decimal_places=4,
        widget=AngkaInput(preset="rupiah", attrs={"placeholder": "0"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_description(self):
        description = (self.cleaned_data.get("description") or "").strip()
        if not description:
            raise forms.ValidationError("Keterangan wajib diisi.")
        return description

    def clean_amount(self):
        amount = self.cleaned_data.get("amount")
        if amount is None or amount <= 0:
            raise forms.ValidationError(
                "Jumlah overhead harus lebih besar dari nol."
            )
        return amount
