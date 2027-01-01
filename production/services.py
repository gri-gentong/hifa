"""Layanan domain Produksi Baglog: Mixing, Logging, Sterilisasi, dan Inokulasi."""

import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from core.inoculation import inoculation_costs, weighted_source_unit_cost
from core.sterilization import allocate_reject_proportionally, sterilization_cost
from inventory.models import Material, MaterialBalance, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from tenancy.services import lock_tenant

from .models import (
    BaglogLogging,
    BaglogLoggingMaterial,
    BibitBatch,
    BibitBatchMaterial,
    BibitProduct,
    BibitRecipe,
    BibitRecipeLine,
    BibitRejectEntry,
    InoculationAllocation,
    InoculationRun,
    InoculationRunMaterial,
    InoculationRunSource,
    MixingBatch,
    MixingBatchMaterial,
    MixingRecipe,
    MixingRecipeLine,
    MixingRecipeVersion,
    ProductionOverheadPeriod,
    StageMaterialRecipe,
    StageMaterialRecipeLine,
    StageMaterialRecipeVersion,
    SterilizationInput,
    SterilizationRun,
    SterilizationRunMaterial,
    Variety,
)

MONEY = Decimal("0.0001")
BAGLOG_USAGES = (Material.Usage.BAGLOG, Material.Usage.BOTH)
BIBIT_USAGES = (Material.Usage.BIBIT, Material.Usage.BOTH)
# Kontrak filter bahan hanya memakai penggunaan dan fase produksi; kategori
# material tidak membatasi tahap agar tenant bebas mengelompokkan bahannya.
_ALL_MATERIAL_KINDS = tuple(Material.Kind.values)
MIXING_KINDS = _ALL_MATERIAL_KINDS
LOGGING_KINDS = _ALL_MATERIAL_KINDS
STERILIZATION_KINDS = _ALL_MATERIAL_KINDS
INOCULATION_SEED_KINDS = _ALL_MATERIAL_KINDS
INOCULATION_SUPPORT_KINDS = _ALL_MATERIAL_KINDS


def _money(value):
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def _decimal(value, label):
    try:
        number = Decimal(value if value not in (None, "") else 0)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label} tidak valid.") from None
    if not number.is_finite():
        raise ValueError(f"{label} tidak valid.")
    return number


def _positive_int(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} harus berupa bilangan bulat lebih dari nol.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} harus berupa bilangan bulat lebih dari nol.") from None
    if str(value).strip() not in {str(number), f"{number}.0"} and not isinstance(value, int):
        try:
            if Decimal(str(value)) != Decimal(number):
                raise ValueError
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError(f"{label} harus berupa bilangan bulat lebih dari nol.") from None
    if number <= 0:
        raise ValueError(f"{label} harus berupa bilangan bulat lebih dari nol.")
    return number


def _nonnegative_int(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} harus berupa bilangan bulat nol atau lebih.")
    try:
        number = int(value)
        if isinstance(value, str) and not value.strip().lstrip("-").isdigit():
            raise ValueError
        if Decimal(str(value)) != Decimal(number):
            raise ValueError
    except (TypeError, ValueError, InvalidOperation):
        raise ValueError(f"{label} harus berupa bilangan bulat nol atau lebih.") from None
    if number < 0:
        raise ValueError(f"{label} harus berupa bilangan bulat nol atau lebih.")
    return number


def _next_number(model, field, prefix, tenant, process_date):
    base = f"{prefix}-{process_date:%Y%m%d}-"
    numbers = model.objects.filter(
        tenant=tenant, **{f"{field}__startswith": base}
    ).values_list(field, flat=True)
    highest = 0
    for number in numbers:
        suffix = number.removeprefix(base)
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"{base}{highest + 1:03d}"


def phase_materials_queryset(tenant, phase, *, kinds=None):
    """Bahan aktif tenant yang boleh dipakai pada satu tahap Produksi Baglog.

    Kontrak filter: ``tenant=tenant``, ``is_active=True``,
    ``usage__in=[baglog, both]``, dan ``production_phase__in=[tahap, all]``.
    """
    if tenant is None:
        return Material.objects.none()
    queryset = Material.objects.filter(
        tenant=tenant,
        is_active=True,
        usage__in=BAGLOG_USAGES,
        production_phase__in=[phase, Material.ProductionPhase.ALL],
    ).select_related("unit", "balance")
    if kinds:
        queryset = queryset.filter(kind__in=kinds)
    return queryset.order_by("name", "id")


def production_materials(tenant, phase, *, kinds=None):
    return phase_materials_queryset(tenant, phase, kinds=kinds)


def mixing_materials(tenant):
    return production_materials(tenant, Material.ProductionPhase.MIXING, kinds=MIXING_KINDS)


def latest_mixing_recipe_versions(tenant):
    """Versi terbaru dari setiap resep Mixing aktif milik tenant."""
    if tenant is None:
        return []
    versions = (
        MixingRecipeVersion.objects.filter(
            recipe__tenant=tenant, recipe__is_active=True
        )
        .select_related("recipe")
        .prefetch_related("lines")
        .order_by("recipe__name", "-version", "-id")
    )
    latest = {}
    ordered = []
    for version in versions:
        if version.recipe_id in latest:
            continue
        latest[version.recipe_id] = version
        ordered.append(version)
    return ordered


def stage_material_candidates(tenant, stage):
    """Bahan kandidat resep bahan tahapan (filter fase produksi + aktif)."""
    if stage == StageMaterialRecipe.Stage.LOGGING:
        return logging_materials(tenant)
    if stage == StageMaterialRecipe.Stage.INOCULATION:
        return inoculation_support_materials(tenant)
    raise ValueError(f"Tahapan resep bahan tidak dikenal: {stage}.")


def latest_stage_recipe_versions(tenant, stage):
    """Versi terbaru dari setiap resep bahan tahapan aktif milik tenant."""
    if tenant is None:
        return []
    versions = (
        StageMaterialRecipeVersion.objects.filter(
            recipe__tenant=tenant,
            recipe__is_active=True,
            recipe__stage=stage,
        )
        .select_related("recipe")
        .prefetch_related("lines__material")
        .order_by("recipe__name", "-version", "-id")
    )
    latest = {}
    ordered = []
    for version in versions:
        if version.recipe_id in latest:
            continue
        latest[version.recipe_id] = version
        ordered.append(version)
    return ordered


def _validated_stage_recipe_version(recipe_version, tenant, stage):
    """Validasi referensi resep tahapan sebelum dipakai menghitung konsumsi."""
    if recipe_version is None:
        return None
    if not isinstance(recipe_version, StageMaterialRecipeVersion):
        raise TypeError("recipe_version harus instance StageMaterialRecipeVersion.")
    recipe = recipe_version.recipe
    if recipe.tenant_id != tenant.pk or recipe.stage != stage:
        stage_label = dict(StageMaterialRecipe.Stage.choices).get(stage, stage)
        raise ValueError(
            f"Resep {recipe.name} bukan resep {stage_label} tenant ini; "
            f"resep tersebut terdaftar untuk tahapan {recipe.get_stage_display()}."
        )
    if not recipe.is_active:
        raise ValueError(f"Resep {recipe.name} tidak aktif.")
    return recipe_version


def _stage_phase_kinds(stage):
    """Fase produksi + kind bahan yang valid untuk resep tahapan."""
    if stage == StageMaterialRecipe.Stage.LOGGING:
        return Material.ProductionPhase.LOGGING, LOGGING_KINDS
    if stage == StageMaterialRecipe.Stage.INOCULATION:
        return (
            Material.ProductionPhase.INOCULATION,
            INOCULATION_SUPPORT_KINDS,
        )
    raise ValueError(f"Tahapan resep bahan tidak dikenal: {stage}.")


@transaction.atomic
def create_stage_recipe(
    *,
    tenant,
    user=None,
    stage,
    name,
    standard_baglog_count,
    material_lines,
):
    """Simpan resep bahan tahapan beserta versi pertama dan takaran bahannya."""
    lock_tenant(tenant)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Nama resep wajib diisi.")
    if StageMaterialRecipe.objects.filter(
        tenant=tenant, stage=stage, name__iexact=clean_name
    ).exists():
        raise ValueError("Nama resep ini sudah digunakan pada tahapan ini.")
    standard_count = _positive_int(standard_baglog_count, "Jumlah baglog standar")
    phase, kinds = _stage_phase_kinds(stage)
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=phase,
        kinds=kinds,
        context=f"resep {stage}",
    )
    if not lines:
        raise ValueError("Tambahkan minimal satu bahan ke resep.")
    recipe = StageMaterialRecipe.objects.create(
        tenant=tenant, stage=stage, name=clean_name, created_by=user
    )
    version = StageMaterialRecipeVersion.objects.create(
        recipe=recipe,
        version=1,
        standard_baglog_count=standard_count,
        created_by=user,
    )
    for material, quantity in lines:
        StageMaterialRecipeLine.objects.create(
            version=version, material=material, quantity=quantity
        )
    return recipe


@transaction.atomic
def add_stage_recipe_version(*, recipe, user=None, standard_baglog_count, material_lines):
    """Tambah versi baru takaran untuk resep bahan tahapan."""
    tenant = recipe.tenant
    lock_tenant(tenant)
    standard_count = _positive_int(standard_baglog_count, "Jumlah baglog standar")
    phase, kinds = _stage_phase_kinds(recipe.stage)
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=phase,
        kinds=kinds,
        context=f"resep {recipe.stage}",
    )
    if not lines:
        raise ValueError("Tambahkan minimal satu bahan ke resep.")
    highest = recipe.versions.aggregate(result=Max("version"))["result"] or 0
    version = StageMaterialRecipeVersion.objects.create(
        recipe=recipe,
        version=highest + 1,
        standard_baglog_count=standard_count,
        created_by=user,
    )
    for material, quantity in lines:
        StageMaterialRecipeLine.objects.create(
            version=version, material=material, quantity=quantity
        )
    return version


def toggle_stage_recipe(*, recipe):
    """Aktif/nonaktifkan resep bahan tahapan."""
    recipe.is_active = not recipe.is_active
    recipe.save(update_fields=["is_active"])
    return recipe


def compute_stage_material_lines(version, baglog_count):
    """Ubah takaran resep tahapan menjadi konsumsi per jumlah baglog.

    Fungsi murni atas ``version.lines``: ``konsumsi = takaran × baglog /
    standard_baglog_count`` dikuantisasi 4 desimal ROUND_HALF_UP. Baris yang
    membulat ke 0 ditolak dengan pesan jelas (bukan dibuang diam-diam).
    """
    if not isinstance(version, StageMaterialRecipeVersion):
        raise TypeError("version harus instance StageMaterialRecipeVersion.")
    count = _positive_int(baglog_count, "Jumlah baglog")
    standard = int(version.standard_baglog_count)
    factor = Decimal(count) / Decimal(standard)
    quantum = Decimal("0.0001")
    prepared = []
    for line in version.lines.all():
        quantity = (line.quantity * factor).quantize(quantum, rounding=ROUND_HALF_UP)
        if quantity <= 0:
            raise ValueError(
                f"Takaran {line.material.name} membulat ke 0 untuk {count} baglog "
                f"dengan resep standar {standard}; sesuaikan resep atau catat manual."
            )
        prepared.append((line.material, quantity))
    return prepared


def logging_materials(tenant):
    return production_materials(tenant, Material.ProductionPhase.LOGGING, kinds=LOGGING_KINDS)


def sterilization_materials(tenant):
    return production_materials(
        tenant, Material.ProductionPhase.STERILIZATION, kinds=STERILIZATION_KINDS
    )


def bibit_products_queryset(tenant):
    """Katalog produk bibit aktif beserta material dan varietasnya."""
    return (
        BibitProduct.objects.filter(
            tenant=tenant,
            is_active=True,
            variety__is_active=True,
            variety__tenant=tenant,
            material__is_active=True,
        )
        .select_related("variety", "material", "material__unit", "material__balance")
        .order_by("variety__name", "filial", "id")
    )


def bibit_seed_materials(tenant):
    """Material F2 aktif yang boleh dipakai sebagai bibit pada Inokulasi Baglog."""
    if tenant is None:
        return Material.objects.none()
    return (
        Material.objects.filter(
            tenant=tenant,
            is_active=True,
            bibit_product__tenant=tenant,
            bibit_product__filial=BibitProduct.Filial.F2,
            bibit_product__is_active=True,
            bibit_product__variety__is_active=True,
            bibit_product__variety__tenant=tenant,
        )
        .select_related("unit", "balance", "bibit_product__variety")
        .order_by("name", "id")
    )


def bibit_input_materials(tenant, phase=None):
    """Bahan aktif Produksi Bibit (penggunaan Bibit/Keduanya), bukan produk bibit."""
    if tenant is None:
        return Material.objects.none()
    queryset = (
        Material.objects.filter(
            tenant=tenant,
            is_active=True,
            usage__in=BIBIT_USAGES,
            bibit_product__isnull=True,
        )
        .select_related("unit", "balance")
    )
    if phase:
        queryset = queryset.filter(
            production_phase__in=[phase, Material.ProductionPhase.ALL]
        )
    return queryset.order_by("name", "id")


def inoculation_seed_materials(tenant):
    return bibit_seed_materials(tenant)


def inoculation_support_materials(tenant):
    return production_materials(
        tenant, Material.ProductionPhase.INOCULATION, kinds=INOCULATION_SUPPORT_KINDS
    )


def _lock_material(tenant, material, *, phase, kinds, label):
    material_id = getattr(material, "pk", material)
    locked = (
        Material.objects.select_for_update(of=("self",))
        .filter(
            pk=material_id,
            tenant=tenant,
            is_active=True,
            kind__in=kinds,
            usage__in=BAGLOG_USAGES,
            production_phase__in=[phase, Material.ProductionPhase.ALL],
        )
        .first()
    )
    if locked is None:
        raise ValueError(f"Bahan {label} tidak tersedia untuk {phase_label(phase)} tenant ini.")
    return locked


def phase_label(phase):
    return dict(Material.ProductionPhase.choices).get(phase, phase)


def _prepare_material_lines(
    tenant,
    material_lines,
    *,
    phase,
    kinds,
    context,
    allow_duplicates=False,
):
    lines = list(material_lines)
    if not lines:
        return []
    seen = set()
    prepared = []
    for material, quantity in lines:
        locked = _lock_material(
            tenant,
            material,
            phase=phase,
            kinds=kinds,
            label=getattr(material, "name", str(material)),
        )
        if locked.pk in seen and not allow_duplicates:
            raise ValueError(f"Setiap bahan {context} hanya boleh dipilih satu kali.")
        seen.add(locked.pk)
        amount = _decimal(quantity, f"Jumlah bahan {locked.name}")
        if amount <= 0:
            raise ValueError(f"Jumlah bahan {locked.name} harus lebih besar dari nol.")
        prepared.append((locked, amount))
    prepared.sort(key=lambda item: item[0].pk)
    return prepared


def _stock_snapshots(tenant, lines, *, context):
    """Validasi saldo dan hitung snapshot biaya per baris bahan."""
    snapshots = []
    total = Decimal("0")
    for material, quantity in lines:
        balance, _ = MaterialBalance.objects.select_for_update(of=("self",)).get_or_create(
            material=material
        )
        if balance.on_hand < quantity:
            raise ValueError(
                f"Stok {material.name} tidak mencukupi. Tersedia {balance.on_hand} "
                f"{material.unit.name}."
            )
        unit_cost = balance.average_unit_cost if balance.on_hand > 0 else Decimal("0")
        line_cost = _money(quantity * unit_cost)
        total += line_cost
        snapshots.append((material, quantity, unit_cost, line_cost))
    return snapshots, _money(total)


def _aggregate_stock_check(lines):
    totals = {}
    materials = {}
    for material, quantity in lines:
        materials[material.pk] = material
        totals[material.pk] = totals.get(material.pk, Decimal("0")) + quantity
    for material_id, quantity in totals.items():
        material = materials[material_id]
        balance, _ = MaterialBalance.objects.select_for_update(of=("self",)).get_or_create(
            material=material
        )
        if balance.on_hand < quantity:
            raise ValueError(
                f"Stok {material.name} tidak mencukupi. Tersedia {balance.on_hand} "
                f"{material.unit.name}."
            )


def _consume(material, quantity, note, user, *, wip_key=None):
    return post_material_movement(
        tenant=material.tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=quantity,
        note=note,
        user=user,
        wip_key=wip_key,
    )


@transaction.atomic
def create_mixing_recipe(
    *,
    tenant,
    user=None,
    name,
    standard_baglog_count,
    reference_material,
    material_lines,
):
    """Simpan resep Mixing tenant beserta versi pertama dan takaran bahannya."""
    lock_tenant(tenant)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Nama resep wajib diisi.")
    if MixingRecipe.objects.filter(tenant=tenant, name__iexact=clean_name).exists():
        raise ValueError("Nama resep ini sudah digunakan pada tenant ini.")
    standard_count = _positive_int(standard_baglog_count, "Jumlah baglog standar")
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=Material.ProductionPhase.MIXING,
        kinds=MIXING_KINDS,
        context="resep Mixing",
    )
    if not lines:
        raise ValueError("Tambahkan minimal satu bahan ke resep.")
    try:
        reference_id = int(getattr(reference_material, "pk", reference_material))
    except (TypeError, ValueError):
        raise ValueError("Bahan acuan resep tidak valid.") from None
    locked_materials = {material.pk: material for material, _quantity in lines}
    locked_reference = locked_materials.get(reference_id)
    if locked_reference is None:
        raise ValueError("Bahan acuan harus termasuk dalam daftar bahan resep.")
    recipe = MixingRecipe.objects.create(
        tenant=tenant,
        name=clean_name,
        created_by=user,
    )
    version = MixingRecipeVersion.objects.create(
        recipe=recipe,
        version=1,
        standard_baglog_count=standard_count,
        reference_material=locked_reference,
        created_by=user,
    )
    for material, quantity in lines:
        MixingRecipeLine.objects.create(
            version=version,
            material=material,
            quantity=quantity,
        )
    return recipe


@transaction.atomic
def create_mixing_batch(
    *,
    tenant,
    user,
    process_date,
    material_lines,
    estimated_baglog_count=None,
    recipe_version_id=None,
    note="",
):
    """Catat batch Mixing, konsumsi bahan baku, dan snapshot biaya."""
    lock_tenant(tenant)
    version = None
    if recipe_version_id not in (None, ""):
        try:
            version_id = int(recipe_version_id)
        except (TypeError, ValueError):
            raise ValueError("Resep tidak tersedia untuk tenant aktif.") from None
        version = (
            MixingRecipeVersion.objects.select_for_update(of=("self",))
            .select_related("recipe", "reference_material")
            .filter(
                pk=version_id,
                recipe__tenant=tenant,
                recipe__is_active=True,
            )
            .first()
        )
        if version is None:
            raise ValueError("Resep tidak tersedia untuk tenant aktif.")
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=Material.ProductionPhase.MIXING,
        kinds=MIXING_KINDS,
        context="Mixing",
    )
    if not lines:
        raise ValueError("Tambahkan minimal satu bahan untuk batch Mixing.")
    if version is not None:
        recipe_lines = {
            line.material_id: line for line in version.lines.all()
        }
        reference = version.reference_material
        reference_line = recipe_lines.get(reference.pk)
        if reference_line is None:
            raise ValueError("Resep tidak memiliki takaran bahan acuan yang valid.")
        submitted = {material.pk: quantity for material, quantity in lines}
        if reference.pk not in submitted:
            raise ValueError("Bahan acuan resep wajib disertakan dalam pemakaian bahan.")
        if not any(material_id in submitted for material_id in recipe_lines):
            raise ValueError("Pemakaian bahan harus mengikuti resep yang dipilih.")
        estimate = (
            Decimal(version.standard_baglog_count)
            * submitted[reference.pk]
            / reference_line.quantity
        )
        estimated = max(
            1, int(estimate.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        )
    else:
        if estimated_baglog_count in (None, ""):
            raise ValueError("Isi estimasi jumlah baglog untuk mode manual.")
        estimated = _positive_int(estimated_baglog_count, "Estimasi jumlah baglog")
    snapshots, material_cost = _stock_snapshots(tenant, lines, context="Mixing")
    total_cost = material_cost
    batch = MixingBatch.objects.create(
        tenant=tenant,
        batch_number=_next_number(
            MixingBatch, "batch_number", "MX", tenant, process_date
        ),
        process_date=process_date,
        recipe_version=version,
        estimated_baglog_count=estimated,
        material_cost=material_cost,
        total_cost=total_cost,
        estimated_cost_per_baglog=_money(total_cost / Decimal(estimated)),
        note=(note or "").strip()[:240],
        created_by=user,
    )
    for material, quantity, unit_cost, line_cost in snapshots:
        MixingBatchMaterial.objects.create(
            batch=batch,
            material=material,
            quantity=quantity,
            unit_cost=unit_cost,
            line_cost=line_cost,
        )
        _consume(material, quantity, f"Pemakaian Mixing {batch.batch_number}", user)
    return batch


@transaction.atomic
def create_baglog_logging(
    *,
    tenant,
    user,
    process_date,
    mixing_batch_id,
    baglog_count,
    material_lines,
    note="",
    recipe_version=None,
):
    """Catat satu bagian Logging dari batch Mixing dan konsumsi bahan pendukungnya."""
    lock_tenant(tenant)
    month_start = process_date.replace(day=1)
    if ProductionOverheadPeriod.objects.filter(
        tenant=tenant,
        period=month_start,
        status=ProductionOverheadPeriod.Status.FINAL,
    ).exists():
        raise ValueError(
            f"Overhead bulan {process_date:%m/%Y} sudah ditutup; Logging baru "
            "tidak dapat dicatat pada bulan tersebut."
        )
    batch = (
        MixingBatch.objects.select_for_update(of=("self",))
        .filter(pk=mixing_batch_id, tenant=tenant)
        .first()
    )
    if batch is None:
        raise ValueError("Batch Mixing tidak tersedia untuk tenant aktif.")
    count = _positive_int(baglog_count, "Jumlah baglog Logging")
    recipe_version = _validated_stage_recipe_version(
        recipe_version, tenant, StageMaterialRecipe.Stage.LOGGING
    )
    existing = list(
        BaglogLogging.objects.select_for_update(of=("self",))
        .filter(tenant=tenant, mixing_batch=batch)
        .order_by("id")
    )
    allocated_count = sum(item.baglog_count for item in existing)
    remaining_count = batch.estimated_baglog_count - allocated_count
    if count > remaining_count:
        raise ValueError(
            f"Jumlah Logging melebihi sisa batch Mixing ({remaining_count} baglog)."
        )
    allocated_mixing_cost = sum(
        (item.mixing_cost for item in existing), Decimal("0")
    )
    remaining_mixing_cost = _money(batch.total_cost - allocated_mixing_cost)
    if count == remaining_count:
        mixing_cost = remaining_mixing_cost
    else:
        mixing_cost = _money(
            batch.total_cost * Decimal(count) / Decimal(batch.estimated_baglog_count)
        )
    if mixing_cost > remaining_mixing_cost:
        mixing_cost = remaining_mixing_cost
    if not material_lines and recipe_version is not None:
        material_lines = compute_stage_material_lines(recipe_version, count)
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=Material.ProductionPhase.LOGGING,
        kinds=LOGGING_KINDS,
        context="Logging",
    )
    snapshots, material_cost = _stock_snapshots(tenant, lines, context="Logging")
    total_cost = _money(mixing_cost + material_cost)
    record = BaglogLogging.objects.create(
        tenant=tenant,
        log_number=_next_number(BaglogLogging, "log_number", "LG", tenant, process_date),
        process_date=process_date,
        mixing_batch=batch,
        baglog_count=count,
        mixing_cost=mixing_cost,
        material_cost=material_cost,
        total_cost=total_cost,
        cost_per_baglog=_money(total_cost / Decimal(count)),
        note=(note or "").strip()[:240],
        recipe_version=recipe_version,
        created_by=user,
    )
    for material, quantity, unit_cost, line_cost in snapshots:
        BaglogLoggingMaterial.objects.create(
            logging=record,
            material=material,
            quantity=quantity,
            unit_cost=unit_cost,
            line_cost=line_cost,
        )
        _consume(material, quantity, f"Pemakaian Logging {record.log_number}", user)
    return record


def available_logging_queue(tenant, *, lock=False):
    """Saldo lot Logging yang belum masuk run Sterilisasi, urut FIFO."""
    records = BaglogLogging.objects.filter(tenant=tenant)
    if lock:
        records = records.select_for_update(of=("self",))
    records = records.prefetch_related("sterilization_inputs").order_by(
        "process_date", "id"
    )
    queue = []
    for record in records:
        consumed = sum(item.loaded_count for item in record.sterilization_inputs.all())
        remaining = record.baglog_count - consumed
        if remaining > 0:
            queue.append(
                {
                    "logging": record,
                    "remaining": remaining,
                    "cost_per_baglog": record.cost_per_baglog,
                }
            )
    return queue


def _select_inputs(queue, source_lines, *, queue_key, quantity_key, missing_message):
    available = {item[queue_key].pk: item for item in queue}
    selected = []
    seen = set()
    for line in source_lines:
        try:
            item_id = int(line[queue_key])
            quantity = _positive_int(line[quantity_key], "Jumlah lot")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Pilihan lot tidak valid.") from error
        if item_id in seen:
            raise ValueError("Lot yang sama tidak boleh dipilih lebih dari satu kali.")
        seen.add(item_id)
        item = available.get(item_id)
        if item is None:
            raise ValueError(missing_message)
        if quantity > item["remaining"]:
            raise ValueError(
                f"Jumlah lot {item[queue_key]} melebihi sisa {item['remaining']} baglog."
            )
        selected.append((item, quantity))
    return selected


@transaction.atomic
def create_sterilization_run(
    *,
    tenant,
    user,
    process_date,
    source_lines,
    reject_count,
    material_lines=(),
    note="",
):
    """Catat run Sterilisasi dari lot Logging, reject, dan konsumsi bahannya."""
    lock_tenant(tenant)
    queue = available_logging_queue(tenant, lock=True)
    selected = _select_inputs(
        queue,
        source_lines,
        queue_key="logging",
        quantity_key="loaded_count",
        missing_message="Lot Logging tidak tersedia untuk tenant ini atau saldonya sudah habis.",
    )
    if not selected:
        raise ValueError("Pilih minimal satu lot Logging untuk run Sterilisasi.")
    loaded_count = sum(quantity for _, quantity in selected)
    reject = _nonnegative_int(reject_count, "Jumlah reject")
    if reject >= loaded_count:
        raise ValueError(
            "Jumlah reject harus lebih kecil dari jumlah yang dimuat agar Lot Sterilisasi "
            "memiliki baglog baik."
        )
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=Material.ProductionPhase.STERILIZATION,
        kinds=STERILIZATION_KINDS,
        context="Sterilisasi",
    )
    snapshots, material_cost = _stock_snapshots(tenant, lines, context="Sterilisasi")
    quantities = [quantity for _, quantity in selected]
    unit_costs = [item["cost_per_baglog"] for item, _ in selected]
    totals = sterilization_cost(
        contribution_quantities=quantities,
        contribution_unit_costs=unit_costs,
        material_cost=material_cost,
        reject_count=reject,
    )
    reject_allocations = allocate_reject_proportionally(quantities, reject)
    input_costs = [
        _money(quantity * item["cost_per_baglog"])
        for item, quantity in selected
    ]
    input_costs[-1] += totals["input_cost"] - sum(input_costs, Decimal("0"))
    run = SterilizationRun.objects.create(
        tenant=tenant,
        run_number=_next_number(
            SterilizationRun, "run_number", "ST", tenant, process_date
        ),
        process_date=process_date,
        loaded_count=loaded_count,
        reject_count=totals["reject_count"],
        good_count=totals["good_count"],
        input_cost=totals["input_cost"],
        material_cost=totals["material_cost"],
        total_cost=totals["total_cost"],
        reject_memo=totals["reject_memo"],
        cost_per_baglog=totals["cost_per_baglog"],
        note=(note or "").strip()[:240],
        created_by=user,
    )
    for (item, quantity), reject_for_lot, input_cost in zip(
        selected, reject_allocations, input_costs, strict=True
    ):
        SterilizationInput.objects.create(
            run=run,
            logging=item["logging"],
            loaded_count=quantity,
            reject_count=reject_for_lot,
            good_count=quantity - reject_for_lot,
            source_cost_per_baglog=item["cost_per_baglog"],
            input_cost=input_cost,
        )
    for material, quantity, unit_cost, line_cost in snapshots:
        SterilizationRunMaterial.objects.create(
            run=run,
            material=material,
            quantity=quantity,
            unit_cost=unit_cost,
            line_cost=line_cost,
        )
        _consume(
            material, quantity, f"Pemakaian Sterilisasi {run.run_number}", user
        )
    return run


def available_sterilization_queue(tenant, *, lock=False):
    """Saldo lot Sterilisasi yang belum dipakai pada Inokulasi."""
    records = SterilizationRun.objects.filter(tenant=tenant)
    if lock:
        records = records.select_for_update(of=("self",))
    records = records.prefetch_related("inoculation_sources").order_by(
        "process_date", "id"
    )
    queue = []
    for record in records:
        used = sum(item.baglog_count for item in record.inoculation_sources.all())
        remaining = record.good_count - used
        if remaining > 0:
            queue.append(
                {
                    "run": record,
                    "remaining": remaining,
                    "cost_per_baglog": record.cost_per_baglog,
                }
            )
    return queue


@transaction.atomic
def create_inoculation_run(
    *,
    tenant,
    user,
    process_date,
    source_lines,
    allocations,
    material_lines=(),
    note="",
    recipe_version=None,
):
    """Catat Inokulasi: konsumsi lot Sterilisasi, bibit, dan bahan penunjang."""
    lock_tenant(tenant)
    recipe_version = _validated_stage_recipe_version(
        recipe_version, tenant, StageMaterialRecipe.Stage.INOCULATION
    )
    queue = available_sterilization_queue(tenant, lock=True)
    selected_sources = _select_inputs(
        queue,
        source_lines,
        queue_key="run",
        quantity_key="baglog_count",
        missing_message=(
            "Lot Sterilisasi tidak tersedia untuk tenant ini atau saldonya sudah habis."
        ),
    )
    if not selected_sources:
        raise ValueError("Pilih minimal satu lot Sterilisasi untuk Inokulasi.")
    total_sources = sum(quantity for _, quantity in selected_sources)

    allocation_rows = list(allocations)
    if not allocation_rows:
        raise ValueError("Tambahkan minimal satu alokasi jenis jamur.")
    normalized = []
    seen_varieties = set()
    for index, row in enumerate(allocation_rows, start=1):
        variety_id = row.get("variety_id")
        variety = Variety.objects.select_for_update(of=("self",)).filter(
            pk=variety_id, tenant=tenant, is_active=True
        ).first()
        if variety is None:
            raise ValueError(
                f"Alokasi {index}: jenis jamur tidak aktif atau bukan milik tenant ini."
            )
        if variety.pk in seen_varieties:
            raise ValueError("Jenis jamur hanya boleh dialokasikan satu kali.")
        seen_varieties.add(variety.pk)
        count = _positive_int(row.get("baglog_count"), "Jumlah baglog alokasi")
        reject = _nonnegative_int(row.get("reject_count"), "Jumlah reject alokasi")
        if reject >= count:
            raise ValueError(
                f"Alokasi {variety.name} harus memiliki baglog baik; reject lebih kecil "
                "dari jumlah alokasi."
            )
        seed_id = getattr(row.get("seed_material_id"), "pk", row.get("seed_material_id"))
        seed = (
            Material.objects.select_for_update(of=("self",))
            .select_related("bibit_product", "bibit_product__variety", "unit")
            .filter(
                pk=seed_id,
                tenant=tenant,
                is_active=True,
                bibit_product__tenant=tenant,
                bibit_product__filial=BibitProduct.Filial.F2,
                bibit_product__is_active=True,
                bibit_product__variety_id=variety.pk,
                bibit_product__variety__is_active=True,
                bibit_product__variety__tenant=tenant,
            )
            .first()
        )
        if seed is None:
            raise ValueError(
                f"Alokasi {variety.name}: bibit harus Bibit F2 aktif dari varietas "
                "yang sama; F0/F1 atau bibit varietas lain tidak boleh dipakai di "
                "Inokulasi Baglog."
            )
        seed_quantity = _decimal(row.get("seed_quantity"), "Jumlah bibit")
        if seed_quantity <= 0:
            raise ValueError(
                f"Alokasi {variety.name}: jumlah bibit harus lebih besar dari nol."
            )
        balance, _ = MaterialBalance.objects.select_for_update(of=("self",)).get_or_create(
            material=seed
        )
        seed_unit_cost = (
            balance.average_unit_cost if balance.on_hand > 0 else seed.unit_price
        )
        seed_cost = _money(seed_quantity * seed_unit_cost)
        normalized.append(
            {
                "variety": variety,
                "baglog_count": count,
                "reject_count": reject,
                "seed": seed,
                "seed_quantity": seed_quantity,
                "seed_unit_cost": seed_unit_cost,
                "seed_cost": seed_cost,
            }
        )
    total_allocated = sum(row["baglog_count"] for row in normalized)
    if total_allocated != total_sources:
        raise ValueError(
            f"Total alokasi {total_allocated} harus sama dengan jumlah lot sumber "
            f"{total_sources} baglog."
        )

    if not material_lines and recipe_version is not None:
        material_lines = compute_stage_material_lines(recipe_version, total_allocated)
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=Material.ProductionPhase.INOCULATION,
        kinds=INOCULATION_SUPPORT_KINDS,
        context="Inokulasi",
    )
    _aggregate_stock_check(
        [(row["seed"], row["seed_quantity"]) for row in normalized] + lines
    )
    shared_snapshots = []
    shared_cost = Decimal("0")
    for material, quantity in lines:
        balance = MaterialBalance.objects.get(material=material)
        unit_cost = balance.average_unit_cost if balance.on_hand > 0 else material.unit_price
        line_cost = _money(quantity * unit_cost)
        shared_cost += line_cost
        shared_snapshots.append((material, quantity, unit_cost, line_cost))
    shared_cost = _money(shared_cost)

    weighted = weighted_source_unit_cost(
        [
            {"quantity": quantity, "unit_cost": item["cost_per_baglog"]}
            for item, quantity in selected_sources
        ]
    )
    source_snapshots = []
    for item, quantity in selected_sources:
        source_cost = _money(quantity * item["cost_per_baglog"])
        source_snapshots.append((item["run"], quantity, item["cost_per_baglog"], source_cost))
    total_source_cost = _money(sum(row[3] for row in source_snapshots))

    cost_rows = inoculation_costs(
        source_unit_cost=weighted["unit_cost"],
        allocations=[
            {
                "input_count": row["baglog_count"],
                "reject_count": row["reject_count"],
                "seed_cost": row["seed_cost"],
            }
            for row in normalized
        ],
        shared_material_cost=shared_cost,
        source_total_cost=total_source_cost,
    )
    total_reject = sum(row["reject_count"] for row in normalized)
    run = InoculationRun.objects.create(
        tenant=tenant,
        run_number=_next_number(
            InoculationRun, "run_number", "IN", tenant, process_date
        ),
        process_date=process_date,
        baglog_count=total_allocated,
        reject_count=total_reject,
        good_count=total_allocated - total_reject,
        source_cost=total_source_cost,
        seed_cost=_money(sum(row["seed_cost"] for row in normalized)),
        material_cost=shared_cost,
        total_cost=_money(sum(row["total_cost"] for row in cost_rows)),
        reject_memo=_money(sum(row["reject_memo"] for row in cost_rows)),
        note=(note or "").strip()[:240],
        recipe_version=recipe_version,
        created_by=user,
    )
    for source, quantity, cost_per_baglog, source_cost in source_snapshots:
        InoculationRunSource.objects.create(
            run=run,
            sterilization_run=source,
            baglog_count=quantity,
            cost_per_baglog=cost_per_baglog,
            source_cost=source_cost,
        )
    for row, costs in zip(normalized, cost_rows, strict=True):
        allocation = InoculationAllocation.objects.create(
            run=run,
            variety=row["variety"],
            baglog_count=row["baglog_count"],
            reject_count=row["reject_count"],
            good_count=costs["good_count"],
            seed_material=row["seed"],
            seed_quantity=row["seed_quantity"],
            seed_unit_cost=row["seed_unit_cost"],
            seed_cost=row["seed_cost"],
            source_cost=costs["source_cost"],
            material_cost=costs["shared_material_cost"],
            total_cost=costs["total_cost"],
            reject_memo=costs["reject_memo"],
            cost_per_baglog=costs["cost_per_baglog"],
        )
        lot_number = f"BGL-{process_date:%Y%m%d}-{allocation.pk:05d}"
        InoculationAllocation.objects.filter(pk=allocation.pk).update(lot_number=lot_number)
        allocation.lot_number = lot_number
        _consume(
            row["seed"],
            row["seed_quantity"],
            f"Bibit Inokulasi {run.run_number} · {row['variety'].name}",
            user,
        )
    for material, quantity, unit_cost, line_cost in shared_snapshots:
        InoculationRunMaterial.objects.create(
            run=run,
            material=material,
            quantity=quantity,
            unit_cost=unit_cost,
            line_cost=line_cost,
        )
        _consume(
            material, quantity, f"Bahan pendukung Inokulasi {run.run_number}", user
        )
    return run


def production_metrics(tenant):
    """Ringkasan singkat produksi baglog untuk halaman ringkasan dan dashboard."""
    mixing_count = MixingBatch.objects.filter(tenant=tenant).count()
    logging_count = BaglogLogging.objects.filter(tenant=tenant).count()
    sterilization_count = SterilizationRun.objects.filter(tenant=tenant).count()
    inoculation_count = InoculationRun.objects.filter(tenant=tenant).count()
    good_aggregate = InoculationAllocation.objects.filter(run__tenant=tenant).aggregate(
        total=Sum("good_count")
    )["total"] or 0
    source_remaining = sum(
        item["remaining"] for item in available_sterilization_queue(tenant)
    )
    logging_remaining = sum(item["remaining"] for item in available_logging_queue(tenant))
    return {
        "mixing_count": mixing_count,
        "logging_count": logging_count,
        "sterilization_count": sterilization_count,
        "inoculation_count": inoculation_count,
        "good_baglog_total": good_aggregate,
        "logging_remaining": logging_remaining,
        "sterilization_remaining": source_remaining,
    }


def variety_options(tenant):
    return Variety.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")


def validate_variety_code(tenant, code, *, exclude_pk=None):
    code = (code or "").strip().lower()
    if not code:
        raise ValidationError("Kode jenis jamur wajib diisi.")
    duplicate = Variety.objects.filter(tenant=tenant, code__iexact=code)
    if exclude_pk:
        duplicate = duplicate.exclude(pk=exclude_pk)
    if duplicate.exists():
        raise ValidationError("Kode jenis jamur sudah dipakai pada tenant ini.")
    return code


# ===== Produksi Bibit =====

BIBIT_FILIALS = (
    BibitProduct.Filial.F0,
    BibitProduct.Filial.F1,
    BibitProduct.Filial.F2,
)
BIBIT_LINE_PHASES = (
    Material.ProductionPhase.MIXING,
    Material.ProductionPhase.LOGGING,
    Material.ProductionPhase.STERILIZATION,
    Material.ProductionPhase.INOCULATION,
)


@transaction.atomic
def ensure_bibit_products(variety):
    """Siapkan katalog F0/F1/F2 dan material Botol untuk satu varietas."""
    tenant = variety.tenant
    units = ensure_default_units(tenant)
    botol = units["botol"]
    products = []
    for filial in BIBIT_FILIALS:
        existing = (
            BibitProduct.objects.filter(
                tenant=tenant, variety=variety, filial=filial
            )
            .select_related("material")
            .first()
        )
        if existing is not None:
            MaterialBalance.objects.get_or_create(material=existing.material)
            products.append(existing)
            continue
        name = f"Bibit {variety.name} {filial}"
        material = Material.objects.filter(tenant=tenant, name__iexact=name).first()
        if material is None:
            material = Material.objects.create(
                tenant=tenant,
                name=name,
                kind=Material.Kind.OTHER,
                usage=Material.Usage.BIBIT,
                production_phase=Material.ProductionPhase.INOCULATION,
                unit=botol,
                minimum_stock=Decimal("0"),
                unit_price=Decimal("0"),
                is_active=True,
            )
        MaterialBalance.objects.get_or_create(material=material)
        product, _ = BibitProduct.objects.get_or_create(
            tenant=tenant,
            variety=variety,
            filial=filial,
            defaults={"material": material, "is_active": variety.is_active},
        )
        products.append(product)
    return products


def ensure_all_bibit_products(tenant=None):
    """Backfill katalog bibit untuk seluruh varietas yang sudah ada."""
    varieties = Variety.objects.all()
    if tenant is not None:
        varieties = varieties.filter(tenant=tenant)
    for variety in varieties.order_by("tenant_id", "id"):
        ensure_bibit_products(variety)


def _resolve_bibit_variety(tenant, variety_id=None, variety=None):
    pk = getattr(variety, "pk", None) or variety_id
    found = (
        Variety.objects.select_for_update(of=("self",))
        .filter(pk=pk, tenant=tenant, is_active=True)
        .first()
    )
    if found is None:
        raise ValueError("Jenis jamur tidak aktif atau bukan milik tenant ini.")
    return found


def _resolve_bibit_products(tenant, variety, target_filial, *, lock=False):
    target = str(target_filial or "")
    if target not in {
        BibitProduct.Filial.F1,
        BibitProduct.Filial.F2,
    }:
        raise ValueError(
            "Target filial Produksi Bibit hanya F1 atau F2; F0 tidak diproduksi."
        )
    source_filial = (
        BibitProduct.Filial.F0
        if target == BibitProduct.Filial.F1
        else BibitProduct.Filial.F1
    )
    ensure_bibit_products(variety)

    def _get(filial):
        queryset = (
            BibitProduct.objects.select_related(
                "material", "material__unit", "variety"
            )
            .filter(
                tenant=tenant,
                variety=variety,
                filial=filial,
                is_active=True,
                variety__is_active=True,
                material__is_active=True,
            )
        )
        if lock:
            queryset = queryset.select_for_update(of=("self",))
        product = queryset.first()
        if product is None:
            raise ValueError(
                f"Produk bibit {filial} untuk {variety.name} tidak aktif atau belum tersedia."
            )
        return product

    return _get(source_filial), _get(target)


def _normalize_bibit_phase(phase):
    value = str(phase or "").strip().lower()
    if value in BIBIT_LINE_PHASES:
        return value
    return ""


def _prepare_bibit_lines(tenant, material_lines):
    lines = list(material_lines or [])
    if not lines:
        return []
    prepared = []
    seen = set()
    for row in lines:
        if isinstance(row, dict):
            material_ref = row.get("material") or row.get("material_id")
            quantity = row.get("quantity", row.get("qty"))
            phase_value = row.get("phase")
        else:
            try:
                parts = list(row)
            except TypeError:
                raise ValueError("Baris bahan Produksi Bibit tidak valid.") from None
            if len(parts) < 2:
                raise ValueError("Baris bahan Produksi Bibit tidak valid.")
            material_ref = parts[0]
            quantity = parts[1]
            phase_value = parts[2] if len(parts) >= 3 else None

        material_id = getattr(material_ref, "pk", material_ref)
        if not phase_value:
            material_hint = getattr(material_ref, "production_phase", "")
            phase_value = (
                material_hint if material_hint in BIBIT_LINE_PHASES else Material.ProductionPhase.MIXING
            )
        phase = _normalize_bibit_phase(phase_value)
        if not phase:
            raise ValueError(
                "Fase bahan Produksi Bibit harus Mixing, Logging, Sterilisasi, atau Inokulasi."
            )

        locked = (
            Material.objects.select_for_update(of=("self",))
            .select_related("unit", "balance")
            .filter(
                pk=material_id,
                tenant=tenant,
                is_active=True,
                usage__in=BIBIT_USAGES,
                production_phase__in=[phase, Material.ProductionPhase.ALL],
                bibit_product__isnull=True,
            )
            .first()
        )
        if locked is None:
            raise ValueError(
                f"Bahan {getattr(material_ref, 'name', material_id)} tidak tersedia "
                f"untuk Produksi Bibit fase {phase_label(phase)} tenant ini."
            )
        if locked.pk in seen:
            raise ValueError("Setiap bahan Produksi Bibit hanya boleh dipilih satu kali.")
        seen.add(locked.pk)
        amount = _decimal(quantity, f"Jumlah bahan {locked.name}")
        if amount <= 0:
            raise ValueError(f"Jumlah bahan {locked.name} harus lebih besar dari nol.")
        prepared.append((locked, phase, amount))
    return prepared


def _validate_bibit_rejects(
    bottle_count, reject_sterilization, reject_inoculation, reject_incubation
):
    bottle_count = _positive_int(bottle_count, "Jumlah botol")
    rejects = (
        _nonnegative_int(reject_sterilization, "Reject Sterilisasi"),
        _nonnegative_int(reject_inoculation, "Reject Inokulasi"),
        _nonnegative_int(reject_incubation, "Reject Inkubasi"),
    )
    if sum(rejects) > bottle_count:
        raise ValueError(
            "Total reject tidak boleh melebihi jumlah botol; bibit baik minimal nol."
        )
    return bottle_count, rejects


def _normalize_bibit_source_quantity(value):
    amount = _decimal(value, "Jumlah bibit induk")
    if amount <= 0:
        raise ValueError("Jumlah bibit induk harus lebih besar dari nol.")
    return amount


def active_bibit_recipes(tenant):
    return (
        BibitRecipe.objects.filter(tenant=tenant, is_active=True)
        .prefetch_related("lines__material__unit")
        .order_by("name", "id")
    )


@transaction.atomic
def create_bibit_recipe(*, tenant, user=None, name, material_lines):
    """Simpan satu resep Persiapan Bahan Produksi Bibit."""
    lock_tenant(tenant)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Nama resep bibit wajib diisi.")
    if BibitRecipe.objects.filter(tenant=tenant, name__iexact=clean_name).exists():
        raise ValueError("Nama resep bibit sudah digunakan pada tenant ini.")
    prepared = _prepare_bibit_lines(tenant, material_lines)
    if not prepared:
        raise ValueError("Tambahkan minimal satu bahan pada resep Persiapan Bahan.")
    recipe = BibitRecipe.objects.create(tenant=tenant, name=clean_name, created_by=user)
    for material, phase, quantity in prepared:
        BibitRecipeLine.objects.create(
            recipe=recipe, material=material, phase=phase, quantity=quantity
        )
    return recipe


@transaction.atomic
def toggle_bibit_recipe(*, tenant, recipe_id):
    recipe = BibitRecipe.objects.select_for_update().filter(
        pk=recipe_id, tenant=tenant
    ).first()
    if recipe is None:
        raise ValueError("Resep Produksi Bibit tidak ditemukan pada tenant aktif.")
    recipe.is_active = not recipe.is_active
    recipe.save(update_fields=["is_active"])
    return recipe


def _resolve_bibit_recipe(tenant, recipe_id):
    recipe = (
        BibitRecipe.objects.filter(pk=recipe_id, tenant=tenant, is_active=True)
        .prefetch_related("lines")
        .first()
    )
    if recipe is None:
        raise ValueError("Pilih resep Produksi Bibit yang aktif pada tenant ini.")
    rows = [(line.material_id, line.quantity, line.phase) for line in recipe.lines.all()]
    prepared = _prepare_bibit_lines(tenant, rows)
    if not prepared:
        raise ValueError("Resep Produksi Bibit belum memiliki bahan.")
    return recipe, prepared


@transaction.atomic
def create_bibit_batch(
    *,
    tenant,
    user=None,
    process_date=None,
    variety_id=None,
    variety=None,
    target_filial=None,
    filial=None,
    source_quantity=None,
    parent_quantity=None,
    bottle_count=None,
    material_lines=(),
    recipe_id=None,
    note="",
    reject_sterilization=0,
    reject_inoculation=0,
    reject_incubation=0,
):
    """Buat draft batch Produksi Bibit tanpa mengubah stok atau jurnal."""
    lock_tenant(tenant)
    variety = _resolve_bibit_variety(tenant, variety_id=variety_id, variety=variety)
    target = target_filial or filial
    source_product, output_product = _resolve_bibit_products(
        tenant, variety, target, lock=True
    )
    source_qty = _normalize_bibit_source_quantity(
        source_quantity if source_quantity is not None else parent_quantity
    )
    bottles, rejects = _validate_bibit_rejects(
        bottle_count, reject_sterilization, reject_inoculation, reject_incubation
    )
    process_date = process_date or timezone.localdate()
    if recipe_id not in (None, ""):
        recipe, prepared = _resolve_bibit_recipe(tenant, recipe_id)
    else:
        prepared = _prepare_bibit_lines(tenant, material_lines)
        batch_number = _next_number(
            BibitBatch, "batch_number", "BB", tenant, process_date
        )
        recipe = BibitRecipe.objects.create(
            tenant=tenant,
            name="Resep batch " + batch_number + " " + uuid.uuid4().hex[:8],
            is_active=False,
            created_by=None,
        )
        for material, phase, quantity in prepared:
            BibitRecipeLine.objects.create(
                recipe=recipe, material=material, phase=phase, quantity=quantity
            )
    batch = BibitBatch.objects.create(
        tenant=tenant,
        batch_number=_next_number(
            BibitBatch, "batch_number", "BB", tenant, process_date
        ),
        process_date=process_date,
        variety=variety,
        recipe=recipe,
        target_filial=str(target),
        source_product=source_product,
        output_product=output_product,
        status=BibitBatch.Status.DRAFT,
        bottle_count=bottles,
        source_quantity=source_qty,
        reject_sterilization=rejects[0],
        reject_inoculation=rejects[1],
        reject_incubation=rejects[2],
        note=(note or "").strip()[:240],
        created_by=user,
    )
    for material, phase, quantity in prepared:
        BibitBatchMaterial.objects.create(
            batch=batch,
            phase=phase,
            material=material,
            quantity=quantity,
            unit_cost=Decimal("0"),
            line_cost=Decimal("0"),
        )
    return batch


@transaction.atomic
def update_bibit_batch(
    *,
    tenant,
    user=None,
    batch_id=None,
    batch=None,
    process_date=None,
    variety_id=None,
    variety=None,
    target_filial=None,
    filial=None,
    source_quantity=None,
    parent_quantity=None,
    bottle_count=None,
    material_lines=None,
    recipe_id=None,
    note=None,
    reject_sterilization=None,
    reject_inoculation=None,
    reject_incubation=None,
):
    """Ubah batch: bebas saat Draft; saat Berjalan hanya tanggal dan catatan."""
    pk = getattr(batch, "pk", None) or batch_id
    current = (
        BibitBatch.objects.select_for_update(of=("self",))
        .select_related("variety", "source_product", "output_product")
        .filter(pk=pk, tenant=tenant)
        .first()
    )
    if current is None:
        raise ValueError("Batch Produksi Bibit tidak ditemukan pada tenant aktif.")
    if current.status == BibitBatch.Status.RUNNING:
        locked_fields = {
            "variety": variety_id is not None or variety is not None,
            "target_filial": (target_filial or filial) is not None,
            "source_quantity": source_quantity is not None or parent_quantity is not None,
            "bottle_count": bottle_count is not None,
            "material_lines": material_lines is not None or recipe_id is not None,
        }
        if any(locked_fields.values()):
            raise ValueError(
                "Bahan, jumlah botol, induk, dan biaya terkunci setelah batch berjalan."
            )
        requested_rejects = (reject_sterilization, reject_inoculation, reject_incubation)
        current_rejects = (
            current.reject_sterilization,
            current.reject_inoculation,
            current.reject_incubation,
        )
        if any(
            value is not None and int(value) != existing
            for value, existing in zip(requested_rejects, current_rejects, strict=True)
        ):
            raise ValueError("Reject bersifat permanen; catat setiap kejadian melalui ledger reject.")
        if process_date is not None:
            current.process_date = process_date
        if note is not None:
            current.note = note.strip()[:240]
        current.save()
        return current
    if current.status != BibitBatch.Status.DRAFT:
        raise ValueError("Batch yang sudah selesai atau dibatalkan tidak dapat diubah.")

    target = target_filial or filial or current.target_filial
    new_variety = current.variety
    if variety_id is not None or variety is not None:
        new_variety = _resolve_bibit_variety(
            tenant, variety_id=variety_id, variety=variety
        )
    source_product, output_product = _resolve_bibit_products(
        tenant, new_variety, target, lock=True
    )
    source_qty = (
        _normalize_bibit_source_quantity(
            source_quantity if source_quantity is not None else parent_quantity
        )
        if (source_quantity is not None or parent_quantity is not None)
        else current.source_quantity
    )
    bottles, rejects = _validate_bibit_rejects(
        current.bottle_count if bottle_count is None else bottle_count,
        current.reject_sterilization
        if reject_sterilization is None
        else reject_sterilization,
        current.reject_inoculation
        if reject_inoculation is None
        else reject_inoculation,
        current.reject_incubation
        if reject_incubation is None
        else reject_incubation,
    )
    prepared = None
    new_recipe = current.recipe
    if recipe_id not in (None, ""):
        new_recipe, prepared = _resolve_bibit_recipe(tenant, recipe_id)
    elif material_lines is not None:
        prepared = _prepare_bibit_lines(tenant, material_lines)
    current.process_date = process_date or current.process_date
    current.variety = new_variety
    current.recipe = new_recipe
    current.target_filial = str(target)
    current.source_product = source_product
    current.output_product = output_product
    current.bottle_count = bottles
    current.source_quantity = source_qty
    current.reject_sterilization, current.reject_inoculation, current.reject_incubation = rejects
    if note is not None:
        current.note = note.strip()[:240]
    current.save()
    if prepared is not None:
        current.materials.all().delete()
        for material, phase, quantity in prepared:
            BibitBatchMaterial.objects.create(
                batch=current,
                phase=phase,
                material=material,
                quantity=quantity,
                unit_cost=Decimal("0"),
                line_cost=Decimal("0"),
            )
    return current


@transaction.atomic
def delete_bibit_batch(*, tenant, batch_id=None, batch=None):
    """Hapus draft batch Produksi Bibit; stok dan jurnal belum terbentuk."""
    pk = getattr(batch, "pk", None) or batch_id
    current = (
        BibitBatch.objects.select_for_update(of=("self",))
        .filter(pk=pk, tenant=tenant)
        .first()
    )
    if current is None:
        raise ValueError("Batch Produksi Bibit tidak ditemukan pada tenant aktif.")
    if current.status != BibitBatch.Status.DRAFT:
        raise ValueError("Hanya batch berstatus Draft yang dapat dihapus.")
    current.delete()


@transaction.atomic
def start_bibit_batch(*, tenant, user=None, batch_id=None, batch=None, incubation_start=None):
    """Mulai batch: konsumsi bahan + bibit induk ke WIP_BIBIT secara atomik."""
    batch_pk = getattr(batch, "pk", None) or batch_id
    current = (
        BibitBatch.objects.select_for_update(of=("self",))
        .select_related("variety", "source_product", "output_product")
        .filter(pk=batch_pk, tenant=tenant)
        .first()
    )
    if current is None:
        raise ValueError("Batch Produksi Bibit tidak ditemukan pada tenant aktif.")
    if current.status != BibitBatch.Status.DRAFT:
        raise ValueError("Hanya batch berstatus Draft yang dapat mulai berjalan.")
    lock_tenant(tenant)
    variety = (
        Variety.objects.select_for_update(of=("self",))
        .filter(pk=current.variety_id, tenant=tenant, is_active=True)
        .first()
    )
    if variety is None:
        raise ValueError("Jenis jamur batch tidak aktif atau bukan milik tenant ini.")
    source_product, output_product = _resolve_bibit_products(
        tenant, variety, current.target_filial, lock=True
    )
    source_qty = _normalize_bibit_source_quantity(current.source_quantity)
    lines = list(
        current.materials.select_related("material", "material__unit").order_by("id")
    )
    supplemental = []
    seen = set()
    for line in lines:
        locked = (
            Material.objects.select_for_update(of=("self",))
            .select_related("unit", "balance")
            .filter(
                pk=line.material_id,
                tenant=tenant,
                is_active=True,
                usage__in=BIBIT_USAGES,
                production_phase__in=[line.phase, Material.ProductionPhase.ALL],
                bibit_product__isnull=True,
            )
            .first()
        )
        if locked is None:
            raise ValueError(
                f"Bahan {line.material.name} tidak tersedia untuk Produksi Bibit."
            )
        if locked.pk in seen:
            raise ValueError("Setiap bahan Produksi Bibit hanya boleh dipilih satu kali.")
        seen.add(locked.pk)
        supplemental.append((line, locked, line.quantity))

    consume_lines = [(source_product.material, source_qty)] + [
        (material, quantity) for _, material, quantity in supplemental
    ]
    snapshots, _ = _stock_snapshots(tenant, consume_lines, context="Produksi Bibit")
    source_material, source_quantity, source_unit_cost, source_cost = snapshots[0]
    source_movement = _consume(
        source_material,
        source_quantity,
        f"Bibit induk Produksi Bibit {current.batch_number}",
        user,
        wip_key="WIP_BIBIT",
    )
    BibitBatchMaterial.objects.create(
        batch=current,
        phase=Material.ProductionPhase.INOCULATION,
        material=source_material,
        quantity=source_quantity,
        unit_cost=source_unit_cost,
        line_cost=source_cost,
        movement=source_movement,
    )
    material_cost = Decimal("0")
    for (line, locked, quantity), snapshot in zip(
        supplemental, snapshots[1:], strict=True
    ):
        _, _, unit_cost, line_cost = snapshot
        movement = _consume(
            locked,
            quantity,
            f"Pemakaian Produksi Bibit {current.batch_number} · {phase_label(line.phase)}",
            user,
            wip_key="WIP_BIBIT",
        )
        line.unit_cost = unit_cost
        line.line_cost = line_cost
        line.movement = movement
        line.save(update_fields=["unit_cost", "line_cost", "movement"])
        material_cost += line_cost
    material_cost = _money(material_cost)
    current.source_product = source_product
    current.output_product = output_product
    current.source_quantity = source_qty
    current.source_cost = source_cost
    current.material_cost = material_cost
    current.total_cost = _money(source_cost + material_cost)
    current.status = BibitBatch.Status.RUNNING
    current.started_at = timezone.now()
    current.incubation_start = incubation_start or timezone.localdate()
    current.incubation_end = None
    current.started_by = user
    current.save()
    return current



@transaction.atomic
def record_bibit_reject(*, tenant, batch_id, stage, quantity, user=None, reason=""):
    """Append a permanent reject event and update the batch's stage counter."""
    lock_tenant(tenant)
    batch = BibitBatch.objects.select_for_update(of=("self",)).filter(pk=batch_id, tenant=tenant).first()
    if batch is None:
        raise ValueError("Batch Produksi Bibit tidak ditemukan pada tenant aktif.")
    if batch.status != BibitBatch.Status.RUNNING:
        raise ValueError("Reject hanya dapat dicatat pada batch yang sedang berjalan.")
    stage_fields = {
        BibitRejectEntry.Stage.STERILIZATION: "reject_sterilization",
        BibitRejectEntry.Stage.INOCULATION: "reject_inoculation",
        BibitRejectEntry.Stage.INCUBATION: "reject_incubation",
    }
    field = stage_fields.get(stage)
    if field is None:
        raise ValueError("Tahap reject tidak valid.")
    qty = _positive_int(quantity, "Jumlah reject")
    if batch.total_reject + qty > batch.bottle_count:
        raise ValueError("Total reject seluruh tahap tidak boleh melebihi jumlah botol batch.")
    entry = BibitRejectEntry.objects.create(
        tenant=tenant, batch=batch, stage=stage, quantity=qty,
        recorded_by=user, reason=(reason or "").strip()[:240],
    )
    setattr(batch, field, getattr(batch, field) + qty)
    batch.save(update_fields=[field, "updated_at"])
    return entry


@transaction.atomic
def complete_bibit_batch(
    *,
    tenant,
    user=None,
    batch_id=None,
    batch=None,
    reject_sterilization=None,
    reject_inoculation=None,
    reject_incubation=None,
    note=None,
    incubation_end=None,
):
    """Selesaikan Inkubasi: output bibit baik atau write-off bila bibit baik nol."""
    from finance.posting import post_bibit_write_off

    batch_pk = getattr(batch, "pk", None) or batch_id
    current = (
        BibitBatch.objects.select_for_update(of=("self",))
        .select_related("variety", "source_product", "output_product")
        .filter(pk=batch_pk, tenant=tenant)
        .first()
    )
    if current is None:
        raise ValueError("Batch Produksi Bibit tidak ditemukan pada tenant aktif.")
    if current.status != BibitBatch.Status.RUNNING:
        raise ValueError("Hanya batch berstatus Berjalan yang dapat diselesaikan.")
    incubation_start = current.incubation_start or (
        current.started_at.date() if current.started_at else current.process_date
    )
    end_date = incubation_end or timezone.localdate()
    if end_date < incubation_start:
        raise ValueError("Tanggal selesai inkubasi tidak boleh sebelum tanggal mulai.")
    requested_rejects = (reject_sterilization, reject_inoculation, reject_incubation)
    current_rejects = (
        current.reject_sterilization,
        current.reject_inoculation,
        current.reject_incubation,
    )
    if any(
        value is not None and int(value) != existing
        for value, existing in zip(requested_rejects, current_rejects, strict=True)
    ):
        raise ValueError("Reject bersifat permanen; catat setiap kejadian melalui ledger reject.")
    bottle_count = current.bottle_count
    if note is not None:
        current.note = note.strip()[:240]
    total_reject = current.total_reject
    good_count = bottle_count - total_reject
    total_cost = _money(current.total_cost)
    now = timezone.now()
    if good_count == 0:
        journal = post_bibit_write_off(
            tenant=tenant,
            batch_id=current.pk,
            batch_number=current.batch_number,
            date_value=timezone.localdate(now),
            total=total_cost,
            reason="Tidak ada bibit baik",
            source_type="bibit_batch_writeoff",
            user=user,
        )
        current.cost_per_bottle = Decimal("0")
        current.reject_memo = total_cost
        current.write_off_value = total_cost
        current.write_off_journal = journal
        current.output_movement = None
    else:
        if (
            current.output_product.variety_id != current.variety_id
            or current.output_product.filial != current.target_filial
            or not current.output_product.is_active
        ):
            raise ValueError("Produk hasil batch tidak sesuai dengan target filial.")
        hpp = _money(total_cost / Decimal(good_count))
        output_material = current.output_product.material
        movement = post_material_movement(
            tenant=tenant,
            material_id=output_material.pk,
            kind=MaterialMovement.Kind.PRODUCTION_IN,
            quantity=Decimal(good_count),
            unit_cost=hpp,
            note=f"Hasil Produksi Bibit {current.batch_number}",
            user=user,
            wip_key="WIP_BIBIT",
        )
        current.cost_per_bottle = hpp
        current.reject_memo = _money(Decimal(total_reject) * hpp)
        current.write_off_value = Decimal("0")
        current.write_off_journal = None
        current.output_movement = movement
    current.status = BibitBatch.Status.COMPLETED
    current.incubation_start = incubation_start
    current.incubation_end = end_date
    current.completed_at = now
    current.completed_by = user
    current.save()
    return current


@transaction.atomic
def cancel_bibit_batch(
    *,
    tenant,
    user=None,
    batch_id=None,
    batch=None,
    reason,
    date_value=None,
):
    """Batalkan batch Berjalan dengan write-off WIP; bahan tidak dikembalikan."""
    from finance.posting import post_bibit_write_off

    batch_pk = getattr(batch, "pk", None) or batch_id
    current = (
        BibitBatch.objects.select_for_update(of=("self",))
        .filter(pk=batch_pk, tenant=tenant)
        .first()
    )
    if current is None:
        raise ValueError("Batch Produksi Bibit tidak ditemukan pada tenant aktif.")
    if current.status != BibitBatch.Status.RUNNING:
        raise ValueError("Hanya batch berstatus Berjalan yang dapat dibatalkan.")
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("Alasan pembatalan wajib diisi.")
    date_value = date_value or timezone.localdate()
    journal = post_bibit_write_off(
        tenant=tenant,
        batch_id=current.pk,
        batch_number=current.batch_number,
        date_value=date_value,
        total=current.total_cost,
        reason=clean_reason,
        source_type="bibit_batch_cancel",
        user=user,
    )
    current.status = BibitBatch.Status.CANCELLED
    current.cancelled_at = timezone.now()
    current.cancelled_by = user
    current.cancel_reason = clean_reason[:240]
    current.write_off_value = _money(current.total_cost)
    current.write_off_journal = journal
    current.save()
    return current


def production_bibit_metrics(tenant):
    batches = BibitBatch.objects.filter(tenant=tenant)
    aggregate = batches.aggregate(
        total_cost=Sum("total_cost"),
        write_off=Sum("write_off_value"),
    )
    return {
        "batch_count": batches.count(),
        "draft_count": batches.filter(status=BibitBatch.Status.DRAFT).count(),
        "running_count": batches.filter(status=BibitBatch.Status.RUNNING).count(),
        "completed_count": batches.filter(status=BibitBatch.Status.COMPLETED).count(),
        "cancelled_count": batches.filter(status=BibitBatch.Status.CANCELLED).count(),
        "total_cost": aggregate["total_cost"] or Decimal("0"),
        "write_off_total": aggregate["write_off"] or Decimal("0"),
    }


def bibit_inoculation_warnings(tenant):
    """Peringatan varietas belum diatur atau stok F2 nol untuk Inokulasi Baglog."""
    active_varieties = Variety.objects.filter(tenant=tenant, is_active=True)
    if not active_varieties.exists():
        return {
            "no_variety": True,
            "no_f2_stock": False,
            "has_variety_without_f2_stock": False,
        }
    products = bibit_products_queryset(tenant).filter(
        filial=BibitProduct.Filial.F2
    )
    has_stock = any(
        product.material.current_stock > 0 for product in products
    )
    return {
        "no_variety": False,
        "no_f2_stock": not has_stock,
        "has_variety_without_f2_stock": not has_stock,
    }
