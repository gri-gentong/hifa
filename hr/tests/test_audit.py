import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory

from hr.access import (
    HR_FEATURE_MESSAGE,
    HR_FORBIDDEN_MESSAGE,
    HR_MANAGER_ROLES,
    HR_WAGE_ROLES,
    hr_required,
    hr_roles_required,
)
from hr.audit import record_hr_read
from tenancy.models import Membership, PlanFeature, TenantAuditLog

User = get_user_model()

pytestmark = pytest.mark.django_db


def _request(user, path="/hr/pekerja/", *, tenant=None, method="get"):
    request = getattr(RequestFactory(), method)(path)
    request.user = user
    if tenant is not None:
        request.tenant = tenant
    return request


def _view(request):
    return HttpResponse("ok")


def _decorated(*roles, decorator=None):
    decorator = decorator or hr_roles_required(*roles)
    return decorator(_view)


def test_konstanta_pesan_dan_peran_verbatim():
    assert HR_FEATURE_MESSAGE == "Fitur SDM / HR belum aktif untuk tenant ini."
    assert HR_FORBIDDEN_MESSAGE == "Anda tidak memiliki hak untuk tindakan ini."
    assert HR_MANAGER_ROLES == (
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
        Membership.Role.MANAGER,
    )
    assert HR_WAGE_ROLES == (Membership.Role.OWNER, Membership.Role.ADMIN)


def test_record_hr_read_membuat_entri_read_dengan_aktor_dan_path(tenant, owner):
    request = _request(owner, "/hr/pekerja/12/")
    record_hr_read(
        tenant,
        owner,
        object_type="hr.worker",
        object_id="12",
        object_label="Budi",
        request=request,
    )

    log = TenantAuditLog.objects.get(
        tenant_key=tenant.pk, action=TenantAuditLog.Action.READ
    )
    assert log.tenant_name == tenant.name
    assert log.actor_key == owner.pk
    assert log.actor_label == owner.get_username()
    assert log.action == TenantAuditLog.Action.READ
    assert log.source == TenantAuditLog.Source.WEB
    assert log.object_type == "hr.worker"
    assert log.object_id == "12"
    assert log.object_label == "Budi"
    assert log.request_path == "/hr/pekerja/12/"
    assert log.before is None
    assert log.after is None


def test_record_hr_read_tanpa_request_mengosongkan_path(tenant, owner):
    record_hr_read(tenant, owner, object_type="hr.payroll", object_label="Daftar payroll")

    log = TenantAuditLog.objects.get(
        tenant_key=tenant.pk, action=TenantAuditLog.Action.READ
    )
    assert log.request_path == ""
    assert log.object_id == ""
    assert log.before is None
    assert log.after is None


def test_record_hr_read_tidak_menulis_token_atau_data_sensitif(tenant, owner):
    request = _request(owner, "/hr/perangkat/", method="post")
    request.POST = request.POST.copy()
    request.POST["token"] = "token-rahasia-sekali"
    request.POST["secret"] = "jangan-disimpan"

    record_hr_read(
        tenant,
        owner,
        object_type="hr.device",
        object_id="7",
        object_label="Perangkat Gate",
        request=request,
    )

    log = TenantAuditLog.objects.get(
        tenant_key=tenant.pk, action=TenantAuditLog.Action.READ
    )
    stored = " ".join(
        str(value)
        for value in (
            log.object_id,
            log.object_label,
            log.before,
            log.after,
            log.request_path,
        )
    )
    assert "token-rahasia-sekali" not in stored
    assert "jangan-disimpan" not in stored
    assert log.before is None
    assert log.after is None
    assert log.source == TenantAuditLog.Source.WEB


def test_record_hr_read_noop_bila_tenant_atau_user_kosong(tenant, owner):
    record_hr_read(None, owner, object_type="hr.worker")
    record_hr_read(tenant, None, object_type="hr.worker")
    record_hr_read(tenant, AnonymousUser(), object_type="hr.worker")

    assert not TenantAuditLog.objects.filter(
        tenant_key=tenant.pk, action=TenantAuditLog.Action.READ
    ).exists()


@pytest.mark.parametrize("role", [Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER])
def test_hr_roles_required_mengizinkan_owner_admin_manager(features, tenant, owner, make_member, role):
    if role == Membership.Role.OWNER:
        user = owner
    else:
        user = make_member(f"{role}@hifa", role)
    request = _request(user, tenant=tenant)

    response = _decorated(*HR_MANAGER_ROLES)(request)

    assert response.status_code == 200
    assert response.content == b"ok"


@pytest.mark.parametrize("role", [Membership.Role.OPERATOR, Membership.Role.VIEWER])
def test_hr_roles_required_tolak_operator_dan_viewer_dengan_pesan_verbatim(
    tenant, make_member, role
):
    user = make_member(f"{role}@hifa", role)
    request = _request(user, tenant=tenant)

    response = _decorated(*HR_MANAGER_ROLES)(request)

    assert response.status_code == 403
    assert response.content.decode() == HR_FORBIDDEN_MESSAGE


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (Membership.Role.OWNER, 200),
        (Membership.Role.ADMIN, 200),
        (Membership.Role.MANAGER, 403),
        (Membership.Role.OPERATOR, 403),
        (Membership.Role.VIEWER, 403),
    ],
)
def test_hr_wage_roles_hanya_owner_dan_admin(tenant, owner, make_member, role, expected):
    user = owner if role == Membership.Role.OWNER else make_member(f"{role}@hifa", role)
    request = _request(user, tenant=tenant)

    response = _decorated(*HR_WAGE_ROLES)(request)

    assert response.status_code == expected
    if expected == 403:
        assert response.content.decode() == HR_FORBIDDEN_MESSAGE


def test_hr_required_tolak_bila_fitur_hr_nonaktif(features, plan, tenant, owner):
    PlanFeature.objects.filter(plan=plan, feature=features["hr"]).delete()
    request = _request(owner, tenant=tenant)

    response = hr_required(_view)(request)

    assert response.status_code == 403
    assert response.content.decode() == HR_FEATURE_MESSAGE


def test_hr_required_izinkan_bila_fitur_hr_aktif(tenant, owner):
    request = _request(owner, tenant=tenant)

    response = hr_required(_view)(request)

    assert response.status_code == 200
    assert response.content == b"ok"


def test_hr_required_wajib_login(tenant):
    request = _request(AnonymousUser(), tenant=tenant)

    response = hr_required(_view)(request)

    assert response.status_code == 302


def test_hr_required_tolak_tanpa_keanggotaan(tenant):
    outsider = User.objects.create_user(email="luar@hifa", password="rahasia-kuat-123")
    request = _request(outsider, tenant=tenant)

    response = hr_required(_view)(request)

    assert response.status_code == 403


def test_hr_roles_required_superuser_selalu_boleh(tenant):
    superuser = User.objects.create_user(
        email="admin-platform@hifa", password="rahasia-kuat-123", is_superuser=True
    )
    request = _request(superuser, tenant=tenant)

    response = _decorated(*HR_WAGE_ROLES)(request)

    assert response.status_code == 200
    assert response.content == b"ok"


def test_hr_roles_required_fitur_nonaktif_mendahulukan_pesan_fitur(
    features, plan, tenant, owner
):
    PlanFeature.objects.filter(plan=plan, feature=features["hr"]).delete()
    request = _request(owner, tenant=tenant)

    response = _decorated(*HR_MANAGER_ROLES)(request)

    assert response.status_code == 403
    assert response.content.decode() == HR_FEATURE_MESSAGE


def test_hr_roles_required_tolak_keanggotaan_tidak_aktif(tenant, make_member):
    user = make_member("admin-nonaktif@hifa", Membership.Role.ADMIN)
    Membership.objects.filter(user=user, tenant=tenant).update(is_active=False)
    request = _request(user, tenant=tenant)

    response = _decorated(*HR_MANAGER_ROLES)(request)

    assert response.status_code == 403
    assert response.content != b"ok"
