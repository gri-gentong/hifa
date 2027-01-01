"""View operasional modul Penjualan Produk."""

from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Case, Prefetch, Sum, When
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.angka import format_rupiah
from tenancy.access import (
    is_tenant_manager,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .costs import invoice_totals
from .forms import (
    CustomerForm,
    FulfillmentForm,
    PaymentForm,
    SalePriceForm,
    SalesOrderForm,
    SalesOrderLineForm,
    SalesOrderLineFormSet,
)
from .models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesLateCost,
    SalesOrder,
    SalesProduct,
    SalesReservation,
)
from .services import (
    PAID_TOTAL_ALIAS,
    allowed_sales_products,
    baglog_stock_rows,
    confirm_sales_order,
    create_sales_order,
    customer_queryset,
    fulfill_sales_order,
    invoice_balance,
    invoice_payment_status,
    invoice_queryset,
    order_line_progress,
    order_lines_with_progress,
    order_queryset,
    receivable_queryset,
    record_sales_payment,
    reject_or_cancel_sales_order,
    reserve_new_sales_stock,
    resolve_sales_product_choice,
    sale_price_rows,
    sales_metrics,
    save_customer,
    save_sale_price,
    stock_rows,
)

ZERO = Decimal("0")
PAGE_SIZE = 25

SALES_FORBIDDEN_MESSAGE = "Modul Penjualan belum aktif untuk tenant ini."
CUSTOMER_FORBIDDEN_MESSAGE = "Modul Pelanggan belum aktif untuk tenant ini."

ORDER_STATUS_META = {
    SalesOrder.Status.SUBMITTED: ("Diajukan", "info", "clock"),
    SalesOrder.Status.APPROVED: ("Disetujui", "success", "check"),
    SalesOrder.Status.PARTIAL: ("Dipenuhi sebagian", "warning", "clock"),
    SalesOrder.Status.FULFILLED: ("Dipenuhi", "success", "check"),
    SalesOrder.Status.REJECTED: ("Ditolak", "danger", "close"),
    SalesOrder.Status.CANCELLED: ("Dibatalkan", "danger", "close"),
}

COST_STATUS_META = {
    SalesInvoiceLine.CostStatus.PROVISIONAL: ("Provisional", "warning", "clock"),
    SalesInvoiceLine.CostStatus.FINAL: ("Final", "success", "check"),
}

PAYMENT_STATUS_VALUES = ("unpaid", "partial", "paid")
CUSTOMER_STATUS_CHOICES = (
    ("", "Semua status"),
    ("active", "Aktif"),
    ("inactive", "Nonaktif"),
)
PAYMENT_STATUS_CHOICES = (
    ("", "Semua status pembayaran"),
    ("unpaid", "Belum dibayar"),
    ("partial", "Dibayar sebagian"),
    ("paid", "Lunas"),
)
PAYMENT_STATUS_FILTER_CHOICES = (
    ("", "Semua status pembayaran"),
    ("unpaid", "Belum dibayar"),
    ("partial", "Dibayar sebagian"),
)
COST_STATUS_CHOICES = (
    ("", "Semua status biaya"),
    ("provisional", "Provisional"),
    ("final", "Final"),
)


# ===== Decorator akses =====


def sales_required(view_func):
    """Wajib login, anggota tenant, dan fitur Penjualan aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "sales"):
            return HttpResponseForbidden(SALES_FORBIDDEN_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def sales_manager_required(view_func):
    """Aksi tulis penjualan hanya untuk owner, admin, atau manajer tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = sales_required(
            tenant_roles_required(
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def customer_required(view_func):
    """Wajib fitur Penjualan dan fitur Pelanggan aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "sales"):
            return HttpResponseForbidden(SALES_FORBIDDEN_MESSAGE)
        if not feature_enabled(request.tenant, "customer"):
            return HttpResponseForbidden(CUSTOMER_FORBIDDEN_MESSAGE)
        return view_func(request, *args, **kwargs)

    return wrapped


def manager_on_post(view_func):
    """Izinkan GET untuk semua peran, tetapi batasi POST ke pengelola tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if request.method == "POST":
            guarded = tenant_roles_required(
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )(view_func)
            return guarded(request, *args, **kwargs)
        return view_func(request, *args, **kwargs)

    return wrapped


# ===== Helper konteks =====


def _base_context(request, *, page_title):
    return {
        "page_title": page_title,
        "can_manage": is_tenant_manager(request.user, request.tenant),
        "customer_enabled": feature_enabled(request.tenant, "customer"),
    }


def _paginate(items, request, *, page_size=PAGE_SIZE):
    return Paginator(items, page_size).get_page(request.GET.get("page"))


def _int_or_none(value):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _order_for_tenant_or_none(tenant, raw):
    pk = _int_or_none(raw)
    if pk is None:
        return None
    return Customer.objects.filter(tenant=tenant, pk=pk).only("pk").first()


def _order_status_meta(status):
    return ORDER_STATUS_META.get(status, (status, "info", "clock"))


def _cost_status_meta(status):
    return COST_STATUS_META.get(status, (status, "info", "clock"))


def _decorate_order(order):
    label, tone, icon = _order_status_meta(order.status)
    order.status_label = label
    order.status_tone = tone
    order.status_icon = icon
    lines = list(order.lines.all())
    order.line_count = len(lines)
    order.total_value = sum(
        (Decimal(line.quantity) * Decimal(line.unit_price) for line in lines), ZERO
    )
    ordered = fulfilled = reserved = shortage = ZERO
    for line in lines:
        progress = order_line_progress(line)
        ordered += progress["ordered"]
        fulfilled += progress["fulfilled"]
        reserved += progress["reserved"]
        shortage += progress["shortage"]
    order.total_ordered = ordered
    order.total_fulfilled = fulfilled
    order.total_reserved = reserved
    order.total_shortage = shortage
    order.fulfillment_percent = (
        int((fulfilled / ordered) * Decimal("100")) if ordered > ZERO else 0
    )
    return order


def _decorate_invoice(invoice):
    payment = invoice_payment_status(invoice)
    balance = invoice_balance(invoice)
    total = Decimal(invoice.total)
    totals = invoice_totals(invoice)
    label, tone, icon = _cost_status_meta(totals["cost_status"])
    invoice.payment_status = payment
    invoice.balance = balance
    invoice.paid = total - balance
    invoice.totals = totals
    invoice.cost_label = label
    invoice.cost_tone = tone
    invoice.cost_icon = icon
    return invoice


def _invoice_queryset(tenant, **filters):
    queryset = invoice_queryset(tenant, **filters)
    if queryset.query.is_sliced:
        return queryset
    return queryset.prefetch_related("lines__late_costs")


def _reservation_rows(order):
    reservations = (
        SalesReservation.objects.filter(order_line__order=order)
        .select_related(
            "order_line__product", "product", "allocation__run", "material"
        )
        .prefetch_related("movements")
        .order_by("created_at", "id")
    )
    rows = []
    for reservation in reservations:
        remaining = sum(
            (
                Decimal(movement.quantity_delta)
                for movement in reservation.movements.all()
            ),
            ZERO,
        )
        if reservation.allocation_id:
            lot_number = reservation.allocation.lot_number
            source_label = f"Lot {lot_number}"
            process_date = reservation.allocation.run.process_date
            is_material = False
        elif reservation.material_id:
            lot_number = reservation.material.name
            source_label = reservation.material.name
            process_date = None
            is_material = True
        else:
            lot_number = "—"
            source_label = "—"
            process_date = None
            is_material = False
        rows.append(
            {
                "reservation": reservation,
                "line": reservation.order_line,
                "product": reservation.product,
                "lot_number": lot_number,
                "source_label": source_label,
                "process_date": process_date,
                "unit_label": reservation.product.unit_label,
                "is_material": is_material,
                "quantity": reservation.quantity,
                "remaining": remaining,
            }
        )
    return rows


# ===== Ringkasan =====


def _dashboard_stock_rows(tenant):
    rows = baglog_stock_rows(tenant)
    allocation_ids = [row["allocation"].pk for row in rows]
    if allocation_ids:
        sold_map = dict(
            SalesInvoiceLine.objects.filter(
                invoice__tenant=tenant, allocation_id__in=allocation_ids
            )
            .values("allocation_id")
            .annotate(total=Sum("quantity"))
            .values_list("allocation_id", "total")
        )
        reserved_map = {}
        reservations = SalesReservation.objects.filter(
            order_line__order__tenant=tenant, allocation_id__in=allocation_ids
        ).prefetch_related("movements")
        for reservation in reservations:
            balance = sum(
                (
                    Decimal(movement.quantity_delta)
                    for movement in reservation.movements.all()
                ),
                ZERO,
            )
            if balance > ZERO:
                reserved_map[reservation.allocation_id] = (
                    reserved_map.get(reservation.allocation_id, ZERO) + balance
                )
        for row in rows:
            allocation = row["allocation"]
            row["good_count"] = allocation.good_count
            row["sold"] = sold_map.get(allocation.pk, ZERO) or ZERO
            row["reserved"] = reserved_map.get(allocation.pk, ZERO)
    for row in rows:
        row["product_type_label"] = "Baglog"
        row["product_name"] = row["variety"].name
        row["source_label"] = row["lot_number"]
        row["unit_label"] = "baglog"

    material_types = (
        SalesProduct.ProductType.BIBIT,
        SalesProduct.ProductType.MATERIAL,
    )
    for product in allowed_sales_products(tenant).filter(product_type__in=material_types):
        for source_row in stock_rows(tenant=tenant, product=product):
            rows.append(
                {
                    "product_type_label": product.get_product_type_display(),
                    "product_name": product.name,
                    "source_label": getattr(source_row.source, "name", ""),
                    "unit_label": product.unit_label,
                    "available": source_row.available,
                    "product": product,
                    "source": source_row.source,
                }
            )
    return rows


@sales_required
def sales_dashboard(request):
    tenant = request.tenant
    metrics = sales_metrics(tenant)
    stock_rows = _dashboard_stock_rows(tenant)
    recent_orders = [
        _decorate_order(order)
        for order in order_queryset(tenant).order_by("-order_date", "-id")[:5]
    ]
    recent_invoices = [
        _decorate_invoice(invoice)
        for invoice in _invoice_queryset(tenant).order_by("-invoice_date", "-id")[:5]
    ]
    context = {
        **_base_context(request, page_title="Penjualan"),
        "metrics": metrics,
        "stock_rows": stock_rows,
        "recent_orders": recent_orders,
        "recent_invoices": recent_invoices,
    }
    return render(request, "sales/dashboard.html", context)


# ===== Pelanggan =====


@customer_required
def sales_customer_list(request):
    tenant = request.tenant
    search = (request.GET.get("q") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    if status_filter in ("aktif", "active"):
        status_filter = "active"
    elif status_filter in ("nonaktif", "inactive"):
        status_filter = "inactive"
    elif status_filter not in ("active", "inactive"):
        status_filter = ""
    customers = customer_queryset(tenant, search=search)
    if status_filter == "active":
        customers = customers.filter(is_active=True)
    elif status_filter == "inactive":
        customers = customers.filter(is_active=False)
    page_obj = _paginate(customers, request)
    context = {
        **_base_context(request, page_title="Pelanggan"),
        "customers": list(page_obj.object_list),
        "page_obj": page_obj,
        "search_query": search,
        "status_filter": status_filter,
        "status_choices": CUSTOMER_STATUS_CHOICES,
    }
    return render(request, "sales/customers.html", context)


def _customer_form_context(
    request,
    *,
    form,
    customer=None,
    page_title="Pelanggan",
):
    context = {
        **_base_context(request, page_title=page_title),
        "form": form,
        "customer": customer,
    }
    return context


@customer_required
@manager_on_post
def sales_customer_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = CustomerForm(request.POST, tenant=tenant)
        if form.is_valid():
            data = form.cleaned_data
            try:
                customer = save_customer(
                    tenant=tenant,
                    user=request.user,
                    name=data["name"],
                    phone=data.get("phone", ""),
                    email=data.get("email", ""),
                    address=data.get("address", ""),
                    note=data.get("note", ""),
                    is_active=data.get("is_active", False),
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request, f'Pelanggan "{customer.name}" berhasil disimpan.'
                )
                return redirect("sales-customer-list")
        messages.error(
            request, "Pelanggan belum tersimpan. Periksa kembali data pada formulir."
        )
        return render(
            request,
            "sales/customer_form.html",
            _customer_form_context(
                request, form=form, page_title="Tambah Pelanggan"
            ),
        )
    form = CustomerForm(tenant=tenant)
    return render(
        request,
        "sales/customer_form.html",
        _customer_form_context(request, form=form, page_title="Tambah Pelanggan"),
    )


@customer_required
@manager_on_post
def sales_customer_update(request, pk):
    tenant = request.tenant
    customer = get_object_or_404(Customer, pk=pk, tenant=tenant)
    if request.method == "POST":
        form = CustomerForm(request.POST, instance=customer, tenant=tenant)
        if form.is_valid():
            data = form.cleaned_data
            try:
                customer = save_customer(
                    tenant=tenant,
                    user=request.user,
                    name=data["name"],
                    phone=data.get("phone", ""),
                    email=data.get("email", ""),
                    address=data.get("address", ""),
                    note=data.get("note", ""),
                    is_active=data.get("is_active", False),
                    customer=customer,
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request, f'Pelanggan "{customer.name}" berhasil diperbarui.'
                )
                return redirect("sales-customer-list")
        messages.error(
            request, "Perubahan pelanggan belum tersimpan. Periksa kembali data."
        )
        return render(
            request,
            "sales/customer_form.html",
            _customer_form_context(
                request,
                form=form,
                customer=customer,
                page_title="Ubah Pelanggan",
            ),
        )
    form = CustomerForm(instance=customer, tenant=tenant)
    return render(
        request,
        "sales/customer_form.html",
        _customer_form_context(
            request, form=form, customer=customer, page_title="Ubah Pelanggan"
        ),
    )


# ===== Harga Jual =====


@sales_required
def sales_price_list(request):
    tenant = request.tenant
    product_obj = None
    customer_obj = None
    product_types = [
        ("", "Semua jenis produk"),
        (SalesProduct.ProductType.BAGLOG, "Baglog"),
        (SalesProduct.ProductType.BIBIT, "Bibit"),
        (SalesProduct.ProductType.MATERIAL, "Bahan baku"),
    ]
    valid_types = {value for value, _ in product_types if value}
    product_type_filter = (request.GET.get("product_type") or "").strip()
    if product_type_filter not in valid_types:
        product_type_filter = ""
    raw_product = request.GET.get("product") or request.GET.get("product_id") or ""
    product_pk = _int_or_none(raw_product)
    if product_pk is not None:
        product_obj = SalesProduct.objects.filter(
            tenant=tenant, pk=product_pk
        ).first()
    raw_customer = request.GET.get("customer") or request.GET.get("customer_id") or ""
    customer_pk = _int_or_none(raw_customer)
    if customer_pk is not None:
        customer_obj = Customer.objects.filter(
            tenant=tenant, pk=customer_pk
        ).first()
    rows = sale_price_rows(
        tenant,
        product_type=product_type_filter or None,
        product_id=product_obj.pk if product_obj else None,
        customer_id=customer_obj.pk if customer_obj else None,
    )
    for row in rows:
        row["status_tone"] = "warning" if row["is_future"] else "success"
        row["status_icon"] = "clock" if row["is_future"] else "check"
        row["is_inactive"] = row["is_future"]
    page_obj = _paginate(rows, request)
    context = {
        **_base_context(request, page_title="Harga Jual"),
        "rows": list(page_obj.object_list),
        "page_obj": page_obj,
        "product_types": product_types,
        "products": SalesProduct.objects.filter(tenant=tenant).order_by(
            "product_type", "name", "id"
        ),
        "customers": Customer.objects.filter(tenant=tenant).order_by("name", "id"),
        "product_filter": str(product_obj.pk) if product_obj else "",
        "product_type_filter": product_type_filter,
        "customer_filter": str(customer_obj.pk) if customer_obj else "",
    }
    return render(request, "sales/prices.html", context)


@sales_required
@manager_on_post
def sales_price_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = SalePriceForm(request.POST, tenant=tenant)
        if form.is_valid():
            data = form.cleaned_data
            customer = data.get("customer")
            try:
                product = resolve_sales_product_choice(
                    tenant, data["product"], user=request.user
                )
                price = save_sale_price(
                    tenant=tenant,
                    user=request.user,
                    product_id=product.pk,
                    customer_id=customer.pk if customer else None,
                    price_per_unit=data["price_per_unit"],
                    effective_from=data["effective_from"],
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request,
                    f"Harga jual {price.product.name} berhasil disimpan.",
                )
                return redirect("sales-price-list")
        messages.error(
            request, "Harga jual belum tersimpan. Periksa kembali data pada formulir."
        )
        return render(
            request,
            "sales/price_form.html",
            {
                **_base_context(request, page_title="Tambah Harga Jual"),
                "form": form,
            },
        )
    form = SalePriceForm(tenant=tenant)
    return render(
        request,
        "sales/price_form.html",
        {
            **_base_context(request, page_title="Tambah Harga Jual"),
            "form": form,
        },
    )


# ===== Pesanan =====


@sales_required
def sales_order_list(request):
    tenant = request.tenant
    search = (request.GET.get("q") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    if status_filter not in SalesOrder.Status.values:
        status_filter = ""
    customer_obj = _order_for_tenant_or_none(
        tenant, request.GET.get("customer") or request.GET.get("customer_id")
    )
    query = order_queryset(
        tenant,
        status=status_filter,
        customer_id=customer_obj.pk if customer_obj else None,
        search=search,
    )
    # Urutan kerja: pesanan yang masih perlu ditindaklanjuti tampil lebih dulu.
    query = query.annotate(
        work_priority=Case(
            When(
                status__in=[
                    SalesOrder.Status.SUBMITTED.value,
                    SalesOrder.Status.APPROVED.value,
                    SalesOrder.Status.PARTIAL.value,
                ],
                then=0,
            ),
            default=1,
        )
    ).order_by("work_priority", "-order_date", "-id")
    page_obj = _paginate(query, request)
    orders = [_decorate_order(order) for order in page_obj.object_list]
    context = {
        **_base_context(request, page_title="Pesanan"),
        "orders": orders,
        "page_obj": page_obj,
        "search_query": search,
        "status_filter": status_filter,
        "status_choices": SalesOrder.Status.choices,
        "customers": Customer.objects.filter(tenant=tenant).order_by("name", "id"),
        "customer_filter": str(customer_obj.pk) if customer_obj else "",
    }
    return render(request, "sales/orders.html", context)


def _order_form_context(
    request,
    *,
    form,
    formset,
    no_active_customers=False,
):
    tenant = request.tenant
    context = {
        **_base_context(request, page_title="Buat Pesanan"),
        "form": form,
        "formset": formset,
        "line_form_template": SalesOrderLineForm(
            prefix="lines-__prefix__", tenant=tenant
        ),
        "next_line_index": len(formset.forms),
        "max_lines": 20,
        "no_active_customers": no_active_customers,
    }
    return context


@sales_required
@manager_on_post
def sales_order_create(request):
    tenant = request.tenant
    active_customers = Customer.objects.filter(tenant=tenant, is_active=True)
    if not active_customers.exists():
        if request.method == "POST":
            messages.error(
                request,
                "Belum ada pelanggan aktif. Aktifkan pelanggan terlebih dahulu "
                "sebelum membuat pesanan.",
            )
        form = SalesOrderForm(tenant=tenant)
        formset = SalesOrderLineFormSet(tenant=tenant)
        return render(
            request,
            "sales/order_form.html",
            _order_form_context(
                request,
                form=form,
                formset=formset,
                no_active_customers=True,
            ),
        )
    if request.method == "POST":
        form = SalesOrderForm(request.POST, tenant=tenant)
        post_data = request.POST.copy()
        if "lines-TOTAL_FORMS" in post_data:
            post_data.setdefault("lines-INITIAL_FORMS", "0")
            post_data.setdefault("lines-MIN_NUM_FORMS", "0")
            post_data.setdefault("lines-MAX_NUM_FORMS", "1000")
        formset = SalesOrderLineFormSet(post_data, tenant=tenant)
        if form.is_valid() and formset.is_valid():
            data = form.cleaned_data
            try:
                order = create_sales_order(
                    tenant=tenant,
                    customer_id=data["customer"].pk,
                    user=request.user,
                    order_date=data["order_date"],
                    note=data.get("note", ""),
                    lines=formset.cleaned_rows(),
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request,
                    f"Pesanan {order.order_number} berhasil dibuat dengan status diajukan.",
                )
                return redirect("sales-order-detail", pk=order.pk)
        messages.error(
            request, "Pesanan belum tersimpan. Periksa kembali data pada formulir."
        )
        return render(
            request,
            "sales/order_form.html",
            _order_form_context(request, form=form, formset=formset),
        )
    form = SalesOrderForm(tenant=tenant)
    formset = SalesOrderLineFormSet(tenant=tenant)
    return render(
        request,
        "sales/order_form.html",
        _order_form_context(request, form=form, formset=formset),
    )


def _order_detail_context(
    request,
    order,
    *,
    fulfillment_form=None,
    fulfillment_modal_open=False,
):
    tenant = request.tenant
    order = (
        SalesOrder.objects.filter(pk=order.pk, tenant=tenant)
        .select_related("customer", "created_by", "confirmed_by")
        .prefetch_related(
            Prefetch(
                "lines",
                queryset=order_lines_with_progress()
                .select_related(
                    "product__variety",
                    "product__bibit_product",
                    "product__material",
                )
                .prefetch_related("reservations__movements"),
            ),
            "invoices__payments",
            "invoices__lines__late_costs",
        )
        .first()
    )
    if order is None:
        raise Http404("Pesanan tidak ditemukan.")
    _decorate_order(order)
    lines = list(order.lines.all())
    line_rows = []
    for line in lines:
        progress = order_line_progress(line)
        line.progress = progress
        line_rows.append({"line": line, "progress": progress})
    orders_progress = {
        "ordered": sum((row["progress"]["ordered"] for row in line_rows), ZERO),
        "fulfilled": sum((row["progress"]["fulfilled"] for row in line_rows), ZERO),
        "reserved": sum((row["progress"]["reserved"] for row in line_rows), ZERO),
        "shortage": sum((row["progress"]["shortage"] for row in line_rows), ZERO),
    }
    reservations = _reservation_rows(order)
    invoices = [_decorate_invoice(invoice) for invoice in order.invoices.all()]
    if fulfillment_form is None:
        fulfillment_form = FulfillmentForm(order=order, tenant=tenant)
    context = {
        **_base_context(request, page_title=f"Pesanan {order.order_number}"),
        "order": order,
        "lines": lines,
        "line_rows": line_rows,
        "order_progress": orders_progress,
        "reservations": reservations,
        "invoices": invoices,
        "fulfillment_form": fulfillment_form,
        "fulfillment_modal_open": fulfillment_modal_open,
        "can_confirm": order.status == SalesOrder.Status.SUBMITTED,
        "can_fulfill": order.status
        in (SalesOrder.Status.APPROVED, SalesOrder.Status.PARTIAL),
        "can_cancel": order.status
        in (SalesOrder.Status.APPROVED, SalesOrder.Status.PARTIAL),
        "has_shortage": orders_progress["shortage"] > ZERO,
    }
    return context


@sales_required
def sales_order_detail(request, pk):
    order = get_object_or_404(SalesOrder, pk=pk, tenant=request.tenant)
    context = _order_detail_context(request, order)
    return render(request, "sales/order_detail.html", context)


@sales_manager_required
@require_POST
def sales_order_confirm(request, pk):
    order = get_object_or_404(SalesOrder, pk=pk, tenant=request.tenant)
    try:
        confirm_sales_order(
            tenant=request.tenant, order_id=order.pk, user=request.user
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Pesanan {order.order_number} berhasil dikonfirmasi dan stok tersedia dicadangkan.",
        )
    return redirect("sales-order-detail", pk=order.pk)


@sales_manager_required
@require_POST
def sales_order_reserve(request, pk):
    order = get_object_or_404(SalesOrder, pk=pk, tenant=request.tenant)
    try:
        reserve_new_sales_stock(
            tenant=request.tenant, order_id=order.pk, user=request.user
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Cadangan stok baru untuk pesanan {order.order_number} berhasil diproses.",
        )
    return redirect("sales-order-detail", pk=order.pk)


@sales_manager_required
@require_POST
def sales_order_reject(request, pk):
    order = get_object_or_404(SalesOrder, pk=pk, tenant=request.tenant)
    try:
        reject_or_cancel_sales_order(
            tenant=request.tenant, order_id=order.pk, user=request.user, cancel=False
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Pesanan {order.order_number} berhasil ditolak.")
    return redirect("sales-order-detail", pk=order.pk)


@sales_manager_required
@require_POST
def sales_order_cancel(request, pk):
    order = get_object_or_404(SalesOrder, pk=pk, tenant=request.tenant)
    try:
        reject_or_cancel_sales_order(
            tenant=request.tenant, order_id=order.pk, user=request.user, cancel=True
        )
    except ValueError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Pesanan {order.order_number} berhasil dibatalkan dan reservasi dilepas.",
        )
    return redirect("sales-order-detail", pk=order.pk)


@sales_manager_required
@require_POST
def sales_order_fulfill(request, pk):
    tenant = request.tenant
    order = get_object_or_404(SalesOrder, pk=pk, tenant=tenant)
    form = FulfillmentForm(request.POST, order=order, tenant=tenant)
    if form.is_valid():
        data = form.cleaned_data
        try:
            invoice = fulfill_sales_order(
                tenant=tenant,
                order_id=order.pk,
                user=request.user,
                quantities=data["quantities"],
                invoice_date=data.get("invoice_date"),
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Pesanan {order.order_number} dipenuhi. Tagihan "
                f"{invoice.invoice_number} berhasil diterbitkan.",
            )
            return redirect("sales-invoice-detail", pk=invoice.pk)
    messages.error(
        request, "Pemenuhan pesanan belum tersimpan. Periksa kembali jumlah dan tanggal."
    )
    context = _order_detail_context(
        request,
        order,
        fulfillment_form=form,
        fulfillment_modal_open=True,
    )
    return render(request, "sales/order_detail.html", context)


# ===== Tagihan, Pembayaran, dan Piutang =====


@sales_required
def sales_invoice_list(request):
    tenant = request.tenant
    search = (request.GET.get("q") or "").strip()
    payment_status = (
        request.GET.get("payment_status") or request.GET.get("status") or ""
    ).strip()
    if payment_status not in PAYMENT_STATUS_VALUES:
        payment_status = ""
    cost_status = (
        request.GET.get("cost_status") or request.GET.get("cost") or ""
    ).strip()
    if cost_status not in ("provisional", "final"):
        cost_status = ""
    customer_obj = _order_for_tenant_or_none(
        tenant, request.GET.get("customer") or request.GET.get("customer_id")
    )
    query = _invoice_queryset(
        tenant,
        payment_status=payment_status,
        cost_status=cost_status,
        customer_id=customer_obj.pk if customer_obj else None,
        search=search,
    )
    page_obj = _paginate(query, request)
    invoices = [_decorate_invoice(invoice) for invoice in page_obj.object_list]
    context = {
        **_base_context(request, page_title="Tagihan Penjualan"),
        "invoices": invoices,
        "page_obj": page_obj,
        "search_query": search,
        "payment_status_filter": payment_status,
        "payment_status_choices": PAYMENT_STATUS_CHOICES,
        "cost_status_filter": cost_status,
        "cost_status_choices": COST_STATUS_CHOICES,
        "customers": Customer.objects.filter(tenant=tenant).order_by("name", "id"),
        "customer_filter": str(customer_obj.pk) if customer_obj else "",
    }
    return render(request, "sales/invoices.html", context)


def _invoice_detail_context(
    request,
    invoice,
    *,
    payment_form=None,
    payment_modal_open=False,
):
    tenant = request.tenant
    invoice = (
        SalesInvoice.objects.filter(pk=invoice.pk, tenant=tenant)
        .select_related("order", "customer", "created_by")
        .prefetch_related(
            "lines__allocation__run",
            "lines__material",
            "lines__late_costs__overhead_period",
            "payments__created_by",
        )
        .first()
    )
    if invoice is None:
        raise Http404("Tagihan tidak ditemukan.")
    payment = invoice_payment_status(invoice)
    balance = invoice_balance(invoice)
    totals = invoice_totals(invoice)
    cost_label, cost_tone, cost_icon = _cost_status_meta(totals["cost_status"])
    lines = list(invoice.lines.all())
    payments = list(invoice.payments.all())
    late_costs = list(
        SalesLateCost.objects.filter(invoice_line__invoice=invoice)
        .select_related("invoice_line", "overhead_period", "created_by")
        .order_by("-created_at", "-id")
    )
    if payment_form is None:
        payment_form = PaymentForm(invoice=invoice, tenant=tenant)
    context = {
        **_base_context(request, page_title=f"Tagihan {invoice.invoice_number}"),
        "invoice": invoice,
        "totals": totals,
        "invoice_totals": totals,
        "balance": balance,
        "invoice_balance": balance,
        "payment_status": payment,
        "invoice_payment_status": payment,
        "paid_total": Decimal(invoice.total) - balance,
        "cost_label": cost_label,
        "cost_tone": cost_tone,
        "cost_icon": cost_icon,
        "cost_status": totals["cost_status"],
        "lines": lines,
        "late_costs": late_costs,
        "payments": payments,
        "payment_form": payment_form,
        "payment_modal_open": payment_modal_open,
        "can_pay": balance > ZERO,
    }
    return context


@sales_required
def sales_invoice_detail(request, pk):
    invoice = get_object_or_404(SalesInvoice, pk=pk, tenant=request.tenant)
    context = _invoice_detail_context(
        request, invoice, payment_modal_open=request.GET.get("bayar") == "1"
    )
    return render(request, "sales/invoice_detail.html", context)


@sales_manager_required
@require_POST
def sales_payment_create(request, pk):
    tenant = request.tenant
    invoice = get_object_or_404(SalesInvoice, pk=pk, tenant=tenant)
    form = PaymentForm(request.POST, invoice=invoice, tenant=tenant)
    if form.is_valid():
        data = form.cleaned_data
        try:
            record_sales_payment(
                tenant=tenant,
                invoice_id=invoice.pk,
                user=request.user,
                payment_date=data.get("payment_date"),
                amount=data["amount"],
                reference=data.get("reference", ""),
                note=data.get("note", ""),
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            invoice.refresh_from_db()
            messages.success(
                request,
                f"Pembayaran tagihan {invoice.invoice_number} berhasil dicatat. "
                f"Sisa piutang sekarang {format_rupiah(invoice_balance(invoice))}.",
            )
            return redirect("sales-invoice-detail", pk=invoice.pk)
    messages.error(
        request, "Pembayaran belum tersimpan. Periksa kembali nominal dan tanggal."
    )
    context = _invoice_detail_context(
        request,
        invoice,
        payment_form=form,
        payment_modal_open=True,
    )
    return render(request, "sales/invoice_detail.html", context)


@sales_required
def sales_receivable_list(request):
    tenant = request.tenant
    search = (request.GET.get("q") or "").strip()
    status_filter = (
        request.GET.get("status") or request.GET.get("payment_status") or ""
    ).strip()
    if status_filter not in PAYMENT_STATUS_VALUES:
        status_filter = ""
    customer_obj = _order_for_tenant_or_none(
        tenant, request.GET.get("customer") or request.GET.get("customer_id")
    )
    query = receivable_queryset(
        tenant,
        payment_status=status_filter,
        customer_id=customer_obj.pk if customer_obj else None,
        search=search,
    ).prefetch_related("lines__late_costs")
    totals = query.aggregate(
        total_receivable_total=Sum("total"),
        paid_total=Sum(PAID_TOTAL_ALIAS),
    )
    total_receivable = (
        totals["total_receivable_total"] or ZERO
    ) - (totals["paid_total"] or ZERO)
    page_obj = _paginate(query, request)
    for invoice in page_obj.object_list:
        _decorate_invoice(invoice)
    context = {
        **_base_context(request, page_title="Piutang Penjualan"),
        "invoices": list(page_obj.object_list),
        "page_obj": page_obj,
        "total_receivable": total_receivable,
        "total": total_receivable,
        "search_query": search,
        "status_filter": status_filter,
        "status_choices": PAYMENT_STATUS_FILTER_CHOICES,
        "customers": Customer.objects.filter(tenant=tenant).order_by("name", "id"),
        "customer_filter": str(customer_obj.pk) if customer_obj else "",
    }
    return render(request, "sales/receivables.html", context)
