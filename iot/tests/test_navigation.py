"""Test integrasi modul IoT pada navigasi, tab, panel perhatian, dan audit."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse

from iot.alerts import acknowledge_alert
from iot.device_auth import verify_device_credentials
from iot.models import IoTAlert, IoTDevice
from tenancy.audit_trail import _eligible, audited_model_labels
from tenancy.context_processors import _notification_count
from tenancy.models import PlanFeature, TenantAuditLog
from tenancy.services import feature_enabled

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def client():
    return Client()


def _tabs_html(html):
    match = re.search(r'<nav class="module-tabs".*?</nav>', html, re.S)
    return match.group(0) if match else ""


def test_sidebar_iot_group_for_feature_enabled(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-nav-group="iot"' in html
    assert "Monitor IoT" in html
    assert f'href="{reverse("iot-dashboard")}"' in html


def test_sidebar_hidden_when_feature_disabled(client, tenant, owner, plan, features):
    PlanFeature.objects.filter(plan=plan, feature=features["iot"]).delete()
    assert feature_enabled(tenant, "iot") is False
    client.force_login(owner)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-nav-group="iot"' not in html
    assert "Monitor IoT" not in html
    assert f'href="{reverse("iot-dashboard")}"' not in html


def test_notification_count_includes_iot_alerts(tenant, kumbung, owner):
    baseline = _notification_count(tenant)
    alert = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu Kumbung A melewati batas maksimum",
    )
    assert _notification_count(tenant) == baseline + 1
    acknowledge_alert(alert, user=owner)
    assert _notification_count(tenant) == baseline


def test_module_tabs_iot_branch():
    html = render_to_string("tenancy/partials/module_tabs.html", {"module": "iot"})
    tabs = _tabs_html(html)
    assert tabs
    assert 'aria-label="Navigasi modul Monitor IoT"' in tabs
    for label in ("Ringkasan", "Perangkat", "Kumbung", "Riwayat Perintah"):
        assert f">{label}</a>" in tabs, label
    for name in (
        "iot-dashboard",
        "iot-device-list",
        "iot-kumbung-list",
        "iot-command-list",
    ):
        assert f'href="{reverse(name)}"' in tabs, name


def test_audit_eligible_includes_iot(tenant, kumbung):
    labels = set(audited_model_labels())
    for label in (
        "iot.iotdevice",
        "iot.iotreading",
        "iot.iotthreshold",
        "iot.iotalert",
        "iot.wateringschedule",
        "iot.irrigationcommand",
        "iot.irrigationexecution",
    ):
        assert label in labels, label
    assert _eligible(IoTDevice(tenant=tenant, kumbung=kumbung)) is True

    device = IoTDevice.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Sensor Navigasi",
        code="IOT-NAV-1",
        token_hash="a" * 64,
        token_last4="1234",
    )
    log = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="iot.iotdevice",
        object_id=str(device.pk),
    ).first()
    assert log is not None
    assert "token_hash" not in (log.after or {})


def test_dashboard_attention_panel_iot_alert(client, tenant, owner, kumbung):
    client.force_login(owner)
    html = client.get(reverse("dashboard")).content.decode()
    assert "Alert Monitor IoT" not in html

    alert = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu Kumbung A melewati batas maksimum",
    )
    html = client.get(reverse("dashboard")).content.decode()
    assert "Alert Monitor IoT" in html
    assert "1 alert Monitor IoT belum diakui." in html
    assert f'href="{reverse("iot-dashboard")}"' in html

    acknowledge_alert(alert, user=owner)
    html = client.get(reverse("dashboard")).content.decode()
    assert "Alert Monitor IoT" not in html


def test_device_heartbeat_writes_no_audit_row_but_name_change_does(
    tenant, device_creds
):
    device, raw_token = device_creds
    audit_qs = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk, object_type="iot.iotdevice"
    )
    # Pembuatan device melalui fixture sudah mencatat satu audit create.
    assert audit_qs.count() == 1

    # Heartbeat dari autentikasi API (update last_seen_at) tidak boleh menambah baris.
    verify_device_credentials(device.code, raw_token)
    verify_device_credentials(device.code, raw_token)
    assert audit_qs.count() == 1

    # Perubahan field konfigurasi yang nyata tetap diaudit.
    device.name = "Nama Device Baru"
    device.save(update_fields=["name", "updated_at"])
    assert audit_qs.count() == 2
    latest = audit_qs.order_by("-id").first()
    assert latest.before.get("name") == "Sensor 1"
    assert latest.after.get("name") == "Nama Device Baru"
    assert "last_seen_at" not in (latest.before or {})
    assert "last_seen_at" not in (latest.after or {})
