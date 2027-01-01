import pytest
from django.core.exceptions import ValidationError

from iot.device_auth import generate_device_token
from iot.errors import IoTPayloadError
from iot.models import IoTDevice, IrrigationCommand
from iot.services import claim_command, complete_command, create_command
from production.models import Kumbung

pytestmark = pytest.mark.django_db


def _make_kumbung(tenant, name="Kumbung B"):
    return Kumbung.objects.create(tenant=tenant, name=name)


def _make_device(
    tenant,
    kumbung,
    *,
    code="IOT-TEST-SENSOR",
    is_controller=False,
    is_active=True,
):
    raw, token_hash, last4 = generate_device_token()
    return IoTDevice.objects.create(
        tenant=tenant,
        name="Perangkat Uji",
        code=code,
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
        is_controller=is_controller,
        is_active=is_active,
    )


def _claimable(controller, kumbung, owner, *, kind=IrrigationCommand.Kind.OPEN):
    return create_command(
        kumbung,
        kind,
        duration_seconds=60 if kind == IrrigationCommand.Kind.OPEN else None,
        user=owner,
    )


def test_create_open_ok(tenant, kumbung, owner, device_creds):
    command = create_command(
        kumbung,
        IrrigationCommand.Kind.OPEN,
        duration_seconds=120,
        user=owner,
    )

    assert command.tenant_id == tenant.id
    assert command.kumbung_id == kumbung.id
    assert command.kind == IrrigationCommand.Kind.OPEN
    assert command.duration_seconds == 120
    assert command.status == IrrigationCommand.Status.PENDING
    assert command.created_by_id == owner.id
    assert IrrigationCommand.objects.filter(
        tenant=tenant, kumbung=kumbung, kind=IrrigationCommand.Kind.OPEN
    ).count() == 1


def test_create_close_ignores_duration(tenant, kumbung, owner, device_creds):
    command = create_command(
        kumbung,
        IrrigationCommand.Kind.CLOSE,
        duration_seconds=45,
        user=owner,
    )

    assert command.kind == IrrigationCommand.Kind.CLOSE
    assert command.duration_seconds is None
    assert command.status == IrrigationCommand.Status.PENDING


def test_create_open_validation(tenant, kumbung, owner, device_creds):
    with pytest.raises(ValidationError) as missing:
        create_command(
            kumbung, IrrigationCommand.Kind.OPEN, user=owner
        )
    assert "Durasi wajib diisi untuk perintah buka." in str(missing.value)

    for invalid_duration in (9, 3601, "60", True):
        with pytest.raises(ValidationError) as invalid:
            create_command(
                kumbung,
                IrrigationCommand.Kind.OPEN,
                duration_seconds=invalid_duration,
                user=owner,
            )
        assert "10 sampai 3600" in str(invalid.value)

    with pytest.raises(ValidationError) as bad_kind:
        create_command(kumbung, "spray", user=owner)
    assert "Jenis perintah tidak valid." in str(bad_kind.value)

    assert not IrrigationCommand.objects.filter(tenant=tenant).exists()


def test_create_open_without_controller_rejected(
    tenant, kumbung, owner, device_creds
    ):
    device, _ = device_creds
    device.is_active = False
    device.save(update_fields=["is_active"])

    with pytest.raises(ValidationError) as exc_info:
        create_command(
            kumbung,
            IrrigationCommand.Kind.OPEN,
            duration_seconds=60,
            user=owner,
        )

    messages = exc_info.value.messages
    assert "Kumbung ini tidak memiliki perangkat pengendali aktif." in messages
    assert not IrrigationCommand.objects.filter(tenant=tenant).exists()


def test_create_command_without_controller_rejected_for_close(
    tenant, kumbung, owner
):
    sensor = _make_device(tenant, kumbung, is_controller=False)

    assert sensor.is_controller is False
    with pytest.raises(ValidationError) as exc_info:
        create_command(kumbung, IrrigationCommand.Kind.CLOSE, user=owner)
    assert (
        "Kumbung ini tidak memiliki perangkat pengendali aktif."
        in exc_info.value.messages
    )


def test_double_open_rejected(tenant, kumbung, owner, device_creds):
    first = _claimable(device_creds[0], kumbung, owner)

    with pytest.raises(ValidationError) as exc_info:
        create_command(
            kumbung,
            IrrigationCommand.Kind.OPEN,
            duration_seconds=90,
            user=owner,
        )
    assert exc_info.value.messages == [
        "Perintah penyiraman sudah pending untuk Kumbung ini."
    ]

    # Dispatched open juga menghalangi open baru.
    first.status = IrrigationCommand.Status.DISPATCHED
    first.save(update_fields=["status"])
    with pytest.raises(ValidationError) as dispatched:
        create_command(
            kumbung,
            IrrigationCommand.Kind.OPEN,
            duration_seconds=90,
            user=owner,
        )
    assert dispatched.value.messages == [
        "Perintah penyiraman sudah pending untuk Kumbung ini."
    ]

    assert IrrigationCommand.objects.filter(
        tenant=tenant, kumbung=kumbung, kind=IrrigationCommand.Kind.OPEN
    ).count() == 1


def test_double_open_allowed_after_terminal(tenant, kumbung, owner, device_creds):
    first = _claimable(device_creds[0], kumbung, owner)
    first.status = IrrigationCommand.Status.COMPLETED
    first.save(update_fields=["status"])

    second = _claimable(device_creds[0], kumbung, owner)

    assert second.pk != first.pk
    assert second.status == IrrigationCommand.Status.PENDING


def test_double_open_allowed_for_sibling_kumbung(
    tenant, kumbung, owner, device_creds
):
    first = _claimable(device_creds[0], kumbung, owner)
    sibling = _make_kumbung(tenant)
    sibling_controller = _make_device(
        tenant,
        sibling,
        code="IOT-TEST-SIBLING-CONTROLLER",
        is_controller=True,
    )

    second = _claimable(sibling_controller, sibling, owner)

    assert first.status == IrrigationCommand.Status.PENDING
    assert second.kumbung_id == sibling.id
    assert second.status == IrrigationCommand.Status.PENDING
    assert IrrigationCommand.objects.filter(
        tenant=tenant,
        kind=IrrigationCommand.Kind.OPEN,
        status__in=[
            IrrigationCommand.Status.PENDING,
            IrrigationCommand.Status.DISPATCHED,
        ],
    ).count() == 2


def test_stop_cancels_pending_open(tenant, kumbung, owner, device_creds):
    open_cmd = _claimable(device_creds[0], kumbung, owner)

    stop = create_command(
        kumbung,
        IrrigationCommand.Kind.STOP,
        duration_seconds=30,
        user=owner,
    )

    open_cmd.refresh_from_db()
    assert open_cmd.status == IrrigationCommand.Status.CANCELLED
    assert open_cmd.completed_at is None
    assert stop.kind == IrrigationCommand.Kind.STOP
    assert stop.duration_seconds is None
    assert stop.status == IrrigationCommand.Status.PENDING

    # Stop kedua tetap boleh dan membatalkan open dispatched juga.
    open_dispatched = IrrigationCommand.objects.create(
        tenant=tenant,
        kumbung=kumbung,
        kind=IrrigationCommand.Kind.OPEN,
        duration_seconds=60,
        status=IrrigationCommand.Status.DISPATCHED,
        created_by=owner,
    )
    stop_again = create_command(
        kumbung, IrrigationCommand.Kind.STOP, user=owner
    )
    open_dispatched.refresh_from_db()
    assert open_dispatched.status == IrrigationCommand.Status.CANCELLED
    assert stop_again.kind == IrrigationCommand.Kind.STOP


def test_claim_transitions(tenant, kumbung, owner, device_creds):
    controller, _ = device_creds
    command = _claimable(controller, kumbung, owner)

    claimed = claim_command(controller, command)

    assert claimed.status == IrrigationCommand.Status.DISPATCHED
    assert claimed.dispatched_at is not None
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.DISPATCHED

    with pytest.raises(IoTPayloadError):
        claim_command(controller, command)

    other_kumbung = _make_kumbung(tenant)
    other_controller = _make_device(
        tenant,
        other_kumbung,
        code="IOT-TEST-OTHER-CONTROLLER",
        is_controller=True,
    )
    foreign_command = _claimable(other_controller, other_kumbung, owner)

    with pytest.raises(IoTPayloadError):
        claim_command(controller, foreign_command)
    foreign_command.refresh_from_db()
    assert foreign_command.status == IrrigationCommand.Status.PENDING


def test_claim_requires_active_controller(tenant, kumbung, owner, device_creds):
    controller, _ = device_creds
    command = _claimable(controller, kumbung, owner)
    sensor = _make_device(tenant, kumbung, is_controller=False)

    with pytest.raises(IoTPayloadError):
        claim_command(sensor, command)

    controller.is_active = False
    controller.save(update_fields=["is_active"])
    with pytest.raises(IoTPayloadError):
        claim_command(controller, command)

    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.PENDING


def test_complete_requires_dispatched(tenant, kumbung, owner, device_creds):
    controller, _ = device_creds
    command = _claimable(controller, kumbung, owner)

    with pytest.raises(IoTPayloadError):
        complete_command(
            controller,
            command,
            IrrigationCommand.Status.COMPLETED,
            note="Belum diklaim",
        )
    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.PENDING
    assert command.completed_at is None

    claim_command(controller, command)
    completed = complete_command(
        controller,
        command,
        IrrigationCommand.Status.COMPLETED,
        note="Katup terbuka normal",
    )
    assert completed.status == IrrigationCommand.Status.COMPLETED
    assert completed.completed_at is not None
    assert completed.result_note == "Katup terbuka normal"

    second = create_command(
        kumbung,
        IrrigationCommand.Kind.CLOSE,
        user=owner,
    )
    claim_command(controller, second)
    failed = complete_command(
        controller,
        second,
        IrrigationCommand.Status.FAILED,
        note="Katup macet",
    )
    assert failed.status == IrrigationCommand.Status.FAILED
    assert failed.result_note == "Katup macet"

    with pytest.raises(IoTPayloadError):
        complete_command(
            controller,
            completed,
            IrrigationCommand.Status.FAILED,
        )


def test_complete_validation(tenant, kumbung, owner, device_creds):
    controller, _ = device_creds
    command = _claimable(controller, kumbung, owner)
    claim_command(controller, command)

    with pytest.raises(IoTPayloadError):
        complete_command(controller, command, IrrigationCommand.Status.PENDING)

    with pytest.raises(IoTPayloadError):
        complete_command(
            controller,
            command,
            IrrigationCommand.Status.COMPLETED,
            note=123,
        )

    with pytest.raises(IoTPayloadError):
        complete_command(
            controller,
            command,
            IrrigationCommand.Status.COMPLETED,
            note="x" * 201,
        )

    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.DISPATCHED
    assert command.completed_at is None


def test_complete_cross_kumbung_rejected(
    tenant, kumbung, owner, device_creds
):
    controller, _ = device_creds
    other_kumbung = _make_kumbung(tenant)
    other_controller = _make_device(
        tenant,
        other_kumbung,
        code="IOT-TEST-OTHER-CONTROLLER",
        is_controller=True,
    )
    command = _claimable(controller, kumbung, owner)
    claim_command(controller, command)

    with pytest.raises(IoTPayloadError):
        complete_command(
            other_controller,
            command,
            IrrigationCommand.Status.COMPLETED,
            note="Bukan milik perangkat",
        )

    command.refresh_from_db()
    assert command.status == IrrigationCommand.Status.DISPATCHED
    assert command.completed_at is None
    assert command.result_note == ""

    foreign_command = _claimable(other_controller, other_kumbung, owner)
    with pytest.raises(IoTPayloadError):
        claim_command(controller, foreign_command)
    foreign_command.refresh_from_db()
    assert foreign_command.status == IrrigationCommand.Status.PENDING


def test_commands_isolated_cross_tenant(
    tenant, kumbung, owner, device_creds, other_tenant
):
    controller, _ = device_creds
    other, _ = other_tenant
    other_kumbung = _make_kumbung(other, name="Kumbung Tenant Lain")
    foreign_command = IrrigationCommand.objects.create(
        tenant=other,
        kumbung=other_kumbung,
        kind=IrrigationCommand.Kind.CLOSE,
    )

    with pytest.raises(IoTPayloadError):
        claim_command(controller, foreign_command)

    foreign_command.refresh_from_db()
    assert foreign_command.status == IrrigationCommand.Status.PENDING

    # Guard open ganda hanya menghitung Kumbung sendiri.
    own = _claimable(controller, kumbung, owner)
    assert own.kumbung_id == kumbung.id
    with pytest.raises(ValidationError):
        create_command(
            kumbung,
            IrrigationCommand.Kind.OPEN,
            duration_seconds=60,
            user=owner,
        )
