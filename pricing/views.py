"""View generik riwayat harga dan pencatatan perubahan harga pasar."""

from datetime import datetime, time

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.utils import timezone

from core.angka import format_rupiah
from tenancy.access import (
    is_tenant_manager,
    tenant_access_required,
    tenant_roles_required,
)
from tenancy.models import Membership
from tenancy.services import feature_enabled

from .forms import MarketPriceForm
from .models import PriceSnapshot
from .registry import adapter_by_key
from .services import price_history, record_market_price_change


def _resolve_subject(request, app_label, model_name, object_id):
    adapter = adapter_by_key(f"{app_label}.{model_name}")
    if adapter is None:
        raise Http404("Subjek harga tidak dikenal.")
    if not feature_enabled(request.tenant, adapter.feature_code):
        return None, None, HttpResponseForbidden(
            "Modul untuk subjek harga ini belum aktif untuk tenant ini."
        )
    model = None
    for candidate in request.tenant._meta.apps.get_models():
        if (
            candidate._meta.app_label == app_label
            and candidate._meta.model_name == model_name
        ):
            model = candidate
            break
    if model is None:
        raise Http404("Subjek harga tidak dikenal.")
    subject = model.objects.filter(pk=object_id, tenant=request.tenant).first()
    if subject is None:
        raise Http404("Subjek harga tidak ditemukan.")
    return adapter, subject, None


def _module_context(request):
    from production.views import STAGE_FEATURES

    return {
        "production_features": {
            stage: feature_enabled(request.tenant, code)
            for stage, code in STAGE_FEATURES.items()
        },
        "can_manage": is_tenant_manager(request.user, request.tenant),
    }


def _aware_on_date(date_value):
    now = timezone.localtime(timezone.now())
    if date_value == now.date():
        return timezone.now()
    return timezone.make_aware(datetime.combine(date_value, time(12, 0)))


@tenant_access_required
def price_history_view(request, app_label, model_name, object_id):
    adapter, subject, error = _resolve_subject(
        request, app_label, model_name, object_id
    )
    if error is not None:
        return error
    queryset = price_history(subject, tenant=request.tenant)
    event_filter = request.GET.get("event", "")
    if event_filter in PriceSnapshot.EventType.values:
        queryset = queryset.filter(event_type=event_filter)
    else:
        event_filter = ""
    role_filter = request.GET.get("peran", "")
    if role_filter in PriceSnapshot.PriceRole.values:
        queryset = queryset.filter(price_role=role_filter)
    else:
        role_filter = ""
    page_obj = Paginator(queryset, 20).get_page(request.GET.get("page"))
    from .services import latest_price_snapshot

    latest = latest_price_snapshot(subject, tenant=request.tenant)
    market = latest_price_snapshot(
        subject,
        tenant=request.tenant,
        price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
    )
    average, inventory_value = (
        adapter.get_inventory_context(subject)
        if adapter.get_inventory_context is not None
        else (None, None)
    )
    return render(
        request,
        "pricing/history.html",
        {
            **_module_context(request),
            "page_title": f"Riwayat Harga {adapter.get_name(subject)}",
            "adapter": adapter,
            "subject": subject,
            "subject_key": adapter.key,
            "subject_label": adapter.get_name(subject),
            "unit_label": adapter.get_unit_label(subject),
            "adapter_label": adapter.label,
            "subject_app_label": app_label,
            "subject_model_name": model_name,
            "snapshots": page_obj.object_list,
            "page_obj": page_obj,
            "event_filter": event_filter,
            "role_filter": role_filter,
            "event_choices": PriceSnapshot.EventType.choices,
            "role_choices": PriceSnapshot.PriceRole.choices,
            "latest_snapshot": latest,
            "latest_market_price": market.amount if market else None,
            "reference_price": adapter.get_reference_price(subject),
            "average_cost": average,
            "inventory_value": inventory_value,
            "back_url_name": adapter.back_url_name,
            "can_manage": is_tenant_manager(request.user, request.tenant),
        },
    )


def _market_price_form(request, adapter, subject):
    return MarketPriceForm(
        request.POST or None,
        initial={
            "amount": adapter.get_reference_price(subject),
            "effective_date": timezone.localdate(),
        },
    )


@tenant_roles_required(
    Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER
)
def market_price_change(request, app_label, model_name, object_id):
    adapter, subject, error = _resolve_subject(
        request, app_label, model_name, object_id
    )
    if error is not None:
        return error
    form = _market_price_form(request, adapter, subject)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            snapshot = record_market_price_change(
                tenant=request.tenant,
                subject=subject,
                amount=data["amount"],
                reason=data["reason"],
                user=request.user,
                effective_at=_aware_on_date(data["effective_date"]),
            )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                f"Harga pasar {adapter.get_name(subject)} dicatat: "
                f"{format_rupiah(snapshot.previous_amount)} → "
                f"{format_rupiah(snapshot.amount)}. "
                "Nilai persediaan tidak berubah.",
            )
            return redirect(adapter.back_url_name)
    old_price = adapter.get_reference_price(subject)
    return render(
        request,
        "pricing/price_form.html",
        {
            **_module_context(request),
            "page_title": f"Catat Harga Pasar · {adapter.get_name(subject)}",
            "form": form,
            "module": adapter.module,
            "cancel_url": adapter.back_url_name,
            "subject_key": adapter.key,
            "subject_label": adapter.get_name(subject),
            "unit_label": adapter.get_unit_label(subject),
            "preview_mode": "market",
            "preview": {
                "old_price": old_price,
                "unit_label": adapter.get_unit_label(subject),
            },
            "submit_label": "Simpan harga pasar",
            "form_description": (
                "Perubahan harga pasar hanya memperbarui harga acuan dan snapshot "
                "riwayat. Nilai persediaan, biaya rata-rata, dan jurnal tidak berubah."
            ),
        },
    )
