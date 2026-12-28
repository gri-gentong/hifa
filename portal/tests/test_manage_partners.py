import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from inventory.models import Supplier
from portal.forms import PartnerInviteForm
from portal.models import PartnerInvitation, PartnerLink, PortalAccount
from portal.views.common import manage_context
from sales.models import Customer
from tenancy.models import Membership, PlanFeature

pytestmark = pytest.mark.django_db
User = get_user_model()


def _login(client, user):
    client.force_login(user)
    return user


def _buyer_link(tenant, customer, *, email="buyer@hifa", active=True, revoked=False):
    user = User.objects.create_user(email=email, password="rahasia-kuat-123")
    account = PortalAccount.objects.create(user=user, display_name="Buyer Mitra")
    return PartnerLink.objects.create(
        tenant=tenant,
        account=account,
        role=PartnerLink.Role.BUYER,
        customer=customer,
        is_active=active,
        accepted_at=timezone.now() - timedelta(days=1),
        revoked_at=timezone.now() if revoked else None,
    )


def _pending_invitation(tenant, owner, customer, *, email="undang@hifa"):
    return PartnerInvitation.objects.create(
        tenant=tenant,
        role=PartnerInvitation.Role.BUYER,
        customer=customer,
        email=email,
        token=uuid.uuid4(),
        status=PartnerInvitation.Status.PENDING,
        expires_at=timezone.now() + timedelta(days=7),
        invited_by=owner,
    )


def test_manage_home_requires_feature_and_active_membership(
    client, tenant, owner, plan, features, make_member
):
    _login(client, owner)
    PlanFeature.objects.filter(plan=plan, feature=features["portal-customer"]).delete()
    cache.clear()
    assert client.get(reverse("portal-manage-home")).status_code == 403

    PlanFeature.objects.create(plan=plan, feature=features["portal-customer"])
    cache.clear()

    outsider = User.objects.create_user(
        email="outsider@hifa", password="rahasia-kuat-123"
    )
    _login(client, outsider)
    assert client.get(reverse("portal-manage-home")).status_code == 403

    inactive = make_member("inactive-portal@hifa", Membership.Role.OWNER)
    inactive.tenant_memberships.update(is_active=False)
    cache.clear()
    _login(client, inactive)
    assert client.get(reverse("portal-manage-home")).status_code == 403
    assert client.get(reverse("portal-manage-partner-list")).status_code == 403

    client.logout()
    assert client.get(reverse("portal-manage-home")).status_code == 302


def test_manage_context_menyediakan_tab_dan_jumlah_permintaan_baru(
    rf, tenant, owner, make_member
):
    request = rf.get(reverse("portal-manage-home"))
    request.user = owner
    request.tenant = tenant
    context = manage_context(request)
    assert context["page_title"] == "Portal Mitra"
    assert context["portal_manage_tab"] == ""
    assert context["new_request_count"] == 0

    viewer = make_member("viewer-ctx@hifa", Membership.Role.VIEWER)
    request.user = viewer
    extra = manage_context(request, page_title="Mitra", portal_manage_tab="partners")
    assert extra["page_title"] == "Mitra"
    assert extra["portal_manage_tab"] == "partners"
    assert extra["new_request_count"] == 0
    assert extra["can_manage"] is False


def test_manage_partner_list_shows_only_active_tenant_and_hifa_status(
    client, tenant, other_tenant, owner, customer, make_member
):
    other, other_owner = other_tenant
    own_link = _buyer_link(tenant, customer, email="own@hifa")
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Asing")
    _buyer_link(other, foreign_customer, email="foreign@hifa")
    invitation = _pending_invitation(tenant, owner, customer)
    foreign_inv = PartnerInvitation.objects.create(
        tenant=other,
        role=PartnerInvitation.Role.BUYER,
        customer=foreign_customer,
        email="asing@hifa",
        token=uuid.uuid4(),
        status=PartnerInvitation.Status.PENDING,
        expires_at=timezone.now() + timedelta(days=7),
        invited_by=other_owner,
    )

    viewer = make_member("viewer-portal@hifa", Membership.Role.VIEWER)
    _login(client, viewer)
    response = client.get(reverse("portal-manage-partner-list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Portal Mitra" in html
    assert reverse("portal-manage-home") in html
    assert customer.name in html
    assert "Pembeli Asing" not in html
    assert own_link.account.user.email in html
    assert invitation.email in html
    assert foreign_inv.email not in html
    assert "status-badge" in html
    assert "font-mono" in html
    assert f"#{customer.pk}" in html
    assert f"#{foreign_customer.pk}" not in html
    assert str(invitation.token) not in html
    assert str(foreign_inv.token) not in html
    # pembaca tidak melihat aksi tulis
    assert reverse("portal-manage-partner-invite") not in html
    assert reverse("portal-manage-partner-revoke", args=[own_link.pk]) not in html


def test_invite_form_hanya_memilih_record_aktif_tenant_sendiri(
    tenant, other_tenant, customer, supplier
):
    other, _ = other_tenant
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Asing")
    foreign_supplier = Supplier.objects.create(tenant=other, name="Pemasok Asing")
    inactive_customer = Customer.objects.create(
        tenant=tenant, name="Pelanggan Nonaktif", is_active=False
    )
    inactive_supplier = Supplier.objects.create(
        tenant=tenant, name="Pemasok Nonaktif", is_active=False
    )

    form = PartnerInviteForm(tenant=tenant)
    assert list(form.fields["customer"].queryset) == [customer]
    assert list(form.fields["supplier"].queryset) == [supplier]

    for payload in (
        {
            "role": PartnerLink.Role.BUYER,
            "email": "buyer@hifa.id",
            "customer": foreign_customer.pk,
        },
        {
            "role": PartnerLink.Role.BUYER,
            "email": "buyer@hifa.id",
            "customer": inactive_customer.pk,
        },
        {
            "role": PartnerLink.Role.SUPPLIER,
            "email": "supplier@hifa.id",
            "supplier": foreign_supplier.pk,
        },
        {
            "role": PartnerLink.Role.SUPPLIER,
            "email": "supplier@hifa.id",
            "supplier": inactive_supplier.pk,
        },
        {
            "role": PartnerLink.Role.BUYER,
            "email": "buyer@hifa.id",
            "customer": customer.pk,
            "supplier": supplier.pk,
        },
        {
            "role": "admin",
            "email": "buyer@hifa.id",
            "customer": customer.pk,
        },
        {
            "role": PartnerLink.Role.BUYER,
            "email": "bukan-email",
            "customer": customer.pk,
        },
    ):
        invalid = PartnerInviteForm(tenant=tenant, data=payload)
        assert not invalid.is_valid(), payload

    valid = PartnerInviteForm(
        tenant=tenant,
        data={
            "role": PartnerLink.Role.BUYER,
            "email": " Baru@Hifa.ID ",
            "customer": customer.pk,
        },
    )
    assert valid.is_valid(), valid.errors
    assert valid.cleaned_data["email"] == "baru@hifa.id"
    assert valid.cleaned_data["customer"] == customer


def test_invite_requires_manager_role_and_scopes_records(
    client, tenant, other_tenant, owner, customer, supplier, make_member
):
    operator = make_member("operator-portal@hifa", Membership.Role.OPERATOR)
    viewer = make_member("viewer2-portal@hifa", Membership.Role.VIEWER)
    manager = make_member("manager-portal@hifa", Membership.Role.MANAGER)
    other, _ = other_tenant
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Asing")

    for user in (operator, viewer):
        _login(client, user)
        assert client.get(reverse("portal-manage-partner-invite")).status_code == 403
        assert (
            client.post(
                reverse("portal-manage-partner-invite"),
                {
                    "role": PartnerLink.Role.BUYER,
                    "customer": customer.pk,
                    "email": "x@hifa.id",
                },
            ).status_code
            == 403
        )

    _login(client, manager)
    response = client.get(reverse("portal-manage-partner-invite"))
    assert response.status_code == 200
    html = response.content.decode()
    assert customer.name in html
    assert supplier.name in html
    assert "Pembeli Asing" not in html

    response = client.post(
        reverse("portal-manage-partner-invite"),
        {
            "role": PartnerLink.Role.BUYER,
            "customer": foreign_customer.pk,
            "email": "curang@hifa.id",
        },
    )
    assert response.status_code == 200
    assert PartnerInvitation.objects.filter(email="curang@hifa.id").count() == 0
    assert len(mail.outbox) == 0

    response = client.post(
        reverse("portal-manage-partner-invite"),
        {
            "role": PartnerLink.Role.BUYER,
            "customer": customer.pk,
            "email": "Baru@Hifa.id",
        },
    )
    assert response.status_code == 302
    inv = PartnerInvitation.objects.get(email="baru@hifa.id")
    assert inv.tenant == tenant
    assert inv.customer == customer
    assert inv.invited_by == manager
    assert len(mail.outbox) == 1
    assert (
        f"http://testserver{reverse('portal-invitation', kwargs={'token': inv.token})}"
        in mail.outbox[0].body
    )


def test_owner_admin_manager_can_manage_invites_and_links(
    client, tenant, owner, customer, make_member
):
    admin = make_member("admin-portal@hifa", Membership.Role.ADMIN)
    manager = make_member("manager2-portal@hifa", Membership.Role.MANAGER)

    invitation = _pending_invitation(tenant, owner, customer, email="cancel@hifa")
    _login(client, owner)
    assert (
        client.get(reverse("portal-manage-partner-invite-cancel", args=[invitation.pk])).status_code
        == 405
    )
    response = client.post(
        reverse("portal-manage-partner-invite-cancel", args=[invitation.pk])
    )
    assert response.status_code == 302
    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.CANCELLED

    invitation2 = _pending_invitation(tenant, owner, customer, email="resend@hifa")
    old_token = invitation2.token
    _login(client, admin)
    response = client.post(
        reverse("portal-manage-partner-invite-resend", args=[invitation2.pk])
    )
    assert response.status_code == 302
    invitation2.refresh_from_db()
    assert invitation2.status == PartnerInvitation.Status.PENDING
    assert invitation2.token != old_token
    assert len(mail.outbox) == 1
    assert (
        f"http://testserver{reverse('portal-invitation', kwargs={'token': invitation2.token})}"
        in mail.outbox[0].body
    )

    link = _buyer_link(tenant, customer, email="link@hifa")
    _login(client, manager)
    response = client.post(reverse("portal-manage-partner-revoke", args=[link.pk]))
    assert response.status_code == 302
    link.refresh_from_db()
    assert link.is_active is False
    assert link.revoked_at is not None

    response = client.post(
        reverse("portal-manage-partner-reactivate", args=[link.pk])
    )
    assert response.status_code == 302
    link.refresh_from_db()
    assert link.is_active is True
    assert link.revoked_at is None


def test_invite_email_failure_keeps_retryable_invitation_and_shows_error(
    client, tenant, customer, make_member, monkeypatch
):
    manager = make_member("mail-failure-manager@hifa", Membership.Role.MANAGER)
    _login(client, manager)

    def fail_email(*args, **kwargs):
        raise OSError("mail transport unavailable")

    monkeypatch.setattr("portal.partners.send_mail", fail_email)
    response = client.post(
        reverse("portal-manage-partner-invite"),
        {
            "role": PartnerLink.Role.BUYER,
            "customer": customer.pk,
            "email": "retry@hifa",
        },
        follow=True,
    )

    invitation = PartnerInvitation.objects.get(email="retry@hifa")
    assert invitation.status == PartnerInvitation.Status.PENDING
    assert response.status_code == 200
    assert "Email undangan gagal terkirim" in response.content.decode()
    assert "Kirim ulang" in response.content.decode()


def test_manage_actions_are_tenant_scoped(client, tenant, other_tenant, owner, customer):
    other, other_owner = other_tenant
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Asing")
    foreign_inv = PartnerInvitation.objects.create(
        tenant=other,
        role=PartnerInvitation.Role.BUYER,
        customer=foreign_customer,
        email="asing2@hifa",
        token=uuid.uuid4(),
        status=PartnerInvitation.Status.PENDING,
        expires_at=timezone.now() + timedelta(days=7),
        invited_by=other_owner,
    )
    foreign_link = _buyer_link(other, foreign_customer, email="fl@hifa")

    _login(client, owner)
    assert (
        client.post(
            reverse("portal-manage-partner-invite-cancel", args=[foreign_inv.pk])
        ).status_code
        == 404
    )
    assert (
        client.post(
            reverse("portal-manage-partner-invite-resend", args=[foreign_inv.pk])
        ).status_code
        == 404
    )
    assert (
        client.post(
            reverse("portal-manage-partner-revoke", args=[foreign_link.pk])
        ).status_code
        == 404
    )
    assert (
        client.post(
            reverse("portal-manage-partner-reactivate", args=[foreign_link.pk])
        ).status_code
        == 404
    )
    foreign_inv.refresh_from_db()
    foreign_link.refresh_from_db()
    assert foreign_inv.status == PartnerInvitation.Status.PENDING
    assert foreign_link.is_active is True


def test_sidebar_shows_portal_link_when_feature_enabled(
    client, tenant, owner, plan, features
):
    _login(client, owner)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    html = response.content.decode()
    assert reverse("portal-manage-home") in html
    assert "Portal Mitra" in html
    # menu panen Task 1 tetap ada
    assert reverse("production-harvest-list") in html
    assert "Catatan Panen" in html

    PlanFeature.objects.filter(plan=plan, feature=features["portal-customer"]).delete()
    cache.clear()
    response = client.get(reverse("dashboard"))
    html = response.content.decode()
    assert reverse("portal-manage-home") not in html
    assert reverse("production-harvest-list") in html


def test_template_manage_memakai_aturan_hifa_ledger():
    root = Path(settings.BASE_DIR) / "portal/templates/portal/manage"
    forbidden = (
        "metric-card",
        "rounded-2xl",
        "text-rose-",
        "bg-rose-",
        "text-emerald-",
        "bg-emerald-",
        "text-amber-",
        "bg-amber-",
    )
    for path in root.rglob("*.html"):
        content = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, (path.name, token)
    for name in ("home.html", "partners.html", "partner_invite.html"):
        content = (root / name).read_text(encoding="utf-8")
        assert "portal/manage/_subnav.html" in content, name
        assert content.count("btn-primary") <= 1, name
