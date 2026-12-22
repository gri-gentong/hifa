import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from production.models import BibitProduct, Variety
from tenancy.models import Membership

User = get_user_model()
pytestmark = pytest.mark.django_db


def _member(tenant, email, role):
    user = User.objects.create_user(email=email, password="rahasia-kuat-123")
    Membership.objects.create(user=user, tenant=tenant, role=role)
    return user


def test_pengaturan_usaha_hanya_pemilik_admin_dan_kelola_jenis_jamur(client, tenant, user):
    admin = _member(tenant, "admin@hifa", Membership.Role.ADMIN)
    manager = _member(tenant, "manajer@hifa", Membership.Role.MANAGER)
    operator = _member(tenant, "operator@hifa", Membership.Role.OPERATOR)

    client.force_login(operator)
    assert client.get(reverse("business-settings")).status_code == 403
    assert client.get(reverse("business-variety-create")).status_code == 403

    client.force_login(manager)
    assert client.get(reverse("business-settings")).status_code == 403
    assert client.post(
        reverse("business-variety-create"),
        {"name": "Tidak Boleh", "code": "", "is_active": "on"},
    ).status_code == 403

    client.force_login(admin)
    response = client.get(reverse("business-settings"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Pengaturan Usaha" in html
    assert "Jenis Jamur" in html
    assert reverse("business-variety-create") in html

    response = client.post(
        reverse("business-variety-create"),
        {
            "name": "Jamur Kuping",
            "code": "",
            "incubation_days": "21",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    assert response.url == reverse("business-settings")
    variety = Variety.objects.get(tenant=tenant, name="Jamur Kuping")
    assert variety.code == "jamur-kuping"
    assert BibitProduct.objects.filter(tenant=tenant, variety=variety).count() == 3

    response = client.post(
        reverse("business-variety-create"),
        {
            "name": "jamur kuping",
            "code": "lain",
            "incubation_days": "",
            "is_active": "on",
        },
    )
    assert response.status_code == 200
    assert "Nama jenis jamur sudah dipakai" in response.content.decode()

    response = client.get(reverse("business-variety-edit", args=[variety.pk]))
    assert response.status_code == 200
    assert "Ubah Jenis Jamur" in response.content.decode()
    response = client.post(
        reverse("business-variety-edit", args=[variety.pk]),
        {
            "name": "Jamur Kuping",
            "code": "kuping",
            "incubation_days": "25",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    variety.refresh_from_db()
    assert variety.code == "kuping"
    assert variety.incubation_days == 25

    filtered = client.get(reverse("business-settings"), {"q": "kuping"})
    assert "Jamur Kuping" in filtered.content.decode()
    inactive = client.get(reverse("business-settings"), {"status": "inactive"})
    assert "Jamur Kuping" not in inactive.content.decode()

    client.force_login(user)
    assert client.get(reverse("business-settings")).status_code == 200


def test_url_lama_jenis_jamur_diarahkan_ke_pengaturan_usaha(client, tenant, user):
    variety = Variety.objects.create(tenant=tenant, name="Tiram Putih", code="tiram-putih")
    client.force_login(user)
    response = client.get("/produksi/jenis-jamur/")
    assert response.status_code == 302
    assert response.url == reverse("business-settings")
    response = client.get("/produksi/jenis-jamur/baru/")
    assert response.status_code == 302
    assert response.url == reverse("business-variety-create")
    response = client.get(f"/produksi/jenis-jamur/{variety.pk}/ubah/")
    assert response.status_code == 302
    assert response.url == reverse("business-variety-edit", args=[variety.pk])


def test_isolasi_jenis_jamur_tenant_lain_lewat_pengaturan(client, tenant, user, plan):
    other_user = User.objects.create_user(email="lain@hifa", password="rahasia-kuat-123")
    from tenancy.models import Subscription, Tenant

    other = Tenant.objects.create(
        name="Tenant Lain", slug="tenant-lain", status=Tenant.Status.ACTIVE
    )
    Membership.objects.create(user=other_user, tenant=other, role=Membership.Role.OWNER)
    Subscription.objects.create(tenant=other, plan=plan, status=Subscription.Status.ACTIVE)
    variety = Variety.objects.create(tenant=tenant, name="Rahasia", code="rahasia")

    client.force_login(other_user)
    page = client.get(reverse("business-settings"))
    assert page.status_code == 200
    assert "Rahasia" not in page.content.decode()
    assert client.get(reverse("business-variety-edit", args=[variety.pk])).status_code == 404
