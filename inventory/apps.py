from django.apps import AppConfig


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "inventory"
    verbose_name = "Inventori"

    def ready(self):
        from django.db.models.signals import post_migrate, post_save

        from tenancy.models import Tenant

        from .signals import seed_existing_tenant_units, seed_tenant_units

        post_save.connect(
            seed_tenant_units,
            sender=Tenant,
            dispatch_uid="inventory_seed_tenant_units",
            weak=False,
        )
        post_migrate.connect(
            seed_existing_tenant_units,
            sender=self,
            dispatch_uid="inventory_seed_existing_tenant_units",
            weak=False,
        )
