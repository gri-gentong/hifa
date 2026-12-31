"""Helper token dan autentikasi perangkat IoT."""

import hashlib
import hmac
import secrets

from django.utils import timezone

from iot.errors import DeviceAuthError
from iot.models import IoTDevice
from tenancy.services import feature_enabled

INVALID_CREDENTIALS_MESSAGE = "Kredensial perangkat tidak valid."
DEVICE_FORBIDDEN_MESSAGE = "Perangkat tidak diizinkan."


def hash_device_token(raw: str) -> str:
    """Hash token perangkat dengan SHA-256 dalam bentuk hex."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_device_token() -> tuple[str, str, str]:
    """Buat token mentah acak beserta hash dan 4 karakter terakhirnya."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_device_token(raw), raw[-4:]


def verify_device_credentials(code: str, token: str) -> IoTDevice:
    """Autentikasi kode dan token perangkat tanpa membocorkan detail rahasia."""
    if not isinstance(code, str) or not code.strip():
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)
    if not isinstance(token, str) or not token.strip():
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)

    device = (
        IoTDevice.objects.select_related("tenant")
        .filter(code=code.strip())
        .first()
    )
    if device is None:
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)

    provided_hash = hash_device_token(token)
    stored_hash = device.token_hash or ""
    if not hmac.compare_digest(provided_hash, stored_hash):
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)

    if not device.is_active or not feature_enabled(device.tenant, "iot"):
        raise DeviceAuthError(403, DEVICE_FORBIDDEN_MESSAGE)

    device.last_seen_at = timezone.now()
    device.save(update_fields=["last_seen_at", "updated_at"])
    return device
