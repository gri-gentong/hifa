"""View modul inventori: stok material, mutasi, pemasok, dan pembelian."""

from decimal import Decimal
from functools import wraps
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Case, F, Q, When
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.angka import format_angka, format_rupiah
from tenancy.access import (
    is_tenant_manager,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .forms import (
    MAX_PURCHASE_LINES,
    MaterialForm,
    MaterialImportForm,
    MaterialPriceCorrectionForm,
    MaterialPurchaseForm,
    MaterialPurchaseLineForm,
    MaterialPurchasePaymentForm,
    StockMovementForm,
    SupplierForm,
)
from .material_excel import (
    MAX_ROWS,
    MODE_CREATE,
    confirm_import,
    load_preview,
    make_error_report,
    make_export_workbook,
    make_template,
    preview_workbook,
    sign_preview,
    summarize_preview,
)
from .models import (
    Material,
    MaterialBalance,
    MaterialImportBatch,
    MaterialMovement,
    MaterialPurchase,
    Supplier,
)
from .services import (
    correct_material_input_price,
    create_purchase_draft,
    delete_purchase_draft,
    ensure_default_units,
    material_metrics,
    pay_purchase,
    post_material_movement,
    preview_material_price_correction,
    purchase_paid,
    purchase_remaining,
    purchase_total,
    receive_purchase,
)

XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


def inventory_required(view_func):
    """Wajib login, anggota tenant, dan fitur Persediaan Bahan aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "stock-material"):
            return HttpResponseForbidden("Modul Persediaan Bahan belum aktif untuk tenant ini.")
        return view_func(request, *args, **kwargs)

    return wrapped


def inventory_manager_required(view_func):
    """Aksi tulis inventori hanya untuk owner, admin, atau manajer tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = inventory_required(
            tenant_roles_required(
                Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def _paginate(queryset, request, *, page_size=12, parameter="page"):
    return Paginator(queryset, page_size).get_page(request.GET.get(parameter))


def _filtered_materials(request):
    items = (
        Material.objects.filter(tenant=request.tenant)
        .select_related("unit", "balance", "bibit_product__variety")
        .order_by("name", "id")
    )
    search = (request.GET.get("q") or "").strip()
    stock_filter = request.GET.get("stock", "")
    if search:
        items = items.filter(name__icontains=search)
    if stock_filter == "low":
        items = items.filter(
            Q(balance__on_hand__lte=F("minimum_stock")) | Q(balance__isnull=True)
        )
    elif stock_filter != "":
        stock_filter = ""
    usage_filter = request.GET.get("penggunaan", "")
    if usage_filter in Material.Usage.values:
        items = items.filter(usage=usage_filter)
    else:
        usage_filter = ""
    phase_filter = request.GET.get("fase", "")
    if phase_filter in Material.ProductionPhase.values:
        items = items.filter(production_phase=phase_filter)
    else:
        phase_filter = ""
    bibit_filter = request.GET.get("jenis_bibit", "")
    if bibit_filter not in ("F0", "F1", "F2"):
        bibit_filter = ""
    else:
        items = items.filter(bibit_product__filial=bibit_filter)
    return items, search, stock_filter, usage_filter, phase_filter, bibit_filter


def _bibit_summary(tenant):
    from production.models import BibitProduct, Variety

    varieties = list(
        Variety.objects.filter(tenant=tenant, is_active=True).order_by("name", "id")
    )
    if not varieties:
        return []
    products = {
        (product.variety_id, product.filial): product
        for product in BibitProduct.objects.filter(
            tenant=tenant,
            is_active=True,
            variety__tenant=tenant,
            variety__is_active=True,
        ).select_related("material__unit", "material__balance")
    }
    cards = []
    for filial in ("F0", "F1", "F2"):
        items = []
        for variety in varieties:
            product = products.get((variety.pk, filial))
            material = product.material if product else None
            items.append(
                {
                    "variety": variety,
                    "material": material,
                    "stock": material.current_stock if material else Decimal("0"),
                    "unit_name": material.unit.name if material else "Botol",
                }
            )
        cards.append({"filial": filial, "items": items})
    return cards


def _xlsx_response(content, filename):
    response = HttpResponse(content, content_type=XLSX_CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@inventory_required
def material_list(request):
    tenant = request.tenant
    (
        items,
        search,
        stock_filter,
        usage_filter,
        phase_filter,
        bibit_filter,
    ) = _filtered_materials(request)
    page_obj = _paginate(items, request)
    for item in page_obj.object_list:
        try:
            product = item.bibit_product
        except Exception:
            product = None
        item.bibit_variety = product.variety.name if product else ""
        item.bibit_filial = product.filial if product else ""
    export_params = {}
    if search:
        export_params["q"] = search
    if stock_filter:
        export_params["stock"] = stock_filter
    if usage_filter:
        export_params["penggunaan"] = usage_filter
    if phase_filter:
        export_params["fase"] = phase_filter
    if bibit_filter:
        export_params["jenis_bibit"] = bibit_filter
    export_query = f"?{urlencode(export_params)}" if export_params else ""

    movements = (
        MaterialMovement.objects.filter(tenant=tenant)
        .select_related("material", "material__unit", "created_by", "finance_journal")
        .order_by("-recorded_at", "-id")
    )
    movement_kind = request.GET.get("movement_kind", "")
    if movement_kind in MaterialMovement.Kind.values:
        movements = movements.filter(kind=movement_kind)
    else:
        movement_kind = ""
    if search:
        movements = movements.filter(material__name__icontains=search)
    movement_page_obj = _paginate(movements, request, page_size=10, parameter="movement_page")

    from production.services import bibit_inoculation_warnings

    return render(
        request,
        "inventory/materials.html",
        {
            "page_title": "Persediaan Bahan",
            "materials": page_obj.object_list,
            "page_obj": page_obj,
            "movements": movement_page_obj.object_list,
            "movement_page_obj": movement_page_obj,
            "search_query": search,
            "stock_filter": stock_filter,
            "usage_filter": usage_filter,
            "phase_filter": phase_filter,
            "bibit_filter": bibit_filter,
            "bibit_filial_choices": (("F0", "F0"), ("F1", "F1"), ("F2", "F2")),
            "bibit_summary": _bibit_summary(tenant),
            "bibit_warnings": bibit_inoculation_warnings(tenant),
            "usage_choices": Material.Usage.choices,
            "phase_choices": Material.ProductionPhase.choices,
            "export_query": export_query,
            "movement_kind": movement_kind,
            "movement_kind_choices": MaterialMovement.Kind.choices,
            "metrics": {
                **material_metrics(tenant),
                "movement_count": MaterialMovement.objects.filter(tenant=tenant).count(),
            },
            "can_manage": is_tenant_manager(request.user, tenant),
        },
    )


@inventory_manager_required
def material_create(request):
    tenant = request.tenant
    ensure_default_units(tenant)
    form = MaterialForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        opening_stock = form.cleaned_data.get("opening_stock") or Decimal("0")
        if opening_stock > 0:
            from finance.posting import material_opening_setup_error

            setup_error = material_opening_setup_error(
                tenant, timezone.localdate(), user=request.user
            )
            if setup_error:
                form.add_error("opening_stock", setup_error)
        if not form.errors:
            try:
                with transaction.atomic():
                    material = form.save(commit=False)
                    material.tenant = tenant
                    material.save()
                    MaterialBalance.objects.create(material=material)
                    if opening_stock > 0:
                        post_material_movement(
                            tenant=tenant,
                            material_id=material.pk,
                            kind=MaterialMovement.Kind.OPENING,
                            quantity=opening_stock,
                            unit_cost=material.unit_price,
                            note="Saldo awal saat material ditambahkan",
                            user=request.user,
                        )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, f"Material {material.name} berhasil ditambahkan.")
                return redirect("material-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Tambah Material",
            "form": form,
            "submit_label": "Simpan material",
            "cancel_url": "material-list",
        },
    )


@inventory_manager_required
def material_edit(request, material_id):
    tenant = request.tenant
    material = get_object_or_404(Material, pk=material_id, tenant=tenant)
    ensure_default_units(tenant)
    form = MaterialForm(request.POST or None, instance=material, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        try:
            material = form.save()
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, f"Material {material.name} diperbarui.")
            return redirect("material-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Ubah Material",
            "form": form,
            "submit_label": "Simpan perubahan",
            "cancel_url": "material-list",
        },
    )


@inventory_manager_required
def material_movement(request):
    tenant = request.tenant
    form = StockMovementForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            movement = post_material_movement(
                tenant=tenant,
                material_id=data["material"].pk,
                kind=data["kind"],
                quantity=data["quantity"],
                unit_cost=data["unit_cost"],
                note=data["note"],
                user=request.user,
            )
        except ValueError as error:
            message = str(error)
            if "biaya" in message.lower():
                form.add_error("unit_cost", message)
            elif "stok" in message.lower() and "tidak cukup" in message.lower():
                form.add_error("quantity", message)
            else:
                form.add_error(None, message)
        else:
            material = data["material"]
            unit_name = material.unit.name
            messages.success(
                request,
                f"Mutasi stok {material.name} berhasil dicatat: "
                f"{movement.get_kind_display()} {format_angka(data['quantity'])} {unit_name}; "
                f"saldo sekarang {format_angka(material.current_stock)} {unit_name}.",
            )
            return redirect("material-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Catat Mutasi Stok",
            "form": form,
            "submit_label": "Catat mutasi",
            "cancel_url": "material-list",
        },
    )


@inventory_manager_required
def material_price_correction(request, material_id):
    tenant = request.tenant
    material = get_object_or_404(
        Material.objects.select_related("unit", "balance"), pk=material_id, tenant=tenant
    )
    initial = {}
    movement_id = request.GET.get("movement", "")
    if str(movement_id).isdigit():
        initial["movement"] = movement_id
    form = MaterialPriceCorrectionForm(
        request.POST or None, tenant=tenant, material=material, initial=initial
    )
    action = request.POST.get("action", "preview") if request.method == "POST" else "preview"
    preview = None
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            plan = preview_material_price_correction(
                tenant=tenant,
                movement_id=data["movement"].pk,
                new_unit_cost=data["new_unit_cost"],
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            if action == "apply":
                try:
                    result = correct_material_input_price(
                        tenant=tenant,
                        movement_id=data["movement"].pk,
                        new_unit_cost=data["new_unit_cost"],
                        reason=data["reason"],
                        user=request.user,
                    )
                except ValueError as error:
                    form.add_error(None, str(error))
                else:
                    journal = result.get("journal")
                    if journal is None:
                        journal_note = " tanpa jurnal keuangan."
                    elif journal.status == "posted":
                        journal_note = f" dan jurnal {journal.number} diposting."
                    else:
                        journal_note = (
                            f". Jurnal {journal.number} berstatus draft menunggu posting owner."
                        )
                    messages.success(
                        request,
                        f"{result['mode_label']} {material.name} diterapkan: "
                        f"nilai persediaan {format_rupiah(result['value_before'])} → "
                        f"{format_rupiah(result['value_after'])}"
                        f"{journal_note}",
                    )
                    return redirect(
                        "pricing-history",
                        app_label="inventory",
                        model_name="material",
                        object_id=material.pk,
                    )
            else:
                preview = plan
    return render(
        request,
        "inventory/price_correction.html",
        {
            "page_title": f"Koreksi Harga {material.name}",
            "form": form,
            "material": material,
            "preview": preview,
            "cancel_url": "material-list",
            "module": "inventory",
            "can_manage": is_tenant_manager(request.user, tenant),
        },
    )


@inventory_required
def material_export(request):
    items, _search, _stock, _usage, _phase, _bibit_filter = _filtered_materials(request)
    filename = f"persediaan-bahan-{timezone.localdate():%Y%m%d}.xlsx"
    return _xlsx_response(make_export_workbook(items), filename)


@inventory_required
def material_import_template(request):
    return _xlsx_response(
        make_template(request.tenant), "template-impor-bahan-hifa.xlsx"
    )


@inventory_manager_required
def material_import(request):
    tenant = request.tenant
    preview_rows = None
    preview_summary = None
    preview_mode = ""
    preview_file_name = ""
    if request.method == "POST":
        request.session.pop("material_import_token", None)
        form = MaterialImportForm(request.POST, request.FILES)
        if form.is_valid():
            upload = form.cleaned_data["file"]
            mode = form.cleaned_data["mode"]
            try:
                rows = preview_workbook(
                    upload, tenant, mode=mode, user=request.user
                )
            except ValueError as error:
                form.add_error("file", str(error))
                request.session.pop("material_import_token", None)
            else:
                preview_rows = rows
                preview_summary = summarize_preview(rows)
                preview_mode = mode
                preview_file_name = upload.name[:255]
                request.session["material_import_token"] = sign_preview(
                    rows, tenant, request.user, mode, preview_file_name
                )
    else:
        form = MaterialImportForm(initial={"mode": MODE_CREATE})
    history = (
        MaterialImportBatch.objects.filter(tenant=tenant)
        .select_related("imported_by")
        .order_by("-created_at", "-id")[:10]
    )
    return render(
        request,
        "inventory/material_import.html",
        {
            "page_title": "Impor Bahan dari Excel",
            "form": form,
            "preview_rows": preview_rows,
            "preview_summary": preview_summary,
            "preview_mode": preview_mode,
            "preview_mode_label": dict(
                MaterialImportBatch.Mode.choices
            ).get(preview_mode, ""),
            "preview_file_name": preview_file_name,
            "can_confirm": bool(
                preview_summary and not preview_summary["has_errors"]
            ),
            "import_history": history,
            "max_rows": MAX_ROWS,
        },
    )


@inventory_manager_required
@require_POST
def material_import_confirm(request):
    token = request.session.get("material_import_token", "")
    try:
        result = confirm_import(token, request.tenant, request.user)
    except ValueError as error:
        messages.error(request, str(error))
        request.session.pop("material_import_token", None)
        return redirect("material-import")
    request.session.pop("material_import_token", None)
    parts = []
    if result["created"]:
        parts.append(f"{result['created']} bahan baru")
    if result["updated"]:
        parts.append(f"{result['updated']} bahan diperbarui")
    messages.success(
        request, f"Impor selesai: {', '.join(parts) or 'tidak ada perubahan'}."
    )
    return redirect("material-list")


@inventory_manager_required
def material_import_error(request):
    token = request.session.get("material_import_token", "")
    try:
        payload = load_preview(token, request.tenant, request.user)
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("material-import")
    return _xlsx_response(
        make_error_report(payload["rows"]), "laporan-error-impor-bahan.xlsx"
    )


@inventory_required
def supplier_list(request):
    tenant = request.tenant
    suppliers = Supplier.objects.filter(tenant=tenant).order_by("name", "id")
    search = (request.GET.get("q") or "").strip()
    status_filter = request.GET.get("status", "")
    if search:
        suppliers = suppliers.filter(
            Q(name__icontains=search)
            | Q(phone__icontains=search)
            | Q(email__icontains=search)
        )
    if status_filter == "active":
        suppliers = suppliers.filter(is_active=True)
    elif status_filter == "inactive":
        suppliers = suppliers.filter(is_active=False)
    else:
        status_filter = ""
    page_obj = _paginate(suppliers, request)
    all_suppliers = Supplier.objects.filter(tenant=tenant)
    return render(
        request,
        "inventory/suppliers.html",
        {
            "page_title": "Pemasok",
            "suppliers": page_obj.object_list,
            "page_obj": page_obj,
            "search_query": search,
            "status_filter": status_filter,
            "metrics": {
                "total": all_suppliers.count(),
                "active": all_suppliers.filter(is_active=True).count(),
                "inactive": all_suppliers.filter(is_active=False).count(),
            },
            "can_manage": is_tenant_manager(request.user, tenant),
        },
    )


@inventory_manager_required
def supplier_create(request):
    tenant = request.tenant
    form = SupplierForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        supplier = form.save(commit=False)
        supplier.tenant = tenant
        try:
            supplier.full_clean()
            supplier.save()
        except (ValidationError, IntegrityError):
            form.add_error(None, "Pemasok dengan nama tersebut sudah ada di tenant ini.")
        else:
            messages.success(request, f"Pemasok {supplier.name} ditambahkan.")
            return redirect("supplier-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Tambah Pemasok",
            "form": form,
            "submit_label": "Simpan pemasok",
            "cancel_url": "supplier-list",
        },
    )


@inventory_manager_required
def supplier_edit(request, supplier_id):
    tenant = request.tenant
    supplier = get_object_or_404(Supplier, pk=supplier_id, tenant=tenant)
    form = SupplierForm(request.POST or None, instance=supplier, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        try:
            supplier = form.save()
        except (ValidationError, IntegrityError):
            form.add_error(None, "Pemasok dengan nama tersebut sudah ada di tenant ini.")
        else:
            messages.success(request, f"Pemasok {supplier.name} diperbarui.")
            return redirect("supplier-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Ubah Pemasok",
            "form": form,
            "submit_label": "Simpan perubahan",
            "cancel_url": "supplier-list",
        },
    )


def _purchase_queryset(tenant):
    return (
        MaterialPurchase.objects.filter(tenant=tenant)
        .select_related("supplier", "created_by", "received_by", "finance_journal")
        .prefetch_related("lines__material__unit", "payments")
    )


def _decorate_purchases(purchases):
    for purchase in purchases:
        purchase.lines_list = list(purchase.lines.all())
        purchase.payments_list = list(purchase.payments.all())
        purchase.total = purchase_total(purchase)
        purchase.paid = purchase_paid(purchase)
        purchase.remaining = purchase_remaining(purchase)
    return purchases


def _purchase_list_context(
    request,
    *,
    purchase_form=None,
    line_forms=None,
    payment_form=None,
    purchase_modal_open=False,
    payment_modal_open=False,
):
    tenant = request.tenant
    query = _purchase_queryset(tenant)
    status_filter = request.GET.get("status", "")
    if status_filter in MaterialPurchase.Status.values:
        query = query.filter(status=status_filter)
    else:
        status_filter = ""
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(reference__icontains=search)
            | Q(supplier__name__icontains=search)
            | Q(note__icontains=search)
        )
    # Urutan kerja: draft yang menunggu penerimaan tampil lebih dulu.
    query = query.annotate(
        work_priority=Case(
            When(status=MaterialPurchase.Status.DRAFT, then=0),
            default=1,
        )
    ).order_by("work_priority", "-purchase_date", "-id")
    page_obj = _paginate(query, request)
    purchases = _decorate_purchases(list(page_obj.object_list))
    line_forms = line_forms if line_forms is not None else [
        MaterialPurchaseLineForm(prefix="lines-0", tenant=tenant)
    ]
    next_line_index = 0
    for line_form in line_forms:
        parts = (line_form.prefix or "").split("-")
        if len(parts) >= 2 and parts[1].isdigit():
            next_line_index = max(next_line_index, int(parts[1]) + 1)
    next_line_index = max(next_line_index, len(line_forms))
    purchase_form = purchase_form or MaterialPurchaseForm(tenant=tenant)
    payable_purchases = _decorate_purchases(
        list(
            _purchase_queryset(tenant).filter(
                status=MaterialPurchase.Status.RECEIVED,
                payment_type=MaterialPurchase.PaymentType.CREDIT,
            )
        )
    )
    total_payable = sum((purchase.remaining for purchase in payable_purchases), Decimal("0"))
    payment_form = payment_form or MaterialPurchasePaymentForm(tenant=tenant)
    outstanding_ids = [
        purchase.pk for purchase in payable_purchases if purchase.remaining > 0
    ]
    payment_form.fields["purchase"].queryset = MaterialPurchase.objects.filter(
        pk__in=outstanding_ids
    ).select_related("supplier")
    return {
        "page_title": "Pembelian Bahan",
        "purchases": purchases,
        "page_obj": page_obj,
        "status_filter": status_filter,
        "status_choices": MaterialPurchase.Status.choices,
        "search_query": search,
        "can_manage": is_tenant_manager(request.user, tenant),
        "purchase_form": purchase_form,
        "purchase_line_forms": line_forms,
        "purchase_line_template": MaterialPurchaseLineForm(
            prefix="lines-__prefix__", tenant=tenant
        ),
        "max_purchase_lines": MAX_PURCHASE_LINES,
        "next_line_index": next_line_index,
        "purchase_modal_open": purchase_modal_open,
        "payment_form": payment_form,
        "payment_modal_open": payment_modal_open,
        "total_payable": total_payable,
        "draft_count": MaterialPurchase.objects.filter(
            tenant=tenant, status=MaterialPurchase.Status.DRAFT
        ).count(),
        "received_count": MaterialPurchase.objects.filter(
            tenant=tenant, status=MaterialPurchase.Status.RECEIVED
        ).count(),
        "payable_count": sum(1 for purchase in payable_purchases if purchase.remaining > 0),
    }


@inventory_required
def material_purchases(request):
    return render(request, "inventory/purchases.html", _purchase_list_context(request))


@inventory_manager_required
def material_purchase_create(request):
    tenant = request.tenant
    if request.method != "POST":
        context = _purchase_list_context(request, purchase_modal_open=True)
        return render(request, "inventory/purchase_form.html", context)
    header = MaterialPurchaseForm(request.POST, tenant=tenant)
    header_valid = header.is_valid()
    submitted_indexes = sorted(
        {
            int(key.split("-")[1])
            for key in request.POST
            if key.startswith("lines-")
            and len(key.split("-")) >= 3
            and key.split("-")[1].isdecimal()
        }
    )
    limit_exceeded = len(submitted_indexes) > MAX_PURCHASE_LINES or any(
        index >= MAX_PURCHASE_LINES for index in submitted_indexes
    )
    if limit_exceeded:
        header.add_error(None, f"Pembelian maksimal memiliki {MAX_PURCHASE_LINES} baris material.")
        submitted_indexes = []
    line_indexes = submitted_indexes or [0]
    rows = []
    line_forms = []
    line_invalid = False
    for index in line_indexes:
        line_form = MaterialPurchaseLineForm(
            request.POST, tenant=tenant, prefix=f"lines-{index}"
        )
        line_forms.append(line_form)
        if line_form.is_valid():
            if line_form.cleaned_data:
                rows.append(line_form.cleaned_data)
        else:
            line_invalid = True
    if not rows and not line_invalid and not limit_exceeded:
        line_forms[0].add_error(None, "Tambahkan minimal satu baris bahan.")
        line_invalid = True
    if header_valid and rows and not line_invalid:
        try:
            purchase = create_purchase_draft(
                tenant=tenant,
                user=request.user,
                purchase_date=header.cleaned_data["purchase_date"],
                supplier=header.cleaned_data["supplier"],
                payment_type=header.cleaned_data["payment_type"],
                extra_cost=header.cleaned_data["extra_cost"],
                note=header.cleaned_data["note"],
                line_data=rows,
            )
        except ValueError as error:
            header.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Draft pembelian {purchase.reference or '#' + str(purchase.pk)} berhasil dibuat. "
                "Stok belum bertambah. Tahap berikutnya: buka rincian lalu terima barang "
                "agar stok dan harga rata-rata diperbarui.",
            )
            return redirect("material-purchases")
    messages.error(
        request, "Draft pembelian belum tersimpan. Periksa kembali data pada formulir."
    )
    context = _purchase_list_context(
        request,
        purchase_form=header,
        line_forms=line_forms,
        purchase_modal_open=True,
    )
    return render(request, "inventory/purchase_form.html", context)


def _purchase_redirect(request, purchase):
    if request.POST.get("next") == "list":
        return redirect("material-purchases")
    return redirect("material-purchase-detail", purchase_id=purchase.pk)


def _purchase_detail_context(
    request,
    purchase,
    *,
    payment_form=None,
    payment_modal_open=False,
):
    purchase.lines_list = list(purchase.lines.select_related("material__unit").all())
    purchase.payments_list = list(purchase.payments.all())
    purchase.total = purchase_total(purchase)
    purchase.paid = purchase_paid(purchase)
    purchase.remaining = purchase_remaining(purchase)
    if payment_form is None:
        payment_form = MaterialPurchasePaymentForm(tenant=request.tenant)
        payment_form.fields["purchase"].initial = purchase.pk
    payment_form.fields["purchase"].queryset = MaterialPurchase.objects.filter(
        pk=purchase.pk
    ).select_related("supplier")
    payment_form.fields["purchase"].widget = forms.HiddenInput()
    return {
        "page_title": f"Pembelian {purchase.reference or '#' + str(purchase.pk)}",
        "purchase": purchase,
        "lines": purchase.lines_list,
        "payments": purchase.payments_list,
        "payment_form": payment_form,
        "payment_modal_open": payment_modal_open,
        "can_manage": is_tenant_manager(request.user, request.tenant),
    }


@inventory_required
def material_purchase_detail(request, purchase_id):
    purchase = get_object_or_404(_purchase_queryset(request.tenant), pk=purchase_id)
    return render(
        request,
        "inventory/purchase_detail.html",
        _purchase_detail_context(request, purchase),
    )


@inventory_manager_required
@require_POST
def material_purchase_receive(request, purchase_id):
    purchase = get_object_or_404(MaterialPurchase, tenant=request.tenant, pk=purchase_id)
    try:
        purchase = receive_purchase(
            tenant=request.tenant, purchase_id=purchase.pk, user=request.user
        )
    except ValueError as error:
        messages.error(request, str(error))
        return _purchase_redirect(request, purchase)
    journal = purchase.finance_journal
    remaining = purchase_remaining(purchase)
    if journal is None:
        messages.success(
            request,
            f"Barang dari pembelian {purchase.reference or '#' + str(purchase.pk)} diterima "
            "dan stok diperbarui.",
        )
    elif journal.status == "posted":
        messages.success(
            request,
            f"Barang diterima, stok dan biaya rata-rata diperbarui, dan jurnal {journal.number} diposting."
            + (
                f" Sisa utang {format_rupiah(remaining)} dapat dibayar dari daftar pembelian."
                if remaining > 0
                else ""
            ),
        )
    else:
        messages.success(
            request,
            f"Barang diterima dan stok diperbarui. Jurnal {journal.number} menunggu posting owner."
            + (
                f" Sisa utang {format_rupiah(remaining)} dapat dibayar dari daftar pembelian."
                if remaining > 0
                else ""
            ),
        )
    return _purchase_redirect(request, purchase)


@inventory_manager_required
@require_POST
def material_purchase_pay(request):
    tenant = request.tenant
    form = MaterialPurchasePaymentForm(request.POST, tenant=tenant)
    origin = request.POST.get("origin", "list")
    if form.is_valid():
        data = form.cleaned_data
        try:
            payment = pay_purchase(
                tenant=tenant,
                purchase_id=data["purchase"].pk,
                user=request.user,
                payment_date=data["payment_date"],
                amount=data["amount"],
                reference=data["reference"],
                note=data["note"],
            )
        except ValueError as error:
            form.add_error("amount", str(error))
        else:
            journal = payment.finance_journal
            if journal is None:
                messages.success(
                    request, "Pembayaran utang pembelian dicatat, tanpa jurnal keuangan."
                )
            elif journal.status == "posted":
                messages.success(
                    request,
                    f"Pembayaran utang dicatat dan jurnal {journal.number} diposting.",
                )
            else:
                messages.success(
                    request,
                    f"Pembayaran utang dicatat. Jurnal {journal.number} menunggu posting owner.",
                )
            remaining = purchase_remaining(data["purchase"])
            messages.info(
                request,
                f"Sisa utang pembelian {data['purchase'].reference or '#' + str(data['purchase'].pk)} "
                f"sekarang {format_rupiah(remaining)}.",
            )
            return _purchase_redirect(request, data["purchase"])
    messages.error(
        request, "Pembayaran utang belum tersimpan. Periksa kembali data pada formulir."
    )
    if origin == "detail" and str(request.POST.get("purchase", "")).isdigit():
        purchase = MaterialPurchase.objects.filter(
            tenant=tenant, pk=request.POST.get("purchase")
        ).first()
        if purchase is not None:
            purchase = get_object_or_404(_purchase_queryset(tenant), pk=purchase.pk)
            return render(
                request,
                "inventory/purchase_detail.html",
                _purchase_detail_context(
                    request, purchase, payment_form=form, payment_modal_open=True
                ),
            )
    context = _purchase_list_context(
        request, payment_form=form, payment_modal_open=True
    )
    return render(request, "inventory/purchases.html", context)


@inventory_manager_required
@require_POST
def material_purchase_delete(request, purchase_id):
    try:
        delete_purchase_draft(tenant=request.tenant, purchase_id=purchase_id)
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Draft pembelian dihapus.")
    return redirect("material-purchases")
