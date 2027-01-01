import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory
from django.utils import timezone

from iot.access import (
    IOT_DEVICE_ROLES,
    IOT_FEATURE_MESSAGE,
    IOT_FORBIDDEN_MESSAGE,
    IOT_MANAGER_ROLES,
    iot_required,
    iot_roles_required,
)
from iot.device_auth import (
    generate_device_token,
    hash_device_token,
    verify_device_credentials,
)
from iot.errors import DeviceAuthError, IoTPayloadError
from tenancy.models import Membership, PlanFeature

User = get_user_model()

pytestmark = pytest.mark.django_db


def _request(user, path="/iot/", *, tenant=None, method="get"):
    request = getattr(RequestFactory(), method)(path)
    request.user = user
    if tenant is not None:
        request.tenant = tenant
    return request


def _view(request):
    return HttpResponse("ok")


def _decorated(*roles):
    return iot_roles_required(*roles)(_view)


def test_generate_token_shape():
    raw, token_hash, last4 = generate_device_token()
    assert isinstance(raw, str) and raw
    assert last4 == raw[-4:]
    assert len(token_hash) == 64
    assert all(char in "0123456789abcdef" for char in token_hash)
    assert token_hash == hash_device_token(raw)


def test_errors_carry_status_and_message():
    auth_error = DeviceAuthError(401, "Kredensial perangkat tidak valid.")
    assert auth_error.status_code == 401
    assert auth_error.message == "Kredensial perangkat tidak valid."
    assert str(auth_error) == "Kredensial perangkat tidak valid."

    payload_error = IoTPayloadError("Payload tidak valid.")
    assert payload_error.message == "Payload tidak valid."
    assert str(payload_error) == "Payload tidak valid."


def test_verify_wrong_code_401(device_creds):
    device, raw = device_creds
    for code in ("", "   ", None, "IOT-TIDAK-ADA"):
        with pytest.raises(DeviceAuthError) as exc:
            verify_device_credentials(code, raw)
        assert exc.value.status_code == 401
        assert exc.value.message == "Kredensial perangkat tidak valid."
        assert str(exc.value) == "Kredensial perangkat tidak valid."


def test_verify_wrong_token_401(device_creds):
    device, raw = device_creds
    for token in ("", "   ", None, "salah-" + raw):
        with pytest.raises(DeviceAuthError) as exc:
            verify_device_credentials(device.code, token)
        assert exc.value.status_code == 401
        assert exc.value.message == "Kredensial perangkat tidak valid."
        message = str(exc.value)
        assert raw not in message
        assert device.token_hash not in message
        assert device.code not in message


def test_verify_inactive_device_403(device_creds):
    device, raw = device_creds
    device.is_active = False
    device.save(update_fields=["is_active", "updated_at"])

    with pytest.raises(DeviceAuthError) as exc:
        verify_device_credentials(device.code, raw)

    assert exc.value.status_code == 403
    assert exc.value.message == "Perangkat tidak diizinkan."
    assert str(exc.value) == "Perangkat tidak diizinkan."


def test_verify_feature_disabled_403(features, plan, device_creds):
    device, raw = device_creds
    PlanFeature.objects.filter(plan=plan, feature=features["iot"]).delete()

    with pytest.raises(DeviceAuthError) as exc:
        verify_device_credentials(device.code, raw)

    assert exc.value.status_code == 403
    assert exc.value.message == "Perangkat tidak diizinkan."
    assert raw not in str(exc.value)


def test_verify_updates_last_seen(device_creds):
    device, raw = device_creds
    assert device.last_seen_at is None
    before = timezone.now()

    verified = verify_device_credentials(device.code, raw)

    assert verified.pk == device.pk
    assert verified.tenant_id == device.tenant_id
    device.refresh_from_db()
    assert device.last_seen_at is not None
    assert device.last_seen_at >= before
    assert verified.last_seen_at == device.last_seen_at


def test_access_constants_verbatim():
    assert IOT_FEATURE_MESSAGE == "Fitur Monitor IoT belum aktif untuk tenant ini."
    assert IOT_FORBIDDEN_MESSAGE == "Anda tidak memiliki hak untuk tindakan ini."
    assert IOT_MANAGER_ROLES == (
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
        Membership.Role.MANAGER,
    )
    assert IOT_DEVICE_ROLES == (
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
    )


def test_access_decorators(tenant, owner, make_member):
    manager = make_member("manager@hifa", Membership.Role.MANAGER)
    operator = make_member("operator@hifa", Membership.Role.OPERATOR)
    viewer = make_member("viewer@hifa", Membership.Role.VIEWER)

    # Manager lolos route operasional (owner/admin/manager).
    response = _decorated(*IOT_MANAGER_ROLES)(_request(manager, tenant=tenant))
    assert response.status_code == 200
    assert response.content == b"ok"

    # Manager ditolak di route perangkat (owner/admin saja).
    response = _decorated(*IOT_DEVICE_ROLES)(_request(manager, tenant=tenant))
    assert response.status_code == 403
    assert response.content.decode() == IOT_FORBIDDEN_MESSAGE

    # Owner lolos kedua route.
    for roles in (IOT_MANAGER_ROLES, IOT_DEVICE_ROLES):
        response = _decorated(*roles)(_request(owner, tenant=tenant))
        assert response.status_code == 200

    # Operator dan viewer ditolak di semua route.
    for user in (operator, viewer):
        for roles in (IOT_MANAGER_ROLES, IOT_DEVICE_ROLES):
            response = _decorated(*roles)(_request(user, tenant=tenant))
            assert response.status_code == 403
            assert response.content.decode() == IOT_FORBIDDEN_MESSAGE


def test_iot_required_feature_disabled_403(features, plan, tenant, owner):
    PlanFeature.objects.filter(plan=plan, feature=features["iot"]).delete()
    request = _request(owner, tenant=tenant)

    response = iot_required(_view)(request)

    assert response.status_code == 403
    assert response.content.decode() == IOT_FEATURE_MESSAGE


def test_iot_required_feature_enabled_allows(tenant, owner):
    request = _request(owner, tenant=tenant)
    response = iot_required(_view)(request)
    assert response.status_code == 200
    assert response.content == b"ok"


def test_iot_required_requires_login(tenant):
    request = _request(AnonymousUser(), tenant=tenant)
    response = iot_required(_view)(request)
    assert response.status_code == 302


def test_iot_roles_required_superuser_allowed(tenant):
    superuser = User.objects.create_user(
        email="admin-platform@hifa",
        password="rahasia-kuat-123",
        is_superuser=True,
    )
    request = _request(superuser, tenant=tenant)
    response = _decorated(*IOT_DEVICE_ROLES)(request)
    assert response.status_code == 200
    assert response.content == b"ok"


def test_iot_roles_required_feature_disabled_message(features, plan, tenant, owner):
    PlanFeature.objects.filter(plan=plan, feature=features["iot"]).delete()
    request = _request(owner, tenant=tenant)

    response = _decorated(*IOT_MANAGER_ROLES)(request)

    assert response.status_code == 403
    assert response.content.decode() == IOT_FEATURE_MESSAGE
