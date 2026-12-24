from datetime import date
from decimal import Decimal
from uuid import uuid4

from inventory.models import Material
from inventory.services import ensure_default_units
from production.models import (
    BaglogLogging,
    InoculationAllocation,
    InoculationRun,
    InoculationRunSource,
    MixingBatch,
    SterilizationInput,
    SterilizationRun,
    Variety,
)


class ChainFactory:
    """Pembuat rantai Logging -> Sterilisasi -> Inokulasi untuk tes HPP."""

    def __init__(self, tenant, user):
        self.tenant = tenant
        self.user = user
        self.unit = ensure_default_units(tenant)["kg"]
        self._counter = 0

    def material(self, name):
        return Material.objects.create(
            tenant=self.tenant,
            name=name,
            unit=self.unit,
            minimum_stock=Decimal("0"),
        )

    def chain(
        self,
        *,
        process_date=date(2026, 12, 10),
        baglog_count=100,
        reject_count=0,
        source_cost="100000",
        seed_cost="0",
        material_cost="0",
        lot_number=None,
        variety_name="Tiram Putih",
        logging_baglog_count=None,
    ):
        self._counter += 1
        suffix = f"{self._counter}-{uuid4().hex[:8]}"
        logging_baglog_count = logging_baglog_count or baglog_count
        material = self.material(f"Bibit Uji {suffix}")
        variety, _ = Variety.objects.get_or_create(
            tenant=self.tenant,
            name=variety_name,
            defaults={"code": f"v-{uuid4().hex[:8]}"},
        )
        batch = MixingBatch.objects.create(
            tenant=self.tenant,
            batch_number=f"MX-T{suffix}",
            process_date=process_date,
            estimated_baglog_count=logging_baglog_count,
            created_by=self.user,
        )
        logging = BaglogLogging.objects.create(
            tenant=self.tenant,
            log_number=f"LG-T{suffix}",
            process_date=process_date,
            mixing_batch=batch,
            baglog_count=logging_baglog_count,
            created_by=self.user,
        )
        sterilization = SterilizationRun.objects.create(
            tenant=self.tenant,
            run_number=f"ST-T{suffix}",
            process_date=process_date,
            loaded_count=baglog_count,
            reject_count=0,
            good_count=baglog_count,
            created_by=self.user,
        )
        SterilizationInput.objects.create(
            run=sterilization,
            logging=logging,
            loaded_count=baglog_count,
            reject_count=0,
            good_count=baglog_count,
            source_cost_per_baglog=Decimal(source_cost) / Decimal(baglog_count),
            input_cost=Decimal(source_cost),
        )
        good_count = baglog_count - reject_count
        total_cost = Decimal(source_cost) + Decimal(seed_cost) + Decimal(material_cost)
        run = InoculationRun.objects.create(
            tenant=self.tenant,
            run_number=f"IN-T{suffix}",
            process_date=process_date,
            baglog_count=baglog_count,
            reject_count=reject_count,
            good_count=good_count,
            source_cost=Decimal(source_cost),
            seed_cost=Decimal(seed_cost),
            material_cost=Decimal(material_cost),
            total_cost=total_cost,
            reject_memo=Decimal("0"),
            created_by=self.user,
        )
        InoculationRunSource.objects.create(
            run=run,
            sterilization_run=sterilization,
            baglog_count=baglog_count,
            cost_per_baglog=Decimal(source_cost) / Decimal(baglog_count),
            source_cost=Decimal(source_cost),
        )
        allocation = InoculationAllocation.objects.create(
            run=run,
            variety=variety,
            lot_number=lot_number or f"BGL-T{suffix}",
            baglog_count=baglog_count,
            reject_count=reject_count,
            good_count=good_count,
            seed_material=material,
            seed_quantity=Decimal("1"),
            seed_unit_cost=Decimal(seed_cost),
            seed_cost=Decimal(seed_cost),
            source_cost=Decimal(source_cost),
            material_cost=Decimal(material_cost),
            total_cost=total_cost,
            cost_per_baglog=(total_cost / good_count) if good_count else Decimal("0"),
            reject_memo=Decimal("0"),
        )
        return allocation
