from django.urls import path

from . import views

urlpatterns = [
    path("", views.sales_dashboard, name="sales-dashboard"),
    path("pelanggan/", views.sales_customer_list, name="sales-customer-list"),
    path(
        "pelanggan/baru/",
        views.sales_customer_create,
        name="sales-customer-create",
    ),
    path(
        "pelanggan/<int:pk>/ubah/",
        views.sales_customer_update,
        name="sales-customer-update",
    ),
    path("harga/", views.sales_price_list, name="sales-price-list"),
    path("harga/baru/", views.sales_price_create, name="sales-price-create"),
    path("pesanan/", views.sales_order_list, name="sales-order-list"),
    path("pesanan/baru/", views.sales_order_create, name="sales-order-create"),
    path(
        "pesanan/<int:pk>/",
        views.sales_order_detail,
        name="sales-order-detail",
    ),
    path(
        "pesanan/<int:pk>/konfirmasi/",
        views.sales_order_confirm,
        name="sales-order-confirm",
    ),
    path(
        "pesanan/<int:pk>/cadangkan/",
        views.sales_order_reserve,
        name="sales-order-reserve",
    ),
    path(
        "pesanan/<int:pk>/tolak/",
        views.sales_order_reject,
        name="sales-order-reject",
    ),
    path(
        "pesanan/<int:pk>/batal/",
        views.sales_order_cancel,
        name="sales-order-cancel",
    ),
    path(
        "pesanan/<int:pk>/penuhi/",
        views.sales_order_fulfill,
        name="sales-order-fulfill",
    ),
    path("tagihan/", views.sales_invoice_list, name="sales-invoice-list"),
    path(
        "tagihan/<int:pk>/",
        views.sales_invoice_detail,
        name="sales-invoice-detail",
    ),
    path(
        "tagihan/<int:pk>/bayar/",
        views.sales_payment_create,
        name="sales-payment-create",
    ),
    path("piutang/", views.sales_receivable_list, name="sales-receivable-list"),
]
