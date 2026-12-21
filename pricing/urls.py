from django.urls import path

from . import views

urlpatterns = [
    path(
        "riwayat/<str:app_label>/<str:model_name>/<int:object_id>/",
        views.price_history_view,
        name="pricing-history",
    ),
    path(
        "harga-pasar/<str:app_label>/<str:model_name>/<int:object_id>/",
        views.market_price_change,
        name="pricing-market-price",
    ),
]
