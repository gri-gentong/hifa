"""Route HTML modul HR."""

from django.urls import path

from . import views

urlpatterns = [
    path("", views.hr_dashboard, name="hr-dashboard"),
    path("jadwal-gaji/", views.hr_schedule_list, name="hr-schedule-list"),
    path(
        "jadwal-gaji/baru/",
        views.hr_schedule_create,
        name="hr-schedule-create",
    ),
    path(
        "jadwal-gaji/<int:pk>/ubah/",
        views.hr_schedule_update,
        name="hr-schedule-update",
    ),
    path("pekerja/", views.hr_worker_list, name="hr-worker-list"),
    path("pekerja/baru/", views.hr_worker_create, name="hr-worker-create"),
    path(
        "pekerja/<int:pk>/ubah/",
        views.hr_worker_update,
        name="hr-worker-update",
    ),
    path("perangkat/", views.hr_device_list, name="hr-device-list"),
    path(
        "perangkat/baru/",
        views.hr_device_create,
        name="hr-device-create",
    ),
    path(
        "perangkat/<int:pk>/",
        views.hr_device_detail,
        name="hr-device-detail",
    ),
    path(
        "perangkat/<int:pk>/rotasi-token/",
        views.hr_device_rotate_token,
        name="hr-device-rotate-token",
    ),
    path(
        "perangkat/<int:pk>/toggle/",
        views.hr_device_toggle,
        name="hr-device-toggle",
    ),
    path(
        "perangkat/<int:pk>/identitas/baru/",
        views.hr_device_identity_create,
        name="hr-device-identity-create",
    ),
    path(
        "perangkat/identitas/<int:pk>/toggle/",
        views.hr_device_identity_toggle,
        name="hr-device-identity-toggle",
    ),
    path(
        "komponen-gaji/",
        views.hr_component_settings,
        name="hr-component-settings",
    ),
]