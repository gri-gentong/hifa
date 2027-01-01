"""Konteks template untuk shell aplikasi Hifa."""

from django.conf import settings
from django.core.cache import cache
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .models import Feature, Membership
from .services import feature_enabled, nav_cache_key

# Peta fitur katalog ke nama route yang sudah tersedia pada tahap berjalan.
NAV_ROUTE_MAP = {
    "dashboard": "dashboard",
    "stock-material": "material-list",
    "production-baglog": "production-dashboard",
    "production-overhead": "production-overhead",
    "hpp-report": "hpp-report",
    "production-bibit": "production-bibit",
    "mushroom-harvest": "production-harvest-list",
    "sales": "sales-dashboard",
    "customer": "sales-customer-list",
    "portal-customer": "portal-manage-home",
    "finance": "finance-dashboard",
    "reporting": "operational-report",
    "hr": "hr-dashboard",
    "iot": "iot-dashboard",
    "audit-trail": "audit-trail",
}

# Pemetaan prefix nama route ke fitur induk agar menu tetap aktif di subhalaman.
# Prefix fitur yang lebih spesifik harus ditempatkan sebelum prefix induknya.
NAV_ACTIVE_PREFIXES = {
    "dashboard": ("dashboard",),
    "stock-material": ("material-", "supplier-"),
    "production-bibit": ("production-bibit",),
    "mushroom-harvest": ("production-harvest-",),
    "production-baglog": ("production-",),
    "hpp-report": ("hpp-report",),
    "customer": ("sales-customer-",),
    "portal-customer": ("portal-manage-",),
    "sales": ("sales-",),
    "finance": ("finance-",),
    "hr": ("hr-", "api-hr-"),
    "iot": ("iot-",),
    "audit-trail": ("audit-trail",),
}

WORKFLOW_GROUPS = (
    ("today", "Hari ini"),
    ("pengadaan", "Pengadaan"),
    ("persediaan", "Persediaan"),
    ("produksi", "Produksi"),
    ("penjualan", "Penjualan & Distribusi"),
    ("keuangan", "Keuangan"),
    ("laporan", "Laporan"),
    ("sdm", "SDM"),
    ("iot", "Monitor IoT"),
    ("pengaturan", "Pengaturan"),
    ("platform", "Platform"),
)

SETTINGS_ACTIVE_URLS = {
    "business-settings",
    "business-variety-create",
    "business-variety-edit",
    "pricing-history",
    "pricing-market-price",
}
MEMBER_ACTIVE_URLS = {"member-list", "member-create", "member-update"}
THEME_ACTIVE_URLS = {"theme-studio"}
PLATFORM_ACTIVE_URLS = {
    "tenant-admin",
    "tenant-detail",
    "tenant-edit",
    "tenant-features",
    "tenant-review",
    "subscription-update",
    "plan-list",
    "plan-create",
    "plan-edit",
    "feature-list",
    "feature-create",
    "feature-edit",
}


def active_feature_code(request):
    match = getattr(request, "resolver_match", None)
    url_name = getattr(match, "url_name", "") or ""
    for feature_code, prefixes in NAV_ACTIVE_PREFIXES.items():
        if any(url_name == prefix or url_name.startswith(prefix) for prefix in prefixes):
            return feature_code
    return ""


def get_nav_features(user_id, tenant):
    """Susun menu fitur aktif tenant dengan cache 5 menit."""
    key = nav_cache_key(user_id, tenant.pk if tenant else "none")
    cached = cache.get(key)
    if cached is not None:
        return cached
    nav_features = []
    if tenant:
        features = (
            Feature.objects.filter(is_active=True, parent__isnull=True)
            .prefetch_related("children")
            .order_by("sort_order", "name")
        )
        for feature in features:
            if not feature_enabled(tenant, feature.code):
                continue
            children = [
                {"feature": child, "url_name": NAV_ROUTE_MAP.get(child.code)}
                for child in feature.children.all()
                if child.is_active
                and child.code in NAV_ROUTE_MAP
                and feature_enabled(tenant, child.code)
            ]
            url_name = NAV_ROUTE_MAP.get(feature.code)
            if url_name or children:
                nav_features.append({"feature": feature, "url_name": url_name, "children": children})
    cache.set(key, nav_features, 300)
    return nav_features


def _nav_item(
    label,
    url_name,
    icon,
    *,
    active,
    description="",
):
    return {
        "label": label,
        "url_name": url_name,
        "icon": icon,
        "active": bool(active),
        "description": description,
    }


def _route_active(url_name, *expected):
    return url_name in expected


def build_nav_groups(nav_features, *, request, tenant, can_audit, user):
    """Kelompokkan menu sidebar berdasarkan alur kerja, bukan daftar modul.

    ``nav_features`` tetap menjadi sumber hak fitur. Grup hanya muncul saat
    minimal satu itemnya tersedia sehingga feature flag tetap dihormati.
    """
    url_name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""
    active_code = active_feature_code(request)
    feature_by_code = {
        item["feature"].code: item
        for item in nav_features
        if item.get("feature") is not None
    }
    groups = {key: {"key": key, "label": label, "items": []} for key, label in WORKFLOW_GROUPS}

    def add(group_key, item):
        groups[group_key]["items"].append(item)

    dashboard = feature_by_code.get("dashboard")
    if dashboard and dashboard.get("url_name"):
        add(
            "today",
            _nav_item(
                dashboard["feature"].name if dashboard["feature"].name != "Dashboard" else "Hari ini",
                dashboard["url_name"],
                "home",
                active=_route_active(url_name, "dashboard"),
            ),
        )

    stock = feature_by_code.get("stock-material")
    if stock:
        add(
            "pengadaan",
            _nav_item(
                "Pembelian",
                "material-purchases",
                "cart",
                active=_route_active(
                    url_name,
                    "material-purchases",
                    "material-purchase-detail",
                    "material-purchase-create",
                ),
                description="Draft, penerimaan barang, dan utang pemasok.",
            ),
        )
        add(
            "persediaan",
            _nav_item(
                "Persediaan Bahan",
                "material-list",
                "boxes",
                active=_route_active(
                    url_name,
                    "material-list",
                    "material-create",
                    "material-edit",
                    "material-import",
                    "material-import-template",
                    "material-import-confirm",
                    "material-import-error",
                    "material-price-correction",
                    "material-movement",
                    "supplier-list",
                    "supplier-create",
                    "supplier-edit",
                ),
                description="Stok, mutasi, pemasok, dan nilai persediaan.",
            ),
        )

    def child_by_code(parent_code, child_code):
        parent = feature_by_code.get(parent_code)
        if not parent:
            return None
        for child in parent.get("children", []):
            if child["feature"].code == child_code:
                return child
        return None

    for item in nav_features:
        feature = item.get("feature")
        if feature is None:
            continue
        if feature.code == "mushroom-sales":
            harvest_child = child_by_code(feature.code, "mushroom-harvest")
            if harvest_child and harvest_child.get("url_name"):
                add(
                    "produksi",
                    _nav_item(
                        "Catatan Panen",
                        harvest_child["url_name"],
                        "mushroom",
                        active=active_code == "mushroom-harvest",
                        description="Catatan hasil panen jamur segar.",
                    ),
                )
        if not item.get("url_name"):
            continue
        if feature.code in ("production-baglog", "production-bibit"):
            add(
                "produksi",
                _nav_item(
                    feature.name,
                    item["url_name"],
                    "mushroom",
                    active=active_code == feature.code,
                    description=(
                        "Pipeline mixing, logging, sterilisasi, dan inokulasi."
                        if feature.code == "production-baglog"
                        else "Produksi bibit F0/F1/F2."
                    ),
                ),
            )
            if feature.code == "production-baglog":
                overhead_child = child_by_code(feature.code, "production-overhead")
                if overhead_child and overhead_child.get("url_name"):
                    add(
                        "produksi",
                        _nav_item(
                            "Overhead Produksi",
                            overhead_child["url_name"],
                            "coins",
                            active=url_name
                            in {"production-overhead", "production-overhead-close"},
                            description="Biaya overhead bulanan dan alokasi ke Logging.",
                        ),
                    )
            harvest_child = child_by_code(feature.code, "mushroom-harvest")
            if harvest_child and harvest_child.get("url_name"):
                add(
                    "produksi",
                    _nav_item(
                        "Catatan Panen",
                        harvest_child["url_name"],
                        "mushroom",
                        active=active_code == "mushroom-harvest",
                        description="Catatan hasil panen jamur segar.",
                    ),
                )
        elif feature.code in ("sales", "mushroom-sales"):
            add(
                "penjualan",
                _nav_item(
                    feature.name,
                    item["url_name"],
                    "cart",
                    active=active_code == feature.code,
                ),
            )
        elif feature.code == "mushroom-harvest":
            add(
                "produksi",
                _nav_item(
                    "Catatan Panen",
                    item["url_name"],
                    "mushroom",
                    active=active_code == "mushroom-harvest",
                    description="Catatan hasil panen jamur segar.",
                ),
            )
        elif feature.code == "customer":
            add(
                "penjualan",
                _nav_item(
                    feature.name,
                    item["url_name"],
                    "users",
                    active=active_code == "customer",
                    description="Master pelanggan dan kontak penagihan.",
                ),
            )
        elif feature.code == "portal-customer":
            add(
                "penjualan",
                _nav_item(
                    "Portal Mitra",
                    item["url_name"],
                    "users",
                    active=active_code == "portal-customer",
                    description="Kelola buyer, supplier, dan undangan portal mitra.",
                ),
            )
        elif feature.code == "finance":
            add(
                "keuangan",
                _nav_item(
                    feature.name,
                    item["url_name"],
                    "coins",
                    active=active_code == "finance",
                    description="Jurnal, posting, saldo awal, dan laporan.",
                ),
            )
        elif feature.code == "hr":
            add(
                "sdm",
                _nav_item(
                    "SDM / HR",
                    item["url_name"],
                    "users",
                    active=active_code == "hr",
                    description="Pekerja, jadwal gaji, kehadiran, dan payroll.",
                ),
            )
        elif feature.code == "iot":
            add(
                "iot",
                _nav_item(
                    "Monitor IoT",
                    item["url_name"],
                    "bell",
                    active=active_code == "iot",
                    description="Sensor dan kendali irigasi Kumbung.",
                ),
            )

    finance = feature_by_code.get("finance")
    if finance or "reporting" in feature_by_code:
        add(
            "laporan",
            _nav_item(
                "Laporan Keuangan",
                "finance-report-trial",
                "file-spreadsheet",
                active=url_name
                in {
                    "finance-report-trial",
                    "finance-report-income",
                    "finance-report-balance",
                    "finance-report-ledger",
                },
                description="Neraca saldo, laba rugi, neraca, dan buku besar.",
            ),
        )
    hpp_child = child_by_code("production-baglog", "hpp-report")
    if hpp_child and hpp_child.get("url_name"):
        add(
            "laporan",
            _nav_item(
                "Laporan HPP",
                hpp_child["url_name"],
                "file-spreadsheet",
                active=url_name in {"hpp-report", "hpp-report-pdf", "hpp-report-excel"},
                description="HPP per lot baglog dan rekap 12 bulan.",
            ),
        )
    reporting = feature_by_code.get("reporting")
    if reporting and reporting.get("url_name"):
        add(
            "laporan",
            _nav_item(
                "Rekap Operasional",
                reporting["url_name"],
                "file-spreadsheet",
                active=url_name
                in {
                    "operational-report",
                    "operational-report-pdf",
                    "operational-report-excel",
                },
                description="Rekap produksi, stok rak, dan panen bulanan.",
            ),
        )

    settings_children = []
    if tenant:
        settings_children.extend(
            [
                _nav_item(
                    "Pengaturan Usaha",
                    "business-settings",
                    "warehouse",
                    active=url_name in SETTINGS_ACTIVE_URLS,
                ),
                _nav_item(
                    "Pengguna",
                    "member-list",
                    "users",
                    active=url_name in MEMBER_ACTIVE_URLS,
                ),
            ]
        )
        if feature_by_code.get("production-baglog"):
            settings_children.append(
                _nav_item(
                    "Resep Bahan",
                    "production-stage-recipes",
                    "layers",
                    active=_route_active(
                        url_name,
                        "production-stage-recipes",
                        "production-stage-recipe-create",
                        "production-stage-recipe-version",
                        "production-stage-recipe-toggle",
                    ),
                    description="Resep bahan Mixing, Logging, dan Inokulasi.",
                )
            )
        if can_audit:
            settings_children.append(
                _nav_item(
                    "Riwayat Perubahan",
                    "audit-trail",
                    "receipt",
                    active=_route_active(url_name, "audit-trail"),
                )
            )
    settings_children.append(
        _nav_item(
            "Tema Tampilan",
            "theme-studio",
            "palette",
            active=url_name in THEME_ACTIVE_URLS,
        )
    )
    groups["pengaturan"]["items"].extend(settings_children)

    if user is not None and getattr(user, "is_staff", False):
        add(
            "platform",
            _nav_item(
                "Admin Tenant",
                "tenant-admin",
                "warehouse",
                active=url_name in PLATFORM_ACTIVE_URLS
                and url_name
                not in {
                    "plan-list",
                    "plan-create",
                    "plan-edit",
                    "feature-list",
                    "feature-create",
                    "feature-edit",
                },
            ),
        )
        add(
            "platform",
            _nav_item(
                "Paket Langganan",
                "plan-list",
                "package",
                active=_route_active(url_name, "plan-list", "plan-create", "plan-edit"),
            ),
        )
        add(
            "platform",
            _nav_item(
                "Katalog Fitur",
                "feature-list",
                "layers",
                active=_route_active(
                    url_name, "feature-list", "feature-create", "feature-edit"
                ),
            ),
        )

    visible_groups = []
    for key, label in WORKFLOW_GROUPS:
        group = groups[key]
        if not group["items"]:
            continue
        group["label"] = label
        group["icon"] = {
            "today": "home",
            "pengadaan": "cart",
            "persediaan": "boxes",
            "produksi": "mushroom",
            "penjualan": "cart",
            "keuangan": "coins",
            "laporan": "file-spreadsheet",
            "sdm": "users",
            "iot": "bell",
            "pengaturan": "settings",
            "platform": "warehouse",
        }.get(key, "layers")
        group["expanded"] = any(item["active"] for item in group["items"])
        visible_groups.append(group)
    return visible_groups


def _notification_count(tenant):
    """Hitung antrean singkat yang perlu perhatian untuk badge notifikasi."""
    if tenant is None:
        return 0
    count = 0
    try:
        if feature_enabled(tenant, "finance"):
            from finance.models import JournalEntry

            count += JournalEntry.objects.filter(
                tenant=tenant, status=JournalEntry.Status.DRAFT
            ).count()
        if feature_enabled(tenant, "stock-material"):
            from inventory.models import MaterialPurchase

            count += MaterialPurchase.objects.filter(
                tenant=tenant, status=MaterialPurchase.Status.DRAFT
            ).count()
        if feature_enabled(tenant, "iot"):
            from iot.alerts import open_alerts_queryset

            count += open_alerts_queryset(tenant).count()
    except Exception:  # pragma: no cover - shell tidak boleh gagal karena modul opsional
        return count
    return count


def _safe_reverse(url_name):
    try:
        return reverse(url_name)
    except NoReverseMatch:
        return ""


def build_command_actions(*, tenant, user, membership, can_audit):
    """Aksi cepat sesuai feature flag dan peran pengguna.

    Operator dan pembaca hanya mendapat tautan navigasi; aksi pembuatan data
    dibatasi untuk pemilik/admin/manajer.
    """
    if tenant is None:
        return []
    role = getattr(membership, "role", "") if membership else ""
    is_super = bool(user and getattr(user, "is_superuser", False))
    can_manage = is_super or role in (
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
        Membership.Role.MANAGER,
    )
    can_admin = is_super or role in (
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
    )

    actions = []

    def add(label, url_name, icon, keywords, description="", enabled=True):
        if not enabled:
            return
        href = _safe_reverse(url_name)
        if not href:
            return
        actions.append(
            {
                "label": label,
                "href": href,
                "icon": icon,
                "keywords": keywords,
                "description": description,
            }
        )

    if feature_enabled(tenant, "stock-material"):
        add(
            "Buka persediaan",
            "material-list",
            "boxes",
            "stok bahan material persediaan",
            "Lihat stok, batas minimum, dan nilai persediaan.",
        )
        add(
            "Catat pembelian",
            "material-purchases",
            "cart",
            "pembelian purchase pemasok terima barang",
            "Buat draft atau terima barang masuk.",
            enabled=can_manage,
        )
    if feature_enabled(tenant, "production-baglog"):
        add(
            "Buka produksi",
            "production-dashboard",
            "mushroom",
            "produksi baglog pipeline mixing logging sterilisasi inokulasi",
            "Pantau alur produksi dan antrean tahap.",
        )
        add(
            "Mulai mixing",
            "production-mixing-create",
            "plus",
            "mixing batch baru produksi",
            "Catat batch mixing baru.",
            enabled=can_manage,
        )
    if feature_enabled(tenant, "production-bibit"):
        add(
            "Produksi bibit",
            "production-bibit",
            "mushroom",
            "bibit f0 f1 f2",
            "Kelola batch bibit.",
        )
    if feature_enabled(tenant, "sales"):
        add(
            "Buka penjualan",
            "sales-dashboard",
            "cart",
            "penjualan sales pesanan tagihan piutang",
            "Pantau pesanan, tagihan, dan piutang penjualan.",
        )
        add(
            "Buat pesanan",
            "sales-order-create",
            "plus",
            "pesanan order baru penjualan",
            "Catat pesanan pelanggan baru.",
            enabled=can_manage,
        )
    if feature_enabled(tenant, "customer"):
        add(
            "Tambah pelanggan",
            "sales-customer-create",
            "users",
            "pelanggan customer baru kontak",
            "Tambahkan master pelanggan baru.",
            enabled=can_manage,
        )
    if feature_enabled(tenant, "finance"):
        add(
            "Buka keuangan",
            "finance-dashboard",
            "coins",
            "keuangan akuntansi jurnal laporan",
            "Ringkasan keuangan dan laporan utama.",
        )
        add(
            "Jurnal baru",
            "finance-journal-create",
            "plus",
            "jurnal baru create entry akuntansi",
            "Buat jurnal manual baru.",
            enabled=can_manage,
        )
    if can_admin:
        add(
            "Tambah pengguna",
            "member-create",
            "users",
            "pengguna anggota undang tambah",
            "Tambahkan anggota baru ke workspace.",
        )
    if can_audit:
        add(
            "Riwayat perubahan",
            "audit-trail",
            "receipt",
            "audit trail log riwayat perubahan",
            "Telusuri catatan audit tenant.",
        )
    return actions


def build_context_bar(tenant, user, current_membership):
    today = timezone.localdate()
    role_label = ""
    if current_membership is not None:
        role_label = current_membership.get_role_display()
    elif user is not None and getattr(user, "is_staff", False):
        role_label = "Admin platform"
    display_name = ""
    if user is not None:
        display_name = user.get_full_name() or user.email
    return {
        "tenant_name": tenant.name if tenant else "Platform Hifa",
        "tenant_slug": tenant.slug if tenant else "",
        "today": today,
        "notification_count": _notification_count(tenant),
        "role_label": role_label,
        "user_display": display_name,
        "user_initial": (display_name[:1] or "?").upper(),
    }


def shell_context(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {
            "tenant": None,
            "tenant_memberships": [],
            "nav_features": [],
            "nav_groups": [],
            "context_bar": {},
            "command_actions": [],
            "audit_trail_available": False,
            "sales_features": {"sales": False, "customer": False},
            "sales_report_available": False,
            "operational_report_available": False,
            "active_feature_code": "",
            "STATIC_VERSION": settings.STATIC_VERSION,
        }
    memberships = list(
        Membership.objects.filter(user=user, is_active=True, tenant__status="active")
        .select_related("tenant")
        .order_by("tenant__name")
    )
    tenant = getattr(request, "tenant", None)
    current = next((item for item in memberships if tenant and item.tenant_id == tenant.pk), None)
    can_audit = bool(
        tenant
        and feature_enabled(tenant, "audit-trail")
        and (
            user.is_superuser
            or current is None
            or current.role in ("owner", "admin", "manager")
        )
    )
    sales_features = {
        "sales": bool(tenant and feature_enabled(tenant, "sales")),
        "customer": bool(tenant and feature_enabled(tenant, "customer")),
    }
    nav_features = get_nav_features(user.pk, tenant)
    nav_groups = build_nav_groups(
        nav_features,
        request=request,
        tenant=tenant,
        can_audit=can_audit,
        user=user,
    )
    return {
        "tenant": tenant,
        "tenant_memberships": memberships,
        "current_membership": current,
        "nav_features": nav_features,
        "nav_groups": nav_groups,
        "context_bar": build_context_bar(tenant, user, current),
        "command_actions": build_command_actions(
            tenant=tenant,
            user=user,
            membership=current,
            can_audit=can_audit,
        ),
        "audit_trail_available": can_audit,
        "sales_features": sales_features,
        "sales_report_available": sales_features["sales"],
        "operational_report_available": bool(
            tenant and feature_enabled(tenant, "reporting")
        ),
        "active_feature_code": active_feature_code(request),
        "STATIC_VERSION": settings.STATIC_VERSION,
    }
