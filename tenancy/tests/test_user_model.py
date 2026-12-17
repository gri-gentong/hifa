import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError

pytestmark = pytest.mark.django_db

User = get_user_model()


def test_email_menjadi_identitas_login_dan_dinormalisasi():
    user = User.objects.create_user(email="Budi@Contoh.LOCAL", password="rahasia-kuat")

    assert user.email == "budi@contoh.local"
    assert user.USERNAME_FIELD == "email"
    assert user.check_password("rahasia-kuat")
    assert user.is_staff is False
    assert user.is_superuser is False


def test_create_superuser_mengatur_flag_admin():
    admin = User.objects.create_superuser(email="admin@hifa", password="rahasia-kuat")

    assert admin.is_staff is True
    assert admin.is_superuser is True
    assert admin.is_active is True


def test_create_user_tanpa_email_ditolak():
    with pytest.raises(ValueError, match="Email wajib diisi"):
        User.objects.create_user(email="", password="rahasia-kuat")


def test_email_harus_unik():
    User.objects.create_user(email="sama@hifa", password="rahasia-kuat")

    with pytest.raises(IntegrityError):
        User.objects.create_user(email="SAMA@hifa", password="rahasia-kuat")
