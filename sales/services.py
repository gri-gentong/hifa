"""Layanan domain Penjualan: pelanggan, produk, harga jual, stok, dan metrik."""

import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from tenancy.models import Tenant
from tenancy.validators import validate_email_address

from .models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesPayment,
    SalesPrice,
    SalesProduct,
    SalesReservationMovement,
)
from .products import require_supported_adapter

ZERO = Decimal("0")

_PHONE_PATTERN = re.compile(r"^[0-9+\-\s().]+$")


def _decimal(value, places, label):
    """Konversi nilai ke Decimal terkuantisasi ROUND_HALF_UP."""
    if value in (None, "") or isinstance(value, bool):
        raise ValueError(f"{label} wajib diisi.")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label} tidak valid.") from None
    if not number.is_finite():
        raise ValueError(f"{label} tidak valid.")
    quantum = Decimal(1).scaleb(-places)
    return number.quantize(quantum, rounding=ROUND_HALF_UP)


def _as_date(value, label):
    if value in (None, ""):
        raise ValueError(f"{label} wajib diisi.")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label} tidak valid.")


def _as_pk(value, label):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{label} tidak valid.")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} tidak valid.") from None


def _lock_tenant(tenant):
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    Tenant.objects.select_for_update(of=("self",)).get(pk=tenant_id)
    return tenant_id


def customer_queryset(tenant, *, search="", active_only=False):
    if tenant is None or not getattr(tenant, "pk", None):
        return Customer.objects.none()
    queryset = Customer.objects.filter(tenant=tenant)
    if active_only:
        queryset = queryset.filter(is_active=True)
    term = (search or "").strip()
    if term:
        queryset = queryset.filter(
            Q(name__icontains=term)
            | Q(phone__icontains=term)
            | Q(email__icontains=term)
        )
    return queryset.order_by("name", "id")


def save_customer(
    *,
    tenant,
    user=None,
    name,
    phone="",
    email="",
    address="",
    note="",
    is_active=True,
    customer=None,
):
    """Buat atau ubah pelanggan tanpa mengubah snapshot dokumen lama."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Nama pelanggan wajib diisi.")
    if len(name) > 180:
        raise ValueError("Nama pelanggan maksimal 180 karakter.")

    phone = (phone or "").strip()
    if phone:
        if len(phone) > 40 or not _PHONE_PATTERN.match(phone) or not any(
            char.isdigit() for char in phone
        ):
            raise ValueError("Format telepon tidak valid.")

    email = (email or "").strip()
    if email:
        try:
            email = validate_email_address(email)
        except ValidationError as error:
            raise ValueError(error.messages[0]) from None
        email = email.lower()
        if len(email) > 254:
            raise ValueError("Email pelanggan terlalu panjang.")

    address = (address or "").strip()
    note = (note or "").strip()
    if len(note) > 240:
        raise ValueError("Catatan pelanggan maksimal 240 karakter.")

    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        if customer is not None:
            customer_id = getattr(customer, "pk", customer)
            existing = (
                Customer.objects.select_for_update(of=("self",))
                .filter(pk=customer_id, tenant_id=tenant_id)
                .first()
            )
            if existing is None:
                raise ValueError("Pelanggan tidak ditemukan pada tenant ini.")
        else:
            existing = Customer(tenant_id=tenant_id, created_by=user)

        duplicates = Customer.objects.filter(tenant_id=tenant_id, name__iexact=name)
        if existing.pk:
            duplicates = duplicates.exclude(pk=existing.pk)
        if duplicates.exists():
            raise ValueError("Nama pelanggan sudah digunakan pada tenant ini.")

        existing.name = name
        existing.phone = phone
        existing.email = email
        existing.address = address
        existing.note = note
        existing.is_active = bool(is_active)
        if existing._state.adding and user is not None:
            existing.created_by = user
        existing.save()
        return existing


def resolve_baglog_product(tenant, variety, *, user=None):
    """Sediakan SalesProduct baglog per tenant+varietas dan sinkronkan master."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    if variety is None or not getattr(variety, "pk", None):
        raise ValueError("Varietas wajib diisi.")
    if variety.tenant_id != tenant_id:
        raise ValueError("Varietas harus berasal dari tenant yang sama.")

    with transaction.atomic():
        _lock_tenant(tenant)
        product, _created = SalesProduct.objects.get_or_create(
            tenant_id=tenant_id,
            product_type=SalesProduct.ProductType.BAGLOG,
            variety=variety,
            defaults={
                "name": variety.name,
                "unit_label": "baglog",
                "is_active": variety.is_active,
            },
        )
        product.name = (variety.name or "").strip()
        product.unit_label = "baglog"
        product.is_active = bool(variety.is_active)
        product.save(update_fields=["name", "unit_label", "is_active", "updated_at"])
        return product


def _require_tenant_id(tenant):
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    return tenant_id


def _resolve_sales_price_row(*, tenant, customer, product, on_date):
    tenant_id = _require_tenant_id(tenant)
    if product is None or not getattr(product, "pk", None):
        raise ValueError("Produk penjualan wajib diisi.")
    if product.tenant_id != tenant_id:
        raise ValueError("Produk harus berasal dari tenant yang sama.")

    customer_pk = None
    if customer is not None:
        customer_pk = getattr(customer, "pk", customer)
        customer_tenant_id = getattr(customer, "tenant_id", None)
        if customer_tenant_id is not None:
            if customer_tenant_id != tenant_id:
                raise ValueError("Pelanggan harus berasal dari tenant yang sama.")
        elif not Customer.objects.filter(pk=customer_pk, tenant_id=tenant_id).exists():
            raise ValueError("Pelanggan tidak ditemukan pada tenant ini.")

    queryset = SalesPrice.objects.filter(
        tenant_id=tenant_id,
        product_id=product.pk,
        effective_from__lte=on_date,
    )
    if customer_pk is not None:
        specific = (
            queryset.filter(customer_id=customer_pk)
            .order_by("-effective_from", "-id")
            .first()
        )
        if specific is not None:
            return specific
    return (
        queryset.filter(customer__isnull=True)
        .order_by("-effective_from", "-id")
        .first()
    )


def current_sales_price(*, tenant, customer, product, on_date):
    """Ambil harga jual berlaku: khusus pelanggan lalu harga dasar."""
    on_date = _as_date(on_date, "Tanggal harga")
    row = _resolve_sales_price_row(
        tenant=tenant,
        customer=customer,
        product=product,
        on_date=on_date,
    )
    if row is None:
        raise ValueError(
            f"Harga jual untuk {product.name} belum diatur pada tanggal "
            f"{on_date:%d/%m/%Y}."
        )
    return row.price_per_unit


def save_sale_price(
    *,
    tenant,
    user,
    product_id,
    customer_id,
    price_per_unit,
    effective_from,
):
    """Catat harga jual baru yang append-only untuk produk dan cakupan pelanggan."""
    tenant_id = _require_tenant_id(tenant)
    product_pk = _as_pk(product_id, "Produk penjualan")
    if product_pk is None:
        raise ValueError("Produk penjualan wajib diisi.")
    customer_pk = _as_pk(customer_id, "Pelanggan")
    price = _decimal(price_per_unit, 2, "Harga jual")
    if price <= ZERO:
        raise ValueError("Harga jual harus lebih dari 0.")
    effective_date = _as_date(effective_from, "Tanggal berlaku")

    with transaction.atomic():
        _lock_tenant(tenant)
        product = (
            SalesProduct.objects.select_related(
                "variety", "bibit_product", "material"
            )
            .filter(pk=product_pk, tenant_id=tenant_id)
            .first()
        )
        if product is None:
            raise ValueError("Produk penjualan tidak ditemukan pada tenant ini.")
        adapter = require_supported_adapter(product)
        if not product.is_active:
            raise ValueError("Produk penjualan tidak aktif.")
        if not adapter.is_source_active(product):
            raise ValueError("Sumber produk penjualan tidak aktif.")

        customer = None
        if customer_pk is not None:
            customer = Customer.objects.filter(
                pk=customer_pk, tenant_id=tenant_id
            ).first()
            if customer is None:
                raise ValueError("Pelanggan tidak ditemukan pada tenant ini.")
            if not customer.is_active:
                raise ValueError("Pelanggan tidak aktif.")

        duplicate = SalesPrice.objects.filter(
            tenant_id=tenant_id,
            product_id=product.pk,
            customer_id=customer_pk,
            effective_from=effective_date,
        )
        if duplicate.exists():
            raise ValueError(
                "Harga jual untuk cakupan dan tanggal tersebut sudah ada."
            )

        price_row = SalesPrice(
            tenant_id=tenant_id,
            product=product,
            customer=customer,
            price_per_unit=price,
            effective_from=effective_date,
            created_by=user,
        )
        price_row.save()
        return price_row


def save_baglog_price(
    *,
    tenant,
    user,
    variety_id,
    customer_id,
    price_per_unit,
    effective_from,
):
    """Catat harga jual baglog dari varietas, menolak varietas nonaktif."""
    from production.models import Variety

    tenant_id = _require_tenant_id(tenant)
    variety_pk = _as_pk(variety_id, "Varietas")
    if variety_pk is None:
        raise ValueError("Varietas wajib diisi.")

    with transaction.atomic():
        _lock_tenant(tenant)
        variety = Variety.objects.filter(pk=variety_pk, tenant_id=tenant_id).first()
        if variety is None:
            raise ValueError("Varietas tidak ditemukan pada tenant ini.")
        if not variety.is_active:
            raise ValueError("Varietas tidak aktif.")
        product = resolve_baglog_product(tenant, variety, user=user)
        return save_sale_price(
            tenant=tenant,
            user=user,
            product_id=product.pk,
            customer_id=customer_id,
            price_per_unit=price_per_unit,
            effective_from=effective_from,
        )


def sale_price_rows(
    tenant,
    *,
    product_type=None,
    variety_id=None,
    customer_id=None,
    on_date=None,
):
    """Daftar baris harga terbaru dengan label berlaku/akan datang dan status current."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return []
    reference_date = (
        _as_date(on_date, "Tanggal harga") if on_date is not None else timezone.localdate()
    )

    queryset = (
        SalesPrice.objects.filter(tenant_id=tenant_id)
        .select_related("product", "product__variety", "customer")
        .order_by("-effective_from", "-id")
    )
    if product_type:
        queryset = queryset.filter(product__product_type=product_type)
    if variety_id not in (None, ""):
        queryset = queryset.filter(product__variety_id=_as_pk(variety_id, "Varietas"))
    if customer_id not in (None, ""):
        queryset = queryset.filter(customer_id=_as_pk(customer_id, "Pelanggan"))
    prices = list(queryset)

    winners = {}
    for price in prices:
        if price.effective_from > reference_date:
            continue
        scope = (price.product_id, price.customer_id)
        winners.setdefault(scope, price.pk)

    rows = []
    for price in prices:
        is_future = price.effective_from > reference_date
        is_current = winners.get((price.product_id, price.customer_id)) == price.pk
        customer = price.customer
        rows.append(
            {
                "price": price,
                "id": price.pk,
                "product": price.product,
                "product_type": price.product.product_type,
                "product_name": price.product.name,
                "unit_label": price.product.unit_label,
                "variety": price.product.variety,
                "variety_id": price.product.variety_id,
                "customer": customer,
                "customer_name": customer.name if customer else "Harga dasar",
                "price_per_unit": price.price_per_unit,
                "effective_from": price.effective_from,
                "label": "Akan datang" if is_future else "Berlaku",
                "is_future": is_future,
                "is_current": is_current,
                "current": is_current,
            }
        )
    return rows


def stock_rows(*, tenant, product, on_date=None):
    """Delegasi daftar sumber stok ke adapter produk."""
    tenant_id = _require_tenant_id(tenant)
    if product is None or not getattr(product, "pk", None):
        raise ValueError("Produk penjualan wajib diisi.")
    if product.tenant_id != tenant_id:
        raise ValueError("Produk harus berasal dari tenant yang sama.")
    adapter = require_supported_adapter(product)
    if on_date is not None:
        on_date = _as_date(on_date, "Tanggal stok")
    return adapter.stock_rows(tenant, product, on_date=on_date)


def baglog_stock_rows(tenant, *, variety_id=None):
    """Kumpulkan StockRow baglog beserta produknya, urut FIFO lintas varietas."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return []
    products = (
        SalesProduct.objects.filter(
            tenant_id=tenant_id,
            product_type=SalesProduct.ProductType.BAGLOG,
        )
        .select_related("variety")
        .order_by("variety__name", "name", "id")
    )
    if variety_id not in (None, ""):
        products = products.filter(variety_id=_as_pk(variety_id, "Varietas"))

    collected = []
    for product in products:
        for row in stock_rows(tenant=tenant, product=product):
            collected.append(
                {
                    "product": product,
                    "stock_row": row,
                    "source": row.source,
                    "allocation": row.source,
                    "variety": product.variety,
                    "variety_id": product.variety_id,
                    "lot_number": row.lot_number,
                    "process_date": row.process_date,
                    "available": row.available,
                }
            )
    collected.sort(
        key=lambda item: (
            item["process_date"] or date.min,
            getattr(item["source"], "pk", 0) or 0,
            item["product"].pk,
        )
    )
    return collected


def sales_metrics(tenant, *, month_start=None):
    """Hitung metrik dashboard penjualan dengan penjumlahan Decimal di Python."""
    from production.models import InoculationAllocation

    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return {
            "baglog_stock": ZERO,
            "baglog_sold": ZERO,
            "baglog_reserved": ZERO,
            "baglog_available": ZERO,
            "active_orders": 0,
            "receivable": ZERO,
            "month_revenue": ZERO,
            "invoice_count": 0,
        }

    if month_start is None:
        month_start = timezone.localdate().replace(day=1)
    else:
        month_start = _as_date(month_start, "Awal bulan").replace(day=1)
    next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_end = next_month - timedelta(days=1)

    baglog_stock = sum(
        (
            Decimal(value)
            for value in InoculationAllocation.objects.filter(
                run__tenant_id=tenant_id
            ).values_list("good_count", flat=True)
        ),
        ZERO,
    )
    baglog_sold = sum(
        (
            Decimal(value)
            for value in SalesInvoiceLine.objects.filter(
                invoice__tenant_id=tenant_id,
                product_type=SalesProduct.ProductType.BAGLOG,
            ).values_list("quantity", flat=True)
        ),
        ZERO,
    )
    baglog_reserved = sum(
        (
            Decimal(value)
            for value in SalesReservationMovement.objects.filter(
                reservation__order_line__order__tenant_id=tenant_id,
                reservation__product__product_type=SalesProduct.ProductType.BAGLOG,
            ).values_list("quantity_delta", flat=True)
        ),
        ZERO,
    )
    active_orders = SalesOrder.objects.filter(
        tenant_id=tenant_id,
        status__in=[
            SalesOrder.Status.SUBMITTED,
            SalesOrder.Status.APPROVED,
            SalesOrder.Status.PARTIAL,
        ],
    ).count()

    invoice_total = sum(
        (
            Decimal(value)
            for value in SalesInvoice.objects.filter(
                tenant_id=tenant_id
            ).values_list("total", flat=True)
        ),
        ZERO,
    )
    payment_total = sum(
        (
            Decimal(value)
            for value in SalesPayment.objects.filter(
                invoice__tenant_id=tenant_id
            ).values_list("amount", flat=True)
        ),
        ZERO,
    )
    month_invoice_totals = list(
        SalesInvoice.objects.filter(
            tenant_id=tenant_id,
            invoice_date__gte=month_start,
            invoice_date__lte=month_end,
        ).values_list("total", flat=True)
    )
    month_revenue = sum((Decimal(value) for value in month_invoice_totals), ZERO)

    return {
        "baglog_stock": baglog_stock,
        "baglog_sold": baglog_sold,
        "baglog_reserved": baglog_reserved,
        "baglog_available": baglog_stock - baglog_sold - baglog_reserved,
        "active_orders": active_orders,
        "receivable": invoice_total - payment_total,
        "month_revenue": month_revenue,
        "invoice_count": len(month_invoice_totals),
    }
