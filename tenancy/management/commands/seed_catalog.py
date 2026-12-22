from django.core.management.base import BaseCommand

from tenancy.models import Feature, Plan, PlanFeature

# (kode, nama, inti, add-on, urutan, kode induk)
FEATURES = [
    ("dashboard", "Dashboard", True, False, 10, None),
    ("stock-material", "Persediaan Bahan", True, False, 20, None),
    ("production-baglog", "Produksi Baglog", False, False, 30, None),
    ("mixing", "Mixing", False, False, 31, "production-baglog"),
    ("logging", "Logging", False, False, 32, "production-baglog"),
    ("sterilization", "Sterilisasi", False, False, 33, "production-baglog"),
    ("inoculation", "Inokulasi", False, False, 34, "production-baglog"),
    ("production-overhead", "Overhead Produksi", False, False, 35, "production-baglog"),
    ("hpp-report", "Laporan HPP", False, False, 36, "production-baglog"),
    ("baglog-stock", "Manajemen Baglog", False, False, 37, None),
    ("sales", "Penjualan", False, False, 40, None),
    ("mushroom-sales", "Panen & Jamur Segar", False, False, 41, None),
    ("mushroom-harvest", "Catatan Panen", False, False, 42, "mushroom-sales"),
    ("mushroom-invoice", "Penjualan Jamur Segar", False, False, 43, "mushroom-sales"),
    ("finance", "Keuangan", False, False, 45, None),
    ("reporting", "Laporan & Analitik", False, True, 47, None),
    ("hr", "SDM / HR", False, False, 50, None),
    ("production-bibit", "Produksi Bibit", False, False, 38, None),
    ("customer", "Pelanggan", False, False, 70, None),
    ("portal-customer", "Portal Pelanggan", False, False, 80, None),
    ("iot", "Monitor IoT", False, True, 85, None),
    ("settings", "Pengaturan", True, False, 90, None),
    ("audit-trail", "Riwayat Perubahan", False, False, 95, None),
]

BASIC_FEATURES = [
    "dashboard", "stock-material", "settings", "production-baglog", "mixing", "logging",
    "sterilization", "inoculation", "production-overhead", "hpp-report", "baglog-stock",
    "sales", "mushroom-sales", "mushroom-harvest", "mushroom-invoice", "finance",
    "audit-trail",
]
PRO_FEATURES = [
    *BASIC_FEATURES, "hr", "production-bibit", "customer", "reporting",
]
PLAN_SPECS = {
    Plan.Code.BASIC: (
        "Basic",
        "Paket dasar untuk budidaya, produksi baglog, dan penjualan.",
        BASIC_FEATURES,
    ),
    Plan.Code.PRO: (
        "Pro",
        "Paket Basic ditambah SDM, produksi bibit, pelanggan, dan laporan analitik.",
        PRO_FEATURES,
    ),
    Plan.Code.PREMIUM: (
        "Premium",
        "Semua modul yang tersedia, termasuk monitor IoT dan portal pelanggan.",
        [code for code, *_ in FEATURES],
    ),
}


class Command(BaseCommand):
    help = "Siapkan katalog fitur dan paket Basic, Pro, Premium secara idempoten."

    def handle(self, *args, **options):
        features = {}
        for code, name, core, addon, order, parent_code in FEATURES:
            feature, _ = Feature.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "is_core": core,
                    "is_addon": addon,
                    "sort_order": order,
                    "is_active": True,
                    "parent": features.get(parent_code),
                },
            )
            features[code] = feature
        for order, (code, (name, description, feature_codes)) in enumerate(PLAN_SPECS.items()):
            plan, _ = Plan.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "description": description,
                    "sort_order": order,
                    "is_active": True,
                },
            )
            PlanFeature.objects.filter(plan=plan).exclude(
                feature__code__in=feature_codes
            ).delete()
            for feature_code in feature_codes:
                PlanFeature.objects.get_or_create(plan=plan, feature=features[feature_code])
        self.stdout.write(
            self.style.SUCCESS("Katalog fitur dan paket Hifa berhasil disiapkan.")
        )
