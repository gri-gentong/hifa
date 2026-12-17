from django.apps import AppConfig


class TenancyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tenancy"
    verbose_name = "Tenant & Identitas"

    def ready(self):
        from . import signals  # noqa: F401
        from .audit_trail import register_audit_signals

        register_audit_signals()
