"""View HTML modul IoT: manajemen perangkat (halaman lain masih placeholder)."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from tenancy.access import tenant_role

from .access import IOT_DEVICE_ROLES, IOT_MANAGER_ROLES, iot_roles_required
from .device_auth import generate_device_token
from .forms import DeviceForm
from .models import IoTDevice

PAGE_SIZE = 25


def _base_context(request, *, page_title):
    role = tenant_role(request.user, request.tenant)
    return {
        "page_title": page_title,
        "module": "iot",
        "is_device_manager": (
            getattr(request.user, "is_superuser", False)
            or role in IOT_DEVICE_ROLES
        ),
    }


def _paginate(items, request, *, page_size=PAGE_SIZE):
    return Paginator(items, page_size).get_page(request.GET.get("page"))


# ---------- placeholder ----------


def iot_dashboard(request):
    return HttpResponse("", status=200)


def iot_kumbung_list(request):
    return HttpResponse("", status=200)


def iot_command_list(request):
    return HttpResponse("", status=200)


# ---------- perangkat ----------


@iot_roles_required(*IOT_MANAGER_ROLES)
@require_GET
def iot_device_list(request):
    tenant = request.tenant
    devices = (
        IoTDevice.objects.filter(tenant=tenant)
        .select_related("kumbung")
        .order_by("name", "id")
    )
    page_obj = _paginate(devices, request)
    return render(
        request,
        "iot/device_list.html",
        {
            **_base_context(request, page_title="Perangkat"),
            "devices": list(page_obj.object_list),
            "page_obj": page_obj,
        },
    )


def _device_detail_context(request, device, *, new_token=None):
    return {
        **_base_context(request, page_title=device.name),
        "device": device,
        "new_token": new_token,
    }


@iot_roles_required(*IOT_DEVICE_ROLES)
def iot_device_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = DeviceForm(request.POST, tenant=tenant)
        if form.is_valid():
            device, raw_token = form.save(user=request.user)
            return render(
                request,
                "iot/device_detail.html",
                _device_detail_context(request, device, new_token=raw_token),
            )
        messages.error(
            request,
            "Perangkat belum tersimpan. Periksa kembali data pada formulir.",
        )
    else:
        form = DeviceForm(tenant=tenant)
    return render(
        request,
        "iot/device_form.html",
        {
            **_base_context(request, page_title="Tambah Perangkat"),
            "form": form,
        },
    )


@iot_roles_required(*IOT_MANAGER_ROLES)
def iot_device_detail(request, pk):
    tenant = request.tenant
    device = get_object_or_404(IoTDevice, pk=pk, tenant=tenant)
    return render(
        request,
        "iot/device_detail.html",
        _device_detail_context(request, device),
    )


@iot_roles_required(*IOT_DEVICE_ROLES)
@require_POST
def iot_device_rotate_token(request, pk):
    tenant = request.tenant
    device = get_object_or_404(IoTDevice, pk=pk, tenant=tenant)
    raw_token, token_hash, token_last4 = generate_device_token()
    device.token_hash = token_hash
    device.token_last4 = token_last4
    device.save(update_fields=["token_hash", "token_last4", "updated_at"])
    messages.success(request, "Token perangkat berhasil diperbarui.")
    return render(
        request,
        "iot/device_detail.html",
        _device_detail_context(request, device, new_token=raw_token),
    )


@iot_roles_required(*IOT_DEVICE_ROLES)
@require_POST
def iot_device_toggle(request, pk):
    tenant = request.tenant
    device = get_object_or_404(IoTDevice, pk=pk, tenant=tenant)
    if not device.is_active and device.is_controller:
        conflict = IoTDevice.objects.filter(
            tenant=tenant,
            kumbung=device.kumbung,
            is_active=True,
            is_controller=True,
        )
        if conflict.exclude(pk=device.pk).exists():
            messages.error(
                request,
                "Maksimal satu perangkat pengendali aktif per Kumbung.",
            )
            return redirect("iot-device-detail", pk=device.pk)
    device.is_active = not device.is_active
    device.save(update_fields=["is_active", "updated_at"])
    if device.is_active:
        messages.success(request, "Perangkat berhasil diaktifkan.")
    else:
        messages.success(request, "Perangkat berhasil dinonaktifkan.")
    return redirect("iot-device-detail", pk=device.pk)
