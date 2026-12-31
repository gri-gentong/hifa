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
    path("perintah/", views.iot_command_list, name="iot-command-list"),
]
