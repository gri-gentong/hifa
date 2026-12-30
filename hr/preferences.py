"""Preferensi komponen gaji opsional HR per tenant."""

from collections.abc import Mapping

from django.core.exceptions import ValidationError

from hr.models import HrSetting
from tenancy.audit_trail import suspend_audit

COMPONENT_META = {
    "overtime": {
        "flag": "enable_overtime",
        "label": "Lembur",
        "description": "Upah lembur per jam di luar jam kerja.",
    },
    "bonus": {
        "flag": "enable_bonus",
        "label": "Bonus",
        "description": "Bonus atau insentif tambahan untuk pekerja.",
    },
    "meal_allowance": {
        "flag": "enable_meal_allowance",
        "label": "Uang makan",
        "description": "Tunjangan uang makan pekerja.",
    },
    "position_allowance": {
        "flag": "enable_position_allowance",
        "label": "Tunjangan jabatan",
        "description": "Tunjangan jabatan pekerja.",
    },
    "attendance_allowance": {
        "flag": "enable_attendance_allowance",
        "label": "Tunjangan hadir",
        "description": "Tunjangan kehadiran pekerja.",
    },
    "pph21": {
        "flag": "enable_pph21",
        "label": "Potongan PPh 21",
        "description": "Potongan PPh 21 berisi nominal manual, belum dihitung otomatis.",
    },
    "bpjs": {
        "flag": "enable_bpjs",
        "label": "Potongan BPJS",
        "description": "Potongan BPJS berisi nominal manual, belum dihitung otomatis.",
    },
}

_FLAG_TO_COMPONENT = {meta["flag"]: component for component, meta in COMPONENT_META.items()}


def get_hr_setting(tenant) -> HrSetting:
    """Ambil pengaturan HR tenant, buat baris default secara lazy tanpa audit."""
    with suspend_audit():
        setting, _ = HrSetting.objects.get_or_create(tenant=tenant)
    return setting


def enabled_flags(setting) -> dict[str, bool]:
    """Kembalikan status aktif semua komponen opsional berbasis nama komponen."""
    return {component: bool(getattr(setting, meta["flag"])) for component, meta in COMPONENT_META.items()}


def is_component_enabled(setting, component) -> bool:
    """Apakah komponen opsional aktif untuk tenant; nama tak dikenal -> False."""
    meta = COMPONENT_META.get(component)
    if meta is None:
        return False
    return bool(getattr(setting, meta["flag"]))


def save_hr_setting(tenant, data, *, user) -> HrSetting:
    """Perbarui flag komponen HR yang dikenal dan tinggalkan jejak audit."""
    if not isinstance(data, Mapping):
        raise ValidationError("Data pengaturan HR harus berupa mapping.")

    updates = {}
    for key, value in data.items():
        if key not in _FLAG_TO_COMPONENT:
            continue
        if not isinstance(value, bool):
            raise ValidationError(f"Nilai {key} harus berupa boolean (benar atau salah).")
        updates[key] = value

    setting = get_hr_setting(tenant)
    for flag, value in updates.items():
        setattr(setting, flag, value)
    if updates:
        setting.save(update_fields=[*updates, "updated_at"])
    return setting
