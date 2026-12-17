import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def user():
    return User.objects.create_user(email="owner@contoh.local", password="rahasia-kuat-123")


def test_home_dan_health_root(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "Hifa" in home.content.decode()

    health = client.get("/health/")
    assert health.status_code == 200
    assert health.json()["service"] == "hifa"


def test_health_tanpa_autentikasi(client):
    response = client.get("/api/v1/health/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": True}


def test_health_503_saat_database_gagal(client, monkeypatch):
    from api import views

    class BrokenCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args):
            raise RuntimeError("db mati")

    monkeypatch.setattr(views.connection, "cursor", lambda: BrokenCursor())

    response = client.get("/api/v1/health/")

    assert response.status_code == 503
    assert response.json()["status"] == "error"


def test_skema_openapi_tersedia(client):
    response = client.get("/api/v1/schema/")

    assert response.status_code == 200
    assert b"/api/v1/health/" in response.content


def test_dokumentasi_swagger_tersedia(client):
    response = client.get("/api/v1/docs/")

    assert response.status_code == 200


def test_jwt_login_refresh_dan_revoke_dengan_email(client, user):
    token_response = client.post(
        "/api/v1/auth/token/",
        {"email": "owner@contoh.local", "password": "rahasia-kuat-123"},
        format="json",
    )
    assert token_response.status_code == 200, token_response.content
    tokens = token_response.json()
    assert {"access", "refresh"} <= set(tokens)

    refresh_response = client.post(
        "/api/v1/auth/token/refresh/",
        {"refresh": tokens["refresh"]},
        format="json",
    )
    assert refresh_response.status_code == 200
    new_refresh = refresh_response.json()["refresh"]

    revoke_response = client.post(
        "/api/v1/auth/token/revoke/",
        {"refresh": new_refresh},
        format="json",
    )
    assert revoke_response.status_code == 200

    after_revoke = client.post(
        "/api/v1/auth/token/refresh/",
        {"refresh": new_refresh},
        format="json",
    )
    assert after_revoke.status_code == 401


def test_jwt_menolak_kata_sandi_salah(client, user):
    response = client.post(
        "/api/v1/auth/token/",
        {"email": "owner@contoh.local", "password": "salah"},
        format="json",
    )

    assert response.status_code == 401
