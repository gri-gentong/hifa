import pytest
from django.core.exceptions import ValidationError
from django.test import RequestFactory

from hr.models import HrSetting
from hr.preferences import (
    COMPONENT_META,
    enabled_flags,
    get_hr_setting,
    is_component_enabled,
    save_hr_setting,
)
from tenancy.audit_trail import reset_audit_request, set_audit_request
from tenancy.models import TenantAuditLog

pytestmark = pytest.mark.django_db

COMPONENT_FLAGS = {
    "overtime": "enable_overtime",
    "bonus": "enable_bonus",
    "meal_allowance": "enable_meal_allowance",
    "position_allowance": "enable_position_allowance",
    "attendance_allowance": "enable_attendance_allowance",
    "pph21": "enable_pph21",
    "bpjs": "enable_bpjs",
}

COMPONENT_LABELS = {
    "overtime": "Lembur",
    "bonus": "Bonus",
    "meal_allowance": "Uang makan",
    "position_allowance": "Tunjangan jabatan",
    "attendance_allowance": "Tunjangan hadir",
    "pph21": "Potongan PPh 21",
    "bpjs": "Potongan BPJS",
}


def _setting_logs(tenant):
    return TenantAuditLog.objects.filter(tenant_key=tenant.pk, object_type="hr.hrsetting")


def test_component_meta_lengkap_berbahasa_indonesia():
    assert set(COMPONENT_META) == set(COMPONENT_FLAGS)
    for component, flag in COMPONENT_FLAGS.items():
        meta = COMPONENT_META[component]
        assert meta["flag"] == flag
        assert meta["label"] == COMPONENT_LABELS[component]
        assert meta["description"].strip()
    assert "manual" in COMPONENT_META["pph21"]["description"].lower()
    assert "manual" in COMPONENT_META["bpjs"]["description"].lower()


def test_get_hr_setting_default_semua_flag_false(tenant):
    setting = get_hr_setting(tenant)
    assert isinstance(setting, HrSetting)
    assert setting.tenant_id == tenant.pk
    for flag in COMPONENT_FLAGS.values():
        assert getattr(setting, flag) is False


def test_get_hr_setting_lazy_satu_baris_per_tenant_dan_tanpa_audit(tenant, owner):
    request = RequestFactory().get("/hr/komponen-gaji/")
    request.user = owner
    token = set_audit_request(request)
    try:
        first = get_hr_setting(tenant)
        second = get_hr_setting(tenant)
    finally:
        reset_audit_request(token)

    assert first.pk == second.pk
    assert HrSetting.objects.filter(tenant=tenant).count() == 1
    assert not _setting_logs(tenant).exists()


def test_isolasi_pengaturan_antar_tenant(tenant, other_tenant):
    other, _ = other_tenant
    primary = get_hr_setting(tenant)
    primary.enable_overtime = True
    primary.save(update_fields=["enable_overtime"])

    setting_primary = get_hr_setting(tenant)
    setting_other = get_hr_setting(other)

    assert setting_primary.enable_overtime is True
    assert setting_other.enable_overtime is False
    assert HrSetting.objects.filter(tenant=other).count() == 1
    assert setting_primary.pk != setting_other.pk


def test_enabled_flags_dan_is_component_enabled(tenant):
    setting = get_hr_setting(tenant)
    setting.enable_overtime = True
    setting.enable_attendance_allowance = True
    setting.enable_pph21 = True
    setting.save()

    flags = enabled_flags(setting)
    assert set(flags) == set(COMPONENT_FLAGS)
    for component, flag in COMPONENT_FLAGS.items():
        expected = getattr(setting, flag)
        assert flags[component] is expected
        assert is_component_enabled(setting, component) is expected

    assert is_component_enabled(setting, "overtime") is True
    assert is_component_enabled(setting, "bonus") is False
    assert is_component_enabled(setting, "tidak_dikenal") is False


def test_save_hr_setting_mengubah_flag_dan_ter_audit_update(tenant, owner):
    get_hr_setting(tenant)
    request = RequestFactory().post("/hr/komponen-gaji/")
    request.user = owner
    token = set_audit_request(request)
    try:
        setting = save_hr_setting(
            tenant,
            {
                "enable_overtime": True,
                "enable_bpjs": True,
                "enable_bonus": False,
            },
            user=owner,
        )
    finally:
        reset_audit_request(token)

    setting.refresh_from_db()
    assert setting.enable_overtime is True
    assert setting.enable_bpjs is True
    assert setting.enable_bonus is False

    logs = _setting_logs(tenant)
    assert logs.count() == 1
    log = logs.get()
    assert log.action == TenantAuditLog.Action.UPDATE
    assert log.actor_key == owner.pk
    assert log.source == TenantAuditLog.Source.WEB
    assert log.request_path == "/hr/komponen-gaji/"
    assert log.after["enable_overtime"] is True
    assert log.after["enable_bpjs"] is True


def test_save_hr_setting_pertama_kali_tetap_audit_update(tenant, other_tenant, owner):
    other, _ = other_tenant
    request = RequestFactory().post("/hr/komponen-gaji/")
    request.user = owner
    token = set_audit_request(request)
    try:
        setting = save_hr_setting(other, {"enable_bonus": True}, user=owner)
    finally:
        reset_audit_request(token)

    assert setting.enable_bonus is True
    logs = _setting_logs(other)
    assert logs.count() == 1
    assert logs.get().action == TenantAuditLog.Action.UPDATE


def test_save_hr_setting_partial_tidak_ubah_flag_lain(tenant, owner):
    setting = get_hr_setting(tenant)
    setting.enable_meal_allowance = True
    setting.save()

    save_hr_setting(tenant, {"enable_bonus": True}, user=owner)

    setting.refresh_from_db()
    assert setting.enable_bonus is True
    assert setting.enable_meal_allowance is True
    assert setting.enable_overtime is False


def test_save_hr_setting_abaikan_kunci_tak_dikenal(tenant, owner):
    other = get_hr_setting(tenant)
    save_hr_setting(
        tenant,
        {"enable_bonus": True, "tenant": 999, "enable_unknown": True},
        user=owner,
    )

    setting = HrSetting.objects.get(pk=other.pk)
    assert setting.tenant_id == tenant.pk
    assert setting.enable_bonus is True


def test_save_hr_setting_tolak_nilai_bukan_boolean_tanpa_parsial(tenant, owner):
    get_hr_setting(tenant)
    with pytest.raises(ValidationError):
        save_hr_setting(
            tenant,
            {"enable_overtime": True, "enable_bonus": "ya"},
            user=owner,
        )

    setting = get_hr_setting(tenant)
    assert setting.enable_overtime is False
    assert setting.enable_bonus is False
