"""Pembacaan environment yang ketat dan konsisten untuk seluruh settings."""
import os

from django.core.exceptions import ImproperlyConfigured


def env(name, default=None):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def required_env(name):
    value = env(name)
    if value is None:
        raise ImproperlyConfigured(f"{name} wajib diatur secara eksplisit di environment/.env.")
    return value


def env_bool(name, default=False):
    raw = env(name)
    if raw is None:
        return default
    normalized = raw.lower()
    if normalized in {"1", "true", "ya", "yes", "on"}:
        return True
    if normalized in {"0", "false", "tidak", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} harus bernilai boolean (0/1), bukan {raw!r}.")


def env_int(name, default):
    raw = env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} harus berupa bilangan bulat, bukan {raw!r}.") from exc


def env_list(name, default=""):
    raw = env(name, default) or ""
    return [item.strip() for item in raw.split(",") if item.strip()]
