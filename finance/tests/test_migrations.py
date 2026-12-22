import importlib
from datetime import date
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection

from finance.models import Account, AccountMapping, FinanceSetting
from finance.services import ensure_ledger
from tenancy.models import Tenant

pytestmark = pytest.mark.django_db


def _backfill_wip_bibit():
    module = importlib.import_module(
        "finance.migrations.0003_alter_accountmapping_key_and_more"
    )
    module.backfill_wip_bibit(apps, SimpleNamespace(connection=connection))


def test_backfill_migrasi_menyiapkan_akun_dan_mapping_wip_bibit(tenant, owner):
    ensure_ledger(tenant, user=owner)
    FinanceSetting.objects.filter(tenant=tenant).update(
        finance_start_date=date(2025, 6, 1)
    )
    AccountMapping.objects.filter(tenant=tenant, key="WIP_BIBIT").delete()
    Account.objects.filter(tenant=tenant, code="1311").delete()
    Account.objects.filter(tenant=tenant, code="6180").update(
        name="Beban Lain-lain"
    )

    other = Tenant.objects.create(
        name="Tanpa Buku Besar", slug="tanpa-buku-besar", status=Tenant.Status.ACTIVE
    )
    _backfill_wip_bibit()
    _backfill_wip_bibit()

    wip = Account.objects.get(tenant=tenant, code="1311")
    assert wip.name == "WIP Bibit"
    assert wip.account_type == Account.Type.ASSET
    assert wip.normal_balance == Account.NormalBalance.DEBIT
    assert wip.report_group == Account.ReportGroup.CURRENT_ASSET
    assert wip.parent.code == "1000"
    assert wip.is_postable is True
    assert wip.is_cash_account is False
    assert wip.is_active is True

    mapping = AccountMapping.objects.get(tenant=tenant, key="WIP_BIBIT")
    assert mapping.account_id == wip.pk
    assert mapping.effective_from == date(2025, 1, 1)

    expense = Account.objects.get(tenant=tenant, code="6180")
    assert expense.name == "Beban write-off / kerugian produksi"
    assert not Account.objects.filter(tenant=other, code="1311").exists()
    assert not AccountMapping.objects.filter(tenant=other, key="WIP_BIBIT").exists()
