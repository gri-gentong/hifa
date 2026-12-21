from django.urls import path

from . import views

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
    path("jenis-jamur/", views.variety_list, name="production-variety-list"),
    path(
        "jenis-jamur/baru/",
        views.variety_create,
        name="production-variety-create",
    ),
    path(
        "jenis-jamur/<int:variety_id>/ubah/",
        views.variety_edit,
        name="production-variety-edit",
    ),
]
