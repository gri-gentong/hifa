import re
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material, MaterialPurchase
from inventory.services import ensure_default_units
from tenancy.templatetags.form_grid import ALLOWED_SPANS

pytestmark = pytest.mark.django_db


def _page_actions(html):
    match = re.search(
        r'<div class="page-actions">(.*?)</div>\s*(?=<section|<div class="danger-zone|$)',
        html,
        re.S,
    )
    return match.group(1) if match else ""


def _assert_module_tabs(html, labels):
    assert "module-tabs" in html
    for label in labels:
        assert label in html


def _assert_settings_subnav(html, active_label):
    assert 'data-nav-group="pengaturan"' in html
    assert '<details class="nav-workflow-group" data-nav-group="pengaturan" open>' in html
    assert 'class="nav-workflow-group__items"' in html
    for label in ("Pengaturan Usaha", "Pengguna", "Tema Tampilan"):
        assert label in html
    assert "nav-active\" aria-current=\"page\"" in html
    assert active_label in html
    assert 'aria-current="page"' in html


def test_filter_panel_intro_berada_di_luar_panel_di_semua_template():
    template_root = Path(settings.BASE_DIR)
    checked = 0
    for path in sorted(template_root.glob("*/templates/**/*.html")):
        content = path.read_text(encoding="utf-8")
        if "filter-panel__intro" not in content:
            continue
        checked += 1
        panels = re.findall(
            r'<section class="filter-panel[^"]*">(.*?)</section>', content, re.S
        )
        assert panels, f"panel filter tidak ditemukan di {path}"
        assert all("filter-panel__intro" not in panel for panel in panels), path
        assert '<section class="filter-panel mt-6">' not in content, path
        assert '<section class="filter-panel">' in content, path
        assert content.index("filter-panel__intro") < content.index(
            '<section class="filter-panel">'
        ), path
        intro_classes = re.findall(
            r'<div class="(filter-panel__intro(?: mt-6)?)">', content
        )
        assert intro_classes, path
    assert checked >= 22


def test_css_filter_panel_memisahkan_intro_dan_form():
    css = (Path(settings.BASE_DIR) / "static/css/input.css").read_text(
        encoding="utf-8"
    )
    assert ".filter-panel__intro {\n  min-width: 0;\n  margin-bottom: 0.75rem;\n}" in css
    assert (
        "  .filter-panel .filter-form {\n"
        "    width: 100%;\n"
        "    justify-content: flex-start;\n"
        "  }"
    ) in css
    assert (
        "  .filter-form {\n"
        "    width: auto;\n"
        "    flex-wrap: wrap;\n"
        "    justify-content: flex-end;\n"
        "  }"
    ) in css
    assert "@media (min-width: 1024px) {\n  .filter-panel {" not in css


def test_modal_memakai_grid_dan_kerangka_global_yang_seragam():
    css = (Path(settings.BASE_DIR) / "static/css/input.css").read_text(
        encoding="utf-8"
    )
    assert ALLOWED_SPANS == {"half", "full"}
    assert ".form-grid {\n  display: grid;\n  grid-template-columns: minmax(0, 1fr);" in css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in css
    assert "grid-template-columns: repeat(12, minmax(0, 1fr));" not in css
    assert ".mp-form-dialog__header h2," in css
    assert ".mp-form-dialog__scroll-body {" in css
    assert ".mp-form-dialog__footer > .btn-primary," in css


def test_header_aksi_tab_dan_filter_pada_inventori(client, tenant, user):
    client.force_login(user)
    unit = ensure_default_units(tenant)["kg"]
    material = Material.objects.create(
        tenant=tenant,
        name="Serbuk Kayu",
        unit=unit,
        minimum_stock=Decimal("2"),
        unit_price=Decimal("5000"),
    )

    materials = client.get(reverse("material-list"))
    assert materials.status_code == 200
    html = materials.content.decode()
    assert 'class="page-header"' in html
    _assert_module_tabs(html, ("Persediaan", "Mutasi", "Pemasok", "Pembelian"))
    assert 'class="page-actions"' in html
    assert 'class="filter-panel__intro mt-6"' in html
    assert 'class="filter-panel"' in html
    assert ">Terapkan</button>" in html
    assert ">Filter</button>" not in html
    assert html.count('class="btn-primary"') == 1

    suppliers = client.get(reverse("supplier-list"))
    assert suppliers.status_code == 200
    supplier_html = suppliers.content.decode()
    _assert_module_tabs(supplier_html, ("Persediaan", "Pemasok", "Pembelian"))
    assert "empty-state" in supplier_html
    assert "Tambah pemasok" in supplier_html
    assert supplier_html.count('class="btn-primary"') == 1

    purchases = client.get(reverse("material-purchases"))
    assert purchases.status_code == 200
    purchase_html = purchases.content.decode()
    _assert_module_tabs(purchase_html, ("Persediaan", "Mutasi", "Pemasok", "Pembelian"))
    assert 'class="filter-panel__intro mt-6"' in purchase_html
    assert 'class="filter-panel"' in purchase_html
    assert ">Terapkan</button>" in purchase_html
    assert "Catat pembelian" in purchase_html
    assert "empty-state" in purchase_html
    assert _page_actions(purchase_html).count('class="btn-primary"') == 1

    purchase = MaterialPurchase.objects.create(
        tenant=tenant,
        payment_type=MaterialPurchase.PaymentType.CASH,
        purchase_date=timezone.localdate(),
    )
    detail = client.get(reverse("material-purchase-detail", args=[purchase.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert "danger-zone" in detail_html
    assert "Hapus draft" in detail_html
    assert "Hapus draft" not in _page_actions(detail_html)
    assert "Terima barang" in _page_actions(detail_html)
    # baris kosong pembelian dan pembayaran memakai partial empty state
    assert detail_html.count("empty-state") >= 2
    assert material.name  # material fixture tetap valid


def test_header_aksi_tab_dan_filter_pada_workspace_dan_platform(client, tenant, user, staff_user):
    client.force_login(user)
    dashboard = client.get(reverse("dashboard"))
    assert dashboard.status_code == 200
    dashboard_html = dashboard.content.decode()
    assert 'class="page-header"' in dashboard_html
    assert "Pintasan modul" in dashboard_html
    assert "Aksi cepat" in dashboard_html
    assert 'class="page-actions"' in dashboard_html
    assert "Atur workspace" in dashboard_html
    assert dashboard_html.count("btn-primary") <= 1

    members = client.get(reverse("member-list"))
    assert members.status_code == 200
    members_html = members.content.decode()
    _assert_settings_subnav(members_html, "Pengguna")
    assert "module-tabs" not in members_html
    assert 'class="page-actions"' in members_html
    assert "Tambah pengguna" in members_html
    assert members_html.count('class="btn-primary"') <= 3  # aksi halaman, tambah, dan ubah anggota

    audit = client.get(reverse("audit-trail"))
    assert audit.status_code == 200
    audit_html = audit.content.decode()
    _assert_settings_subnav(audit_html, "Riwayat Perubahan")
    assert "module-tabs" not in audit_html
    assert 'class="filter-panel__intro mt-6"' in audit_html
    assert 'class="filter-panel"' in audit_html
    assert ">Terapkan</button>" in audit_html

    audit_empty = client.get(reverse("audit-trail"), {"q": "tidak-ada-yang-cocok"})
    assert audit_empty.status_code == 200
    assert "empty-state" in audit_empty.content.decode()

    theme = client.get(reverse("theme-studio"))
    assert theme.status_code == 200
    theme_html = theme.content.decode()
    _assert_settings_subnav(theme_html, "Tema Tampilan")
    assert "module-tabs" not in theme_html
    assert 'class="page-actions"' in theme_html
    assert "Reset ke Studio Mobile" in theme_html

    client.logout()
    client.force_login(staff_user)
    for name, marker in (
        ("tenant-admin", "Admin Tenant"),
        ("plan-list", "Paket Langganan"),
        ("feature-list", "Katalog Fitur"),
    ):
        response = client.get(reverse(name))
        assert response.status_code == 200, name
        html = response.content.decode()
        assert marker in html
        assert 'class="page-header"' in html
        _assert_module_tabs(html, ("Admin Tenant", "Paket Langganan", "Katalog Fitur"))
        assert 'class="filter-panel__intro mt-6"' in html
        assert 'class="filter-panel"' in html
        assert ">Terapkan</button>" in html


def test_fondasi_hifa_ledger_tersedia_dan_tidak_ada_teks_di_bawah_12px():
    root = Path(settings.BASE_DIR)
    design = (root / "docs/DESIGN.md").read_text(encoding="utf-8")
    assert "Hifa Ledger" in design
    assert "Jejak Batch" in design
    assert "SignalStrip" in design
    assert "form" in design.lower()

    css = (root / "static/css/input.css").read_text(encoding="utf-8")
    for marker in (
        "@font-face",
        "--font-sans",
        ".signal-strip",
        ".trace-rail",
        ".pipeline-board",
        ".ledger-panel",
        ".density-compact",
    ):
        assert marker in css, marker

    presets = (root / "static/js/theme/presets.js").read_text(encoding="utf-8")
    assert "Hifa Command" in presets

    small_text = re.compile(r"text-\[(?:9|10|11)px\]")
    offenders = []
    for path in sorted(root.glob("*/templates/**/*.html")):
        if small_text.search(path.read_text(encoding="utf-8")):
            offenders.append(path.relative_to(root))
    assert not offenders, offenders


def test_dashboard_hari_ini_menampilkan_signal_dan_aksi_cepat(client, tenant, user):
    client.force_login(user)
    unit = ensure_default_units(tenant)["kg"]
    Material.objects.create(
        tenant=tenant,
        name="Serbuk Kritis",
        unit=unit,
        minimum_stock=Decimal("2"),
        unit_price=Decimal("5000"),
    )
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Hari ini" in html
    assert 'class="signal-strip"' in html
    assert "Stok kritis" in html
    assert "stock=low" in html
    assert "data-home-quick-actions" in html
    assert 'data-workspace-board' in html
    assert 'data-panel-id="signals"' in html
    assert 'data-panel-id="attention"' in html
    assert 'data-panel-id="quick-actions"' in html
    assert 'data-workspace-dialog' in html
    assert 'data-workspace-open' in html
    assert 'workspace-layout.js' in html
    assert 'class="metric-card' not in html
    assert "Pengguna tenant" in html


def test_komponen_rollout_hifa_ledger_dan_pengaturan_memakai_ledger():
    root = Path(settings.BASE_DIR)
    partial = root / "tenancy/templates/tenancy/partials/status_badge.html"
    assert partial.exists()
    partial_text = partial.read_text(encoding="utf-8")
    assert "status-badge" in partial_text
    assert "ui-icon" in partial_text or "icon.html" in partial_text

    forbidden = ["metric-card", "rounded-2xl", "text-rose-500", "bg-emerald-50", "text-emerald-700"]
    scoped_dirs = [
        root / "inventory/templates",
        root / "finance/templates",
        root / "tenancy/templates/tenancy/settings",
    ]
    offenders = []
    for directory in scoped_dirs:
        for path in sorted(directory.rglob("*.html")):
            content = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token in content:
                    offenders.append((str(path.relative_to(root)), token))
    assert not offenders, offenders


def test_pengaturan_dan_pengguna_memakai_ledger_panel_dan_status_badge(client, tenant, user):
    client.force_login(user)
    members = client.get(reverse("member-list"))
    assert members.status_code == 200
    members_html = members.content.decode()
    assert 'class="signal-strip' in members_html
    assert 'class="ledger-panel' in members_html
    assert 'class="status-badge' in members_html
    assert "ui-icon" in members_html

    business = client.get(reverse("business-settings"))
    assert business.status_code == 200
    business_html = business.content.decode()
    assert 'class="signal-strip' in business_html
    assert 'class="ledger-panel' in business_html

    theme = client.get(reverse("theme-studio"))
    assert theme.status_code == 200
    assert 'class="ledger-panel' in theme.content.decode()


def test_shell_sidebar_alur_kerja_dan_context_bar_global(client, tenant, user):
    client.force_login(user)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()

    assert "data-context-bar" in html
    assert "data-context-tenant" in html
    assert "data-context-date" in html
    assert "data-command-open" in html
    assert "Ctrl+K" in html or "Ctrl K" in html
    assert "data-context-quick-actions" in html
    assert "data-context-notifications" in html
    assert "data-context-user" in html
    assert "Jamur Jaya" in html

    sidebar = html.split('<aside id="app-sidebar"', 1)[1].split("</aside>", 1)[0]
    assert "nav-workflow-group" in sidebar
    for label in ("Hari ini", "Pengadaan", "Persediaan", "Pengaturan"):
        assert label in sidebar, label
    assert 'class="nav-group"' not in sidebar
    assert 'data-nav-group="pengaturan"' in sidebar
    assert "nav-workflow-group__trigger" in sidebar
    assert 'aria-label="Kelompok Pengaturan"' in sidebar
    assert f'href="{reverse("material-purchases")}"' in sidebar
    assert f'href="{reverse("material-list")}"' in sidebar


def test_command_actions_tidak_menampilkan_aksi_pengelolaan_untuk_operator(
    client, tenant, user
):
    from tenancy.models import Membership

    operator = user.__class__.objects.create_user(
        email="operator@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(user=operator, tenant=tenant, role=Membership.Role.OPERATOR)
    client.force_login(operator)
    html = client.get(reverse("dashboard")).content.decode()
    # Operator tetap bisa membuka modul, tetapi tidak mendapat aksi pembuatan data.
    assert reverse("material-list") in html
    assert reverse("member-create") not in html
    assert reverse("finance-journal-create") not in html


def _grant_plan_feature(plan, code, name):
    from tenancy.models import Feature, PlanFeature

    feature, _ = Feature.objects.get_or_create(
        code=code, defaults={"name": name, "is_active": True}
    )
    PlanFeature.objects.get_or_create(plan=plan, feature=feature)
    return feature


def test_beranda_per_peran_dan_langganan_dipindah_ke_pengaturan(
    client, tenant, plan, user
):
    from tenancy.models import Membership

    _grant_plan_feature(plan, "production-baglog", "Produksi Baglog")
    _grant_plan_feature(plan, "finance", "Keuangan")
    client.force_login(user)
    html = client.get(reverse("dashboard")).content.decode()
    assert "Perlu perhatian" in html
    assert "Persetujuan" in html
    assert "Alur produksi" in html
    assert "Aksi cepat" in html
    assert "Status singkat" not in html
    assert "Paket Pro" not in html
    assert "Pemilik" in html

    settings_html = client.get(reverse("business-settings")).content.decode()
    assert "Paket aktif" in settings_html
    assert "Pro" in settings_html

    operator = user.__class__.objects.create_user(
        email="operator-beranda@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(
        user=operator, tenant=tenant, role=Membership.Role.OPERATOR
    )
    client.force_login(operator)
    operator_html = client.get(reverse("dashboard")).content.decode()
    assert "Alur produksi" in operator_html
    assert "Persetujuan" not in operator_html
    assert "Jurnal baru" not in operator_html
    assert "Catat pembelian" not in operator_html
    assert "Operator" in operator_html


def test_platform_produksi_dan_auth_tanpa_warna_hardcoded_memakai_token_dan_status_badge():
    root = Path(settings.BASE_DIR)
    forbidden = [
        "metric-card",
        "text-rose-",
        "bg-rose-",
        "border-rose-",
        "text-emerald-",
        "bg-emerald-",
        "text-amber-",
        "bg-amber-",
        "border-amber-",
    ]
    scoped_dirs = [
        root / "tenancy/templates/tenancy/platform",
        root / "tenancy/templates/tenancy/auth",
        root / "production/templates",
    ]
    offenders = []
    for directory in scoped_dirs:
        for path in sorted(directory.rglob("*.html")):
            content = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token in content:
                    offenders.append((str(path.relative_to(root)), token))
    assert not offenders, offenders

    for name in (
        "tenants.html",
        "plans.html",
        "features.html",
        "tenant_features.html",
        "tenant_detail.html",
    ):
        template = (
            root / "tenancy/templates/tenancy/platform" / name
        ).read_text(encoding="utf-8")
        assert "status_badge.html" in template, name


def test_shell_html_tidak_memanggil_init_duplikat_serta_favicon():
    root = Path(settings.BASE_DIR)
    base = root / "templates" / "base.html"
    content = base.read_text(encoding="utf-8")
    assert 'x-data="appShell()"' in content
    assert 'x-init=' not in content
    assert 'rel="icon"' in content


def test_shell_hanya_satu_topbar_terpadu_dengan_konteks_global():
    root = Path(settings.BASE_DIR)
    base = root / "templates" / "base.html"
    content = base.read_text(encoding="utf-8")
    assert content.count("<header") == 1
    assert 'class="context-bar"' not in content
    assert content.count("data-context-bar") == 1
    header = content.split("<header", 1)[1].split("</header>", 1)[0]
    for token in (
        "data-context-bar",
        "data-context-tenant",
        "data-context-date",
        "data-command-open",
        "data-context-quick-actions",
        "data-context-notifications",
        "data-context-user",
    ):
        assert token in header, token
    assert "context-bar__user-trigger" in header
    assert "text-danger" in content


def test_tabel_detail_pembelian_jurnal_platform_pengaturan_pengguna_memakai_record_table():
    root = Path(settings.BASE_DIR)
    templates = [
        root / "inventory/templates" / "inventory" / "purchase_detail.html",
        root / "finance/templates" / "finance" / "journal_list.html",
        root / "finance/templates" / "finance" / "journal_detail.html",
        root / "tenancy/templates" / "tenancy" / "platform" / "tenants.html",
        root / "tenancy/templates" / "tenancy" / "platform" / "plans.html",
        root / "tenancy/templates" / "tenancy" / "platform" / "features.html",
        root / "tenancy/templates" / "tenancy" / "platform" / "tenant_features.html",
        root / "tenancy/templates" / "tenancy" / "platform" / "tenant_detail.html",
        root / "tenancy/templates" / "tenancy" / "settings" / "business.html",
        root / "tenancy/templates" / "tenancy" / "settings" / "members.html",
    ]
    for path in templates:
        content = path.read_text(encoding="utf-8")
        assert "data-table record-table" in content, path
    # Label kartu mobile untuk kolom penting
    purchase = templates[0].read_text(encoding="utf-8")
    assert 'data-label="Material"' in purchase
    assert 'data-label="Tanggal bayar"' in purchase
    journal_list = templates[1].read_text(encoding="utf-8")
    assert 'data-label="Nomor"' in journal_list
    assert 'data-label="Status"' in journal_list
    journal_detail = templates[2].read_text(encoding="utf-8")
    assert 'data-label="Akun"' in journal_detail
    tenants = templates[3].read_text(encoding="utf-8")
    assert 'data-label="Aksi / tinjauan"' in tenants
    plans = templates[4].read_text(encoding="utf-8")
    assert 'data-label="Nama paket"' in plans
    features = templates[5].read_text(encoding="utf-8")
    assert 'data-label="Nama fitur"' in features
    tenant_features = templates[6].read_text(encoding="utf-8")
    assert 'data-label="Aksi"' in tenant_features
    tenant_detail = templates[7].read_text(encoding="utf-8")
    assert 'data-label="Paket"' in tenant_detail
    assert 'data-label="Status"' in tenant_detail
    assert 'data-label="Email"' in tenant_detail
    assert 'data-label="Harga"' in tenant_detail
    assert 'data-label="Pelaku"' in tenant_detail
    business = templates[8].read_text(encoding="utf-8")
    assert 'data-label="Nama jenis jamur"' in business
    members = templates[9].read_text(encoding="utf-8")
    assert 'data-label="Email"' in members


def test_css_topbar_tunggal_record_table_footer_dan_jurnal_tabs():
    css = (Path(settings.BASE_DIR) / "static" / "css" / "input.css").read_text(
        encoding="utf-8"
    )
    assert ".app-header {" in css
    assert "sticky top-16" not in css
    assert ".context-bar {" not in css
    assert ".app-header__context" in css
    assert ".app-header__meta" in css
    assert ".context-bar__user-trigger" in css
    assert ".record-table tfoot" in css
    assert ".journal-tabs" in css


def test_base_home_dan_css_tanpa_warna_hardcoded_token():
    root = Path(settings.BASE_DIR)
    forbidden = [
        "metric-card",
        "text-rose-",
        "bg-rose-",
        "border-rose-",
        "text-emerald-",
        "bg-emerald-",
        "text-amber-",
        "bg-amber-",
        "border-amber-",
    ]
    for path in (
        root / "templates" / "base.html",
        root / "templates" / "home.html",
    ):
        content = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, (path, token)
    css = (root / "static" / "css" / "input.css").read_text(encoding="utf-8")
    for token in (
        "text-rose-",
        "bg-rose-",
        "border-rose-",
        "text-emerald-",
        "bg-emerald-",
        "text-amber-",
        "bg-amber-",
        "border-amber-",
    ):
        assert token not in css, (path, token)


def test_css_workspace_panel_memuaskan_hierarki_visual():
    css = (Path(settings.BASE_DIR) / "static/css/input.css").read_text(encoding="utf-8")
    for token in (
        ".workspace-board",
        '.workspace-panel[data-panel-id="attention"]',
        '.workspace-panel[data-panel-id="production"]',
        ".workspace-panel-settings__row",
        ".workspace-panel .ledger-panel__header",
    ):
        assert token in css, token

    assert ".nav-workflow-group__trigger" in css
    assert ".nav-workflow-group__items" in css
    assert ".sidebar-mini .nav-workflow-group__items" in css
    assert ".app-sidebar" in css



def test_form_containers_are_explicit_and_repeaters_are_not_inside_dialogs():
    root = Path(settings.BASE_DIR)
    app_js = (root / "static/js/app.js").read_text(encoding="utf-8")
    css = (root / "static/css/input.css").read_text(encoding="utf-8")

    # Form layout must be selected by the template, not wrapped globally.
    assert "document.createElement('dialog')" not in app_js
    assert "Form dan overlay eksplisit" in app_js
    assert ".mp-form-dialog--narrow" in css
    assert ".mp-form-dialog--drawer" in css
    assert ".form-page__footer" in css

    repeater_templates = []
    for path in sorted(root.glob("*/templates/**/*.html")):
        content = path.read_text(encoding="utf-8")
        for line in content.splitlines():
            if "<dialog id=" in line:
                assert "{{" not in line, path
        if "data-line-repeater" not in content:
            continue
        repeater_templates.append(path)
        for chunk in content.split("<dialog")[1:]:
            dialog = chunk.split("</dialog>", 1)[0]
            assert "data-line-repeater" not in dialog, path
    assert repeater_templates
    for relative in (
        "inventory/templates/inventory/purchase_form.html",
        "production/templates/production/sterilization_form.html",
        "production/templates/production/inoculation_form.html",
    ):
        page = (root / relative).read_text(encoding="utf-8")
        assert 'class="form-page"' in page
        assert "data-line-repeater" in page
        assert "<dialog" not in page
