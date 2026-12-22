from django.apps import AppConfig


class ProductionConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "production"
    verbose_name = "Produksi"

    def ready(self):
        from django.db.models.signals import post_save

        from .models import Variety
        from .signals import provision_bibit_products

        post_save.connect(
            provision_bibit_products,
            sender=Variety,
            dispatch_uid="production_provision_bibit_products",
            weak=False,
        )
