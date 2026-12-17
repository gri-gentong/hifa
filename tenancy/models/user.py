from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models

from ..validators import validate_email_address


class UserManager(BaseUserManager):
    """Manager pengguna dengan email sebagai identitas login tunggal."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Email wajib diisi.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser wajib is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser wajib is_superuser=True.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Pengguna Hifa; login memakai email, bukan username."""

    username = None
    email = models.CharField(
        "email", max_length=254, unique=True, validators=[validate_email_address]
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "Pengguna"
        verbose_name_plural = "Pengguna"

    def __str__(self):
        return self.email
