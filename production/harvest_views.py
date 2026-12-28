"""View catatan panen jamur segar tenant."""

from functools import wraps

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from tenancy.access import (
    is_tenant_manager,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership, Tenant
from tenancy.services import feature_enabled

from .harvest_forms import HarvestRecordForm
from .models import HarvestRecord


def harvest_required(view_func):
    """Wajib login, anggota tenant aktif, dan fitur Catatan Panen aktif."""

    @wraps(view_func)
    @tenant_access_required
    def wrapped(request, *args, **kwargs):
        if not feature_enabled(request.tenant, "mushroom-harvest"):
            return HttpResponseForbidden(
                "Fitur Catatan Panen belum aktif untuk tenant ini."
            )
        return view_func(request, *args, **kwargs)

    return wrapped


def harvest_write_required(view_func):
    """Aksi tulis panen hanya untuk owner, admin, atau manajer tenant."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        guarded = harvest_required(
            tenant_roles_required(
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )(view_func)
        )
        return guarded(request, *args, **kwargs)

    return wrapped


def _harvest_context(
    request,
    *,
    form=None,
    record=None,
    is_update=False,
    page_title="Catatan Panen",
):
    tenant = request.tenant
    query = (
        HarvestRecord.objects.filter(tenant=tenant)
        .select_related("variety", "recorded_by")
        .order_by("-harvest_date", "-id")
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(variety__name__icontains=search)
            | Q(grade__icontains=search)
            | Q(notes__icontains=search)
        )
    page_obj = Paginator(query, 12).get_page(request.GET.get("page"))
    total_quantity = (
        HarvestRecord.objects.filter(tenant=tenant).aggregate(
            total=Sum("quantity_kg")
        )["total"]
        or 0
    )
    return {
        "page_title": page_title,
        "records": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "total_records": page_obj.paginator.count,
        "total_quantity_kg": total_quantity,
        "can_manage": is_tenant_manager(request.user, tenant),
        "form": form,
        "record": record,
        "is_update": is_update,
    }


@harvest_required
def harvest_list(request):
    return render(request, "production/harvest_list.html", _harvest_context(request))


@harvest_write_required
def harvest_create(request):
    tenant = request.tenant
    if request.method == "POST":
        form = HarvestRecordForm(request.POST, tenant=tenant)
        if form.is_valid():
            record = form.save(commit=False)
            record.tenant = tenant
            record.recorded_by = request.user
            record.save()
            messages.success(request, "Catatan panen berhasil dicatat.")
            return redirect("production-harvest-list")
        messages.error(
            request,
            "Catatan panen belum tersimpan. Periksa kembali data pada formulir.",
        )
    else:
        form = HarvestRecordForm(tenant=tenant)
    return render(
        request,
        "production/harvest_form.html",
        _harvest_context(request, form=form, page_title="Catat Panen"),
    )


@harvest_write_required
def harvest_update(request, pk):
    tenant = request.tenant
    if request.method == "POST":
        with transaction.atomic():
            Tenant.objects.select_for_update(of=("self",)).get(pk=tenant.pk)
            record = get_object_or_404(
                HarvestRecord.objects.select_for_update(of=("self",)),
                pk=pk,
                tenant=tenant,
            )
            form = HarvestRecordForm(request.POST, tenant=tenant, instance=record)
            if form.is_valid():
                updated = form.save(commit=False)
                updated.tenant = tenant
                updated.save()
                messages.success(request, "Catatan panen berhasil diperbarui.")
                return redirect("production-harvest-list")
        messages.error(
            request,
            "Catatan panen belum diperbarui. Periksa kembali data pada formulir.",
        )
    else:
        record = get_object_or_404(
            HarvestRecord.objects.select_related("variety"), pk=pk, tenant=tenant
        )
        form = HarvestRecordForm(tenant=tenant, instance=record)
    return render(
        request,
        "production/harvest_form.html",
        _harvest_context(
            request,
            form=form,
            record=record,
            is_update=True,
            page_title="Ubah Catatan Panen",
        ),
    )
