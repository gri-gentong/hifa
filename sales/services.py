"""Layanan domain Penjualan: pelanggan, produk, harga jual, stok, pesanan, dan metrik."""

import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import (
    DecimalField,
    F,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from tenancy.models import Tenant
from tenancy.services import feature_enabled
from tenancy.validators import validate_email_address

from .models import (
    Customer,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesPayment,
    SalesPrice,
    SalesProduct,
    SalesReservation,
    SalesReservationMovement,
)
from .products import (
    COST_QUANTUM,
    UNIT_COST_QUANTUM,
    StockRow,
    require_supported_adapter,
)

ZERO = Decimal("0")
MONEY = Decimal("0.01")

PAYMENT_STATUS_META = {
    "unpaid": ("Belum dibayar", "warning", "clock"),
    "partial": ("Dibayar sebagian", "info", "clock"),
    "paid": ("Lunas", "success", "check"),
}

_PHONE_PATTERN = re.compile(r"^[0-9+\-\s().]+$")


def _parse_decimal(value, label):
    """Konversi nilai ke Decimal terbatas tanpa pembulatan."""
    if value in (None, "") or isinstance(value, bool):
        raise ValueError(f"{label} wajib diisi.")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label} tidak valid.") from None
    if not number.is_finite():
        raise ValueError(f"{label} tidak valid.")
    return number


def _decimal(value, places, label):
    """Konversi nilai ke Decimal terkuantisasi ROUND_HALF_UP."""
    number = _parse_decimal(value, label)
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


def resolve_bibit_product(tenant, bibit_product, *, user=None):
    """Sediakan SalesProduct bibit per tenant+BibitProduct dan sinkronkan master."""
    from production.models import BibitProduct

    tenant_id = _require_tenant_id(tenant)
    if bibit_product is None or not getattr(bibit_product, "pk", None):
        raise ValueError("Produk bibit wajib diisi.")
    master = (
        BibitProduct.objects.select_related("variety", "material__unit")
        .filter(pk=bibit_product.pk)
        .first()
    )
    if master is None or master.tenant_id != tenant_id:
        raise ValueError("Produk bibit harus berasal dari tenant yang sama.")

    with transaction.atomic():
        _lock_tenant(tenant)
        name = str(master)
        unit_label = master.material.unit.name
        is_active = bool(
            master.is_active and master.material.is_active and master.variety.is_active
        )
        product, _created = SalesProduct.objects.get_or_create(
            tenant_id=tenant_id,
            product_type=SalesProduct.ProductType.BIBIT,
            bibit_product=master,
            defaults={
                "name": name,
                "unit_label": unit_label,
                "is_active": is_active,
            },
        )
        product.name = name
        product.unit_label = unit_label
        product.is_active = is_active
        product.save(update_fields=["name", "unit_label", "is_active", "updated_at"])
        return product


def resolve_material_product(tenant, material, *, user=None):
    """Sediakan SalesProduct bahan baku per tenant+Material dan sinkronkan master."""
    from inventory.models import Material

    tenant_id = _require_tenant_id(tenant)
    if material is None or not getattr(material, "pk", None):
        raise ValueError("Material wajib diisi.")
    master = (
        Material.objects.select_related("unit")
        .filter(pk=material.pk)
        .first()
    )
    if master is None or master.tenant_id != tenant_id:
        raise ValueError("Material harus berasal dari tenant yang sama.")

    with transaction.atomic():
        _lock_tenant(tenant)
        name = (master.name or "").strip()
        unit_label = master.unit.name
        is_active = bool(master.is_active)
        product, _created = SalesProduct.objects.get_or_create(
            tenant_id=tenant_id,
            product_type=SalesProduct.ProductType.MATERIAL,
            material=master,
            defaults={
                "name": name,
                "unit_label": unit_label,
                "is_active": is_active,
            },
        )
        product.name = name
        product.unit_label = unit_label
        product.is_active = is_active
        product.save(update_fields=["name", "unit_label", "is_active", "updated_at"])
        return product


def enabled_sales_product_types(tenant):
    """Jenis produk yang boleh dijual tenant berdasarkan fitur aktif."""
    if tenant is None or not getattr(tenant, "pk", None):
        return ()
    if not feature_enabled(tenant, "sales"):
        return ()
    types = ["baglog"]
    if feature_enabled(tenant, "production-bibit"):
        types.append("bibit")
    if feature_enabled(tenant, "stock-material"):
        types.append("material")
    return tuple(types)


def allowed_sales_products(tenant):
    """Produk aktif tenant dari jenis yang fiturnya aktif dan master aktif."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return SalesProduct.objects.none()
    types = enabled_sales_product_types(tenant)
    if not types:
        return SalesProduct.objects.none()
    return (
        SalesProduct.objects.filter(
            tenant_id=tenant_id,
            product_type__in=types,
            is_active=True,
        )
        .select_related(
            "variety",
            "bibit_product__variety",
            "bibit_product__material__unit",
            "material__unit",
        )
        .filter(
            Q(
                product_type=SalesProduct.ProductType.BAGLOG,
                variety__is_active=True,
            )
            | Q(
                product_type=SalesProduct.ProductType.BIBIT,
                bibit_product__is_active=True,
                bibit_product__variety__is_active=True,
                bibit_product__material__is_active=True,
            )
            | Q(
                product_type=SalesProduct.ProductType.MATERIAL,
                material__is_active=True,
            )
        )
        .order_by("product_type", "name", "id")
    )


_PRODUCT_TYPE_FEATURE_MESSAGES = {
    SalesProduct.ProductType.BIBIT: "Fitur penjualan bibit belum aktif untuk tenant ini.",
    SalesProduct.ProductType.MATERIAL: (
        "Fitur penjualan bahan baku belum aktif untuk tenant ini."
    ),
}


def _ensure_sales_product_type_enabled(tenant, product_type):
    if product_type in enabled_sales_product_types(tenant):
        return
    message = _PRODUCT_TYPE_FEATURE_MESSAGES.get(product_type)
    if message is None:
        message = "Fitur penjualan belum aktif untuk tenant ini."
    raise ValueError(message)


def price_product_choices(tenant):
    """Pilihan master produk untuk form harga, dikelompokkan per jenis produk."""
    from inventory.models import Material
    from production.models import BibitProduct, Variety

    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return []
    enabled = enabled_sales_product_types(tenant)
    choices = []
    if SalesProduct.ProductType.BAGLOG in enabled:
        options = [
            (f"{SalesProduct.ProductType.BAGLOG}:{variety.pk}", variety.name)
            for variety in Variety.objects.filter(
                tenant_id=tenant_id, is_active=True
            ).order_by("name", "id")
        ]
        if options:
            choices.append(("Baglog", options))
    if SalesProduct.ProductType.BIBIT in enabled:
        options = [
            (f"{SalesProduct.ProductType.BIBIT}:{bibit.pk}", str(bibit))
            for bibit in BibitProduct.objects.filter(
                tenant_id=tenant_id,
                is_active=True,
                variety__is_active=True,
                material__is_active=True,
            )
            .select_related("variety", "material")
            .order_by("variety__name", "filial", "id")
        ]
        if options:
            choices.append(("Bibit", options))
    if SalesProduct.ProductType.MATERIAL in enabled:
        options = [
            (
                f"{SalesProduct.ProductType.MATERIAL}:{material.pk}",
                f"{material.name} ({material.unit.name})",
            )
            for material in Material.objects.filter(
                tenant_id=tenant_id, is_active=True
            )
            .select_related("unit")
            .order_by("name", "id")
        ]
        if options:
            choices.append(("Bahan baku", options))
    return choices


def parse_sales_product_choice(value):
    """Ubah nilai '<jenis>:<pk>' menjadi tuple jenis produk dan pk master."""
    if not isinstance(value, str):
        raise ValueError("Produk yang dipilih tidak valid.")
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError("Produk yang dipilih tidak valid.")
    product_type, raw_pk = parts
    if product_type not in (
        SalesProduct.ProductType.BAGLOG,
        SalesProduct.ProductType.BIBIT,
        SalesProduct.ProductType.MATERIAL,
    ):
        raise ValueError("Produk yang dipilih tidak valid.")
    if not raw_pk.isascii() or not raw_pk.isdigit() or int(raw_pk) <= 0:
        raise ValueError("Produk yang dipilih tidak valid.")
    return product_type, int(raw_pk)


def resolve_sales_product_choice(tenant, value, *, user=None):
    """Resolve pilihan form harga menjadi SalesProduct dan pastikan masih sah."""
    from inventory.models import Material
    from production.models import BibitProduct, Variety

    tenant_id = _require_tenant_id(tenant)
    product_type, pk = parse_sales_product_choice(value)
    _ensure_sales_product_type_enabled(tenant, product_type)

    if product_type == SalesProduct.ProductType.BAGLOG:
        master = Variety.objects.filter(pk=pk, tenant_id=tenant_id).first()
        if master is None:
            raise ValueError("Sumber produk penjualan tidak ditemukan pada tenant ini.")
        if not master.is_active:
            raise ValueError("Sumber produk penjualan tidak aktif.")
        return resolve_baglog_product(tenant, master, user=user)

    if product_type == SalesProduct.ProductType.BIBIT:
        master = (
            BibitProduct.objects.select_related("variety", "material")
            .filter(pk=pk, tenant_id=tenant_id)
            .first()
        )
        if master is None:
            raise ValueError("Sumber produk penjualan tidak ditemukan pada tenant ini.")
        if not (
            master.is_active
            and master.variety.is_active
            and master.material.is_active
        ):
            raise ValueError("Sumber produk penjualan tidak aktif.")
        return resolve_bibit_product(tenant, master, user=user)

    master = (
        Material.objects.select_related("unit")
        .filter(pk=pk, tenant_id=tenant_id)
        .first()
    )
    if master is None:
        raise ValueError("Sumber produk penjualan tidak ditemukan pada tenant ini.")
    if not master.is_active:
        raise ValueError("Sumber produk penjualan tidak aktif.")
    return resolve_material_product(tenant, master, user=user)


def _require_tenant_id(tenant):
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        raise ValueError("Tenant wajib diisi.")
    return tenant_id


def _require_tenant_row(queryset, pk, tenant_id, label):
    row = queryset.filter(pk=pk, tenant_id=tenant_id).first()
    if row is None:
        raise ValueError(f"{label} tidak ditemukan pada tenant ini.")
    return row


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
        _ensure_sales_product_type_enabled(tenant, product.product_type)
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
    product_id=None,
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
        .select_related(
            "product",
            "product__variety",
            "product__bibit_product",
            "product__material",
            "customer",
        )
        .order_by("-effective_from", "-id")
    )
    if product_type:
        queryset = queryset.filter(product__product_type=product_type)
    if product_id not in (None, ""):
        queryset = queryset.filter(product_id=_as_pk(product_id, "Produk penjualan"))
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
                "product_type_label": price.product.get_product_type_display(),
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


def _lock_sales_order(order_id, tenant_id):
    order_pk = _as_pk(order_id, "Pesanan")
    if order_pk is None:
        raise ValueError("Pesanan wajib diisi.")
    order = (
        SalesOrder.objects.select_for_update(of=("self",))
        .filter(pk=order_pk, tenant_id=tenant_id)
        .first()
    )
    if order is None:
        raise ValueError("Pesanan tidak ditemukan pada tenant ini.")
    return order


def create_sales_order(*, tenant, customer_id, user, order_date, note="", lines):
    """Buat pesanan submitted dengan snapshot pelanggan, produk, dan harga."""
    tenant_id = _require_tenant_id(tenant)
    customer_pk = _as_pk(customer_id, "Pelanggan")
    if customer_pk is None:
        raise ValueError("Pelanggan wajib diisi.")
    order_date = _as_date(order_date, "Tanggal pesanan")
    if order_date > timezone.localdate():
        raise ValueError("Tanggal pesanan tidak boleh melebihi hari ini.")
    note = (note or "").strip()
    if len(note) > 500:
        raise ValueError("Catatan pesanan maksimal 500 karakter.")

    if lines is None:
        raw_lines = []
    else:
        raw_lines = list(lines)
    if not raw_lines:
        raise ValueError("Pesanan wajib memiliki minimal satu baris.")

    prepared_lines = []
    seen_products = set()
    for raw in raw_lines:
        if not isinstance(raw, dict):
            raise ValueError("Baris pesanan tidak valid.")
        product_pk = _as_pk(raw.get("product_id"), "Produk penjualan")
        if product_pk is None:
            raise ValueError("Produk penjualan wajib diisi.")
        if product_pk in seen_products:
            raise ValueError("Produk duplikat tidak boleh ada dalam satu pesanan.")
        seen_products.add(product_pk)
        quantity = _parse_decimal(raw.get("quantity"), "Jumlah")
        prepared_lines.append((product_pk, quantity))

    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        customer = _require_tenant_row(
            Customer.objects.all(),
            customer_pk,
            tenant_id,
            "Pelanggan",
        )
        if not customer.is_active:
            raise ValueError("Pelanggan tidak aktif.")

        validated_lines = []
        for product_pk, quantity in prepared_lines:
            product = _require_tenant_row(
                SalesProduct.objects.select_related(
                    "variety",
                    "bibit_product",
                    "material",
                ),
                product_pk,
                tenant_id,
                "Produk penjualan",
            )
            adapter = require_supported_adapter(product)
            _ensure_sales_product_type_enabled(tenant, product.product_type)
            if not product.is_active:
                raise ValueError("Produk penjualan tidak aktif.")
            if not adapter.is_source_active(product):
                raise ValueError("Sumber produk penjualan tidak aktif.")
            quantity = adapter.validate_quantity(product, quantity)
            unit_price = current_sales_price(
                tenant=tenant,
                customer=customer,
                product=product,
                on_date=order_date,
            )
            validated_lines.append((product, quantity, unit_price))

        order = SalesOrder(
            tenant_id=tenant_id,
            customer=customer,
            order_date=order_date,
            note=note,
            created_by=user,
        )
        order.save()
        for product, quantity, unit_price in validated_lines:
            SalesOrderLine.objects.create(
                order=order,
                product=product,
                product_type=product.product_type,
                product_name=product.name,
                unit_label=product.unit_label,
                quantity=quantity,
                unit_price=unit_price,
            )
        return order


def order_lines_with_progress():
    """Queryset baris pesanan dengan total fulfilled dan reserved terannotasi."""
    output_field = DecimalField(max_digits=19, decimal_places=4)
    fulfilled = (
        SalesInvoiceLine.objects.filter(order_line_id=OuterRef("pk"))
        .values("order_line_id")
        .annotate(total=Sum("quantity"))
        .values("total")[:1]
    )
    reserved = (
        SalesReservationMovement.objects.filter(
            reservation__order_line_id=OuterRef("pk")
        )
        .values("reservation__order_line_id")
        .annotate(total=Sum("quantity_delta"))
        .values("total")[:1]
    )
    return SalesOrderLine.objects.annotate(
        progress_fulfilled_total=Coalesce(
            Subquery(fulfilled, output_field=output_field),
            Value(ZERO, output_field=output_field),
            output_field=output_field,
        ),
        progress_reserved_total=Coalesce(
            Subquery(reserved, output_field=output_field),
            Value(ZERO, output_field=output_field),
            output_field=output_field,
        ),
    )


def order_line_progress(line):
    """Hitung progres pemenuhan dan reservasi satu baris pesanan."""
    ordered = Decimal(line.quantity)
    if hasattr(line, "progress_fulfilled_total") and hasattr(
        line, "progress_reserved_total"
    ):
        fulfilled = Decimal(line.progress_fulfilled_total)
        reserved = Decimal(line.progress_reserved_total)
    else:
        fulfilled = sum(
            (
                Decimal(value)
                for value in line.invoice_lines.values_list("quantity", flat=True)
            ),
            ZERO,
        )
        reserved = sum(
            (
                Decimal(value)
                for value in SalesReservationMovement.objects.filter(
                    reservation__order_line_id=line.pk
                ).values_list("quantity_delta", flat=True)
            ),
            ZERO,
        )
    shortage = ordered - fulfilled - reserved
    if shortage < ZERO:
        shortage = ZERO
    return {
        "ordered": ordered,
        "fulfilled": fulfilled,
        "reserved": reserved,
        "shortage": shortage,
    }


def _reserve_available(order, *, user=None, on_date=None):
    """Cadangkan stok FIFO yang tersedia untuk sisa kebutuhan seluruh baris."""
    tenant = order.tenant
    lines = (
        order_lines_with_progress()
        .filter(order=order)
        .select_related(
            "product__variety",
            "product__bibit_product",
            "product__material",
        )
        .order_by("id")
    )
    for line in lines:
        progress = order_line_progress(line)
        remaining = progress["ordered"] - progress["fulfilled"] - progress["reserved"]
        if remaining <= ZERO:
            continue
        product = line.product
        adapter = require_supported_adapter(product)
        rows = stock_rows(tenant=tenant, product=product, on_date=on_date)
        for row in rows:
            if remaining <= ZERO:
                break
            take = min(remaining, row.available)
            if take <= ZERO:
                continue
            adapter.make_reservation(
                tenant=tenant,
                product=product,
                order_line=line,
                quantity=take,
                stock_row=row,
                user=user,
            )
            remaining -= take
    return order


def confirm_sales_order(*, tenant, order_id, user, on_date=None):
    """Konfirmasi pesanan submitted dan cadangkan stok FIFO yang tersedia."""
    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        order = _lock_sales_order(order_id, tenant_id)
        if order.status != SalesOrder.Status.SUBMITTED:
            raise ValueError(
                "Hanya pesanan berstatus diajukan (submitted) yang dapat dikonfirmasi."
            )
        _reserve_available(order, user=user, on_date=on_date)
        order.status = SalesOrder.Status.APPROVED
        order.confirmed_by = user
        order.confirmed_at = timezone.now()
        order.save(
            update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"]
        )
        return order


def reserve_new_sales_stock(*, tenant, order_id, user, on_date=None):
    """Cadangkan stok baru untuk pesanan approved/partial tanpa ubah status."""
    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        order = _lock_sales_order(order_id, tenant_id)
        if order.status not in (
            SalesOrder.Status.APPROVED,
            SalesOrder.Status.PARTIAL,
        ):
            raise ValueError(
                "Hanya pesanan berstatus disetujui (approved) atau dipenuhi "
                "sebagian (partial) yang dapat dicadangkan."
            )
        _reserve_available(order, user=user, on_date=on_date)
        return order


def reject_or_cancel_sales_order(*, tenant, order_id, user, cancel=False):
    """Tolak pesanan submitted atau batalkan pesanan approved/partial."""
    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        order = _lock_sales_order(order_id, tenant_id)
        if cancel:
            if order.status not in (
                SalesOrder.Status.APPROVED,
                SalesOrder.Status.PARTIAL,
            ):
                raise ValueError(
                    "Hanya pesanan berstatus disetujui (approved) atau dipenuhi "
                    "sebagian (partial) yang dapat dibatalkan."
                )
            reservations = (
                SalesReservation.objects.filter(order_line__order_id=order.pk)
                .select_related("order_line__order")
                .order_by("created_at", "id")
            )
            for reservation in reservations:
                balance = sum(
                    (
                        Decimal(value)
                        for value in reservation.movements.values_list(
                            "quantity_delta", flat=True
                        )
                    ),
                    ZERO,
                )
                if balance <= ZERO:
                    continue
                SalesReservationMovement.objects.create(
                    reservation=reservation,
                    quantity_delta=-balance,
                    note=f"Pembatalan pesanan {order.order_number}",
                    created_by=user,
                )
            order.status = SalesOrder.Status.CANCELLED
        else:
            if order.status != SalesOrder.Status.SUBMITTED:
                raise ValueError(
                    "Hanya pesanan berstatus diajukan (submitted) yang dapat ditolak."
                )
            order.status = SalesOrder.Status.REJECTED
        order.save(update_fields=["status", "updated_at"])
        return order


def order_queryset(tenant, *, status="", customer_id=None, search=""):
    """Queryset pesanan tenant untuk daftar/view dengan filter standar."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return SalesOrder.objects.none()
    queryset = (
        SalesOrder.objects.filter(tenant_id=tenant_id)
        .select_related("customer", "created_by")
        .prefetch_related(
            Prefetch("lines", queryset=order_lines_with_progress())
        )
    )
    status_value = (status or "").strip()
    if status_value:
        queryset = queryset.filter(status=status_value)
    if customer_id not in (None, ""):
        queryset = queryset.filter(
            customer_id=_as_pk(customer_id, "Pelanggan")
        )
    term = (search or "").strip()
    if term:
        queryset = queryset.filter(
            Q(order_number__icontains=term) | Q(customer_name__icontains=term)
        )
    return queryset.order_by("-order_date", "-id")


def fulfill_sales_order(
    *,
    tenant,
    order_id,
    user,
    quantities,
    invoice_date=None,
):
    """Penuhi pesanan approved/partial dengan tagihan, reservasi, dan jurnal."""
    if not isinstance(quantities, dict):
        raise ValueError("Daftar jumlah pemenuhan tidak valid.")
    if invoice_date is None:
        invoice_date = timezone.localdate()
    else:
        invoice_date = _as_date(invoice_date, "Tanggal tagihan")

    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        order = _lock_sales_order(order_id, tenant_id)
        if order.status not in (
            SalesOrder.Status.APPROVED,
            SalesOrder.Status.PARTIAL,
        ):
            raise ValueError(
                "Hanya pesanan berstatus disetujui (approved) atau dipenuhi "
                "sebagian (partial) yang dapat dipenuhi."
            )
        if invoice_date < order.order_date:
            raise ValueError(
                "Tanggal tagihan tidak boleh mendahului tanggal pesanan."
            )
        if invoice_date > timezone.localdate():
            raise ValueError("Tanggal tagihan tidak boleh melebihi hari ini.")

        lines = list(
            order_lines_with_progress()
            .filter(order=order)
            .select_related(
                "product__variety",
                "product__bibit_product",
                "product__material",
            )
            .order_by("id")
        )
        lines_by_id = {line.pk: line for line in lines}
        requested = {}
        for raw_line_id, raw_quantity in quantities.items():
            line_pk = _as_pk(raw_line_id, "Baris pesanan")
            if line_pk is None:
                raise ValueError("Baris pesanan tidak valid.")
            if line_pk in requested:
                raise ValueError("Baris pesanan duplikat dalam jumlah pemenuhan.")
            if line_pk not in lines_by_id:
                raise ValueError(
                    "Baris pesanan tidak ditemukan pada pesanan ini."
                )
            quantity = _parse_decimal(raw_quantity, "Jumlah")
            if quantity < ZERO:
                raise ValueError("Jumlah pemenuhan tidak boleh negatif.")
            line = lines_by_id[line_pk]
            if quantity > ZERO:
                adapter = require_supported_adapter(line.product)
                quantity = adapter.validate_quantity(line.product, quantity)
            requested[line_pk] = quantity

        planned = []
        for line in lines:
            quantity = requested.get(line.pk, ZERO)
            if quantity <= ZERO:
                continue
            progress = order_line_progress(line)
            remaining = progress["ordered"] - progress["fulfilled"]
            if quantity > remaining:
                raise ValueError("Jumlah pemenuhan melebihi sisa pesanan.")
            if quantity > progress["reserved"]:
                raise ValueError("Jumlah pemenuhan melebihi reservasi aktif.")
            adapter = require_supported_adapter(line.product)
            reservations = list(
                line.reservations.select_related(
                    "allocation__run", "material"
                )
                .prefetch_related("movements")
                .order_by("created_at", "id")
            )
            need = quantity
            for reservation in reservations:
                if need <= ZERO:
                    break
                balance = sum(
                    (
                        Decimal(movement.quantity_delta)
                        for movement in reservation.movements.all()
                    ),
                    ZERO,
                )
                if balance <= ZERO:
                    continue
                take = min(need, balance)
                if reservation.allocation_id:
                    process_date = reservation.allocation.run.process_date
                    if invoice_date < process_date:
                        raise ValueError(
                            "Tanggal tagihan tidak boleh mendahului tanggal "
                            "proses inokulasi."
                        )
                source = (
                    reservation.allocation
                    if reservation.allocation_id
                    else reservation.material
                )
                stock_row = StockRow(source=source, available=balance)
                snapshot = adapter.cost_snapshot(
                    stock_row=stock_row, quantity=take
                )
                line_total = (line.unit_price * take).quantize(
                    MONEY, rounding=ROUND_HALF_UP
                )
                planned.append(
                    {
                        "line": line,
                        "adapter": adapter,
                        "reservation": reservation,
                        "quantity": take,
                        "line_total": line_total,
                        "snapshot": snapshot,
                    }
                )
                need -= take
            if need > ZERO:
                raise ValueError(
                    "Reservasi aktif tidak mencukupi jumlah pemenuhan."
                )

        total = sum((item["line_total"] for item in planned), ZERO)
        if total <= ZERO:
            raise ValueError("Total tagihan harus lebih besar dari nol.")

        invoice = SalesInvoice(
            tenant_id=tenant_id,
            order=order,
            customer=order.customer,
            invoice_date=invoice_date,
            total=total,
            created_by=user,
        )
        invoice.save()

        created_lines = []
        lines_by_product = {}
        for item in planned:
            line = item["line"]
            reservation = item["reservation"]
            snapshot = item["snapshot"]
            take = item["quantity"]
            SalesReservationMovement.objects.create(
                reservation=reservation,
                quantity_delta=-take,
                note=f"Pemenuhan tagihan {invoice.invoice_number}",
                created_by=user,
            )
            invoice_line = SalesInvoiceLine(
                invoice=invoice,
                order_line=line,
                product=line.product,
                product_type=line.product_type,
                product_name=line.product_name,
                unit_label=line.unit_label,
                allocation=snapshot["allocation"],
                material=snapshot["material"],
                quantity=take,
                unit_price=line.unit_price,
                line_total=item["line_total"],
                unit_cost=snapshot["unit_cost"],
                cost_total=snapshot["cost_total"],
                cost_status=snapshot["cost_status"],
                cost_finalized_at=snapshot["cost_finalized_at"],
            )
            created_lines.append(invoice_line)
            key = line.product_id
            if key not in lines_by_product:
                lines_by_product[key] = (line.product, item["adapter"], [])
            lines_by_product[key][2].append(invoice_line)

        for product, adapter, product_lines in lines_by_product.values():
            movement = adapter.after_fulfill(
                tenant=tenant,
                product=product,
                invoice_lines=product_lines,
                user=user,
            )
            if movement is not None:
                # Mutasi keluar adalah acuan biaya saat pemenuhan, termasuk saat
                # beberapa produk berbagi material yang sama dalam satu tagihan.
                unit_cost = Decimal(movement.unit_cost).quantize(
                    UNIT_COST_QUANTUM, rounding=ROUND_HALF_UP
                )
                for invoice_line in product_lines:
                    invoice_line.unit_cost = unit_cost
                    invoice_line.cost_total = (
                        unit_cost * invoice_line.quantity
                    ).quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)

        for invoice_line in created_lines:
            invoice_line.save()

        revenue_by_type = {}
        cogs_by_type = {}
        for invoice_line in created_lines:
            product_type = invoice_line.product_type
            revenue_by_type[product_type] = (
                revenue_by_type.get(product_type, ZERO)
                + invoice_line.line_total
            )
            cogs_by_type[product_type] = (
                cogs_by_type.get(product_type, ZERO)
                + invoice_line.cost_total
            )
        revenue_by_type = {
            key: value.quantize(MONEY, rounding=ROUND_HALF_UP)
            for key, value in revenue_by_type.items()
        }
        cogs_by_type = {
            key: value.quantize(MONEY, rounding=ROUND_HALF_UP)
            for key, value in cogs_by_type.items()
        }

        from finance.posting import post_sales_invoice

        post_sales_invoice(
            tenant=tenant,
            invoice_id=invoice.pk,
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            total=invoice.total,
            revenue_by_type=revenue_by_type,
            cogs_by_type=cogs_by_type,
            customer_id=order.customer_id,
            customer_name=order.customer_name,
            user=user,
        )

        all_fulfilled = all(
            order_line_progress(line)["fulfilled"] >= Decimal(line.quantity)
            for line in order_lines_with_progress().filter(order=order)
        )
        order.status = (
            SalesOrder.Status.FULFILLED
            if all_fulfilled
            else SalesOrder.Status.PARTIAL
        )
        order.save(update_fields=["status", "updated_at"])
        return invoice


def _lock_sales_invoice(invoice_id, tenant_id):
    invoice_pk = _as_pk(invoice_id, "Tagihan")
    if invoice_pk is None:
        raise ValueError("Tagihan wajib diisi.")
    invoice = (
        SalesInvoice.objects.select_for_update(of=("self",))
        .filter(pk=invoice_pk, tenant_id=tenant_id)
        .first()
    )
    if invoice is None:
        raise ValueError("Tagihan tidak ditemukan pada tenant ini.")
    return invoice


def _invoice_paid_total(invoice):
    return sum(
        (Decimal(payment.amount) for payment in invoice.payments.all()),
        ZERO,
    )


def invoice_balance(invoice):
    """Sisa piutang tagihan: total dikurangi seluruh pembayaran."""
    return Decimal(invoice.total) - _invoice_paid_total(invoice)


def _invoice_payment_code(invoice):
    paid = _invoice_paid_total(invoice)
    total = Decimal(invoice.total)
    if paid <= ZERO:
        return "unpaid"
    if paid >= total:
        return "paid"
    return "partial"


def invoice_payment_status(invoice):
    """Status pembayaran tagihan beserta label, tone, dan ikon tampilan."""
    code = _invoice_payment_code(invoice)
    label, tone, icon = PAYMENT_STATUS_META[code]
    return {"status": code, "label": label, "tone": tone, "icon": icon}


def record_sales_payment(
    *,
    tenant,
    invoice_id,
    user,
    payment_date=None,
    amount,
    reference="",
    note="",
):
    """Catat pembayaran tagihan dan posting jurnalnya dalam satu transaksi."""
    if payment_date is None:
        payment_date = timezone.localdate()
    else:
        payment_date = _as_date(payment_date, "Tanggal pembayaran")
    amount_value = _decimal(amount, 2, "Jumlah pembayaran")
    reference = (reference or "").strip()
    note = (note or "").strip()
    if len(reference) > 100:
        raise ValueError("Referensi pembayaran maksimal 100 karakter.")
    if len(note) > 240:
        raise ValueError("Catatan pembayaran maksimal 240 karakter.")

    with transaction.atomic():
        tenant_id = _lock_tenant(tenant)
        invoice = _lock_sales_invoice(invoice_id, tenant_id)
        if payment_date < invoice.invoice_date:
            raise ValueError(
                "Tanggal pembayaran tidak boleh mendahului tanggal tagihan."
            )
        if payment_date > timezone.localdate():
            raise ValueError(
                "Tanggal pembayaran tidak boleh melebihi hari ini."
            )
        if amount_value <= ZERO:
            raise ValueError("Jumlah pembayaran harus lebih dari 0.")
        if amount_value > invoice_balance(invoice):
            raise ValueError("Nominal pembayaran melebihi sisa tagihan.")

        payment = SalesPayment(
            invoice=invoice,
            payment_date=payment_date,
            amount=amount_value,
            reference=reference,
            note=note,
            created_by=user,
        )
        payment.save()

        from finance.posting import post_sales_payment

        post_sales_payment(
            tenant=tenant,
            payment_id=payment.pk,
            invoice_number=invoice.invoice_number,
            payment_date=payment.payment_date,
            amount=payment.amount,
            customer_id=invoice.customer_id,
            customer_name=invoice.customer_name,
            user=user,
        )
        return payment


PAID_TOTAL_ALIAS = "paid_amount_total"


def _with_paid_total(queryset):
    """Tambahkan total pembayaran per tagihan sebagai subquery terkorelasi."""
    if PAID_TOTAL_ALIAS in queryset.query.annotations:
        return queryset
    output_field = DecimalField(max_digits=19, decimal_places=2)
    paid_total = (
        SalesPayment.objects.filter(invoice_id=OuterRef("pk"))
        .values("invoice_id")
        .annotate(total=Sum("amount"))
        .values("total")[:1]
    )
    return queryset.annotate(
        **{
            PAID_TOTAL_ALIAS: Coalesce(
                Subquery(paid_total, output_field=output_field),
                Value(ZERO, output_field=output_field),
                output_field=output_field,
            )
        }
    )


def invoice_queryset(
    tenant,
    *,
    payment_status="",
    status="",
    cost_status="",
    customer_id=None,
    search="",
):
    """Queryset tagihan tenant dengan filter pembayaran, biaya, pelanggan, cari."""
    tenant_id = getattr(tenant, "pk", None)
    if not tenant_id:
        return SalesInvoice.objects.none()
    queryset = (
        SalesInvoice.objects.filter(tenant_id=tenant_id)
        .select_related("order", "customer")
        .prefetch_related("payments", "lines")
    )
    payment_value = (payment_status or status or "").strip()
    if payment_value:
        if payment_value not in PAYMENT_STATUS_META:
            return SalesInvoice.objects.none()
        queryset = _with_paid_total(queryset)
        if payment_value == "unpaid":
            queryset = queryset.filter(**{f"{PAID_TOTAL_ALIAS}__lte": ZERO})
        elif payment_value == "paid":
            queryset = queryset.filter(
                **{
                    f"{PAID_TOTAL_ALIAS}__gt": ZERO,
                    f"{PAID_TOTAL_ALIAS}__gte": F("total"),
                }
            )
        else:
            queryset = queryset.filter(
                **{
                    f"{PAID_TOTAL_ALIAS}__gt": ZERO,
                    f"{PAID_TOTAL_ALIAS}__lt": F("total"),
                }
            )
    cost_value = (cost_status or "").strip()
    if cost_value == "provisional":
        queryset = queryset.filter(
            lines__cost_status=SalesInvoiceLine.CostStatus.PROVISIONAL
        ).distinct()
    elif cost_value == "final":
        queryset = (
            queryset.filter(lines__isnull=False)
            .exclude(lines__cost_status=SalesInvoiceLine.CostStatus.PROVISIONAL)
            .distinct()
        )
    elif cost_value:
        return SalesInvoice.objects.none()
    if customer_id not in (None, ""):
        queryset = queryset.filter(
            customer_id=_as_pk(customer_id, "Pelanggan")
        )
    term = (search or "").strip()
    if term:
        queryset = queryset.filter(
            Q(invoice_number__icontains=term)
            | Q(customer_name__icontains=term)
            | Q(order__order_number__icontains=term)
        )
    return queryset.order_by("-invoice_date", "-id")


def receivable_queryset(
    tenant,
    *,
    status="",
    payment_status="",
    customer_id=None,
    search="",
):
    """Queryset tagihan tenant yang masih memiliki sisa piutang."""
    status_value = (payment_status or status or "").strip()
    queryset = invoice_queryset(
        tenant,
        payment_status=status_value,
        customer_id=customer_id,
        search=search,
    )
    queryset = _with_paid_total(queryset)
    return queryset.filter(**{f"{PAID_TOTAL_ALIAS}__lt": F("total")})
