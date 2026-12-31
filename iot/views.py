"""View placeholder modul IoT; implementasi nyata ditambahkan pada task berikutnya."""

from django.http import HttpResponse


def iot_dashboard(request):
    return HttpResponse("", status=200)


def iot_device_list(request):
    return HttpResponse("", status=200)


def iot_kumbung_list(request):
    return HttpResponse("", status=200)


def iot_command_list(request):
    return HttpResponse("", status=200)
