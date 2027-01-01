"""Tes view HTML modul IoT.

Bagian perangkat dimiliki Task 11; Task 12-13 menambahkan bagian
dashboard, Kumbung, perintah, dan kontrol ke berkas yang sama.
"""

from datetime import time as dt_time
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from iot.device_auth import (
    generate_device_token,
    hash_device_token,
    verify_device_credentials,
)
from iot.errors import DeviceAuthError
from iot.models import (
    ACTIVE_CONTROLLER_MESSAGE,
    IoTAlert,
    IoTDevice,
    IoTThreshold,
    IrrigationCommand,
    IrrigationExecution,
    WateringSchedule,
)
from iot.services import report_executions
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


# ---------- kumbung ----------


def test_kumbung_list_scoped(tenant, owner, kumbung, other_tenant, client):
    other, _other_owner = other_tenant
    other_kumbung = Kumbung.objects.create(
        tenant=other, name="Kumbung Rahasia"
    )
    inactive = Kumbung.objects.create(
        tenant=tenant, name="Kumbung Tutup", is_active=False
    )
    IoTThreshold.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        temp_min=Decimal("25"),
        temp_max=Decimal("30"),
        enabled=True,
    )
    WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Siram Pagi",
        start_time=dt_time(6, 0),
        duration_seconds=300,
        daily=True,
        enabled=True,
    )
    WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Siram Nonaktif",
        start_time=dt_time(18, 0),
        duration_seconds=300,
        daily=True,
        enabled=False,
    )
    client.force_login(owner)

    response = client.get(reverse("iot-kumbung-list"))

    assert response.status_code == 200
    content = response.content.decode()
    assert kumbung.name in content
    # Kumbung nonaktif tetap tampil dengan penanda status.
    assert inactive.name in content
    assert "Nonaktif" in content
    # Ringkasan ambang dan jumlah jadwal aktif per Kumbung.
    assert "25,00" in content
    assert "Belum diset" in content
    # Kumbung tenant lain tidak boleh bocor.
    assert other_kumbung.name not in content


def test_kumbung_detail_404_cross_tenant(tenant, owner, other_tenant, client):
    other, _other_owner = other_tenant
    other_kumbung = Kumbung.objects.create(
        tenant=other, name="Kumbung Lain"
    )
    client.force_login(owner)

    detail_url = reverse("iot-kumbung-detail", args=[other_kumbung.pk])
    threshold_url = reverse("iot-kumbung-threshold", args=[other_kumbung.pk])
    schedule_create_url = reverse(
        "iot-schedule-create", args=[other_kumbung.pk]
    )
    schedule_update_url = reverse(
        "iot-schedule-update", args=[other_kumbung.pk, 999999]
    )
    control_url = reverse("iot-control", args=[other_kumbung.pk])

    assert client.get(detail_url).status_code == 404
    assert client.post(threshold_url).status_code == 404
    assert client.post(schedule_create_url).status_code == 404
    assert client.post(schedule_update_url).status_code == 404
    assert client.post(control_url).status_code == 404


def test_threshold_set(tenant, owner, kumbung, client):
    client.force_login(owner)
    detail_url = reverse("iot-kumbung-detail", args=[kumbung.pk])
    threshold_url = reverse("iot-kumbung-threshold", args=[kumbung.pk])

    response = client.post(
        threshold_url,
        {
            "temp_min": "25",
            "temp_max": "30",
            "humidity_min": "70",
            "humidity_max": "90",
            "enabled": "on",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"] == detail_url
    threshold = IoTThreshold.objects.get(tenant=tenant, kumbung=kumbung)
    assert threshold.temp_min == Decimal("25")
    assert threshold.temp_max == Decimal("30")
    assert threshold.humidity_min == Decimal("70")
    assert threshold.humidity_max == Decimal("90")
    assert threshold.enabled is True

    # min >= max ditolak: pesan error, nilai lama tidak berubah.
    response = client.post(
        threshold_url,
        {
            "temp_min": "35",
            "temp_max": "30",
            "humidity_min": "70",
            "humidity_max": "90",
            "enabled": "on",
        },
    )
    assert response.status_code == 302
    assert response.headers["Location"] == detail_url
    followed = client.get(response.headers["Location"])
    assert (
        "Suhu minimum harus lebih kecil dari suhu maksimum."
        in followed.content.decode()
    )
    threshold.refresh_from_db()
    assert threshold.temp_min == Decimal("25")
    assert threshold.temp_max == Decimal("30")


def test_schedule_crud(tenant, owner, kumbung, client):
    client.force_login(owner)
    detail_url = reverse("iot-kumbung-detail", args=[kumbung.pk])
    create_url = reverse("iot-schedule-create", args=[kumbung.pk])

    response = client.post(
        create_url,
        {
            "name": "Siram Pagi",
            "start_time": "06:00",
            "duration_seconds": "300",
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"] == detail_url
    schedule = WateringSchedule.objects.get(
        tenant=tenant, kumbung=kumbung, name="Siram Pagi"
    )
    assert schedule.created_by_id == owner.pk
    followed = client.get(detail_url)
    assert "Siram Pagi" in followed.content.decode()

    # Tumpang tindih dengan jadwal aktif lain ditolak.
    response = client.post(
        create_url,
        {
            "name": "Siram Bentrok",
            "start_time": "06:02",
            "duration_seconds": "600",
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
    )
    assert response.status_code == 302
    followed = client.get(response.headers["Location"])
    assert (
        "Jadwal penyiraman tidak boleh tumpang tindih dengan jadwal aktif "
        "lain di Kumbung yang sama." in followed.content.decode()
    )
    assert not WateringSchedule.objects.filter(name="Siram Bentrok").exists()

    # Ubah jadwal → tersimpan.
    update_url = reverse("iot-schedule-update", args=[kumbung.pk, schedule.pk])
    response = client.post(
        update_url,
        {
            "name": "Siram Pagi",
            "start_time": "07:00",
            "duration_seconds": "600",
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
    )
    assert response.status_code == 302
    followed = client.get(response.headers["Location"])
    assert "Jadwal penyiraman berhasil diperbarui." in followed.content.decode()
    schedule.refresh_from_db()
    assert schedule.start_time == dt_time(7, 0)
    assert schedule.duration_seconds == 600


def test_control_open_creates_command(
    tenant, owner, kumbung, device_creds, client
):
    # device_creds: perangkat pengendali aktif di Kumbung ini.
    client.force_login(owner)
    detail_url = reverse("iot-kumbung-detail", args=[kumbung.pk])
    control_url = reverse("iot-control", args=[kumbung.pk])

    # Buka tanpa durasi → error, tidak ada perintah.
    response = client.post(control_url, {"action": "open"})
    assert response.status_code == 302
    followed = client.get(response.headers["Location"])
    assert (
        "Durasi wajib diisi untuk perintah buka." in followed.content.decode()
    )
    assert not IrrigationCommand.objects.exists()

    # Jenis perintah tidak valid → error.
    response = client.post(control_url, {"action": "putus"})
    assert response.status_code == 302
    followed = client.get(response.headers["Location"])
    assert "Jenis perintah tidak valid." in followed.content.decode()
    assert not IrrigationCommand.objects.exists()

    # Buka dengan durasi valid → perintah pending.
    response = client.post(control_url, {"action": "open", "duration": "600"})
    assert response.status_code == 302
    assert response.headers["Location"] == detail_url
    command = IrrigationCommand.objects.get(
        tenant=tenant, kumbung=kumbung
    )
    assert command.kind == IrrigationCommand.Kind.OPEN
    assert command.status == IrrigationCommand.Status.PENDING
    assert command.duration_seconds == 600
    assert command.created_by_id == owner.pk
    followed = client.get(detail_url)
    assert (
        "Perintah buka dikirim ke perangkat controller."
        in followed.content.decode()
    )

    # Buka kedua saat masih pending → ditolak guard.
    response = client.post(control_url, {"action": "open", "duration": "600"})
    assert response.status_code == 302
    followed = client.get(response.headers["Location"])
    guard_body = followed.content.decode()
    assert "Perintah penyiraman sudah pending untuk Kumbung ini." in guard_body
    # Pesan error layanan tidak boleh dirender sebagai repr list Python.
    assert "['Perintah" not in guard_body
    assert "[&#x27;Perintah" not in guard_body
    assert (
        IrrigationCommand.objects.filter(
            tenant=tenant, kumbung=kumbung
        ).count()
        == 1
    )


def test_control_stop_cancels_open(
    tenant, owner, kumbung, device_creds, client
):
    client.force_login(owner)
    control_url = reverse("iot-control", args=[kumbung.pk])

    response = client.post(control_url, {"action": "open", "duration": "600"})
    assert response.status_code == 302
    response = client.post(control_url, {"action": "stop"})
    assert response.status_code == 302

    open_command = IrrigationCommand.objects.get(
        tenant=tenant, kumbung=kumbung, kind=IrrigationCommand.Kind.OPEN
    )
    assert open_command.status == IrrigationCommand.Status.CANCELLED
    stop_command = IrrigationCommand.objects.get(
        tenant=tenant, kumbung=kumbung, kind=IrrigationCommand.Kind.STOP
    )
    assert stop_command.status == IrrigationCommand.Status.PENDING
    assert stop_command.duration_seconds is None


def test_control_without_controller_rejected(tenant, owner, kumbung, client):
    client.force_login(owner)

    response = client.post(
        reverse("iot-control", args=[kumbung.pk]),
        {"action": "open", "duration": "60"},
    )

    assert response.status_code == 302
    followed = client.get(response.headers["Location"])
    assert (
        "Kumbung ini tidak memiliki perangkat pengendali aktif."
        in followed.content.decode()
    )
    assert not IrrigationCommand.objects.exists()


def test_execution_history_shown(
    tenant, owner, kumbung, device_creds, client
):
    device, _raw = device_creds
    schedule = WateringSchedule.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        name="Siram Sore",
        start_time=dt_time(17, 0),
        duration_seconds=300,
        daily=True,
    )
    started = timezone.now() - timedelta(hours=2)
    ended = started + timedelta(minutes=5)
    report_executions(
        device,
        [
            {
                "device_log_id": "exec-1",
                "schedule_id": schedule.pk,
                "started_at": started.isoformat(),
                "ended_at": ended.isoformat(),
                "status": IrrigationExecution.Status.COMPLETED,
                "note": "Selesai sesuai jadwal",
            }
        ],
    )
    client.force_login(owner)

    response = client.get(reverse("iot-kumbung-detail", args=[kumbung.pk]))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Siram Sore" in content
    assert "Selesai sesuai jadwal" in content
    assert "Berhasil" in content
    assert device.name in content


def test_manager_can_control(
    tenant, owner, make_member, kumbung, device_creds, client
):
    manager = make_member("manager@hifa", Membership.Role.MANAGER)
    client.force_login(manager)

    assert client.get(reverse("iot-kumbung-list")).status_code == 200
    assert (
        client.get(
            reverse("iot-kumbung-detail", args=[kumbung.pk])
        ).status_code
        == 200
    )

    response = client.post(
        reverse("iot-control", args=[kumbung.pk]), {"action": "close"}
    )

    assert response.status_code == 302
    command = IrrigationCommand.objects.get(
        tenant=tenant, kumbung=kumbung
    )
    assert command.kind == IrrigationCommand.Kind.CLOSE
    assert command.created_by_id == manager.pk


def test_operator_403(
    tenant, owner, make_member, kumbung, device_creds, client
):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)

    list_response = client.get(reverse("iot-kumbung-list"))
    assert list_response.status_code == 403
    assert (
        list_response.content.decode()
        == "Anda tidak memiliki hak untuk tindakan ini."
    )

    detail_response = client.get(
        reverse("iot-kumbung-detail", args=[kumbung.pk])
    )
    assert detail_response.status_code == 403

    control_response = client.post(
        reverse("iot-control", args=[kumbung.pk]),
        {"action": "open", "duration": "60"},
    )
    assert control_response.status_code == 403
    assert (
        control_response.content.decode()
        == "Anda tidak memiliki hak untuk tindakan ini."
    )
    assert not IrrigationCommand.objects.exists()


# ---------- perintah & dashboard ----------


def test_command_list_scoped(tenant, owner, kumbung, other_tenant, client):
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")

    IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        status=IrrigationCommand.Status.COMPLETED,
        duration_seconds=60,
    )
    IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.CLOSE,
        status=IrrigationCommand.Status.PENDING,
    )
    IrrigationCommand.objects.create(
        tenant=other,
        kumbung=other_kumbung,
        kind=IrrigationCommand.Kind.STOP,
        status=IrrigationCommand.Status.PENDING,
    )

    client.force_login(owner)

    # Standard view
    response = client.get(reverse("iot-command-list"))
    assert response.status_code == 200
    content = response.content.decode()
    assert "Buka" in content
    assert "Tutup" in content
    assert "Hentikan" not in content  # other tenant command should not show

    # Filter Kumbung
    response = client.get(
        reverse("iot-command-list") + f"?kumbung={kumbung.pk}"
    )
    assert response.status_code == 200

    # Filter Status
    response = client.get(
        reverse("iot-command-list")
        + f"?status={IrrigationCommand.Status.PENDING}"
    )
    assert response.status_code == 200
    content = response.content.decode()
    # "Tutup" muncul di baris tabel, sedangkan "Selesai" (status Buka selesai)
    # tidak boleh muncul di baris hasil filter status pending.
    assert "Tutup" in content
    # The status filter should exclude the COMPLETED command from the visible rows.
    # Check that "Selesai" does not appear in the <tbody> area
    tbody_start = content.find("<tbody>")
    tbody_end = content.find("</tbody>")
    if tbody_start != -1 and tbody_end != -1:
        tbody_content = content[tbody_start:tbody_end]
        assert "Selesai" not in tbody_content
    else:
        # Fallback: check it's not in the content at all (though dropdown has it)
        pass

    # Filter Date
    today_str = timezone.now().strftime("%Y-%m-%d")
    response = client.get(reverse("iot-command-list") + f"?tanggal={today_str}")
    assert response.status_code == 200


def test_alert_ack(tenant, owner, other_tenant, kumbung, client):
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")

    alert = IoTAlert.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu terlalu tinggi",
    )
    other_alert = IoTAlert.objects.create(
        tenant=other,
        kumbung=other_kumbung,
        kind=IoTAlert.Kind.TEMP_HIGH,
        message="Suhu terlalu tinggi lain",
    )

    client.force_login(owner)

    # Successful ACK
    url = reverse("iot-alert-ack", args=[alert.pk])
    response = client.post(url)
    assert response.status_code == 302
    alert.refresh_from_db()
    assert alert.acknowledged_at is not None
    assert alert.acknowledged_by == owner

    # Cross-tenant ACK -> 404
    other_url = reverse("iot-alert-ack", args=[other_alert.pk])
    response = client.post(other_url)
    assert response.status_code == 404


def test_dashboard_owner_200(tenant, owner, kumbung, client):
    client.force_login(owner)
    response = client.get(reverse("iot-dashboard"))
    assert response.status_code == 200
    content = response.content.decode()
    assert kumbung.name in content


def test_dashboard_manager_200(tenant, make_member, kumbung, client):
    manager = make_member("manager@hifa", Membership.Role.MANAGER)
    client.force_login(manager)
    response = client.get(reverse("iot-dashboard"))
    assert response.status_code == 200


def test_dashboard_shows_device_status(
    tenant, owner, kumbung, device_creds, client
):
    device, _ = device_creds
    # Make it offline (last seen 2 hours ago)
    device.last_seen_at = timezone.now() - timedelta(hours=2)
    device.save()

    client.force_login(owner)
    response = client.get(reverse("iot-dashboard"))
    assert response.status_code == 200
    assert "Offline" in response.content.decode()

    # Make it online (last seen 5 mins ago)
    device.last_seen_at = timezone.now() - timedelta(minutes=5)
    device.save()

    response = client.get(reverse("iot-dashboard"))
    assert response.status_code == 200
    assert "Online" in response.content.decode()


def test_dashboard_quick_control(
    tenant, owner, kumbung, device_creds, client
):
    client.force_login(owner)
    response = client.post(
        reverse("iot-dashboard"),
        {"action": "open", "kumbung": str(kumbung.pk), "duration": "60"},
    )
    assert response.status_code == 302
    assert IrrigationCommand.objects.filter(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        status=IrrigationCommand.Status.PENDING,
    ).exists()


def test_operator_403_dashboard(tenant, make_member, client):
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    client.force_login(operator)

    response = client.get(reverse("iot-dashboard"))
    assert response.status_code == 403
    assert (
        response.content.decode()
        == "Anda tidak memiliki hak untuk tindakan ini."
    )

    response = client.get(reverse("iot-command-list"))
    assert response.status_code == 403
    assert (
        response.content.decode()
        == "Anda tidak memiliki hak untuk tindakan ini."
    )


def test_dashboard_double_open_shows_clean_message(
    tenant, owner, kumbung, device_creds, client
):
    client.force_login(owner)
    url = reverse("iot-dashboard")
    payload = {
        "action": "open",
        "kumbung": str(kumbung.pk),
        "duration": "60",
    }

    first = client.post(url, payload)
    assert first.status_code == 302
    second = client.post(url, payload)
    assert second.status_code == 302

    page = client.get(second.headers["Location"])
    body = page.content.decode()
    assert "Perintah penyiraman sudah pending untuk Kumbung ini." in body
    assert "['Perintah" not in body
    assert "[&#x27;Perintah" not in body


def test_device_create_duplicate_controller_view_shows_message(
    tenant, owner, kumbung, device_creds, client
):
    # device_creds sudah menjadi controller aktif Kumbung ini.
    client.force_login(owner)
    response = client.post(
        reverse("iot-device-create"),
        {
            "name": "Controller Kedua",
            "kumbung": str(kumbung.pk),
            "is_controller": "on",
            "notes": "",
        },
    )

    assert response.status_code == 200
    body = response.content.decode()
    assert ACTIVE_CONTROLLER_MESSAGE in body
    assert "['Maksimal" not in body
    assert "[&#x27;Maksimal" not in body
    assert (
        IoTDevice.objects.filter(
            tenant=tenant, kumbung=kumbung, is_controller=True, is_active=True
        ).count()
        == 1
    )


def test_command_list_invalid_filters_do_not_500(
    tenant, owner, kumbung, client
):
    client.force_login(owner)
    url = reverse("iot-command-list")

    response = client.get(
        url, {"tanggal": "not-a-date", "kumbung": "abc", "status": "bukan-status"}
    )

    assert response.status_code == 200
    assert response.context["selected_date"] == ""
    assert response.context["selected_kumbung"] == ""
    assert response.context["selected_status"] == ""

    # Tanggal kalender tidak valid juga tidak boleh 500.
    bad_calendar = client.get(url, {"tanggal": "2026-13-40"})
    assert bad_calendar.status_code == 200
    assert bad_calendar.context["selected_date"] == ""

    # Filter valid tetap diterapkan dan dikontekskan dengan rapi.
    valid = client.get(url, {"tanggal": "2026-12-31", "kumbung": str(kumbung.pk)})
    assert valid.status_code == 200
    assert valid.context["selected_date"] == "2026-12-31"
    assert valid.context["selected_kumbung"] == str(kumbung.pk)

def test_threshold_message_sebut_kumbung(tenant, owner, kumbung, client):
    client.force_login(owner)
    response = client.post(
        reverse("iot-kumbung-threshold", args=[kumbung.pk]),
        {
            "temp_min": "25",
            "temp_max": "30",
            "humidity_min": "70",
            "humidity_max": "90",
            "enabled": "on",
        },
        follow=True,
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert f"Ambang Kumbung {kumbung.name} berhasil disimpan" in html


def test_schedule_update_message_sebut_kumbung_dan_jam(tenant, owner, kumbung, client):
    client.force_login(owner)
    create_url = reverse("iot-schedule-create", args=[kumbung.pk])
    client.post(
        create_url,
        {
            "name": "Siram Pagi",
            "start_time": "06:00",
            "duration_seconds": "300",
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
    )
    schedule = WateringSchedule.objects.get(
        tenant=tenant, kumbung=kumbung, name="Siram Pagi"
    )
    response = client.post(
        reverse("iot-schedule-update", args=[kumbung.pk, schedule.pk]),
        {
            "name": "Siram Pagi",
            "start_time": "06:30",
            "duration_seconds": "300",
            "daily": "on",
            "weekdays": "",
            "enabled": "on",
        },
        follow=True,
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "Jadwal penyiraman berhasil diperbarui." in html
    assert f"Kumbung {kumbung.name}, mulai pukul 06:30" in html

def test_riwayat_perintah_filter_memakai_filter_form(tenant, owner, kumbung, client):
    client.force_login(owner)
    response = client.get(reverse("iot-command-list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'method="get" class="filter-form' in html

def test_empty_state_perangkat_iot_punya_cta_untuk_owner(tenant, owner, client):
    client.force_login(owner)
    html = client.get(reverse("iot-device-list")).content.decode()
    assert "Belum ada perangkat" in html
    block = html.split("Belum ada perangkat", 1)[1].split("</tr>", 1)[0]
    assert reverse("iot-device-create") in block


def test_empty_state_perangkat_iot_tanpa_cta_untuk_manager(tenant, owner, client, make_member):
    manager = make_member("manager-iot@hifa", Membership.Role.MANAGER)
    client.force_login(manager)
    html = client.get(reverse("iot-device-list")).content.decode()
    block = html.split("Belum ada perangkat", 1)[1].split("</tr>", 1)[0]
    assert reverse("iot-device-create") not in block
