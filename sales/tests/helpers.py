"""Helper pembuat data domain penjualan.

Import model/layanan `sales` dilakukan secara lazy agar modul ini tetap dapat
diimpor sebelum Task 1/5 membuat `Customer` dan `sales.services`.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from production.models import Variety
from reporting.tests.helpers import ChainFactory


class SalesFactory:
    def __init__(self, tenant, user):
        from sales.models import Customer

        self.tenant = tenant
        self.user = user
        self.chains = ChainFactory(tenant, user)
        self.customer = Customer.objects.create(
            tenant=tenant, name="Pedagang Jamur", created_by=user
        )

    def allocation(self, **kwargs):
        return self.chains.chain(**kwargs)

    def baglog_product(self, variety=None, **kwargs):
        from sales.services import resolve_baglog_product

        variety = variety or Variety.objects.create(
            tenant=self.tenant,
            name=f"Varietas {uuid4().hex[:6]}",
            code=f"v{uuid4().hex[:8]}",
            is_active=True,
        )
        return resolve_baglog_product(self.tenant, variety, user=self.user)

    def price(
        self,
        product,
        amount="10000",
        effective_from=date(2026, 12, 1),
        customer=None,
    ):
        from sales.services import save_sale_price

        return save_sale_price(
            tenant=self.tenant,
            user=self.user,
            product_id=product.pk,
            customer_id=customer.pk if customer else None,
            price_per_unit=Decimal(amount),
            effective_from=effective_from,
        )

    def order(self, product, quantity="10", **kwargs):
        from sales.services import create_sales_order

        return create_sales_order(
            tenant=self.tenant,
            customer_id=self.customer.pk,
            user=self.user,
            order_date=kwargs.pop("order_date", date(2026, 12, 15)),
            note="",
            lines=[{"product_id": product.pk, "quantity": Decimal(quantity)}],
        )
