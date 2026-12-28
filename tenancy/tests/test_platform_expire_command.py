from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from tenancy.models import Subscription, TenantAuditLog

pytestmark = pytest.mark.django_db


def test_command_menandai_langganan_kedaluwarsa_dan_idempoten(tenant, plan):
    subscription = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=timezone.now() - timedelta(hours=1),
    )
    output = StringIO()

    call_command("expire_subscriptions", stdout=output)

    assert output.getvalue() == "1 langganan ditandai kedaluwarsa.\n"
    subscription.refresh_from_db()
    assert subscription.status == Subscription.Status.EXPIRED
    assert TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="tenancy.subscription",
        object_id=str(subscription.pk),
        after__status=Subscription.Status.EXPIRED,
    ).exists()

    repeated_output = StringIO()
    call_command("expire_subscriptions", stdout=repeated_output)
    assert repeated_output.getvalue() == "0 langganan ditandai kedaluwarsa.\n"


def test_command_dry_run_tidak_mengubah_data(tenant, plan):
    subscription = Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        status=Subscription.Status.ACTIVE,
        expires_at=timezone.now() - timedelta(hours=1),
    )
    output = StringIO()

    call_command("expire_subscriptions", "--dry-run", stdout=output)

    assert output.getvalue() == "1 langganan akan ditandai kedaluwarsa.\n"
    subscription.refresh_from_db()
    assert subscription.status == Subscription.Status.ACTIVE
    assert not TenantAuditLog.objects.filter(
        object_type="tenancy.subscription",
        object_id=str(subscription.pk),
        after__status=Subscription.Status.EXPIRED,
    ).exists()
