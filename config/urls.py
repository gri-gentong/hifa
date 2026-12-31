from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from tenancy import views as tenancy_views

from .views import health

urlpatterns = [
    path("", tenancy_views.landing, name="home"),
    path("accounts/", include("tenancy.accounts_urls")),
    path("health/", health, name="health"),
    path("api/v1/", include("api.urls")),
    path("inventory/", include("inventory.urls")),
    path("harga/", include("pricing.urls")),
    path("produksi/", include("production.urls")),
    path("finance/", include("finance.urls")),
    path("penjualan/", include("sales.urls")),
    path("laporan/", include("reporting.urls")),
    path("portal/", include("portal.urls")),
    path("hr/", include("hr.urls")),
    path("iot/", include("iot.urls")),
    path("", include("tenancy.urls")),
]

if settings.DJANGO_ADMIN_ENABLED:
    urlpatterns.insert(0, path("django-admin/", admin.site.urls))
