from django.urls import path
from django.views.generic import RedirectView

from . import harvest_views, views, workflow_views

urlpatterns = [
    path("", views.production_dashboard, name="production-dashboard"),
    path("mixing/", views.mixing_list, name="production-mixing"),
    path("mixing/baru/", views.mixing_create, name="production-mixing-create"),
    path(
        "mixing/resep/baru/",
        views.mixing_recipe_create,
        name="production-mixing-recipe-create",
    ),
    path(
        "mixing/resep/<int:recipe_id>/status/",
        views.mixing_recipe_toggle,
        name="production-mixing-recipe-toggle",
    ),
    path("logging/", views.logging_list, name="production-logging"),
    path("logging/baru/", views.logging_create, name="production-logging-create"),
    path(
        "sterilisasi/",
        views.sterilization_list,
        name="production-sterilization",
    ),
    path(
        "sterilisasi/baru/",
        views.sterilization_create,
        name="production-sterilization-create",
    ),
    path("inokulasi/", views.inoculation_list, name="production-inoculation"),
    path(
        "inokulasi/baru/",
        views.inoculation_create,
        name="production-inoculation-create",
    ),
    path(
        "panen/",
        harvest_views.harvest_list,
        name="production-harvest-list",
    ),
    path(
        "panen/baru/",
        harvest_views.harvest_create,
        name="production-harvest-create",
    ),
    path(
        "panen/<int:pk>/ubah/",
        harvest_views.harvest_update,
        name="production-harvest-update",
    ),
    path("inkubasi/rak/", workflow_views.incubation_rack_list, name="production-incubation-racks"),
    path(
        "inkubasi/rak/baru/", workflow_views.incubation_rack_create,
        name="production-incubation-rack-create",
    ),
    path(
        "inkubasi/rak/<uuid:qr_code>/", workflow_views.incubation_rack_detail,
        name="production-incubation-rack-detail",
    ),
    path(
        "inkubasi/rak/<uuid:qr_code>/qr.svg", workflow_views.incubation_rack_qr,
        name="production-incubation-rack-qr",
    ),
    path("inkubasi/penempatan/", workflow_views.incubation_place, name="production-incubation-place"),
    path(
        "inkubasi/lot/<int:lot_id>/reject/", workflow_views.incubation_reject,
        name="production-incubation-reject",
    ),
    path(
        "inkubasi/lot/<int:lot_id>/selesai/", workflow_views.incubation_complete,
        name="production-incubation-complete",
    ),
    path(
        "inkubasi/lot/<int:lot_id>/transfer/", workflow_views.incubation_transfer,
        name="production-incubation-transfer",
    ),
    path("kumbung/", workflow_views.kumbung_list, name="production-kumbung-list"),
    path("kumbung/baru/", workflow_views.kumbung_create, name="production-kumbung-create"),
    path(
        "kumbung/<int:kumbung_id>/rak/baru/", workflow_views.kumbung_rack_create,
        name="production-kumbung-rack-create",
    ),
    path(
        "kumbung/rak/<uuid:qr_code>/", workflow_views.kumbung_rack_detail,
        name="production-kumbung-rack-detail",
    ),
    path(
        "kumbung/rak/<uuid:qr_code>/qr.svg", workflow_views.kumbung_rack_qr,
        name="production-kumbung-rack-qr",
    ),
    path(
        "kumbung/rak/<uuid:qr_code>/panen/", workflow_views.kumbung_harvest,
        name="production-kumbung-harvest",
    ),
    path(
        "kumbung/lot/<int:rack_lot_id>/afkir/", workflow_views.kumbung_afkir,
        name="production-kumbung-afkir",
    ),
    path("overhead/", views.production_overhead, name="production-overhead"),
    path(
        "overhead/tutup/",
        views.production_overhead_close,
        name="production-overhead-close",
    ),
    path("bibit/", views.production_bibit_list, name="production-bibit"),
    path(
        "bibit/resep/baru/",
        views.production_bibit_recipe_create,
        name="production-bibit-recipe-create",
    ),
    path(
        "bibit/resep/<int:recipe_id>/status/",
        views.production_bibit_recipe_toggle,
        name="production-bibit-recipe-toggle",
    ),
    path(
        "bibit/baru/",
        views.production_bibit_create,
        name="production-bibit-create",
    ),
    path(
        "bibit/<int:batch_id>/ubah/",
        views.production_bibit_edit,
        name="production-bibit-edit",
    ),
    path(
        "bibit/<int:batch_id>/hapus/",
        views.production_bibit_delete,
        name="production-bibit-delete",
    ),
    path(
        "bibit/<int:batch_id>/mulai/",
        views.production_bibit_start,
        name="production-bibit-start",
    ),
    path(
        "bibit/<int:batch_id>/selesai/",
        views.production_bibit_complete,
        name="production-bibit-complete",
    ),
    path(
        "bibit/<int:batch_id>/reject/",
        views.production_bibit_reject,
        name="production-bibit-reject",
    ),
    path(
        "bibit/<int:batch_id>/batal/",
        views.production_bibit_cancel,
        name="production-bibit-cancel",
    ),
    path("resep-bahan/", views.stage_recipes, name="production-stage-recipes"),
    path(
        "resep-bahan/<str:stage>/baru/",
        views.stage_recipe_form,
        name="production-stage-recipe-create",
    ),
    path(
        "resep-bahan/<str:stage>/versi-baru/<int:recipe_id>/",
        views.stage_recipe_form,
        name="production-stage-recipe-version",
    ),
    path(
        "resep-bahan/<str:stage>/<int:recipe_id>/toggle/",
        views.stage_recipe_toggle,
        name="production-stage-recipe-toggle",
    ),
    path(
        "jenis-jamur/",
        RedirectView.as_view(pattern_name="business-settings", permanent=False),
    ),
    path(
        "jenis-jamur/baru/",
        RedirectView.as_view(pattern_name="business-variety-create", permanent=False),
    ),
    path(
        "jenis-jamur/<int:variety_id>/ubah/",
        RedirectView.as_view(pattern_name="business-variety-edit", permanent=False),
    ),
]
