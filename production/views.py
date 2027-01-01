"""View modul Produksi Baglog: Mixing, Logging, Sterilisasi, Inokulasi."""

from decimal import Decimal, InvalidOperation
from functools import wraps

from django.contrib import messages
from django.db.models import Case, F, Q, Sum, When
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.angka import format_angka
from core.pagination import paginate
from core.periods import month_label, month_value, parse_month, shift_month
from inventory.models import Material
from tenancy.access import (
    is_tenant_manager,
    is_tenant_owner,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .forms import (
    AllocationLineForm,
    BibitBatchForm,
    BibitCancelForm,
    BibitCompleteForm,
    BibitMaterialLineForm,
    BibitRecipeForm,
    BibitRunningEditForm,
    BibitStartForm,
    InoculationForm,
    InoculationSourceLineForm,
    LoggingForm,
    LoggingSourceLineForm,
    MaterialLineForm,
    MixingForm,
    MixingRecipeForm,
    ProductionOverheadItemForm,
    StageRecipeForm,
    SterilizationForm,
)
from .models import (
    BaglogLogging,
    BibitBatch,
    BibitRecipe,
    InoculationAllocation,
    InoculationRun,
    MixingBatch,
    MixingRecipe,
    ProductionOverheadItem,
    RackTransferReadyNotification,
    StageMaterialRecipe,
    SterilizationRun,
)
from .overhead import (
    category_totals,
    close_overhead_month,
    delete_overhead_item,
    overhead_close_preview,
    overhead_items,
    overhead_summary,
    save_overhead_item,
)
from .services import (
    INOCULATION_SUPPORT_KINDS,
    LOGGING_KINDS,
    MIXING_KINDS,
    STERILIZATION_KINDS,
    add_stage_recipe_version,
    available_logging_queue,
    available_sterilization_queue,
    bibit_inoculation_warnings,
    cancel_bibit_batch,
    complete_bibit_batch,
    create_baglog_logging,
    create_bibit_batch,
    create_bibit_recipe,
    create_inoculation_run,
    create_mixing_batch,
    create_mixing_recipe,
    create_stage_recipe,
    create_sterilization_run,
    delete_bibit_batch,
    latest_mixing_recipe_versions,
    latest_stage_recipe_versions,
    production_bibit_metrics,
    production_metrics,
    record_bibit_reject,
    start_bibit_batch,
    toggle_bibit_recipe,
    toggle_stage_recipe,
    update_bibit_batch,
    variety_options,
)

MAX_PRODUCTION_LINES = 20

STAGE_FEATURES = {
    "mixing": "mixing",
    "logging": "logging",
    "sterilization": "sterilization",
    "inoculation": "inoculation",
}

STAGE_LABELS = {
    "mixing": "Mixing",
    "logging": "Logging",
    "sterilization": "Sterilisasi",
    "inoculation": "Inokulasi",
}


def production_required(view_func):
    """Wajib login, anggota tenant, dan fitur Produksi Baglog aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "production-baglog"):
            return HttpResponseForbidden(
                "Modul Produksi Baglog belum aktif untuk tenant ini."
            )
        return view_func(request, *args, **kwargs)

    return wrapped


def production_stage_required(stage):
    """Wajib fitur induk Produksi Baglog dan subfitur tahap yang dipilih."""

    def decorator(view_func):
        @wraps(view_func)
        @tenant_access_required
        def wrapped(request, *args, **kwargs):
            if not feature_enabled(request.tenant, "production-baglog"):
                return HttpResponseForbidden(
                    "Modul Produksi Baglog belum aktif untuk tenant ini."
                )
            if not feature_enabled(request.tenant, STAGE_FEATURES[stage]):
                return HttpResponseForbidden(
                    f"Fitur {STAGE_LABELS[stage]} belum aktif untuk tenant ini."
                )
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


def production_manager_required(view_func):
    """Aksi tulis produksi hanya untuk owner, admin, atau manajer tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = production_required(
            tenant_roles_required(
                Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def production_bibit_required(view_func):
    """Wajib login, anggota tenant, dan fitur Produksi Bibit aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "production-bibit"):
            return HttpResponseForbidden(
                "Modul Produksi Bibit belum aktif untuk tenant ini."
            )
        return view_func(request, *args, **kwargs)

    return wrapped


def production_bibit_manager_required(view_func):
    """Aksi tulis Produksi Bibit hanya untuk owner, admin, atau manajer tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = production_bibit_required(
            tenant_roles_required(
                Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def production_overhead_required(view_func):
    """Wajib fitur Overhead Produksi aktif untuk tenant."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "production-overhead"):
            return HttpResponseForbidden(
                "Fitur Overhead Produksi belum aktif untuk tenant ini."
            )
        return view_func(request, *args, **kwargs)

    return wrapped


def production_overhead_manager_required(view_func):
    """Aksi overhead hanya untuk owner, admin, atau manajer tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = production_overhead_required(
            tenant_roles_required(
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def production_overhead_owner_required(view_func):
    """Tutup bulan overhead hanya untuk owner tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = production_overhead_required(
            tenant_roles_required(Membership.Role.OWNER)(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def production_stage_manager_required(stage):
    """Aksi tulis tahap produksi wajib fitur tahap dan peran pengelola."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            guarded = production_stage_required(stage)(
                tenant_roles_required(
                    Membership.Role.OWNER,
                    Membership.Role.ADMIN,
                    Membership.Role.MANAGER,
                )(view_func)
            )
            return guarded(request, *args, **kwargs)

        return wrapped

    return decorator


def _enabled_stage_features(tenant):
    features = {
        stage: feature_enabled(tenant, code)
        for stage, code in STAGE_FEATURES.items()
    }
    features["overhead"] = feature_enabled(tenant, "production-overhead")
    features["hpp"] = feature_enabled(tenant, "hpp-report")
    features["bibit"] = feature_enabled(tenant, "production-bibit")
    features["harvest"] = feature_enabled(tenant, "mushroom-harvest")
    return features


def _base_context(request):
    return {
        "production_features": _enabled_stage_features(request.tenant),
        "can_manage": is_tenant_manager(request.user, request.tenant),
        "operator_mode": request.GET.get("mode") == "operator",
    }


def _row_indexes(post, prefix):
    indexes = set()
    needle = f"{prefix}-"
    for key in post:
        if not key.startswith(needle):
            continue
        token = key[len(needle):].split("-", 1)[0]
        if token.isdecimal():
            indexes.add(int(token))
    return sorted(indexes)


def _line_forms_state(
    post,
    prefix,
    factory,
    *,
    max_lines,
    required,
    empty_message,
):
    indexes = _row_indexes(post, prefix)
    limit_exceeded = len(indexes) > max_lines or any(
        index >= max_lines for index in indexes
    )
    if limit_exceeded:
        indexes = []
    if not indexes:
        indexes = [0]
    forms = []
    rows = []
    invalid = False
    for index in indexes:
        form = factory(f"{prefix}-{index}")
        forms.append(form)
        if form.is_valid():
            row = (
                form.cleaned_row()
                if hasattr(form, "cleaned_row")
                else dict(form.cleaned_data)
            )
            if row:
                rows.append(row)
        else:
            invalid = True
    if not rows and not invalid and required:
        forms[0].add_error(None, empty_message)
        invalid = True
    return forms, rows, invalid, limit_exceeded


def _next_line_index(forms_list):
    highest = 0
    for form in forms_list:
        parts = (form.prefix or "").split("-")
        if len(parts) >= 2 and parts[1].isdecimal():
            highest = max(highest, int(parts[1]) + 1)
    return max(highest, len(forms_list))


def _stage_recipes_payload(tenant, stage):
    """Data JSON resep tahapan aktif (versi terbaru) untuk prefill form."""
    return [
        {
            "id": version.pk,
            "name": version.recipe.name,
            "version": version.version,
            "standard_baglog_count": version.standard_baglog_count,
            "lines": [
                {"material_id": line.material_id, "quantity": str(line.quantity)}
                for line in version.lines.all()
            ],
        }
        for version in latest_stage_recipe_versions(tenant, stage)
    ]


def _material_lines(rows):
    return [(row["material"], row["quantity"]) for row in rows]


def _limit_error(header_form, label):
    header_form.add_error(
        None, f"{label} maksimal memiliki {MAX_PRODUCTION_LINES} baris."
    )


# ===== Ringkasan =====


def _unique_records(records):
    seen = set()
    unique = []
    for record in records:
        if record.pk in seen:
            continue
        seen.add(record.pk)
        unique.append(record)
    return unique


def _trace_stage(key, label, records, formatter, href, *, state=None, meta=""):
    numbers = []
    for record in records:
        number = formatter(record)
        if number:
            numbers.append(number)
    return {
        "key": key,
        "label": label,
        "state": state or ("done" if numbers else "upcoming"),
        "records": numbers[:2],
        "extra_count": max(len(numbers) - 2, 0),
        "href": href,
        "meta": meta,
    }


def _production_traces(allocations):
    traces = []
    for allocation in allocations:
        run = allocation.run
        sources = list(run.sources.all())
        sterilization_runs = _unique_records(
            [source.sterilization_run for source in sources]
        )
        loggings = _unique_records(
            [
                input_item.logging
                for sterilization_run in sterilization_runs
                for input_item in sterilization_run.inputs.all()
            ]
        )
        mixing_batches = _unique_records(
            [logging_record.mixing_batch for logging_record in loggings]
        )
        material_consumption = {}
        for batch in mixing_batches:
            for line in batch.materials.all():
                key = (line.material_id, line.material.name, line.material.unit.name)
                material_consumption[key] = material_consumption.get(key, Decimal("0")) + line.quantity
        for logging_record in loggings:
            for line in logging_record.materials.all():
                key = (line.material_id, line.material.name, line.material.unit.name)
                material_consumption[key] = material_consumption.get(key, Decimal("0")) + line.quantity
        for sterilization_run in sterilization_runs:
            for line in sterilization_run.materials.all():
                key = (line.material_id, line.material.name, line.material.unit.name)
                material_consumption[key] = material_consumption.get(key, Decimal("0")) + line.quantity
        for line in run.materials.all():
            key = (line.material_id, line.material.name, line.material.unit.name)
            material_consumption[key] = material_consumption.get(key, Decimal("0")) + line.quantity
        reject_total = allocation.reject_count + sum(
            sterilization_run.reject_count for sterilization_run in sterilization_runs
        )
        stages = [
            _trace_stage(
                "mixing",
                "Mixing",
                mixing_batches,
                lambda record: record.batch_number or f"Mixing #{record.pk}",
                reverse("production-mixing"),
                meta="Konsumsi bahan baku",
            ),
            _trace_stage(
                "logging",
                "Logging",
                loggings,
                lambda record: record.log_number or f"Logging #{record.pk}",
                reverse("production-logging"),
                meta="Batch menjadi lot baglog",
            ),
            _trace_stage(
                "sterilization",
                "Sterilisasi",
                sterilization_runs,
                lambda record: record.run_number or f"Sterilisasi #{record.pk}",
                reverse("production-sterilization"),
                meta="Muat lot FIFO dan reject",
            ),
            _trace_stage(
                "inoculation",
                "Inokulasi",
                [run],
                lambda record: record.run_number or f"Inokulasi #{record.pk}",
                reverse("production-inoculation"),
                meta=allocation.variety.name,
            ),
            _trace_stage(
                "lot",
                "Lot",
                [allocation],
                lambda record: record.lot_number,
                reverse("production-inoculation"),
                state="active" if allocation.good_count > 0 else "blocked",
                meta=f"{allocation.good_count} baglog baik",
            ),
        ]
        traces.append(
            {
                "allocation": allocation,
                "stages": stages,
                "reject_total": reject_total,
                "material_consumption": [
                    {"name": name, "unit": unit, "quantity": quantity}
                    for (_material_id, name, unit), quantity in material_consumption.items()
                ],
                "audit_href": reverse("audit-trail"),
            }
        )
    return traces


@production_required
def production_dashboard(request):
    tenant = request.tenant
    metrics = production_metrics(tenant)
    metrics["ready_mixing_count"] = (
        MixingBatch.objects.filter(tenant=tenant)
        .annotate(logged_count=Sum("logging_records__baglog_count"))
        .filter(Q(logged_count__isnull=True) | Q(logged_count__lt=F("estimated_baglog_count")))
        .count()
    )
    production_features = _enabled_stage_features(tenant)
    lanes = []
    if production_features["mixing"]:
        ready = metrics["ready_mixing_count"]
        total = metrics["mixing_count"]
        if ready:
            status = f"{ready} batch menunggu Logging"
        elif total:
            status = "Semua batch sudah masuk Logging"
        else:
            status = "Belum ada batch"
        lanes.append(
            {
                "key": "mixing",
                "step": "01",
                "label": "Mixing",
                "icon": "boxes",
                "primary_value": total,
                "primary_label": "Batch",
                "queue_value": ready,
                "queue_label": "Siap Logging",
                "attention": ready > 0,
                "status": status,
                "href": reverse("production-mixing"),
                "action": "Buka Mixing",
            }
        )
    if production_features["logging"]:
        ready = metrics["logging_remaining"]
        total = metrics["logging_count"]
        if ready:
            status = f"{ready} baglog menunggu Sterilisasi"
        elif total:
            status = "Semua lot Logging sudah dimuat"
        else:
            status = "Belum ada lot Logging"
        lanes.append(
            {
                "key": "logging",
                "step": "02",
                "label": "Logging",
                "icon": "package",
                "primary_value": total,
                "primary_label": "Lot",
                "queue_value": ready,
                "queue_label": "Siap Sterilisasi",
                "attention": ready > 0,
                "status": status,
                "href": reverse("production-logging"),
                "action": "Buka Logging",
            }
        )
    if production_features["sterilization"]:
        ready = metrics["sterilization_remaining"]
        total = metrics["sterilization_count"]
        if ready:
            status = f"{ready} baglog menunggu Inokulasi"
        elif total:
            status = "Semua hasil Sterilisasi sudah dialokasikan"
        else:
            status = "Belum ada run Sterilisasi"
        lanes.append(
            {
                "key": "sterilization",
                "step": "03",
                "label": "Sterilisasi",
                "icon": "clock",
                "primary_value": total,
                "primary_label": "Run",
                "queue_value": ready,
                "queue_label": "Siap Inokulasi",
                "attention": ready > 0,
                "status": status,
                "href": reverse("production-sterilization"),
                "action": "Buka Sterilisasi",
            }
        )
    if production_features["inoculation"]:
        total = metrics["inoculation_count"]
        good = metrics["good_baglog_total"]
        status = f"{good} baglog baik tercatat" if total else "Belum ada run Inokulasi"
        lanes.append(
            {
                "key": "inoculation",
                "step": "04",
                "label": "Inokulasi",
                "icon": "mushroom",
                "primary_value": total,
                "primary_label": "Run",
                "queue_value": good,
                "queue_label": "Baglog baik",
                "attention": False,
                "status": status,
                "href": reverse("production-inoculation"),
                "action": "Buka Inokulasi",
            }
        )
    for lane in lanes:
        lane["next_action"] = lane["action"]
        lane["blocked"] = bool(lane["attention"])
        lane["blocked_reason"] = (
            f"{lane['queue_value']} {lane['queue_label'].lower()} menunggu diproses."
            if lane["blocked"]
            else ""
        )
    allocations = list(
        InoculationAllocation.objects.filter(run__tenant=tenant)
        .select_related("run", "variety")
        .prefetch_related(
            "run__sources__sterilization_run__inputs__logging__mixing_batch",
            "run__materials__material__unit",
            "run__sources__sterilization_run__materials__material__unit",
            "run__sources__sterilization_run__inputs__logging__materials__material__unit",
            "run__sources__sterilization_run__inputs__logging__mixing_batch__materials__material__unit",
        )
        .order_by("-run__process_date", "-id")[:5]
    )
    context = {
        **_base_context(request),
        "page_title": "Produksi Baglog",
        "metrics": metrics,
        "pipeline_lanes": lanes,
        "recent_allocations": allocations,
        "traces": _production_traces(allocations),
        "ready_transfer_notifications": RackTransferReadyNotification.objects.filter(
            tenant=tenant, read_at__isnull=True
        ).select_related("rack").order_by("-created_at")[:5],
    }
    return render(request, "production/dashboard.html", context)


# ===== Mixing =====


def _mixing_context(
    request,
    *,
    header_form=None,
    line_forms=None,
    modal_open=False,
    recipe_form=None,
    recipe_line_forms=None,
    recipe_modal_open=False,
):
    tenant = request.tenant
    query = (
        MixingBatch.objects.filter(tenant=tenant)
        .select_related(
            "created_by", "recipe_version__recipe"
        )
        .prefetch_related("materials__material__unit", "logging_records")
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(batch_number__icontains=search)
            | Q(note__icontains=search)
            | Q(recipe_version__recipe__name__icontains=search)
            | Q(logging_records__log_number__icontains=search)
        ).distinct()
    page_obj = paginate(query, request)
    batches = list(page_obj.object_list)
    header_form = header_form or MixingForm(tenant=tenant)
    if line_forms is None:
        line_forms = [
            MaterialLineForm(
                prefix="lines-0",
                tenant=tenant,
                phase=Material.ProductionPhase.MIXING,
                kinds=MIXING_KINDS,
            )
        ]
    recipe_form = recipe_form or MixingRecipeForm(tenant=tenant)
    if recipe_line_forms is None:
        recipe_line_forms = [
            MaterialLineForm(
                prefix="recipe-lines-0",
                tenant=tenant,
                phase=Material.ProductionPhase.MIXING,
                kinds=MIXING_KINDS,
            )
        ]
    recipe_versions_data = [
        {
            "id": version.pk,
            "name": version.recipe.name,
            "version": version.version,
            "reference_material_id": version.reference_material_id,
            "standard_baglog_count": version.standard_baglog_count,
            "lines": [
                {"material_id": line.material_id, "quantity": str(line.quantity)}
                for line in version.lines.all()
            ],
        }
        for version in latest_mixing_recipe_versions(tenant)
    ]
    metrics = production_metrics(tenant)
    metrics["mixing_cost_total"] = (
        MixingBatch.objects.filter(tenant=tenant).aggregate(total=Sum("material_cost"))[
            "total"
        ]
        or 0
    )
    return {
        **_base_context(request),
        "page_title": "Mixing Baglog",
        "batches": batches,
        "page_obj": page_obj,
        "search_query": search,
        "form": header_form,
        "line_forms": line_forms,
        "line_form_template": MaterialLineForm(
            prefix="lines-__prefix__",
            tenant=tenant,
            phase=Material.ProductionPhase.MIXING,
            kinds=MIXING_KINDS,
        ),
        "next_line_index": _next_line_index(line_forms),
        "max_lines": MAX_PRODUCTION_LINES,
        "lines_required": True,
        "phase_label": "Mixing",
        "modal_open": modal_open,
        "recipe_form": recipe_form,
        "recipe_line_forms": recipe_line_forms,
        "recipe_line_form_template": MaterialLineForm(
            prefix="recipe-lines-__prefix__",
            tenant=tenant,
            phase=Material.ProductionPhase.MIXING,
            kinds=MIXING_KINDS,
        ),
        "recipe_next_line_index": _next_line_index(recipe_line_forms),
        "recipe_max_lines": MAX_PRODUCTION_LINES,
        "recipe_modal_open": recipe_modal_open,
        "recipe_versions_data": recipe_versions_data,
        "mixing_recipes": (
            MixingRecipe.objects.filter(tenant=tenant)
            .select_related("created_by")
            .prefetch_related(
                "versions__reference_material__unit",
                "versions__lines__material__unit",
            )
        ),
        "metrics": metrics,
    }


@production_stage_required("mixing")
def mixing_list(request):
    return render(request, "production/mixing.html", _mixing_context(request))


@production_stage_manager_required("mixing")
def mixing_create(request):
    tenant = request.tenant
    if request.method != "POST":
        return render(request, "production/mixing_form.html", _mixing_context(request))
    header = MixingForm(request.POST, tenant=tenant)
    header_valid = header.is_valid()
    recipe_version = (
        header.cleaned_data.get("recipe_version") if header_valid else None
    )
    line_data = request.POST
    if recipe_version is not None and not _row_indexes(request.POST, "lines"):
        # Progressive enhancement: tanpa JavaScript pun pemilihan resep tetap
        # mengisi bahan standar secara otoritatif di server.
        line_data = request.POST.copy()
        for index, line in enumerate(recipe_version.lines.all()):
            line_data[f"lines-{index}-material"] = str(line.material_id)
            line_data[f"lines-{index}-quantity"] = format_angka(line.quantity, 4)
    line_forms, rows, line_invalid, limit_exceeded = _line_forms_state(
        line_data,
        "lines",
        lambda prefix: MaterialLineForm(
            line_data,
            prefix=prefix,
            tenant=tenant,
            phase=Material.ProductionPhase.MIXING,
            kinds=MIXING_KINDS,
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=True,
        empty_message="Tambahkan minimal satu bahan untuk batch Mixing.",
    )
    if limit_exceeded:
        _limit_error(header, "Batch Mixing")
    if header_valid and rows and not line_invalid and not limit_exceeded:
        try:
            batch = create_mixing_batch(
                tenant=tenant,
                user=request.user,
                process_date=header.cleaned_data["process_date"],
                estimated_baglog_count=header.cleaned_data.get(
                    "estimated_baglog_count"
                ),
                recipe_version_id=recipe_version.pk if recipe_version else None,
                material_lines=_material_lines(rows),
                note=header.cleaned_data["note"],
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Batch Mixing {batch.batch_number} berhasil dicatat dan bahan sudah dikonsumsi.",
            )
            return redirect("production-mixing")
    messages.error(
        request, "Batch Mixing belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request,
        "production/mixing_form.html",
        _mixing_context(
            request, header_form=header, line_forms=line_forms, modal_open=True
        ),
    )


@production_stage_manager_required("mixing")
@require_POST
def mixing_recipe_toggle(request, recipe_id):
    recipe = get_object_or_404(MixingRecipe, pk=recipe_id, tenant=request.tenant)
    recipe.is_active = not recipe.is_active
    recipe.save(update_fields=["is_active"])
    action = "diaktifkan" if recipe.is_active else "dinonaktifkan"
    messages.success(
        request, f'Resep Mixing "{recipe.name}" berhasil {action}.'
    )
    return redirect("production-mixing")


@production_stage_manager_required("mixing")
def mixing_recipe_create(request):
    tenant = request.tenant
    if request.method != "POST":
        return render(request, "production/mixing_recipe_form.html", _mixing_context(request))
    header = MixingRecipeForm(request.POST, tenant=tenant)
    header_valid = header.is_valid()
    line_forms, rows, line_invalid, limit_exceeded = _line_forms_state(
        request.POST,
        "recipe-lines",
        lambda prefix: MaterialLineForm(
            request.POST,
            prefix=prefix,
            tenant=tenant,
            phase=Material.ProductionPhase.MIXING,
            kinds=MIXING_KINDS,
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=True,
        empty_message="Tambahkan minimal satu bahan ke resep.",
    )
    if limit_exceeded:
        _limit_error(header, "Resep Mixing")
    if header_valid and rows and not line_invalid and not limit_exceeded:
        try:
            recipe = create_mixing_recipe(
                tenant=tenant,
                user=request.user,
                name=header.cleaned_data["name"],
                standard_baglog_count=header.cleaned_data["standard_baglog_count"],
                reference_material=header.cleaned_data["reference_material"],
                material_lines=_material_lines(rows),
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f'Resep Mixing "{recipe.name}" berhasil disimpan.',
            )
            return redirect("production-mixing")
    messages.error(
        request, "Resep Mixing belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request,
        "production/mixing_recipe_form.html",
        _mixing_context(
            request,
            recipe_form=header,
            recipe_line_forms=line_forms,
            recipe_modal_open=True,
        ),
    )


@production_manager_required
def stage_recipes(request):
    """Halaman Pengaturan → Resep Bahan: Mixing, Logging, dan Inokulasi."""
    tenant = request.tenant
    features = _enabled_stage_features(tenant)
    labels = {
        "mixing": "Resep Mixing",
        "logging": "Resep Logging",
        "inoculation": "Resep Inokulasi",
    }
    tabs = [
        {"key": stage, "label": labels[stage]}
        for stage in ("mixing", "logging", "inoculation")
        if features.get(stage)
    ]
    active_tab = request.GET.get("tab") or ""
    if active_tab not in {tab["key"] for tab in tabs}:
        active_tab = tabs[0]["key"] if tabs else ""
    stage_panels = []
    panel_meta = {
        "logging": {
            "title": "Resep Logging",
            "description": (
                "Takaran bahan per jumlah baglog standar; "
                "konsumsi dihitung otomatis saat mencatat Logging."
            ),
            "empty_title": "Belum ada resep Logging",
            "empty_description": (
                "Buat resep standar agar bahan Logging terisi "
                "otomatis sesuai jumlah baglog."
            ),
        },
        "inoculation": {
            "title": "Resep Inokulasi",
            "description": (
                "Takaran bahan penunjang per jumlah baglog standar; "
                "konsumsi dihitung otomatis saat mencatat Inokulasi."
            ),
            "empty_title": "Belum ada resep Inokulasi",
            "empty_description": (
                "Buat resep standar agar bahan penunjang Inokulasi "
                "terisi otomatis sesuai total baglog alokasi."
            ),
        },
    }
    for stage in ("logging", "inoculation"):
        if not features.get(stage):
            continue
        stage_panels.append(
            {
                "stage": stage,
                "recipes": StageMaterialRecipe.objects.filter(
                    tenant=tenant, stage=stage
                )
                .prefetch_related("versions__lines__material__unit")
                .order_by("name", "id"),
                "create_url": reverse("production-stage-recipe-create", args=[stage]),
                **panel_meta[stage],
            }
        )
    context = {
        **_base_context(request),
        "page_title": "Resep Bahan",
        "tabs": tabs,
        "active_tab": active_tab,
        "mixing_recipes": (
            MixingRecipe.objects.filter(tenant=tenant)
            .prefetch_related("versions__lines__material__unit")
            .order_by("name", "id")
            if features.get("mixing")
            else []
        ),
        "stage_panels": stage_panels,
    }
    return render(request, "production/stage_recipes.html", context)


def _stage_recipe_form_context(
    request, stage, *, recipe=None, recipe_form=None, line_forms=None
):
    phase = (
        Material.ProductionPhase.LOGGING
        if stage == "logging"
        else Material.ProductionPhase.INOCULATION
    )
    kinds = LOGGING_KINDS if stage == "logging" else INOCULATION_SUPPORT_KINDS
    recipe_form = recipe_form or StageRecipeForm(
        tenant=request.tenant, stage=stage, validate_name=recipe is None
    )
    line_forms = line_forms or [
        MaterialLineForm(
            prefix="recipe-lines-0", tenant=request.tenant, phase=phase, kinds=kinds
        )
    ]
    return {
        **_base_context(request),
        "page_title": "Resep Bahan",
        "stage": stage,
        "recipe": recipe,
        "recipe_form": recipe_form,
        "line_forms": line_forms,
        "recipe_line_forms": line_forms,
        "recipe_line_form_template": MaterialLineForm(
            prefix="recipe-lines-__prefix__",
            tenant=request.tenant,
            phase=phase,
            kinds=kinds,
        ),
        "recipe_next_line_index": _next_line_index(line_forms),
        "recipe_max_lines": MAX_PRODUCTION_LINES,
        "page_title_form": (
            f"Versi baru Resep {recipe.name}"
            if recipe is not None
            else f"Resep {'Logging' if stage == 'logging' else 'Inokulasi'} baru"
        ),
        "lines_phase": "Logging" if stage == "logging" else "Inokulasi",
        "lines_hint": "Isi takaran untuk jumlah baglog standar.",
        "cancel_url": f"{reverse('production-stage-recipes')}?tab={stage}",
    }


@production_manager_required
def stage_recipe_form(request, stage, recipe_id=None):
    """Buat resep bahan tahapan baru atau tambah versi takaran."""
    if stage not in ("logging", "inoculation"):
        raise Http404("Tahapan resep tidak dikenal.")
    tenant = request.tenant
    if not feature_enabled(tenant, STAGE_FEATURES[stage]):
        return HttpResponseForbidden(
            f"Fitur {STAGE_LABELS[stage]} belum aktif untuk tenant ini."
        )
    recipe = None
    if recipe_id is not None:
        recipe = get_object_or_404(
            StageMaterialRecipe, pk=recipe_id, tenant=tenant, stage=stage
        )
    phase = (
        Material.ProductionPhase.LOGGING
        if stage == "logging"
        else Material.ProductionPhase.INOCULATION
    )
    kinds = LOGGING_KINDS if stage == "logging" else INOCULATION_SUPPORT_KINDS
    if request.method != "POST":
        return render(
            request,
            "production/stage_recipe_form.html",
            _stage_recipe_form_context(request, stage, recipe=recipe),
        )
    recipe_form = StageRecipeForm(
        request.POST, tenant=tenant, stage=stage, validate_name=recipe is None
    )
    line_forms, rows, line_invalid, limit_exceeded = _line_forms_state(
        request.POST,
        "recipe-lines",
        lambda prefix: MaterialLineForm(
            request.POST, prefix=prefix, tenant=tenant, phase=phase, kinds=kinds
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=True,
        empty_message="Tambahkan minimal satu bahan ke resep.",
    )
    if limit_exceeded:
        _limit_error(recipe_form, "Resep")
    if recipe_form.is_valid() and rows and not line_invalid and not limit_exceeded:
        try:
            if recipe is None:
                result = create_stage_recipe(
                    tenant=tenant,
                    user=request.user,
                    stage=stage,
                    name=recipe_form.cleaned_data["name"],
                    standard_baglog_count=recipe_form.cleaned_data["standard_baglog_count"],
                    material_lines=_material_lines(rows),
                )
                label = f'Resep "{result.name}"'
            else:
                result = add_stage_recipe_version(
                    recipe=recipe,
                    user=request.user,
                    standard_baglog_count=recipe_form.cleaned_data["standard_baglog_count"],
                    material_lines=_material_lines(rows),
                )
                label = f'Versi baru "{result.recipe.name}" v{result.version}'
        except ValueError as error:
            recipe_form.add_error(None, str(error))
        else:
            messages.success(request, f"{label} berhasil disimpan.")
            return redirect(f"{reverse('production-stage-recipes')}?tab={stage}")
    messages.error(
        request, "Resep belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request,
        "production/stage_recipe_form.html",
        _stage_recipe_form_context(
            request,
            stage,
            recipe=recipe,
            recipe_form=recipe_form,
            line_forms=line_forms,
        ),
    )


@production_manager_required
@require_POST
def stage_recipe_toggle(request, stage, recipe_id):
    if stage not in ("logging", "inoculation"):
        raise Http404("Tahapan resep tidak dikenal.")
    tenant = request.tenant
    if not feature_enabled(tenant, STAGE_FEATURES[stage]):
        return HttpResponseForbidden(
            f"Fitur {STAGE_LABELS[stage]} belum aktif untuk tenant ini."
        )
    recipe = get_object_or_404(
        StageMaterialRecipe, pk=recipe_id, tenant=tenant, stage=stage
    )
    toggle_stage_recipe(recipe=recipe)
    action = "diaktifkan" if recipe.is_active else "dinonaktifkan"
    messages.success(request, f'Resep "{recipe.name}" berhasil {action}.')
    return redirect(f"{reverse('production-stage-recipes')}?tab={stage}")


# ===== Logging =====


def _logging_context(
    request,
    *,
    header_form=None,
    line_forms=None,
    modal_open=False,
):
    tenant = request.tenant
    query = (
        BaglogLogging.objects.filter(tenant=tenant)
        .select_related("mixing_batch", "created_by")
        .prefetch_related("materials__material__unit")
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(log_number__icontains=search)
            | Q(mixing_batch__batch_number__icontains=search)
            | Q(note__icontains=search)
        )
    page_obj = paginate(query, request)
    header_form = header_form or LoggingForm(tenant=tenant)
    if line_forms is None:
        line_forms = [
            MaterialLineForm(
                prefix="lines-0",
                tenant=tenant,
                phase=Material.ProductionPhase.LOGGING,
                kinds=LOGGING_KINDS,
            )
        ]
    metrics = production_metrics(tenant)
    metrics["ready_mixing_count"] = (
        MixingBatch.objects.filter(tenant=tenant)
        .annotate(logged_count=Sum("logging_records__baglog_count"))
        .filter(Q(logged_count__isnull=True) | Q(logged_count__lt=F("estimated_baglog_count")))
        .count()
    )
    return {
        **_base_context(request),
        "page_title": "Logging Baglog",
        "loggings": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "form": header_form,
        "stage_recipes_data": _stage_recipes_payload(tenant, "logging"),
        "line_forms": line_forms,
        "line_form_template": MaterialLineForm(
            prefix="lines-__prefix__",
            tenant=tenant,
            phase=Material.ProductionPhase.LOGGING,
            kinds=LOGGING_KINDS,
        ),
        "next_line_index": _next_line_index(line_forms),
        "max_lines": MAX_PRODUCTION_LINES,
        "lines_required": False,
        "phase_label": "Logging",
        "modal_open": modal_open,
        "metrics": metrics,
    }


@production_stage_required("logging")
def logging_list(request):
    return render(request, "production/logging.html", _logging_context(request))


@production_stage_manager_required("logging")
def logging_create(request):
    tenant = request.tenant
    if request.method != "POST":
        return render(request, "production/logging_form.html", _logging_context(request))
    header = LoggingForm(request.POST, tenant=tenant)
    header_valid = header.is_valid()
    line_forms, rows, line_invalid, limit_exceeded = _line_forms_state(
        request.POST,
        "lines",
        lambda prefix: MaterialLineForm(
            request.POST,
            prefix=prefix,
            tenant=tenant,
            phase=Material.ProductionPhase.LOGGING,
            kinds=LOGGING_KINDS,
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=False,
        empty_message="Tambahkan minimal satu bahan Logging.",
    )
    if limit_exceeded:
        _limit_error(header, "Logging")
    if header_valid and not line_invalid and not limit_exceeded:
        try:
            record = create_baglog_logging(
                tenant=tenant,
                user=request.user,
                process_date=header.cleaned_data["process_date"],
                mixing_batch_id=header.cleaned_data["mixing_batch"].pk,
                baglog_count=header.cleaned_data["baglog_count"],
                material_lines=_material_lines(rows),
                note=header.cleaned_data["note"],
                recipe_version=header.cleaned_data.get("recipe_version"),
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Logging {record.log_number} berhasil dicatat sebanyak {record.baglog_count} baglog.",
            )
            return redirect("production-logging")
    messages.error(
        request, "Logging belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request,
        "production/logging_form.html",
        _logging_context(
            request, header_form=header, line_forms=line_forms, modal_open=True
        ),
    )


# ===== Sterilisasi =====


def _sterilization_context(
    request,
    *,
    header_form=None,
    source_forms=None,
    line_forms=None,
    modal_open=False,
):
    tenant = request.tenant
    queue = available_logging_queue(tenant)
    query = (
        SterilizationRun.objects.filter(tenant=tenant)
        .select_related("created_by")
        .prefetch_related("inputs__logging", "materials__material__unit")
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(run_number__icontains=search)
            | Q(note__icontains=search)
            | Q(inputs__logging__log_number__icontains=search)
        ).distinct()
    page_obj = paginate(query, request)
    header_form = header_form or SterilizationForm()
    if source_forms is None:
        source_forms = [
            LoggingSourceLineForm(prefix="sources-0", tenant=tenant, queue=queue)
        ]
    if line_forms is None:
        line_forms = [
            MaterialLineForm(
                prefix="lines-0",
                tenant=tenant,
                phase=Material.ProductionPhase.STERILIZATION,
                kinds=STERILIZATION_KINDS,
            )
        ]
    return {
        **_base_context(request),
        "page_title": "Sterilisasi Baglog",
        "runs": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "queue": queue,
        "form": header_form,
        "source_forms": source_forms,
        "source_form_template": LoggingSourceLineForm(
            prefix="sources-__prefix__", tenant=tenant, queue=queue
        ),
        "next_source_index": _next_line_index(source_forms),
        "line_forms": line_forms,
        "line_form_template": MaterialLineForm(
            prefix="lines-__prefix__",
            tenant=tenant,
            phase=Material.ProductionPhase.STERILIZATION,
            kinds=STERILIZATION_KINDS,
        ),
        "next_line_index": _next_line_index(line_forms),
        "max_lines": MAX_PRODUCTION_LINES,
        "lines_required": False,
        "phase_label": "Sterilisasi",
        "modal_open": modal_open,
        "metrics": production_metrics(tenant),
    }


@production_stage_required("sterilization")
def sterilization_list(request):
    return render(
        request, "production/sterilization.html", _sterilization_context(request)
    )


@production_stage_manager_required("sterilization")
def sterilization_create(request):
    tenant = request.tenant
    if request.method != "POST":
        return render(request, "production/sterilization_form.html", _sterilization_context(request))
    header = SterilizationForm(request.POST)
    header_valid = header.is_valid()
    queue = available_logging_queue(tenant)
    source_forms, source_rows, source_invalid, source_limit = _line_forms_state(
        request.POST,
        "sources",
        lambda prefix: LoggingSourceLineForm(
            request.POST, prefix=prefix, tenant=tenant, queue=queue
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=True,
        empty_message="Pilih minimal satu lot Logging untuk run Sterilisasi.",
    )
    line_forms, rows, line_invalid, load_limit = _line_forms_state(
        request.POST,
        "lines",
        lambda prefix: MaterialLineForm(
            request.POST,
            prefix=prefix,
            tenant=tenant,
            phase=Material.ProductionPhase.STERILIZATION,
            kinds=STERILIZATION_KINDS,
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=False,
        empty_message="Tambahkan minimal satu bahan Sterilisasi.",
    )
    if source_limit:
        _limit_error(header, "Lot Sterilisasi")
    if load_limit:
        _limit_error(header, "Bahan Sterilisasi")
    if (
        header_valid
        and not source_invalid
        and not line_invalid
        and not source_limit
        and not load_limit
    ):
        try:
            run = create_sterilization_run(
                tenant=tenant,
                user=request.user,
                process_date=header.cleaned_data["process_date"],
                source_lines=source_rows,
                reject_count=header.cleaned_data["reject_count"],
                material_lines=_material_lines(rows),
                note=header.cleaned_data["note"],
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Run Sterilisasi {run.run_number} berhasil dicatat: "
                f"{run.good_count} baglog baik dari {run.loaded_count} dimuat.",
            )
            return redirect("production-sterilization")
    messages.error(
        request, "Run Sterilisasi belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request,
        "production/sterilization_form.html",
        _sterilization_context(
            request,
            header_form=header,
            source_forms=source_forms,
            line_forms=line_forms,
            modal_open=True,
        ),
    )


# ===== Inokulasi =====


def _inoculation_context(
    request,
    *,
    header_form=None,
    source_forms=None,
    allocation_forms=None,
    line_forms=None,
    modal_open=False,
):
    tenant = request.tenant
    queue = available_sterilization_queue(tenant)
    query = (
        InoculationRun.objects.filter(tenant=tenant)
        .select_related("created_by")
        .prefetch_related(
            "sources__sterilization_run",
            "allocations__variety",
            "allocations__seed_material__unit",
            "materials__material__unit",
        )
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(run_number__icontains=search)
            | Q(note__icontains=search)
            | Q(allocations__lot_number__icontains=search)
            | Q(allocations__variety__name__icontains=search)
        ).distinct()
    page_obj = paginate(query, request)
    header_form = header_form or InoculationForm(tenant=tenant)
    if source_forms is None:
        source_forms = [
            InoculationSourceLineForm(prefix="sources-0", tenant=tenant, queue=queue)
        ]
    if allocation_forms is None:
        allocation_forms = [AllocationLineForm(prefix="alloc-0", tenant=tenant)]
    if line_forms is None:
        line_forms = [
            MaterialLineForm(
                prefix="lines-0",
                tenant=tenant,
                phase=Material.ProductionPhase.INOCULATION,
                kinds=INOCULATION_SUPPORT_KINDS,
            )
        ]
    return {
        **_base_context(request),
        "page_title": "Inokulasi Baglog",
        "runs": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "queue": queue,
        "varieties": list(variety_options(tenant)),
        "form": header_form,
        "source_forms": source_forms,
        "source_form_template": InoculationSourceLineForm(
            prefix="sources-__prefix__", tenant=tenant, queue=queue
        ),
        "next_source_index": _next_line_index(source_forms),
        "stage_recipes_data": _stage_recipes_payload(tenant, "inoculation"),
        "allocation_forms": allocation_forms,
        "allocation_form_template": AllocationLineForm(
            prefix="alloc-__prefix__", tenant=tenant
        ),
        "next_allocation_index": _next_line_index(allocation_forms),
        "line_forms": line_forms,
        "line_form_template": MaterialLineForm(
            prefix="lines-__prefix__",
            tenant=tenant,
            phase=Material.ProductionPhase.INOCULATION,
            kinds=INOCULATION_SUPPORT_KINDS,
        ),
        "next_line_index": _next_line_index(line_forms),
        "max_lines": MAX_PRODUCTION_LINES,
        "lines_required": False,
        "phase_label": "Inokulasi",
        "seed_kinds_label": "Bibit",
        "modal_open": modal_open,
        "metrics": production_metrics(tenant),
        "warnings": bibit_inoculation_warnings(tenant),
        "recent_allocations": (
            InoculationAllocation.objects.filter(run__tenant=tenant)
            .select_related("run", "variety")
            .order_by("-run__process_date", "-id")[:20]
        ),
    }


@production_stage_required("inoculation")
def inoculation_list(request):
    return render(
        request, "production/inoculation.html", _inoculation_context(request)
    )


@production_stage_manager_required("inoculation")
def inoculation_create(request):
    tenant = request.tenant
    if request.method != "POST":
        return render(request, "production/inoculation_form.html", _inoculation_context(request))
    header = InoculationForm(request.POST, tenant=tenant)
    header_valid = header.is_valid()
    queue = available_sterilization_queue(tenant)
    source_forms, source_rows, source_invalid, source_limit = _line_forms_state(
        request.POST,
        "sources",
        lambda prefix: InoculationSourceLineForm(
            request.POST, prefix=prefix, tenant=tenant, queue=queue
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=True,
        empty_message="Pilih minimal satu lot Sterilisasi untuk Inokulasi.",
    )
    allocation_forms, allocation_rows, allocation_invalid, allocation_limit = (
        _line_forms_state(
            request.POST,
            "alloc",
            lambda prefix: AllocationLineForm(
                request.POST, prefix=prefix, tenant=tenant
            ),
            max_lines=MAX_PRODUCTION_LINES,
            required=True,
            empty_message="Tambahkan minimal satu alokasi jenis jamur.",
        )
    )
    line_forms, rows, line_invalid, load_limit = _line_forms_state(
        request.POST,
        "lines",
        lambda prefix: MaterialLineForm(
            request.POST,
            prefix=prefix,
            tenant=tenant,
            phase=Material.ProductionPhase.INOCULATION,
            kinds=INOCULATION_SUPPORT_KINDS,
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=False,
        empty_message="Tambahkan minimal satu bahan penunjang Inokulasi.",
    )
    if source_limit:
        _limit_error(header, "Lot Sterilisasi")
    if allocation_limit:
        _limit_error(header, "Alokasi jenis jamur")
    if load_limit:
        _limit_error(header, "Bahan penunjang")
    if (
        header_valid
        and not source_invalid
        and not allocation_invalid
        and not line_invalid
        and not source_limit
        and not allocation_limit
        and not load_limit
    ):
        try:
            run = create_inoculation_run(
                tenant=tenant,
                user=request.user,
                process_date=header.cleaned_data["process_date"],
                source_lines=source_rows,
                allocations=allocation_rows,
                material_lines=_material_lines(rows),
                recipe_version=header.cleaned_data.get("recipe_version"),
                note=header.cleaned_data["note"],
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Run Inokulasi {run.run_number} berhasil dicatat: "
                f"{run.good_count} baglog baik dari {run.baglog_count} diproses.",
            )
            return redirect("production-inoculation")
    messages.error(
        request, "Run Inokulasi belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request,
        "production/inoculation_form.html",
        _inoculation_context(
            request,
            header_form=header,
            source_forms=source_forms,
            allocation_forms=allocation_forms,
            line_forms=line_forms,
            modal_open=True,
        ),
    )


# ===== Produksi Bibit =====


def _bibit_context(
    request,
    *,
    header_form=None,
    line_forms=None,
    modal_open=False,
    edit_batch=None,
    edit_form=None,
    edit_line_forms=None,
    edit_modal_open=False,
    recipe_form=None,
    recipe_line_forms=None,
    recipe_modal_open=False,
):
    tenant = request.tenant
    query = (
        BibitBatch.objects.filter(tenant=tenant)
        .select_related(
            "variety",
            "recipe",
            "source_product__material__unit",
            "output_product__material__unit",
            "created_by",
            "started_by",
            "completed_by",
            "cancelled_by",
            "output_movement",
            "write_off_journal",
        )
        .prefetch_related("materials__material__unit")
    )
    search = (request.GET.get("q") or "").strip()
    status_filter = request.GET.get("status", "")
    if search:
        query = query.filter(
            Q(batch_number__icontains=search)
            | Q(variety__name__icontains=search)
            | Q(note__icontains=search)
        )
    if status_filter in BibitBatch.Status.values:
        query = query.filter(status=status_filter)
    else:
        status_filter = ""
    # Urutan kerja: draft dan batch berjalan tampil lebih dulu.
    query = query.annotate(
        work_priority=Case(
            When(status__in=[BibitBatch.Status.DRAFT, BibitBatch.Status.RUNNING], then=0),
            default=1,
        )
    ).order_by("work_priority", "-process_date", "-id")
    page_obj = paginate(query, request)
    header_form = header_form or BibitBatchForm(tenant=tenant)
    if line_forms is None:
        line_forms = [BibitMaterialLineForm(prefix="lines-0", tenant=tenant)]
    if edit_form is None and edit_batch is not None:
        if edit_batch.status == BibitBatch.Status.DRAFT:
            edit_form = BibitBatchForm(
                tenant=tenant,
                initial={
                    "process_date": edit_batch.process_date,
                    "variety": edit_batch.variety_id,
                    "recipe": edit_batch.recipe_id,
                    "target_filial": edit_batch.target_filial,
                    "source_quantity": edit_batch.source_quantity,
                    "bottle_count": edit_batch.bottle_count,
                    "note": edit_batch.note,
                },
            )
        else:
            edit_form = BibitRunningEditForm(
                initial={
                    "process_date": edit_batch.process_date,
                    "reject_sterilization": edit_batch.reject_sterilization,
                    "reject_inoculation": edit_batch.reject_inoculation,
                    "reject_incubation": edit_batch.reject_incubation,
                    "note": edit_batch.note,
                }
            )
    if (
        edit_line_forms is None
        and edit_batch is not None
        and edit_batch.status == BibitBatch.Status.DRAFT
    ):
        existing_lines = [
            line
            for line in edit_batch.materials.all()
            if line.material_id != edit_batch.source_product.material_id
        ]
        if not existing_lines:
            edit_line_forms = [BibitMaterialLineForm(prefix="edit-lines-0", tenant=tenant)]
        else:
            edit_line_forms = [
                BibitMaterialLineForm(
                    prefix=f"edit-lines-{index}",
                    tenant=tenant,
                    initial={
                        "phase": line.phase,
                        "material": line.material_id,
                        "quantity": line.quantity,
                    },
                )
                for index, line in enumerate(existing_lines)
            ]
    return {
        **_base_context(request),
        "page_title": "Produksi Bibit",
        "batches": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "status_filter": status_filter,
        "status_choices": BibitBatch.Status.choices,
        "form": header_form,
        "line_forms": line_forms,
        "line_form_template": BibitMaterialLineForm(
            prefix="lines-__prefix__", tenant=tenant
        ),
        "next_line_index": _next_line_index(line_forms),
        "max_lines": MAX_PRODUCTION_LINES,
        "modal_open": modal_open,
        "complete_form": BibitCompleteForm(),
        "cancel_form": BibitCancelForm(),
        "edit_batch": edit_batch,
        "edit_form": edit_form,
        "edit_line_forms": edit_line_forms or [],
        "edit_line_form_template": BibitMaterialLineForm(
            prefix="edit-lines-__prefix__", tenant=tenant
        ),
        "edit_next_line_index": _next_line_index(edit_line_forms or []),
        "edit_modal_open": edit_modal_open,
        "metrics": {
            **production_bibit_metrics(tenant),
            **bibit_inoculation_warnings(tenant),
        },
        "warnings": bibit_inoculation_warnings(tenant),
        "bibit_recipes": (
            BibitRecipe.objects.filter(tenant=tenant, created_by__isnull=False)
            .prefetch_related("lines__material__unit")
            .order_by("name", "id")
        ),
        "recipe_form": recipe_form or BibitRecipeForm(tenant=tenant),
        "recipe_line_forms": recipe_line_forms or [
            BibitMaterialLineForm(prefix="recipe-lines-0", tenant=tenant)
        ],
        "recipe_line_form_template": BibitMaterialLineForm(
            prefix="recipe-lines-__prefix__", tenant=tenant
        ),
        "recipe_next_line_index": _next_line_index(recipe_line_forms or []),
        "recipe_modal_open": recipe_modal_open,
    }


def _bibit_edit_material_lines(request, tenant):
    line_forms, rows, line_invalid, limit_exceeded = _line_forms_state(
        request.POST,
        "edit-lines",
        lambda prefix: BibitMaterialLineForm(
            request.POST, prefix=prefix, tenant=tenant
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=False,
        empty_message="",
    )
    return line_forms, rows, line_invalid, limit_exceeded


def _bibit_material_lines(request, tenant):
    line_forms, rows, line_invalid, limit_exceeded = _line_forms_state(
        request.POST,
        "lines",
        lambda prefix: BibitMaterialLineForm(
            request.POST, prefix=prefix, tenant=tenant
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=False,
        empty_message="",
    )
    return line_forms, rows, line_invalid, limit_exceeded

def _bibit_recipe_material_lines(request, tenant):
    return _line_forms_state(
        request.POST,
        "recipe-lines",
        lambda prefix: BibitMaterialLineForm(
            request.POST, prefix=prefix, tenant=tenant
        ),
        max_lines=MAX_PRODUCTION_LINES,
        required=True,
        empty_message="Tambahkan minimal satu bahan pada resep Persiapan Bahan.",
    )




@production_bibit_required
def production_bibit_list(request):
    warnings = bibit_inoculation_warnings(request.tenant)
    context = _bibit_context(request)
    context["warnings"] = warnings
    return render(request, "production/bibit.html", context)


@production_bibit_manager_required
def production_bibit_recipe_create(request):
    tenant = request.tenant
    if request.method != "POST":
        return render(request, "production/bibit_recipe_form.html", _bibit_context(request))
    header = BibitRecipeForm(request.POST, tenant=tenant)
    line_forms, rows, line_invalid, limit_exceeded = _bibit_recipe_material_lines(
        request, tenant
    )
    if limit_exceeded:
        _limit_error(header, "Resep Produksi Bibit")
    if header.is_valid() and rows and not line_invalid and not limit_exceeded:
        try:
            recipe = create_bibit_recipe(
                tenant=tenant, user=request.user,
                name=header.cleaned_data["name"], material_lines=rows,
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(request, f'Resep Persiapan Bahan "{recipe.name}" berhasil disimpan.')
            return redirect("production-bibit")
    messages.error(request, "Resep Produksi Bibit belum tersimpan. Periksa kembali bahan dan takarannya.")
    return render(
        request, "production/bibit_recipe_form.html",
        _bibit_context(
            request, recipe_form=header, recipe_line_forms=line_forms,
            recipe_modal_open=True,
        ),
    )


@production_bibit_manager_required
@require_POST
def production_bibit_recipe_toggle(request, recipe_id):
    try:
        recipe = toggle_bibit_recipe(tenant=request.tenant, recipe_id=recipe_id)
    except ValueError as error:
        messages.error(request, str(error))
    else:
        status = "diaktifkan" if recipe.is_active else "dinonaktifkan"
        messages.success(request, f'Resep "{recipe.name}" berhasil {status}.')
    return redirect("production-bibit")


@production_bibit_manager_required
@require_POST
def production_bibit_create(request):
    tenant = request.tenant
    header = BibitBatchForm(request.POST, tenant=tenant)
    if header.is_valid():
        try:
            batch = create_bibit_batch(
                tenant=tenant,
                user=request.user,
                process_date=header.cleaned_data["process_date"],
                variety_id=header.cleaned_data["variety"].pk,
                recipe_id=header.cleaned_data["recipe"].pk,
                target_filial=header.cleaned_data["target_filial"],
                source_quantity=header.cleaned_data["source_quantity"],
                bottle_count=header.cleaned_data["bottle_count"],
                note=header.cleaned_data["note"],
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Batch Produksi Bibit {batch.batch_number} berhasil dibuat dari resep "
                f"{batch.recipe.name} sebagai draft. Tahap berikutnya: mulai inkubasi "
                "agar bahan dan bibit induk dikonsumsi.",
            )
            return redirect("production-bibit")
    messages.error(
        request, "Batch Produksi Bibit belum tersimpan. Periksa kembali data pada formulir."
    )
    return render(
        request, "production/bibit.html",
        _bibit_context(request, header_form=header, modal_open=True),
    )


def _bibit_locked_fields_changed(batch, post):
    """Periksa apakah field yang terkunci setelah mulai berjalan ikut berubah."""
    if "variety" in post and str(post.get("variety") or "") != str(batch.variety_id):
        return True
    if "target_filial" in post and (post.get("target_filial") or "") != batch.target_filial:
        return True
    if "source_quantity" in post:
        try:
            if Decimal(post.get("source_quantity") or "0") != batch.source_quantity:
                return True
        except (InvalidOperation, TypeError, ValueError):
            return True
    if "bottle_count" in post:
        try:
            if int(post.get("bottle_count") or "0") != batch.bottle_count:
                return True
        except (TypeError, ValueError):
            return True
    return False


@production_bibit_manager_required
def production_bibit_edit(request, batch_id):
    tenant = request.tenant
    batch = get_object_or_404(BibitBatch, pk=batch_id, tenant=tenant)
    if request.method == "POST":
        is_draft = batch.status == BibitBatch.Status.DRAFT
        header = (
            BibitBatchForm(request.POST, tenant=tenant)
            if is_draft
            else BibitRunningEditForm(request.POST)
        )
        if not is_draft and _bibit_locked_fields_changed(batch, request.POST):
            header.add_error(
                None,
                "Resep, bahan, jumlah botol, induk, dan biaya terkunci setelah batch berjalan. "
                "Hanya tanggal dan catatan yang dapat diubah.",
            )
        if header.is_valid():
            try:
                if is_draft:
                    update_bibit_batch(
                        tenant=tenant, user=request.user, batch=batch,
                        process_date=header.cleaned_data["process_date"],
                        variety_id=header.cleaned_data["variety"].pk,
                        recipe_id=header.cleaned_data["recipe"].pk,
                        target_filial=header.cleaned_data["target_filial"],
                        source_quantity=header.cleaned_data["source_quantity"],
                        bottle_count=header.cleaned_data["bottle_count"],
                        note=header.cleaned_data["note"],
                    )
                else:
                    update_bibit_batch(
                        tenant=tenant, user=request.user, batch=batch,
                        process_date=header.cleaned_data["process_date"],
                        note=header.cleaned_data["note"],
                    )
            except ValueError as error:
                header.add_error(None, str(error))
            else:
                draft_hint = (
                    " Tahap berikutnya: mulai inkubasi dari daftar batch."
                    if is_draft
                    else ""
                )
                messages.success(
                    request,
                    f"Batch Produksi Bibit {batch.batch_number} diperbarui.{draft_hint}",
                )
                return redirect("production-bibit")
        messages.error(request, "Batch Produksi Bibit belum diperbarui. Periksa kembali data.")
        return render(
            request, "production/bibit.html",
            _bibit_context(request, edit_batch=batch, edit_form=header, edit_modal_open=True),
        )
    return render(
        request, "production/bibit.html",
        _bibit_context(request, edit_batch=batch, edit_modal_open=True),
    )


@production_bibit_manager_required
@require_POST
def production_bibit_delete(request, batch_id):
    try:
        delete_bibit_batch(tenant=request.tenant, batch_id=batch_id)
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Draft batch Produksi Bibit berhasil dihapus.")
    return redirect("production-bibit")


@production_bibit_manager_required
@require_POST
def production_bibit_start(request, batch_id):
    form = BibitStartForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Tanggal mulai inkubasi tidak valid.")
        return redirect("production-bibit")
    try:
        batch = start_bibit_batch(
            tenant=request.tenant, user=request.user, batch_id=batch_id,
            incubation_start=form.cleaned_data["incubation_start"] or timezone.localdate(),
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Batch {batch.batch_number} mulai berjalan; inkubasi dimulai "
            f"{batch.incubation_start:%d %b %Y}. Bahan dan bibit induk sudah dikonsumsi. "
            "Tahap berikutnya: selesaikan inkubasi untuk memposting stok bibit dan HPP.",
        )
    return redirect("production-bibit")


@production_bibit_manager_required
@require_POST
def production_bibit_complete(request, batch_id):
    tenant = request.tenant
    batch = get_object_or_404(BibitBatch, pk=batch_id, tenant=tenant)
    form = BibitCompleteForm(request.POST)
    if form.is_valid():
        try:
            batch = complete_bibit_batch(
                tenant=tenant,
                user=request.user,
                batch=batch,
                note=form.cleaned_data["note"],
                incubation_end=form.cleaned_data["incubation_end"],
            )
        except ValueError as error:
            messages.error(request, str(error))
        else:
            if batch.good_count:
                messages.success(
                    request,
                    f"Batch {batch.batch_number} selesai; {batch.good_count} botol bibit baik diterima "
                    "dan stok bibit sudah diperbarui.",
                )
            else:
                messages.warning(
                    request,
                    f"Batch {batch.batch_number} selesai tanpa bibit baik; "
                    "seluruh WIP dibebankan sebagai write-off.",
                )
    else:
        messages.error(request, "Data reject atau catatan belum valid.")
    return redirect("production-bibit")



@production_bibit_manager_required
@require_POST
def production_bibit_reject(request, batch_id):
    batch = get_object_or_404(BibitBatch, pk=batch_id, tenant=request.tenant)
    stage = request.POST.get("stage")
    try:
        entry = record_bibit_reject(
            tenant=request.tenant, batch_id=batch.pk, stage=stage,
            quantity=request.POST.get("quantity"), user=request.user,
            reason=request.POST.get("reason", ""),
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{entry.quantity} botol dicatat sebagai reject permanen.")
    return redirect("production-bibit")


@production_bibit_manager_required
@require_POST
def production_bibit_cancel(request, batch_id):
    tenant = request.tenant
    batch = get_object_or_404(BibitBatch, pk=batch_id, tenant=tenant)
    form = BibitCancelForm(request.POST)
    if form.is_valid():
        try:
            cancel_bibit_batch(
                tenant=tenant,
                user=request.user,
                batch=batch,
                reason=form.cleaned_data["reason"],
            )
        except ValueError as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                f"Batch {batch.batch_number} dibatalkan; WIP dibebankan sebagai write-off.",
            )
    else:
        messages.error(request, "Alasan pembatalan wajib diisi.")
    return redirect("production-bibit")


# ===== Overhead Produksi =====


def _overhead_context(
    request,
    *,
    month_start=None,
    form=None,
    modal_open=False,
    edit_item=None,
    edit_form=None,
    edit_modal_open=False,
):
    tenant = request.tenant
    month_start = month_start or parse_month(request.GET.get("month"))
    items = list(overhead_items(tenant, month_start))
    for item in items:
        if edit_item is not None and edit_item.pk == item.pk and edit_form is not None:
            item.edit_form = edit_form
        else:
            item.edit_form = ProductionOverheadItemForm(
                initial={
                    "category": item.category,
                    "description": item.description,
                    "amount": item.amount,
                }
            )
    summary = overhead_summary(tenant, month_start)
    preview = overhead_close_preview(tenant, month_start)
    is_final = preview["is_final"]
    can_close_month = is_tenant_owner(request.user, tenant)
    return {
        **_base_context(request),
        "page_title": "Overhead Produksi",
        "month_start": month_start,
        "month_value": month_value(month_start),
        "month_label": month_label(month_start),
        "previous_month": month_value(shift_month(month_start, -1)),
        "next_month": month_value(shift_month(month_start, 1)),
        "items": items,
        "summary": summary,
        "categories": category_totals(tenant, month_start),
        "preview": preview,
        "is_final": is_final,
        "status_tone": "success" if is_final else "warning",
        "status_icon": "check" if is_final else "clock",
        "form": form or ProductionOverheadItemForm(),
        "modal_open": modal_open,
        "edit_item": edit_item,
        "edit_modal_open": edit_modal_open,
        "can_close_month": can_close_month,
    }


@production_overhead_manager_required
def production_overhead(request):
    tenant = request.tenant
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "delete_overhead":
            item = get_object_or_404(
                ProductionOverheadItem, pk=request.POST.get("item_id"), tenant=tenant
            )
            month_start = item.period.period
            try:
                delete_overhead_item(tenant=tenant, item_id=item.pk)
            except ValueError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, "Item overhead berhasil dihapus.")
            return redirect(
                f"{reverse('production-overhead')}?month={month_value(month_start)}"
            )

        month_start = parse_month(request.POST.get("month"))
        edit_item = None
        item_id = request.POST.get("item_id")
        if item_id:
            edit_item = get_object_or_404(
                ProductionOverheadItem, pk=item_id, tenant=tenant
            )
        form = ProductionOverheadItemForm(request.POST)
        if form.is_valid():
            try:
                saved = save_overhead_item(
                    tenant=tenant,
                    user=request.user,
                    month_start=month_start,
                    category=form.cleaned_data["category"],
                    description=form.cleaned_data["description"],
                    amount=form.cleaned_data["amount"],
                    item=edit_item,
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                saved_month = saved.period.period
                messages.success(
                    request,
                    f"Item overhead {saved.description} untuk periode "
                    f"{saved_month:%B %Y} berhasil disimpan.",
                )
                return redirect(
                    f"{reverse('production-overhead')}?month={month_value(saved_month)}"
                )
        messages.error(
            request, "Item overhead belum tersimpan. Periksa kembali data pada formulir."
        )
        context = _overhead_context(
            request,
            month_start=month_start,
            form=form if edit_item is None else None,
            modal_open=edit_item is None,
            edit_item=edit_item,
            edit_form=form if edit_item is not None else None,
            edit_modal_open=edit_item is not None,
        )
        return render(request, "production/overhead.html", context)

    return render(request, "production/overhead.html", _overhead_context(request))


@production_overhead_owner_required
@require_POST
def production_overhead_close(request):
    month_start = parse_month(request.POST.get("month"))
    try:
        close_overhead_month(
            tenant=request.tenant, user=request.user, month_start=month_start
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Overhead {month_label(month_start)} berhasil ditutup dan dialokasikan ke Logging.",
        )
    return redirect(
        f"{reverse('production-overhead')}?month={month_value(month_start)}"
    )
