"""Tes view HTML modul IoT.

Bagian perangkat dimiliki Task 11; Task 12-13 menambahkan bagian
dashboard, Kumbung, perintah, dan kontrol ke berkas yang sama.
"""

import pytest
from django.urls import reverse

from iot.device_auth import (
    generate_device_token,
    hash_device_token,
    verify_device_credentials,
)
from iot.errors import DeviceAuthError
from iot.models import IoTDevice
from production.models import Kumbung
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db


# ---------- perangkat ----------


def test_device_list_owner_manager_ok(
    tenant, owner, make_member, device_creds, client
):
    manager = make_member("manager@hifa", Membership.Role.MANAGER)
    device, raw_token = device_creds
    for user in (owner, manager):
        client.force_login(user)
        response = client.get(reverse("iot-device-list"))
        assert response.status_code == 200
        content = response.content.decode()
        assert device.name in content
        assert device.code in content
        assert device.token_last4 in content
        # Token mentah tidak pernah tampil di daftar.
        assert raw_token not in content


def test_device_list_operator_403(tenant, owner, make_member, client):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)

    response = client.get(reverse("iot-device-list"))

    assert response.status_code == 403
    assert (
        response.content.decode()
        == "Anda tidak memiliki hak untuk tindakan ini."
    )


def test_device_create_shows_token_once(tenant, owner, kumbung, client):
    client.force_login(owner)

    response = client.post(
        reverse("iot-device-create"),
        {
            "name": "Sensor Baru",
            "kumbung": str(kumbung.pk),
            "is_controller": "",
            "notes": "Sensor uC lokal",
        },
    )

    assert response.status_code == 200
    new_token = response.context["new_token"]
    assert new_token
    content = response.content.decode()
    assert new_token in content
    assert (
        "Salin sekarang — token tidak akan ditampilkan lagi setelah "
        "halaman ini dimuat ulang." in content
    )

    device = IoTDevice.objects.get(name="Sensor Baru")
    assert device.code.startswith("IOT-")
    assert device.token_hash == hash_device_token(new_token)
    assert device.token_last4 == new_token[-4:]
    assert device.kumbung_id == kumbung.pk

    # GET detail berikutnya: token tidak lagi tersedia di konteks/konten.
    response = client.get(reverse("iot-device-detail", args=[device.pk]))
    assert response.status_code == 200
    assert response.context["new_token"] is None
    assert new_token not in response.content.decode()


def test_device_create_get_form_ok(tenant, owner, kumbung, client):
    client.force_login(owner)

    response = client.get(reverse("iot-device-create"))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Tambah Perangkat" in content
    assert kumbung.name in content


def test_device_create_invalid_post_rerenders_form(tenant, owner, kumbung, client):
    client.force_login(owner)

    response = client.post(reverse("iot-device-create"), {"name": "Sensor"})

    assert response.status_code == 200
    content = response.content.decode()
    assert "Tambah Perangkat" in content
    assert (
        "Perangkat belum tersimpan. Periksa kembali data pada formulir."
        in content
    )
    # Kumbung wajib: error validasi field tampil di formulir ulang.
    assert "Bidang ini harus diisi." in content
    assert not IoTDevice.objects.exists()


def test_device_create_manager_403(tenant, owner, make_member, kumbung, client):
    manager = make_member("manager@hifa", Membership.Role.MANAGER)
    client.force_login(manager)

    response = client.post(
        reverse("iot-device-create"),
        {"name": "Sensor Manager", "kumbung": str(kumbung.pk)},
    )

    assert response.status_code == 403
    assert (
        response.content.decode()
        == "Anda tidak memiliki hak untuk tindakan ini."
    )
    assert not IoTDevice.objects.filter(name="Sensor Manager").exists()


def test_rotate_token_new_token_old_fails(tenant, owner, device_creds, client):
    device, old_raw = device_creds
    client.force_login(owner)

    response = client.post(reverse("iot-device-rotate-token", args=[device.pk]))

    assert response.status_code == 200
    new_token = response.context["new_token"]
    assert new_token and new_token != old_raw
    assert new_token in response.content.decode()

    device.refresh_from_db()
    assert device.token_hash == hash_device_token(new_token)
    assert device.token_last4 == new_token[-4:]

    verified = verify_device_credentials(device.code, new_token)
    assert verified.pk == device.pk
    with pytest.raises(DeviceAuthError) as excinfo:
        verify_device_credentials(device.code, old_raw)
    assert excinfo.value.status_code == 401


def test_toggle_deactivates(tenant, owner, device_creds, client):
    device, _raw = device_creds
    client.force_login(owner)

    response = client.post(reverse("iot-device-toggle", args=[device.pk]))

    assert response.status_code == 302
    assert response.headers["Location"] == reverse(
        "iot-device-detail", args=[device.pk]
    )
    device.refresh_from_db()
    assert device.is_active is False


def test_toggle_enable_controller_conflict(
    tenant, owner, kumbung, device_creds, client
):
    # device_creds: pengendali aktif di Kumbung yang sama.
    _device, _raw = device_creds
    raw, token_hash, last4 = generate_device_token()
    second = IoTDevice.objects.create(
        tenant=tenant,
        name="Pengendali Kedua",
        code="IOT-TEST-2",
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=True,
        is_active=False,
    )
    client.force_login(owner)

    response = client.post(reverse("iot-device-toggle", args=[second.pk]))

    assert response.status_code == 302
    second.refresh_from_db()
    assert second.is_active is False
    followed = client.get(response.headers["Location"])
    assert (
        "Maksimal satu perangkat pengendali aktif per Kumbung."
        in followed.content.decode()
    )


def test_cross_tenant_device_404(tenant, owner, other_tenant, client):
    other, _other_owner = other_tenant
    kumbung_lain = Kumbung.objects.create(tenant=other, name="Kumbung Lain")
    _raw, token_hash, last4 = generate_device_token()
    device = IoTDevice.objects.create(
        tenant=other,
        name="Sensor Lain",
        code="IOT-LAIN-1",
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung_lain,
    )
    client.force_login(owner)

    detail_url = reverse("iot-device-detail", args=[device.pk])
    rotate_url = reverse("iot-device-rotate-token", args=[device.pk])
    toggle_url = reverse("iot-device-toggle", args=[device.pk])

    assert client.get(detail_url).status_code == 404
    assert client.post(rotate_url).status_code == 404
    assert client.post(toggle_url).status_code == 404


def test_feature_disabled_403_verbatim(features, plan, tenant, owner, client):
    PlanFeature.objects.filter(plan=plan, feature=features["iot"]).delete()
    client.force_login(owner)

    response = client.get(reverse("iot-device-list"))

    assert response.status_code == 403
    assert (
        response.content.decode()
        == "Fitur Monitor IoT belum aktif untuk tenant ini."
    )
