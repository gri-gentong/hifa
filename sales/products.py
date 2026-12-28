"""Registry adapter per jenis produk penjualan.

Seluruh perilaku stok, HPP, dan akun jurnal yang berbeda antar jenis produk
diisolasi di sini agar model/dokumen penjualan generik tidak bercabang per tipe.
"""

from dataclasses import dataclass
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from reporting.hpp import allocation_cost_snapshot

from .models import SalesProduct

COST_QUANTUM = Decimal("0.0001")
UNIT_COST_QUANTUM = Decimal("0.00000001")
ZERO = Decimal("0")
DISCRETE_UNIT_CODES = {"pcs", "pack", "sak", "paket", "tabung", "botol"}


def _material_for_product(product):
    if product.product_type == SalesProduct.ProductType.BIBIT:
        if not product.bibit_product_id:
            raise ValueError("Produk bibit belum tertaut ke produk bibit.")
        return product.bibit_product.material
    if product.product_type == SalesProduct.ProductType.MATERIAL:
        if not product.material_id:
            raise ValueError("Produk bahan baku belum tertaut ke material.")
        return product.material
    raise ValueError("Jenis produk tidak didukung oleh adapter material.")


@dataclass(frozen=True)
class StockRow:
    """Satu sumber stok tersedia untuk penjualan beserta kuantitas tersisa."""

    source: object
    available: Decimal
    lot_number: str = ""
    process_date: object = None


class BaseProductAdapter:
    product_type = None
    is_supported = False
    supports_late_cost = False
    revenue_key = ""
    cogs_key = ""
    inventory_key = ""

    def journal_accounts(self):
        return {
            "revenue_key": self.revenue_key,
            "cogs_key": self.cogs_key,
            "inventory_key": self.inventory_key,
        }

    def _unsupported(self):
        raise ValueError(
            f"Penjualan jenis {self.product_type} belum tersedia pada tahap ini."
        )

    def validate_quantity(self, product, quantity):
        self._unsupported()

    def is_source_active(self, product):
        self._unsupported()

    def stock_rows(self, tenant, product, on_date=None):
        self._unsupported()

    def make_reservation(
        self,
        product=None,
        order_line=None,
        quantity=None,
        stock_row=None,
        user=None,
        *,
        tenant=None,
    ):
        self._unsupported()

    def cost_snapshot(self, stock_row=None, quantity=None):
        self._unsupported()

    def after_fulfill(self, *, tenant, product, invoice_lines, user):
        return None


class BaglogAdapter(BaseProductAdapter):
    product_type = "baglog"
    is_supported = True
    supports_late_cost = True
    revenue_key = "SALES_REVENUE_BAGLOG"
    cogs_key = "COGS_BAGLOG"
    inventory_key = "FINISHED_BAGLOG"

    def validate_quantity(self, product, quantity):
        value = Decimal(quantity)
        if value <= 0:
            raise ValueError("Jumlah harus lebih besar dari nol.")
        if value != value.to_integral_value():
            raise ValueError("Jumlah baglog harus bilangan bulat.")
        return value.quantize(COST_QUANTUM)

    def is_source_active(self, product):
        return bool(product.variety_id and product.variety.is_active)

    def stock_rows(self, tenant, product, on_date=None):
        from production.models import InoculationAllocation

        from .models import SalesInvoiceLine, SalesReservation

        allocations = InoculationAllocation.objects.filter(
            run__tenant=tenant,
            variety_id=product.variety_id,
        ).select_related("run", "variety")
        if on_date is not None:
            allocations = allocations.filter(run__process_date__lte=on_date)
        allocations = list(allocations.order_by("run__process_date", "id"))
        allocation_ids = [item.pk for item in allocations]
        sold_map = dict(
            SalesInvoiceLine.objects.filter(
                invoice__tenant=tenant,
                allocation_id__in=allocation_ids,
            )
            .values("allocation_id")
            .annotate(total=Sum("quantity"))
            .values_list("allocation_id", "total")
        )
        reserved_map = {}
        reservations = SalesReservation.objects.filter(
            order_line__order__tenant=tenant,
            allocation_id__in=allocation_ids,
        ).prefetch_related("movements")
        for reservation in reservations:
            balance = sum(
                (movement.quantity_delta for movement in reservation.movements.all()),
                ZERO,
            )
            if balance > ZERO:
                reserved_map[reservation.allocation_id] = (
                    reserved_map.get(reservation.allocation_id, ZERO) + balance
                )
        rows = []
        for allocation in allocations:
            sold = sold_map.get(allocation.pk, ZERO) or ZERO
            reserved = reserved_map.get(allocation.pk, ZERO)
            available = Decimal(allocation.good_count) - sold - reserved
            if available > ZERO:
                rows.append(
                    StockRow(
                        source=allocation,
                        available=available.quantize(COST_QUANTUM),
                        lot_number=allocation.lot_number,
                        process_date=allocation.run.process_date,
                    )
                )
        return rows

    def make_reservation(
        self,
        product=None,
        order_line=None,
        quantity=None,
        stock_row=None,
        user=None,
        *,
        tenant=None,
    ):
        from .models import SalesReservation, SalesReservationMovement

        if (
            product is None
            or order_line is None
            or quantity is None
            or stock_row is None
        ):
            raise ValueError("Data reservasi baglog wajib diisi.")
        if tenant is not None:
            tenant_id = getattr(tenant, "pk", tenant)
            if order_line.order.tenant_id != tenant_id:
                raise ValueError("Pesanan harus berasal dari tenant yang sama.")
        allocation = stock_row.source
        if product.variety_id is None or allocation.variety_id != product.variety_id:
            raise ValueError("Lot baglog tidak sesuai varietas produk.")
        quantity = self.validate_quantity(product, quantity)
        if quantity > Decimal(stock_row.available):
            raise ValueError("Kuantitas reservasi melebihi stok tersedia.")
        with transaction.atomic():
            reservation = SalesReservation.objects.create(
                order_line=order_line,
                product=product,
                allocation=allocation,
                quantity=quantity,
                created_by=user,
            )
            SalesReservationMovement.objects.create(
                reservation=reservation,
                quantity_delta=quantity,
                note=f"Reservasi pesanan {order_line.order.order_number}",
                created_by=user,
            )
        return reservation

    def cost_snapshot(self, stock_row=None, quantity=None):
        if stock_row is None or quantity is None:
            raise ValueError("Data snapshot HPP baglog wajib diisi.")
        snapshot = allocation_cost_snapshot(stock_row.source)
        cost_total = (snapshot.unit_cost * Decimal(quantity)).quantize(
            COST_QUANTUM, rounding=ROUND_HALF_UP
        )
        cost_status = "final" if snapshot.cost_is_final else "provisional"
        finalized_at = timezone.now() if snapshot.cost_is_final else None
        return {
            "allocation": stock_row.source,
            "material": None,
            "unit_cost": snapshot.unit_cost,
            "cost_total": cost_total,
            "cost_status": cost_status,
            "cost_finalized_at": finalized_at,
        }


class MaterialBackedAdapter(BaseProductAdapter):
    """Adapter bersama untuk produk yang bersumber dari stok Material."""

    is_supported = True
    supports_late_cost = False

    def validate_quantity(self, product, quantity):
        value = Decimal(quantity)
        if value <= 0:
            raise ValueError("Jumlah harus lebih besar dari nol.")
        material = _material_for_product(product)
        if self.product_type == SalesProduct.ProductType.BIBIT:
            if value != value.to_integral_value():
                raise ValueError("Jumlah bibit harus bilangan bulat.")
        elif material.unit.code in DISCRETE_UNIT_CODES:
            if value != value.to_integral_value():
                raise ValueError(
                    f"Jumlah bahan baku bersatuan {material.unit.name} harus bilangan bulat."
                )
        elif value != value.quantize(COST_QUANTUM):
            raise ValueError("Jumlah maksimal memiliki 4 angka desimal.")
        return value.quantize(COST_QUANTUM)

    def is_source_active(self, product):
        if self.product_type == SalesProduct.ProductType.BIBIT:
            bibit = product.bibit_product if product.bibit_product_id else None
            return bool(
                bibit
                and bibit.is_active
                and bibit.material.is_active
                and bibit.variety.is_active
            )
        return bool(product.material_id and product.material.is_active)

    def stock_rows(self, tenant, product, on_date=None):
        from .models import material_available

        material = _material_for_product(product)
        available = material_available(material)
        if available > ZERO:
            return [
                StockRow(
                    source=material,
                    available=available.quantize(COST_QUANTUM),
                    lot_number="",
                    process_date=None,
                )
            ]
        return []

    def make_reservation(
        self,
        product=None,
        order_line=None,
        quantity=None,
        stock_row=None,
        user=None,
        *,
        tenant=None,
    ):
        from .models import (
            SalesReservation,
            SalesReservationMovement,
            material_available,
        )

        if (
            product is None
            or order_line is None
            or quantity is None
            or stock_row is None
        ):
            raise ValueError("Data reservasi material wajib diisi.")
        if tenant is not None:
            tenant_id = getattr(tenant, "pk", tenant)
            if order_line.order.tenant_id != tenant_id:
                raise ValueError("Pesanan harus berasal dari tenant yang sama.")
        material = _material_for_product(product)
        if stock_row.source.pk != material.pk:
            raise ValueError("Material tidak sesuai dengan produk.")
        quantity = self.validate_quantity(product, quantity)
        if quantity > material_available(material):
            raise ValueError("Kuantitas reservasi melebihi stok tersedia.")
        with transaction.atomic():
            reservation = SalesReservation.objects.create(
                order_line=order_line,
                product=product,
                allocation=None,
                material=material,
                quantity=quantity,
                created_by=user,
            )
            SalesReservationMovement.objects.create(
                reservation=reservation,
                quantity_delta=quantity,
                note=f"Reservasi pesanan {order_line.order.order_number}",
                created_by=user,
            )
        return reservation

    def cost_snapshot(self, stock_row=None, quantity=None):
        from inventory.models import MaterialBalance

        if stock_row is None or quantity is None:
            raise ValueError("Data snapshot HPP material wajib diisi.")
        material = stock_row.source
        balance = MaterialBalance.objects.filter(material=material).first()
        unit_cost = (
            balance.average_unit_cost if balance is not None else ZERO
        ).quantize(UNIT_COST_QUANTUM, rounding=ROUND_HALF_UP)
        cost_total = (unit_cost * Decimal(quantity)).quantize(
            COST_QUANTUM, rounding=ROUND_HALF_UP
        )
        return {
            "allocation": None,
            "material": material,
            "unit_cost": unit_cost,
            "cost_total": cost_total,
            "cost_status": "final",
            "cost_finalized_at": timezone.now(),
        }

    def after_fulfill(self, *, tenant, product, invoice_lines, user):
        from inventory.models import MaterialMovement
        from inventory.services import post_material_movement

        lines = list(invoice_lines)
        total = sum((Decimal(line.quantity) for line in lines), ZERO)
        if total <= ZERO:
            return None
        material = _material_for_product(product)
        invoice = lines[0].invoice
        if invoice.invoice_date == timezone.localdate():
            recorded_at = timezone.now()
        else:
            recorded_at = timezone.make_aware(
                datetime.combine(invoice.invoice_date, time(12, 0))
            )
        return post_material_movement(
            tenant=tenant,
            material_id=material.pk,
            kind=MaterialMovement.Kind.SALE,
            quantity=total,
            note=f"Penjualan {invoice.invoice_number}",
            user=user,
            recorded_at=recorded_at,
        )


class BibitAdapter(MaterialBackedAdapter):
    product_type = "bibit"
    revenue_key = "SALES_REVENUE_BIBIT"
    cogs_key = "COGS_BIBIT"
    inventory_key = "RAW_MATERIAL_INVENTORY"


class MaterialAdapter(MaterialBackedAdapter):
    product_type = "material"
    revenue_key = "SALES_REVENUE_MATERIAL"
    cogs_key = "COGS_MATERIAL"
    inventory_key = "RAW_MATERIAL_INVENTORY"


class MushroomAdapter(BaseProductAdapter):
    product_type = "mushroom"
    revenue_key = "SALES_REVENUE_MUSHROOM"
    cogs_key = "COGS_MUSHROOM"
    inventory_key = "MUSHROOM_INVENTORY"


PRODUCT_ADAPTERS = {
    "baglog": BaglogAdapter(),
    "bibit": BibitAdapter(),
    "material": MaterialAdapter(),
    "mushroom": MushroomAdapter(),
}
SUPPORTED_PRODUCT_TYPES = {
    SalesProduct.ProductType.BAGLOG,
    SalesProduct.ProductType.BIBIT,
    SalesProduct.ProductType.MATERIAL,
}


def get_adapter(product):
    adapter = PRODUCT_ADAPTERS.get(getattr(product, "product_type", product))
    if adapter is None:
        raise ValueError("Jenis produk penjualan tidak dikenal.")
    return adapter


def require_supported_adapter(product):
    adapter = get_adapter(product)
    product_type = getattr(product, "product_type", product)
    if not adapter.is_supported or product_type not in SUPPORTED_PRODUCT_TYPES:
        adapter._unsupported()
    return adapter
