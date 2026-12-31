from django.urls import path

from . import views

urlpatterns = [
    path("", views.iot_dashboard, name="iot-dashboard"),
    path("perangkat/", views.iot_device_list, name="iot-device-list"),
    path(
        "perangkat/baru/",
        views.iot_device_create,
        name="iot-device-create",
    ),
    path(
        "perangkat/<int:pk>/",
        views.iot_device_detail,
        name="iot-device-detail",
    ),
    path(
        "perangkat/<int:pk>/rotasi-token/",
        views.iot_device_rotate_token,
        name="iot-device-rotate-token",
    ),
    path(
        "perangkat/<int:pk>/toggle/",
        views.iot_device_toggle,
        name="iot-device-toggle",
    ),
    path("kumbung/", views.iot_kumbung_list, name="iot-kumbung-list"),
    path(
        "kumbung/<int:pk>/",
        views.iot_kumbung_detail,
        name="iot-kumbung-detail",
    ),
    path(
        "kumbung/<int:pk>/ambang/",
        views.iot_kumbung_threshold,
        name="iot-kumbung-threshold",
    ),
    path(
        "kumbung/<int:pk>/jadwal/baru/",
        views.iot_schedule_create,
        name="iot-schedule-create",
    ),
    path(
        "kumbung/<int:pk>/jadwal/<int:schedule_id>/ubah/",
        views.iot_schedule_update,
        name="iot-schedule-update",
    ),
    path(
        "kumbung/<int:pk>/kontrol/",
        views.iot_control,
        name="iot-control",
    ),
    path("perintah/", views.iot_command_list, name="iot-command-list"),
    path("alert/<int:pk>/ack/", views.iot_alert_ack, name="iot-alert-ack"),
]
