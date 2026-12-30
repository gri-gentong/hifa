"""Test navigasi sidebar dan tab modul HR."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from tenancy.models import Membership, Tenant

pytestmark = pytest.mark.django_db

User = get_user_model()


# ---------- helper ----------

def _tabs_html(html):
    match = re.search(r'<nav class="module-tabs".*?</nav>', html, re.S)
    return match.group(0) if match else ""


# ---------- fixtures ----------

@pytest.fixture
def client():
    return Client()


@pytest.fixture
def manager(make_member):
    return make_member("manajer@hifa", Membership.Role.MANAGER)


@pytest.fixture
def no_feature_user(owner, plan):
    tenant = Tenant.objects.create(
        name="Tanpa HR",
        slug="tanpa-hr-nav",
        status=Tenant.Status.ACTIVE,
        email=owner.email,
    )
    user = User.objects.create_user(
        email="pemilik-tanpa-hr-nav@hifa", password="rahasia-kuat-123"
    )
    Membership.objects.create(
        user=user, tenant=tenant, role=Membership.Role.OWNER
    )
    return user


# ---------- sidebar ----------

class TestSidebarNavigation:
    def test_sdm_group_and_entry_for_hr_enabled_tenant(
        self, client, tenant, owner
    ):
        client.force_login(owner)
        response = client.get(reverse("dashboard"))
        assert response.status_code == 200
        html = response.content.decode()
        assert 'data-nav-group="sdm"' in html
        assert "SDM / HR" in html
        assert f'href="{reverse("hr-dashboard")}"' in html

    def test_sdm_hidden_when_feature_disabled(self, client, no_feature_user):
        client.force_login(no_feature_user)
        response = client.get(reverse("dashboard"))
        assert response.status_code == 200
        html = response.content.decode()
        assert 'data-nav-group="sdm"' not in html
        assert "SDM / HR" not in html

    def test_nav_active_on_hr_pages(self, client, tenant, owner):
        client.force_login(owner)
        html = client.get(reverse("hr-dashboard")).content.decode()
        assert (
            f'href="{reverse("hr-dashboard")}" class="nav-link nav-active"'
            in html
        )
        # subhalaman HR tetap menjaga entri sidebar aktif
        html = client.get(reverse("hr-worker-list")).content.decode()
        assert (
            f'href="{reverse("hr-dashboard")}" class="nav-link nav-active"'
            in html
        )


# ---------- tab modul ----------

WAGE_TAB_LABELS = (
    "Pekerja",
    "Jadwal Gaji",
    "Borongan",
    "Komponen Gaji",
    "Kasbon",
    "Payroll",
    "Perangkat",
)


class TestModuleTabs:
    def test_owner_sees_all_hr_tabs(self, client, tenant, owner):
        client.force_login(owner)
        for url in (reverse("hr-dashboard"), reverse("hr-attendance")):
            html = client.get(url).content.decode()
            tabs = _tabs_html(html)
            assert tabs, url
            assert ">Ringkasan</a>" in tabs, url
            assert ">Kehadiran</a>" in tabs, url
            for label in WAGE_TAB_LABELS:
                assert f">{label}</a>" in tabs, (url, label)

    def test_manager_sees_only_non_wage_tabs(
        self, client, tenant, owner, manager
    ):
        client.force_login(manager)
        html = client.get(reverse("hr-dashboard")).content.decode()
        tabs = _tabs_html(html)
        assert tabs
        assert ">Ringkasan</a>" in tabs
        assert ">Kehadiran</a>" in tabs
        for label in WAGE_TAB_LABELS:
            assert f">{label}</a>" not in tabs, label

    def test_hr_templates_have_no_hardcoded_colors(self):
        root = Path(settings.BASE_DIR) / "hr" / "templates"
        paths = sorted(root.rglob("*.html"))
        assert paths
        hex_color = re.compile(r"#[0-9a-fA-F]{3,8}\b")
        for path in paths:
            content = path.read_text(encoding="utf-8")
            assert "background-color" not in content, path
            assert "style=" not in content, path
            assert not hex_color.search(content), path