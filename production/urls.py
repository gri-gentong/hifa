from django.urls import path
from django.views.generic import RedirectView

from . import harvest_views, views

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
    path("overhead/", views.production_overhead, name="production-overhead"),
    path(
        "overhead/tutup/",
        views.production_overhead_close,
        name="production-overhead-close",
    ),
    path("bibit/", views.production_bibit_list, name="production-bibit"),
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
        "bibit/<int:batch_id>/batal/",
        views.production_bibit_cancel,
        name="production-bibit-cancel",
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
