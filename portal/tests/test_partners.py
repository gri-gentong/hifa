import uuid
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from inventory.models import Supplier
from portal.forms import PartnerRegistrationForm
from portal.models import PartnerInvitation, PartnerLink, PortalAccount
from portal.partners import (
    accept_partner_invitation,
    cancel_partner_invitation,
    invite_partner,
    reactivate_partner_link,
    resend_partner_invitation,
    revoke_partner_link,
)
from sales.models import Customer, SalesOrder

pytestmark = pytest.mark.django_db
User = get_user_model()


def _invite(tenant, owner, *, email="mitra@hifa", customer=None, supplier=None, **kwargs):
    role = kwargs.pop("role", PartnerLink.Role.BUYER)
    accept_url = kwargs.pop("accept_url", "http://testserver/portal/undangan/abc/")
    return invite_partner(
        tenant=tenant,
        role=role,
        customer=customer,
        supplier=supplier,
        email=email,
        invited_by=owner,
        accept_url=accept_url,
        **kwargs,
    )


def test_invite_buyer_dan_supplier_mengirim_email_dan_menormalkan_email(
    tenant, owner, customer, supplier
):
    before = timezone.now()
    buyer_invitation = _invite(
        tenant,
        owner,
        email="  Pembeli@Contoh.ID  ",
        customer=customer,
        accept_url="http://testserver/portal/undangan/buyer/",
    )

    assert buyer_invitation.role == PartnerLink.Role.BUYER
    assert buyer_invitation.tenant == tenant
    assert buyer_invitation.customer == customer
    assert buyer_invitation.supplier is None
    assert buyer_invitation.email == "pembeli@contoh.id"
    assert buyer_invitation.status == PartnerInvitation.Status.PENDING
    assert isinstance(buyer_invitation.token, uuid.UUID)
    assert buyer_invitation.invited_by == owner
    assert buyer_invitation.expires_at >= before + timedelta(days=7) - timedelta(seconds=5)
    assert buyer_invitation.expires_at <= before + timedelta(days=7) + timedelta(seconds=5)
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["pembeli@contoh.id"]
    assert "Jamur Jaya" in mail.outbox[0].body
    assert "http://testserver/portal/undangan/buyer/" in mail.outbox[0].body

    supplier_invitation = _invite(
        tenant,
        owner,
        role=PartnerLink.Role.SUPPLIER,
        email="  Pemasok@Contoh.ID  ",
        supplier=supplier,
        accept_url="http://testserver/portal/undangan/supplier/",
    )
    assert supplier_invitation.role == PartnerLink.Role.SUPPLIER
    assert supplier_invitation.customer is None
    assert supplier_invitation.supplier == supplier
    assert supplier_invitation.email == "pemasok@contoh.id"
    assert len(mail.outbox) == 2
    assert mail.outbox[1].to == ["pemasok@contoh.id"]
    assert "http://testserver/portal/undangan/supplier/" in mail.outbox[1].body


def test_invite_menolak_record_tenant_lain_tidak_aktif_dan_peran_tidak_cocok(
    tenant, other_tenant, owner, customer, supplier
):
    other, _other_owner = other_tenant
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Luar")
    foreign_supplier = Supplier.objects.create(tenant=other, name="Pemasok Luar")
    inactive_customer = Customer.objects.create(
        tenant=tenant, name="Pembeli Nonaktif", is_active=False
    )
    inactive_supplier = Supplier.objects.create(
        tenant=tenant, name="Pemasok Nonaktif", is_active=False
    )

    invalid_cases = [
        {"role": PartnerLink.Role.BUYER, "customer": foreign_customer},
        {"role": PartnerLink.Role.BUYER, "customer": inactive_customer},
        {"role": PartnerLink.Role.BUYER, "customer": None},
        {"role": PartnerLink.Role.BUYER, "customer": customer, "supplier": supplier},
        {"role": PartnerLink.Role.SUPPLIER, "supplier": foreign_supplier},
        {"role": PartnerLink.Role.SUPPLIER, "supplier": inactive_supplier},
        {"role": PartnerLink.Role.SUPPLIER, "supplier": None},
        {"role": PartnerLink.Role.SUPPLIER, "customer": customer},
        {"role": "admin", "customer": customer},
    ]
    for case in invalid_cases:
        with pytest.raises(ValueError):
            _invite(tenant, owner, email="salah@hifa", **case)

    assert PartnerInvitation.objects.count() == 0
    assert len(mail.outbox) == 0


def test_invite_menolak_email_tidak_valid(tenant, owner, customer):
    with pytest.raises(ValueError):
        _invite(tenant, owner, email="bukan-email", customer=customer)
    assert PartnerInvitation.objects.count() == 0


def test_invite_menolak_tautan_aktif_dan_membatalkan_undangan_lama(
    tenant, owner, customer
):
    first = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    second = _invite(tenant, owner, email="MITRA@hifa", customer=customer)

    first.refresh_from_db()
    assert first.status == PartnerInvitation.Status.CANCELLED
    assert second.status == PartnerInvitation.Status.PENDING
    assert PartnerInvitation.objects.count() == 2
    assert len(mail.outbox) == 2

    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    link = accept_partner_invitation(token=second.token, user=user, display_name="Mitra")
    assert link.is_active

    with pytest.raises(ValueError):
        _invite(tenant, owner, email="mitra@hifa", customer=customer)
    assert PartnerInvitation.objects.count() == 2
    assert len(mail.outbox) == 2


def test_accept_akun_baru_dan_akun_lama_menerima(tenant, owner, customer, supplier):
    buyer_invitation = _invite(
        tenant, owner, email="baru@hifa", customer=customer
    )
    new_user = User.objects.create_user(email="baru@hifa", password="rahasia-kuat-123")
    before = timezone.now()
    buyer_link = accept_partner_invitation(
        token=buyer_invitation.token,
        user=new_user,
        display_name="Budi Pembeli",
    )

    account = PortalAccount.objects.get(user=new_user)
    assert account.display_name == "Budi Pembeli"
    assert buyer_link.account == account
    assert buyer_link.tenant == tenant
    assert buyer_link.role == PartnerLink.Role.BUYER
    assert buyer_link.customer == customer
    assert buyer_link.supplier is None
    assert buyer_link.is_active is True
    assert buyer_link.revoked_at is None
    assert buyer_link.accepted_at >= before
    buyer_invitation.refresh_from_db()
    assert buyer_invitation.status == PartnerInvitation.Status.ACCEPTED
    assert buyer_invitation.accepted_by == new_user
    assert buyer_invitation.accepted_at is not None

    supplier_invitation = _invite(
        tenant,
        owner,
        role=PartnerLink.Role.SUPPLIER,
        email="baru@hifa",
        supplier=supplier,
    )
    supplier_link = accept_partner_invitation(
        token=supplier_invitation.token,
        user=new_user,
        display_name="Nama Lain",
    )
    assert supplier_link.account == account
    assert supplier_link.role == PartnerLink.Role.SUPPLIER
    assert supplier_link.supplier == supplier
    assert PortalAccount.objects.filter(user=new_user).count() == 1
    assert PortalAccount.objects.get(user=new_user).display_name == "Budi Pembeli"
    assert SalesOrder.objects.filter(tenant=tenant).count() == 0


def test_beberapa_akun_boleh_tertaut_ke_record_yang_sama(tenant, owner, customer):
    first_user = User.objects.create_user(email="satu@hifa", password="rahasia-kuat-123")
    second_user = User.objects.create_user(email="dua@hifa", password="rahasia-kuat-123")
    first_invitation = _invite(tenant, owner, email="satu@hifa", customer=customer)
    second_invitation = _invite(tenant, owner, email="dua@hifa", customer=customer)

    first_link = accept_partner_invitation(
        token=first_invitation.token, user=first_user
    )
    second_link = accept_partner_invitation(
        token=second_invitation.token, user=second_user
    )

    assert first_link.pk != second_link.pk
    assert first_link.customer == second_link.customer == customer
    assert PartnerLink.objects.filter(customer=customer, is_active=True).count() == 2


def test_accept_email_berbeda_ditolak(tenant, owner, customer):
    invitation = _invite(tenant, owner, email="benar@hifa", customer=customer)
    wrong_user = User.objects.create_user(
        email="salah@hifa", password="rahasia-kuat-123"
    )
    with pytest.raises(ValueError):
        accept_partner_invitation(token=invitation.token, user=wrong_user)

    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.PENDING
    assert PartnerLink.objects.count() == 0


def test_accept_token_kedaluwarsa_dibatalkan_dan_tidak_dikenal_ditolak(
    tenant, owner, customer
):
    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")

    expired = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    expired.expires_at = timezone.now() - timedelta(seconds=1)
    expired.save(update_fields=["expires_at"])
    with pytest.raises(ValueError):
        accept_partner_invitation(token=expired.token, user=user)
    expired.refresh_from_db()
    assert expired.status == PartnerInvitation.Status.EXPIRED
    assert PartnerLink.objects.count() == 0

    cancelled = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    cancel_partner_invitation(cancelled)
    cancelled.refresh_from_db()
    assert cancelled.status == PartnerInvitation.Status.CANCELLED
    with pytest.raises(ValueError):
        accept_partner_invitation(token=cancelled.token, user=user)

    with pytest.raises(ValueError):
        accept_partner_invitation(token=uuid.uuid4(), user=user)
    assert PartnerLink.objects.count() == 0


def test_penerimaan_ganda_tidak_menggandakan_dan_tautan_dicabut_diundang_ulang(
    tenant, owner, customer
):
    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    invitation = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    link = accept_partner_invitation(token=invitation.token, user=user)
    link_id = link.pk
    assert PartnerLink.objects.count() == 1

    with pytest.raises(ValueError):
        accept_partner_invitation(token=invitation.token, user=user)
    assert PartnerLink.objects.count() == 1

    revoked = revoke_partner_link(link)
    revoked.refresh_from_db()
    assert revoked.is_active is False
    assert revoked.revoked_at is not None

    reinvitation = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    reactivated = accept_partner_invitation(token=reinvitation.token, user=user)
    assert reactivated.pk == link_id
    assert reactivated.is_active is True
    assert reactivated.revoked_at is None
    assert PartnerLink.objects.count() == 1

    reactivated = revoke_partner_link(reactivated)
    reactivated = reactivate_partner_link(reactivated)
    assert reactivated.pk == link_id
    assert reactivated.is_active is True
    assert reactivated.revoked_at is None
    assert PartnerLink.objects.count() == 1


def test_resend_dan_cancel_undangan(tenant, owner, customer):
    invitation = _invite(
        tenant, owner, email="mitra@hifa", customer=customer,
        accept_url="http://testserver/lama/",
    )
    old_token = invitation.token
    invitation.expires_at = timezone.now() + timedelta(hours=1)
    invitation.save(update_fields=["expires_at"])
    before = timezone.now()

    resent = resend_partner_invitation(
        invitation, accept_url="http://testserver/baru/"
    )
    assert resent.pk == invitation.pk
    assert resent.token != old_token
    assert resent.status == PartnerInvitation.Status.PENDING
    assert resent.expires_at >= before + timedelta(days=7) - timedelta(seconds=5)
    assert len(mail.outbox) == 2
    assert mail.outbox[1].to == ["mitra@hifa"]
    assert "http://testserver/baru/" in mail.outbox[1].body

    cancelled = cancel_partner_invitation(resent)
    assert cancelled.status == PartnerInvitation.Status.CANCELLED
    with pytest.raises(ValueError):
        resend_partner_invitation(
            cancelled, accept_url="http://testserver/lagi/"
        )

    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    accepted_invitation = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    accept_partner_invitation(token=accepted_invitation.token, user=user)
    with pytest.raises(ValueError):
        cancel_partner_invitation(accepted_invitation)


def test_resend_undangan_kedaluwarsa_dengan_undangan_menunggu_lebih_baru(
    tenant, owner, customer
):
    old = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    old.status = PartnerInvitation.Status.EXPIRED
    old.expires_at = timezone.now() - timedelta(seconds=1)
    old.save(update_fields=["status", "expires_at"])
    newer = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    assert newer.status == PartnerInvitation.Status.PENDING
    old_token = old.token
    before = timezone.now()

    resent = resend_partner_invitation(
        old, accept_url="http://testserver/ulang/"
    )

    old.refresh_from_db()
    newer.refresh_from_db()
    assert resent.pk == old.pk
    assert old.status == PartnerInvitation.Status.PENDING
    assert old.token != old_token
    assert old.expires_at >= before + timedelta(days=7) - timedelta(seconds=5)
    assert newer.status == PartnerInvitation.Status.CANCELLED
    assert (
        PartnerInvitation.objects.filter(
            tenant=tenant,
            role=PartnerLink.Role.BUYER,
            email="mitra@hifa",
            customer=customer,
            status=PartnerInvitation.Status.PENDING,
        ).count()
        == 1
    )
    assert len(mail.outbox) == 3
    assert "http://testserver/ulang/" in mail.outbox[-1].body


def test_resend_menolak_tautan_aktif_dan_record_tidak_aktif(
    tenant, owner, customer
):
    old = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    old.status = PartnerInvitation.Status.EXPIRED
    old.expires_at = timezone.now() - timedelta(seconds=1)
    old.save(update_fields=["status", "expires_at"])
    newer = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    accept_partner_invitation(token=newer.token, user=user)

    with pytest.raises(ValueError):
        resend_partner_invitation(old, accept_url="http://testserver/tidak/")
    assert len(mail.outbox) == 2

    calon = _invite(tenant, owner, email="calon@hifa", customer=customer)
    customer.is_active = False
    customer.save(update_fields=["is_active"])
    with pytest.raises(ValueError):
        resend_partner_invitation(calon, accept_url="http://testserver/tidak/")
    calon.refresh_from_db()
    assert calon.status == PartnerInvitation.Status.PENDING
    assert len(mail.outbox) == 3


def test_model_constraints_peran_record_dan_tenant(tenant, other_tenant, customer, supplier, owner):
    other, _other_owner = other_tenant
    foreign_customer = Customer.objects.create(tenant=other, name="Pembeli Asing")
    user = User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    account = PortalAccount.objects.create(user=user, display_name="Mitra")

    with pytest.raises(ValidationError):
        PartnerLink(
            tenant=tenant,
            account=account,
            role=PartnerLink.Role.BUYER,
            supplier=supplier,
        ).full_clean()
    with pytest.raises(ValueError):
        PartnerLink.objects.create(
            tenant=tenant,
            account=account,
            role=PartnerLink.Role.BUYER,
            supplier=supplier,
        )
    with pytest.raises(ValueError):
        PartnerLink.objects.create(
            tenant=tenant,
            account=account,
            role=PartnerLink.Role.BUYER,
            customer=foreign_customer,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        PartnerLink.objects.bulk_create(
            [
                PartnerLink(
                    tenant=tenant,
                    account=account,
                    role=PartnerLink.Role.BUYER,
                    customer=None,
                    supplier=None,
                )
            ]
        )

    link = PartnerLink.objects.create(
        tenant=tenant,
        account=account,
        role=PartnerLink.Role.BUYER,
        customer=customer,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        PartnerLink.objects.bulk_create(
            [PartnerLink(tenant=tenant, account=account, role=PartnerLink.Role.BUYER, customer=customer)]
        )
    assert PartnerLink.objects.filter(pk=link.pk).count() == 1

    invitation = PartnerInvitation(
        tenant=tenant,
        role=PartnerInvitation.Role.SUPPLIER,
        customer=customer,
        email="MITRA@HIFA",
    )
    with pytest.raises(ValidationError):
        invitation.full_clean()
    with pytest.raises(ValueError):
        PartnerInvitation.objects.create(
            tenant=tenant,
            role=PartnerInvitation.Role.SUPPLIER,
            customer=customer,
            email="mitra@hifa",
            invited_by=owner,
            expires_at=timezone.now() + timedelta(days=7),
        )
    normalized = PartnerInvitation.objects.create(
        tenant=tenant,
        role=PartnerInvitation.Role.BUYER,
        customer=customer,
        email=" MITRA@HIFA ",
        invited_by=owner,
        expires_at=timezone.now() + timedelta(days=7),
    )
    assert normalized.email == "mitra@hifa"


def test_form_registrasi_mitra_memvalidasi_nama_dan_kata_sandi():
    form = PartnerRegistrationForm(
        data={
            "display_name": "Budi",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
        email="mitra@hifa",
    )
    assert form.is_valid(), form.errors

    mismatch = PartnerRegistrationForm(
        data={
            "display_name": "Budi",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Berbeda-9",
        },
        email="mitra@hifa",
    )
    assert not mismatch.is_valid()
    assert "password2" in mismatch.errors

    empty_name = PartnerRegistrationForm(
        data={
            "display_name": "   ",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
        email="mitra@hifa",
    )
    assert not empty_name.is_valid()
    assert "display_name" in empty_name.errors


def test_view_undangan_akun_baru_mendaftar_atomik_login_dan_redirect(
    client, tenant, owner, customer
):
    invitation = _invite(
        tenant,
        owner,
        email="baru@hifa",
        customer=customer,
        accept_url="http://testserver/portal/undangan/x/",
    )
    url = reverse("portal-invitation", args=[invitation.token])
    client.logout()

    page = client.get(url)
    assert page.status_code == 200
    html = page.content.decode()
    assert "baru@hifa" in html
    assert 'name="display_name"' in html
    assert 'name="password1"' in html

    invalid = client.post(
        url,
        {
            "display_name": "Mitra Baru",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Berbeda-9",
        },
    )
    assert invalid.status_code == 200
    assert not User.objects.filter(email="baru@hifa").exists()
    assert PortalAccount.objects.count() == 0
    assert PartnerLink.objects.count() == 0

    response = client.post(
        url,
        {
            "display_name": "Mitra Baru",
            "password1": "Sandi-Kuat-Sekali-9",
            "password2": "Sandi-Kuat-Sekali-9",
        },
    )
    assert response.status_code == 302
    assert response.url == "/portal/"
    user = User.objects.get(email="baru@hifa")
    assert int(client.session["_auth_user_id"]) == user.pk
    account = PortalAccount.objects.get(user=user)
    assert account.display_name == "Mitra Baru"
    link = PartnerLink.objects.get(account=account, tenant=tenant)
    assert link.is_active
    assert link.customer == customer
    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.ACCEPTED
    assert invitation.accepted_by == user


def test_view_undangan_akun_lama_menampilkan_login_next_lalu_terima(
    client, tenant, owner, customer
):
    existing = User.objects.create_user(
        email="lama@hifa", password="rahasia-kuat-123"
    )
    invitation = _invite(tenant, owner, email="lama@hifa", customer=customer)
    url = reverse("portal-invitation", args=[invitation.token])
    client.logout()

    page = client.get(url)
    assert page.status_code == 200
    html = page.content.decode()
    login_url = f"{reverse('login')}?{urlencode({'next': url})}"
    assert login_url in html
    assert "_auth_user_id" not in client.session
    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.PENDING
    assert PartnerLink.objects.count() == 0

    client.force_login(existing)
    accepted = client.get(url)
    assert accepted.status_code == 302
    assert accepted.url == "/portal/"
    link = PartnerLink.objects.get(account__user=existing, tenant=tenant)
    assert link.is_active and link.customer == customer
    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.ACCEPTED


def test_view_undangan_menolak_akun_berbeda_dan_token_tidak_berlaku(
    client, tenant, owner, customer
):
    User.objects.create_user(email="mitra@hifa", password="rahasia-kuat-123")
    other = User.objects.create_user(email="lain@hifa", password="rahasia-kuat-123")
    invitation = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    url = reverse("portal-invitation", args=[invitation.token])

    client.force_login(other)
    response = client.get(url)
    assert response.status_code in (200, 403)
    assert PartnerLink.objects.count() == 0
    invitation.refresh_from_db()
    assert invitation.status == PartnerInvitation.Status.PENDING

    new_email_invitation = _invite(
        tenant, owner, email="baru-sekali@hifa", customer=customer
    )
    client.force_login(other)
    response = client.get(
        reverse("portal-invitation", args=[new_email_invitation.token])
    )
    assert response.status_code == 403
    assert not User.objects.filter(email="baru-sekali@hifa").exists()

    client.logout()
    expired = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    expired.expires_at = timezone.now() - timedelta(seconds=1)
    expired.save(update_fields=["expires_at"])
    expired_url = reverse("portal-invitation", args=[expired.token])
    page = client.get(expired_url)
    assert page.status_code == 200
    assert "kedaluwarsa" in page.content.decode().lower()
    assert PartnerLink.objects.count() == 0

    cancelled = _invite(tenant, owner, email="mitra@hifa", customer=customer)
    cancel_partner_invitation(cancelled)
    page = client.get(reverse("portal-invitation", args=[cancelled.token]))
    assert page.status_code == 200
    assert "dibatalkan" in page.content.decode().lower()

    page = client.get(reverse("portal-invitation", args=[uuid.uuid4()]))
    assert page.status_code == 404
    assert client.get("/tidak-ada/").status_code == 404
