"""Validasi email Hifa.

Di development, alamat email bohongan (mis. `budi@hifa`, `budi@contoh.local`)
diizinkan lewat ALLOW_FAKE_EMAILS supaya pendaftaran dan verifikasi mudah diuji.
Di produksi validasi selalu memakai EmailValidator bawaan Django.
"""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator

_FAKE_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+$")


def validate_email_address(value):
    value = (value or "").strip()
    if settings.ALLOW_FAKE_EMAILS:
        if not _FAKE_EMAIL_PATTERN.match(value):
            raise ValidationError("Format email tidak valid.", code="invalid")
        return value
    EmailValidator(message="Format email tidak valid.")(value)
    return value
