from django.urls import path

from . import views

urlpatterns = [
    path("", views.material_list, name="material-list"),
    path("material/baru/", views.material_create, name="material-create"),
    path("material/ekspor/", views.material_export, name="material-export"),
    path("material/impor/", views.material_import, name="material-import"),
    path(
        "material/impor/template/",
        views.material_import_template,
        name="material-import-template",
    ),
    path(
        "material/impor/konfirmasi/",
        views.material_import_confirm,
        name="material-import-confirm",
    ),
    path(
        "material/impor/laporan-error/",
        views.material_import_error,
        name="material-import-error",
    ),
    path("material/<int:material_id>/ubah/", views.material_edit, name="material-edit"),
    path(
        "material/<int:material_id>/koreksi-harga/",
        views.material_price_correction,
        name="material-price-correction",
    ),
    path("mutasi/", views.material_movement, name="material-movement"),
    path("pemasok/", views.supplier_list, name="supplier-list"),
    path("pemasok/baru/", views.supplier_create, name="supplier-create"),
    path("pemasok/<int:supplier_id>/ubah/", views.supplier_edit, name="supplier-edit"),
    path("pembelian/", views.material_purchases, name="material-purchases"),
    path(
        "pembelian/baru/",
        views.material_purchase_create,
        name="material-purchase-create",
    ),
    path(
        "pembelian/<int:purchase_id>/",
        views.material_purchase_detail,
        name="material-purchase-detail",
    ),
    path(
        "pembelian/<int:purchase_id>/terima/",
        views.material_purchase_receive,
        name="material-purchase-receive",
    ),
    path("pembelian/bayar/", views.material_purchase_pay, name="material-purchase-pay"),
    path(
        "pembelian/<int:purchase_id>/hapus/",
        views.material_purchase_delete,
        name="material-purchase-delete",
    ),
]
