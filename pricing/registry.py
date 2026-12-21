"""Registry adapter subjek harga agar modul baru dapat memakai pricing."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class SubjectAdapter:
    """Kontrak adapter untuk model yang memiliki harga dan riwayat harga."""

    key: str
    label: str
    feature_code: str
    module: str
    back_url_name: str
    get_tenant_id: Callable[[object], int]
    get_name: Callable[[object], str]
    get_unit_label: Callable[[object], str]
    get_category: Callable[[object], str]
    get_reference_price: Callable[[object], object]
    set_reference_price: Callable[[object, object], object] | None = None
    normalize_price: Callable[[object], object] | None = None
    get_inventory_context: Callable[[object], tuple] | None = None


_ADAPTERS: dict[str, SubjectAdapter] = {}
_ADAPTERS_LOADED = False


def _ensure_loaded() -> None:
    global _ADAPTERS_LOADED
    if _ADAPTERS_LOADED:
        return
    _ADAPTERS_LOADED = True
    try:
        from . import adapters  # noqa: F401
    except Exception:
        _ADAPTERS_LOADED = False


def register_adapter(adapter: SubjectAdapter) -> None:
    global _ADAPTERS_LOADED
    _ADAPTERS[adapter.key] = adapter
    _ADAPTERS_LOADED = True


def key_for_instance(subject) -> str:
    meta = subject._meta
    return f"{meta.app_label}.{meta.model_name}"


def key_for_model(model) -> str:
    meta = model._meta
    return f"{meta.app_label}.{meta.model_name}"


def adapter_by_key(key: str) -> SubjectAdapter | None:
    _ensure_loaded()
    return _ADAPTERS.get(key)


def adapter_for(subject) -> SubjectAdapter:
    adapter = adapter_by_key(key_for_instance(subject))
    if adapter is None:
        raise ValueError("Subjek harga belum terdaftar pada registry pricing.")
    return adapter


def registered_adapters() -> dict[str, SubjectAdapter]:
    _ensure_loaded()
    return dict(_ADAPTERS)
