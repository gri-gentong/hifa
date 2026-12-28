from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from tenancy.forms import AddonGrantForm, SubscriptionForm
from tenancy.models import Plan, Subscription, TenantFeatureAddon
from tenancy.services import ADDON_STATUS_LABELS, addon_status

pytestmark = pytest.mark.django_db


def _local_datetime(year, month, day, hour=0, minute=0, second=0):
    return timezone.make_aware(
        datetime(year, month, day, hour, minute, second), timezone.get_current_timezone()
    )


def test_subscription_form_initial_dari_langganan_terbuka_atau_terbaru(tenant, plan):
    subscription = tenant.current_subscription
    subscription.expires_at = _local_datetime(2027, 1, 31, 23, 59, 59)
    subscription.auto_renew = True
    subscription.save(update_fields=["expires_at", "auto_renew"])

    form = SubscriptionForm(subscription=tenant.latest_subscription)
    assert form.initial["plan"] == plan.pk
    assert form.initial["status"] == Subscription.Status.ACTIVE
    assert form.initial["expires_at"] == date(2027, 1, 31)
    assert form.initial["auto_renew"] is True

    Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.CANCELLED,
        started_at=timezone.now() + timedelta(days=1),
    )
    form = SubscriptionForm(subscription=tenant.latest_subscription)
    assert form.initial["status"] == Subscription.Status.ACTIVE
    assert form.initial["expires_at"] == date(2027, 1, 31)

    kosong = SubscriptionForm()
    assert kosong.initial.get("plan") in (None, "")
    assert kosong.initial["status"] == Subscription.Status.ACTIVE


def test_subscription_form_menyimpan_tanggal_akhir_hari_lokal_dan_auto_renew(tenant, plan):
    form = SubscriptionForm(
        {"plan": plan.pk, "status": "active", "expires_at": "2027-01-15", "auto_renew": "on"}
    )
    assert form.is_valid(), form.errors
    expiry = form.cleaned_data["expires_at"]
    assert timezone.is_aware(expiry)
    assert timezone.localtime(expiry).date() == date(2027, 1, 15)
    assert timezone.localtime(expiry).time() == time(23, 59, 59)
    assert form.cleaned_data["auto_renew"] is True

    no_renew = SubscriptionForm({"plan": plan.pk, "status": "active", "expires_at": ""})
    assert no_renew.is_valid(), no_renew.errors
    assert no_renew.cleaned_data["auto_renew"] is False
    assert no_renew.cleaned_data["expires_at"] is None


def test_subscription_form_validasi_kedaluwarsa_lokal_dan_batas_mulai(tenant, plan):
    subscription = tenant.current_subscription
    subscription.started_at = timezone.now() - timedelta(days=10)
    subscription.save(update_fields=["started_at"])
    yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()

    past_open = SubscriptionForm(
        {"plan": plan.pk, "status": "active", "expires_at": yesterday},
        subscription=subscription,
    )
    assert not past_open.is_valid()
    assert "sebelum hari ini" in str(past_open.errors["expires_at"])

    before_start = SubscriptionForm(
        {
            "plan": plan.pk,
            "status": "expired",
            "expires_at": (timezone.localdate() - timedelta(days=12)).isoformat(),
        },
        subscription=subscription,
    )
    assert not before_start.is_valid()
    assert "tidak boleh mendahului tanggal mulai" in str(before_start.errors["expires_at"])

    basic = Plan.objects.create(code="basic", name="Basic", max_users=2)
    new_row_before_today = SubscriptionForm(
        {"plan": basic.pk, "status": "expired", "expires_at": yesterday},
        subscription=subscription,
    )
    assert not new_row_before_today.is_valid()
    assert "tidak boleh mendahului tanggal mulai" in str(
        new_row_before_today.errors["expires_at"]
    )

    today_same_plan = SubscriptionForm(
        {"plan": plan.pk, "status": "active", "expires_at": timezone.localdate().isoformat()},
        subscription=subscription,
    )
    assert today_same_plan.is_valid(), today_same_plan.errors

    start_date = timezone.localtime(subscription.started_at).date()
    same_start_day = SubscriptionForm(
        {"plan": plan.pk, "status": "expired", "expires_at": start_date.isoformat()},
        subscription=subscription,
    )
    assert same_start_day.is_valid(), same_start_day.errors


def test_subscription_form_menolak_status_tidak_valid_dan_plan_nonaktif(tenant, plan):
    plan.is_active = False
    plan.save(update_fields=["is_active"])
    inactive_plan = SubscriptionForm({"plan": plan.pk, "status": "active"})
    assert not inactive_plan.is_valid()
    assert "plan" in inactive_plan.errors

    invalid_status = SubscriptionForm({"plan": "", "status": "tidak-ada"})
    assert not invalid_status.is_valid()
    assert "status" in invalid_status.errors


def test_addon_grant_form_initial_dari_grant_atau_default(tenant, features):
    grant = TenantFeatureAddon.objects.create(
        tenant=tenant,
        feature=features["iot"],
        is_enabled=True,
        starts_at=_local_datetime(2027, 1, 5),
        ends_at=_local_datetime(2027, 1, 20, 23, 59, 59),
        price=Decimal("25000"),
    )
    form = AddonGrantForm(grant=grant)
    assert form.initial["starts_at"] == date(2027, 1, 5)
    assert form.initial["ends_at"] == date(2027, 1, 20)
    assert form.initial["is_enabled"] is True
    assert Decimal(form.initial["price"]) == Decimal("25000")

    default = AddonGrantForm()
    assert default.initial["starts_at"] == timezone.localdate()
    assert default.initial["is_enabled"] is True
    assert Decimal(default.initial["price"]) == Decimal("0")


def test_addon_grant_form_mengonversi_tanggal_dan_menyimpan_harga(tenant, features):
    form = AddonGrantForm(
        {
            "is_enabled": "on",
            "starts_at": "2027-01-01",
            "ends_at": "2027-01-31",
            "price": "15000.50",
        }
    )
    assert form.is_valid(), form.errors
    start = timezone.localtime(form.cleaned_data["starts_at"])
    end = timezone.localtime(form.cleaned_data["ends_at"])
    assert (start.date(), start.time()) == (date(2027, 1, 1), time(0, 0, 0))
    assert (end.date(), end.time()) == (date(2027, 1, 31), time(23, 59, 59))
    assert form.cleaned_data["price"] == Decimal("15000.50")
    assert form.cleaned_data["is_enabled"] is True

    disabled = AddonGrantForm(
        {"starts_at": "2027-01-01", "ends_at": "", "price": "0"}
    )
    assert disabled.is_valid(), disabled.errors
    assert disabled.cleaned_data["is_enabled"] is False
    assert disabled.cleaned_data["ends_at"] is None


def test_addon_grant_form_menolak_rentang_terbalik_dan_tanggal_mulai_wajib():
    reversed_range = AddonGrantForm(
        {"is_enabled": "on", "starts_at": "2027-02-01", "ends_at": "2027-01-31", "price": "1000"}
    )
    assert not reversed_range.is_valid()
    assert "Tanggal berakhir tidak boleh mendahului tanggal mulai." in str(
        reversed_range.errors["ends_at"]
    )

    same_day = AddonGrantForm(
        {"starts_at": "2027-02-01", "ends_at": "2027-02-01", "price": "0"}
    )
    assert same_day.is_valid(), same_day.errors

    missing_start = AddonGrantForm({"price": "0"})
    assert not missing_start.is_valid()
    assert "starts_at" in missing_start.errors


def test_addon_status_klasifikasi_aktif_terjadwal_kedaluwarsa_nonaktif():
    now = timezone.now()
    assert addon_status(None, now) == "inactive"
    assert addon_status(SimpleNamespace(is_enabled=False), now) == "inactive"
    assert addon_status(
        SimpleNamespace(is_enabled=True, starts_at=now - timedelta(hours=1), ends_at=None), now
    ) == "active"
    assert addon_status(
        SimpleNamespace(
            is_enabled=True,
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
        ),
        now,
    ) == "active"
    assert addon_status(
        SimpleNamespace(is_enabled=True, starts_at=now + timedelta(hours=1), ends_at=None), now
    ) == "scheduled"
    assert addon_status(
        SimpleNamespace(
            is_enabled=True,
            starts_at=now - timedelta(hours=2),
            ends_at=now - timedelta(hours=1),
        ),
        now,
    ) == "expired"
    assert ADDON_STATUS_LABELS == {
        "active": "Aktif",
        "scheduled": "Terjadwal",
        "expired": "Kedaluwarsa",
        "inactive": "Nonaktif",
    }
