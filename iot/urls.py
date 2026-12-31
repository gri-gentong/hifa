from django.urls import path

from . import views

urlpatterns = [
    path("", views.iot_dashboard, name="iot-dashboard"),
    path("perangkat/", views.iot_device_list, name="iot-device-list"),
    path("kumbung/", views.iot_kumbung_list, name="iot-kumbung-list"),
    path("perintah/", views.iot_command_list, name="iot-command-list"),
]
