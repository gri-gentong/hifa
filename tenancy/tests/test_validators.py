import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings

from tenancy.validators import validate_email_address


@pytest.mark.parametrize(
    "email",
    ["budi@contoh.local", "budi@hifa", "admin@example.com"],
)
def test_email_bohongan_diterima_saat_development(email):
    assert validate_email_address(email) == email


@pytest.mark.parametrize("email", ["", "budi", "budi@", "@hifa", "bu di@hifa"])
def test_format_email_salah_ditolak_saat_development(email):
    with pytest.raises(ValidationError):
        validate_email_address(email)


@override_settings(ALLOW_FAKE_EMAILS=False)
def test_fake_email_ditolak_saat_allow_fake_nonaktif():
    with pytest.raises(ValidationError):
        validate_email_address("budi@hifa")


def test_email_valid_tetap_diterima_saat_allow_fake_nonaktif():
    with override_settings(ALLOW_FAKE_EMAILS=False):
        assert validate_email_address("budi@example.com") == "budi@example.com"
