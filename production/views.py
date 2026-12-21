"""View modul Produksi Baglog: Mixing, Logging, Sterilisasi, Inokulasi."""

from functools import wraps

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Q, Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.angka import format_angka
from inventory.models import Material
from tenancy.access import (
    is_tenant_manager,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .forms import (
    AllocationLineForm,
    InoculationForm,
    InoculationSourceLineForm,
    LoggingForm,
    LoggingSourceLineForm,
    MaterialLineForm,
    MixingForm,
    MixingRecipeForm,
    SterilizationForm,
    VarietyForm,
)
from .models import (
    BaglogLogging,
    InoculationAllocation,
    InoculationRun,
    MixingBatch,
    MixingRecipe,
    SterilizationRun,
    Variety,
)
from .services import (
    INOCULATION_SUPPORT_KINDS,
    LOGGING_KINDS,
    MIXING_KINDS,
    STERILIZATION_KINDS,
    available_logging_queue,
    available_sterilization_queue,
    create_baglog_logging,
    create_inoculation_run,
    create_mixing_batch,
    create_mixing_recipe,
    create_sterilization_run,
    latest_mixing_recipe_versions,
    production_metrics,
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
    return {
        stage: feature_enabled(tenant, code)
        for stage, code in STAGE_FEATURES.items()
    }


def _base_context(request):
    return {
        "production_features": _enabled_stage_features(request.tenant),
        "can_manage": is_tenant_manager(request.user, request.tenant),
    }


def _paginate(queryset, request, *, page_size=12):
    return Paginator(queryset, page_size).get_page(request.GET.get("page"))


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


def _material_lines(rows):
    return [(row["material"], row["quantity"]) for row in rows]


def _limit_error(header_form, label):
    header_form.add_error(
        None, f"{label} maksimal memiliki {MAX_PRODUCTION_LINES} baris."
    )


# ===== Ringkasan =====


@production_required
def production_dashboard(request):
    tenant = request.tenant
    context = {
        **_base_context(request),
        "page_title": "Produksi Baglog",
        "metrics": production_metrics(tenant),
        "recent_allocations": (
            InoculationAllocation.objects.filter(run__tenant=tenant)
            .select_related("run", "variety")
            .order_by("-run__process_date", "-id")[:5]
        ),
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
            "logging_record", "created_by", "recipe_version__recipe"
        )
        .prefetch_related("materials__material__unit")
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(batch_number__icontains=search)
            | Q(note__icontains=search)
            | Q(recipe_version__recipe__name__icontains=search)
            | Q(logging_record__log_number__icontains=search)
        )
    page_obj = _paginate(query, request)
    batches = list(page_obj.object_list)
    for batch in batches:
        try:
            linked = batch.logging_record
        except BaglogLogging.DoesNotExist:
            linked = None
        batch.logging_record = linked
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
@require_POST
def mixing_create(request):
    tenant = request.tenant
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
        "production/mixing.html",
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
@require_POST
def mixing_recipe_create(request):
    tenant = request.tenant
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
        "production/mixing.html",
        _mixing_context(
            request,
            recipe_form=header,
            recipe_line_forms=line_forms,
            recipe_modal_open=True,
        ),
    )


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
    page_obj = _paginate(query, request)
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
        .exclude(logging_record__isnull=False)
        .count()
    )
    return {
        **_base_context(request),
        "page_title": "Logging Baglog",
        "loggings": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "form": header_form,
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
@require_POST
def logging_create(request):
    tenant = request.tenant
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
        "production/logging.html",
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
    page_obj = _paginate(query, request)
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
@require_POST
def sterilization_create(request):
    tenant = request.tenant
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
        "production/sterilization.html",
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
    page_obj = _paginate(query, request)
    header_form = header_form or InoculationForm()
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
@require_POST
def inoculation_create(request):
    tenant = request.tenant
    header = InoculationForm(request.POST)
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
        "production/inoculation.html",
        _inoculation_context(
            request,
            header_form=header,
            source_forms=source_forms,
            allocation_forms=allocation_forms,
            line_forms=line_forms,
            modal_open=True,
        ),
    )


# ===== Jenis jamur =====


@production_required
def variety_list(request):
    tenant = request.tenant
    query = Variety.objects.filter(tenant=tenant)
    search = (request.GET.get("q") or "").strip()
    status_filter = request.GET.get("status", "")
    if search:
        query = query.filter(
            Q(name__icontains=search) | Q(code__icontains=search)
        )
    if status_filter == "active":
        query = query.filter(is_active=True)
    elif status_filter == "inactive":
        query = query.filter(is_active=False)
    else:
        status_filter = ""
    page_obj = _paginate(query, request)
    all_varieties = Variety.objects.filter(tenant=tenant)
    page_varieties = list(page_obj.object_list)
    if page_varieties:
        from django.contrib.contenttypes.models import ContentType

        from pricing.models import PriceSnapshot

        content_type = ContentType.objects.get_for_model(Variety)
        market_prices = {}
        for snapshot in (
            PriceSnapshot.objects.filter(
                tenant=tenant,
                content_type=content_type,
                object_id__in=[variety.pk for variety in page_varieties],
                price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
            )
            .order_by("-effective_at", "-id")
            .values_list("object_id", "amount")
        ):
            market_prices.setdefault(snapshot[0], snapshot[1])
        for variety in page_varieties:
            variety.market_price = market_prices.get(variety.pk)
    return render(
        request,
        "production/varieties.html",
        {
            **_base_context(request),
            "page_title": "Jenis Jamur",
            "varieties": page_varieties,
            "page_obj": page_obj,
            "search_query": search,
            "status_filter": status_filter,
            "metrics": {
                "total": all_varieties.count(),
                "active": all_varieties.filter(is_active=True).count(),
                "inactive": all_varieties.filter(is_active=False).count(),
            },
        },
    )


@production_manager_required
def variety_create(request):
    tenant = request.tenant
    form = VarietyForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        try:
            variety = form.save(commit=False)
            variety.tenant = tenant
            variety.save()
        except (ValueError, IntegrityError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, f"Jenis jamur {variety.name} ditambahkan.")
            return redirect("production-variety-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            **_base_context(request),
            "page_title": "Tambah Jenis Jamur",
            "form": form,
            "submit_label": "Simpan jenis jamur",
            "cancel_url": "production-variety-list",
        },
    )


@production_manager_required
def variety_edit(request, variety_id):
    tenant = request.tenant
    variety = get_object_or_404(Variety, pk=variety_id, tenant=tenant)
    form = VarietyForm(request.POST or None, instance=variety, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        try:
            variety = form.save()
        except (ValueError, IntegrityError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, f"Jenis jamur {variety.name} diperbarui.")
            return redirect("production-variety-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            **_base_context(request),
            "page_title": "Ubah Jenis Jamur",
            "form": form,
            "submit_label": "Simpan perubahan",
            "cancel_url": "production-variety-list",
        },
    )
