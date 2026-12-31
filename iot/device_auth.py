"""Helper token perangkat IoT (fungsi murni)."""

import hashlib
import secrets


def hash_device_token(raw: str) -> str:
    """Hash token perangkat dengan SHA-256 dalam bentuk hex."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_device_token() -> tuple[str, str, str]:
    """Buat token mentah acak beserta hash dan 4 karakter terakhirnya."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_device_token(raw), raw[-4:]
