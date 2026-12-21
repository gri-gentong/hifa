"""Layanan domain Produksi Baglog: Mixing, Logging, Sterilisasi, dan Inokulasi."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from core.inoculation import inoculation_costs, weighted_source_unit_cost
from core.sterilization import allocate_reject_proportionally, sterilization_cost
from inventory.models import Material, MaterialBalance, MaterialMovement
from inventory.services import post_material_movement
from tenancy.models import Tenant

from .models import (
    BaglogLogging,
    BaglogLoggingMaterial,
    InoculationAllocation,
    InoculationRun,
    InoculationRunMaterial,
    InoculationRunSource,
    MixingBatch,
    MixingBatchMaterial,
    MixingRecipe,
    MixingRecipeLine,
    MixingRecipeVersion,
    SterilizationInput,
    SterilizationRun,
    SterilizationRunMaterial,
    Variety,
)

MONEY = Decimal("0.0001")
BAGLOG_USAGES = (Material.Usage.BAGLOG, Material.Usage.BOTH)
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


def _lock_tenant(tenant):
    Tenant.objects.select_for_update(of=("self",)).get(pk=tenant.pk)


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


def logging_materials(tenant):
    return production_materials(tenant, Material.ProductionPhase.LOGGING, kinds=LOGGING_KINDS)


def sterilization_materials(tenant):
    return production_materials(
        tenant, Material.ProductionPhase.STERILIZATION, kinds=STERILIZATION_KINDS
    )


def inoculation_seed_materials(tenant):
    return production_materials(
        tenant, Material.ProductionPhase.INOCULATION, kinds=INOCULATION_SEED_KINDS
    )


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


def _consume(material, quantity, note, user):
    post_material_movement(
        tenant=material.tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.CONSUMPTION,
        quantity=quantity,
        note=note,
        user=user,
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
    _lock_tenant(tenant)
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
    _lock_tenant(tenant)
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
):
    """Catat Logging satu batch Mixing dan konsumsi bahan pendukungnya."""
    _lock_tenant(tenant)
    batch = (
        MixingBatch.objects.select_for_update(of=("self",))
        .filter(pk=mixing_batch_id, tenant=tenant)
        .first()
    )
    if batch is None:
        raise ValueError("Batch Mixing tidak tersedia untuk tenant aktif.")
    if BaglogLogging.objects.filter(tenant=tenant, mixing_batch=batch).exists():
        raise ValueError("Batch Mixing ini sudah dicatat pada Logging.")
    count = _positive_int(baglog_count, "Jumlah baglog Logging")
    lines = _prepare_material_lines(
        tenant,
        material_lines,
        phase=Material.ProductionPhase.LOGGING,
        kinds=LOGGING_KINDS,
        context="Logging",
    )
    snapshots, material_cost = _stock_snapshots(tenant, lines, context="Logging")
    mixing_cost = batch.total_cost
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
    _lock_tenant(tenant)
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
):
    """Catat Inokulasi: konsumsi lot Sterilisasi, bibit, dan bahan penunjang."""
    _lock_tenant(tenant)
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
        seed = _lock_material(
            tenant,
            row.get("seed_material_id"),
            phase=Material.ProductionPhase.INOCULATION,
            kinds=INOCULATION_SEED_KINDS,
            label="bibit",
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
