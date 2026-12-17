from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from .views import health, home

urlpatterns = [
    path("", home, name="home"),
    path("health/", health, name="health"),
    path("api/v1/", include("api.urls")),
]

if settings.DJANGO_ADMIN_ENABLED:
    urlpatterns.insert(0, path("django-admin/", admin.site.urls))
