from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from inventory.models import Material, MaterialMovement
from inventory.services import ensure_default_units, post_material_movement
from production.models import BibitBatch, BibitProduct, Variety
from production.services import create_bibit_recipe
from tenancy.models import Membership, TenantAuditLog

pytestmark = pytest.mark.django_db


def _variety(tenant, name="Tiram Putih"):
    return Variety.objects.create(
        tenant=tenant, name=name, code=name.lower().replace(" ", "-")
    )


def _stock(tenant, user, material, qty, cost):
    post_material_movement(
        tenant=tenant,
        material_id=material.pk,
        kind=MaterialMovement.Kind.OPENING,
        quantity=Decimal(str(qty)),
        unit_cost=Decimal(str(cost)),
        note="Saldo awal pengujian",
        user=user,
    )



def _recipe(tenant, user):
    unit = ensure_default_units(tenant)["botol"]
    material = Material.objects.create(
        tenant=tenant,
        name="Media Resep Bibit",
        kind=Material.Kind.SUPPORT,
        usage=Material.Usage.BIBIT,
        production_phase=Material.ProductionPhase.MIXING,
        unit=unit,
    )
    _stock(tenant, user, material, "100", "500")
    return create_bibit_recipe(
        tenant=tenant,
        user=user,
        name="Resep Bibit Standar",
        material_lines=[{
            "phase": Material.ProductionPhase.MIXING,
            "material": material,
            "quantity": Decimal("1"),
        }],
    )


def _products(tenant, variety):
    return {
        p.filial: p
        for p in BibitProduct.objects.filter(tenant=tenant, variety=variety)
    }


def test_halaman_produksi_bibit_dan_alur_draft_sampai_selesai_lewat_view(
    client, tenant, owner, make_member
):
    operator = make_member("operator-bibit@hifa", Membership.Role.OPERATOR)
    variety = _variety(tenant)
    recipe = _recipe(tenant, owner)
    products = _products(tenant, variety)
    _stock(tenant, owner, products["F0"].material, "10", "1000")
    _stock(tenant, owner, products["F1"].material, "5", "2000")

    client.force_login(operator)
    response = client.get(reverse("production-bibit"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Produksi Bibit" in html
    assert "Belum ada batch Produksi Bibit" in html
    assert client.get(reverse("production-bibit-create")).status_code == 403
    assert client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F1",
            "source_quantity": "1",
            "bottle_count": "10",
            "note": "",
        },
    ).status_code == 403

    client.force_login(owner)
    # Validasi reject melebihi botol ditolak dan modal tetap terbuka.
    response = client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F0",
            "source_quantity": "1",
            "bottle_count": "10",
            "note": "",
        },
    )
    assert response.status_code == 200
    assert 'data-open-on-load="true"' in response.content.decode()

    response = client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F1",
            "source_quantity": "2",
            "bottle_count": "10",
            "note": "Draft lewat view",
        },
    )
    assert response.status_code == 302
    batch = BibitBatch.objects.get(tenant=tenant)
    assert batch.status == BibitBatch.Status.DRAFT
    assert batch.source_product == products["F0"]
    assert batch.output_product == products["F1"]

    # Draft dapat diubah dan dihapus tanpa menyentuh stok.
    response = client.post(
        reverse("production-bibit-edit", args=[batch.pk]),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F2",
            "source_quantity": "2",
            "bottle_count": "12",
            "note": "Revisi draft",
            "edit-lines-0-phase": "",
            "edit-lines-0-material": "",
            "edit-lines-0-quantity": "",
        },
    )
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.target_filial == "F2"
    assert batch.output_product == products["F2"]
    assert batch.bottle_count == 12
    assert batch.source_quantity == Decimal("2.0000")
    assert products["F0"].material.current_stock == Decimal("10")
    assert products["F1"].material.current_stock == Decimal("5")

    # Mulai berjalan mengonsumsi bibit induk.
    response = client.post(reverse("production-bibit-start", args=[batch.pk]))
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.RUNNING
    batch.source_product.material.refresh_from_db()
    assert batch.source_product.material.current_stock == Decimal("3")

    # Saat berjalan, perubahan bahan/jumlah ditolak.
    response = client.post(
        reverse("production-bibit-edit", args=[batch.pk]),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F2",
            "source_quantity": "2",
            "bottle_count": "99",
            "note": "Tidak boleh",
        },
    )
    assert response.status_code == 200
    assert "terkunci" in response.content.decode()
    batch.refresh_from_db()
    assert batch.bottle_count == 12

    client.post(
        reverse("production-bibit-reject", args=[batch.pk]),
        {"stage": "sterilization", "quantity": "1"},
    )
    client.post(
        reverse("production-bibit-reject", args=[batch.pk]),
        {"stage": "inoculation", "quantity": "1"},
    )
    response = client.post(
        reverse("production-bibit-complete", args=[batch.pk]),
        {"note": "Selesai lewat view", "incubation_end": timezone.localdate().isoformat()},
    )
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.COMPLETED
    assert batch.good_count == 10
    products["F2"].material.refresh_from_db()
    assert products["F2"].material.current_stock == Decimal("10")


def test_pembatalan_bibit_lewat_view_hanya_pengelola_dengan_alasan(
    client, tenant, owner, make_member
):
    operator = make_member("operator-batal@hifa", Membership.Role.OPERATOR)
    manager = make_member("manajer-batal@hifa", Membership.Role.MANAGER)
    variety = _variety(tenant)
    recipe = _recipe(tenant, owner)
    products = _products(tenant, variety)
    _stock(tenant, owner, products["F0"].material, "5", "4000")

    client.force_login(owner)
    client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F1",
            "source_quantity": "1",
            "bottle_count": "5",
            "note": "",
        },
    )
    batch = BibitBatch.objects.get(tenant=tenant)
    assert client.post(reverse("production-bibit-start", args=[batch.pk])).status_code == 302

    client.force_login(operator)
    assert client.post(
        reverse("production-bibit-cancel", args=[batch.pk]), {"reason": "Kontaminasi"}
    ).status_code == 403

    client.force_login(manager)
    response = client.post(
        reverse("production-bibit-cancel", args=[batch.pk]), {"reason": ""}
    )
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.RUNNING

    response = client.post(
        reverse("production-bibit-cancel", args=[batch.pk]),
        {"reason": "Kontaminasi berat"},
        follow=True,
    )
    assert response.status_code == 200
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.CANCELLED
    assert batch.cancel_reason == "Kontaminasi berat"
    assert batch.write_off_value == Decimal("4500.0000")
    assert batch.write_off_journal is not None
    audit = TenantAuditLog.objects.filter(
        tenant_key=tenant.pk,
        object_type="production.bibitbatch",
        object_id=str(batch.pk),
        action=TenantAuditLog.Action.UPDATE,
    ).latest("id")
    assert audit.actor_key == manager.pk
    assert audit.after["status"] == BibitBatch.Status.CANCELLED


def test_produksi_bibit_terisolasi_tenant_dan_feature(client, tenant, owner, other_tenant, features):
    client.force_login(owner)
    variety = _variety(tenant)
    recipe = _recipe(tenant, owner)
    client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F1",
            "source_quantity": "1",
            "bottle_count": "5",
            "note": "",
        },
    )
    batch = BibitBatch.objects.get(tenant=tenant)

    other, other_owner = other_tenant
    client.force_login(other_owner)
    assert client.get(reverse("production-bibit")).status_code == 200
    assert batch.batch_number not in client.get(reverse("production-bibit")).content.decode()
    assert client.get(reverse("production-bibit-edit", args=[batch.pk])).status_code == 404
    assert client.post(reverse("production-bibit-start", args=[batch.pk])).status_code == 302
    batch.refresh_from_db()
    assert batch.status == BibitBatch.Status.DRAFT

    client.force_login(owner)
    features["production-bibit"].is_active = False
    features["production-bibit"].save(update_fields=["is_active"])
    assert client.get(reverse("production-bibit")).status_code == 403
    assert client.post(reverse("production-bibit-start", args=[batch.pk])).status_code == 403


def test_navigasi_produksi_bibit_masuk_tab_produksi_baglog(client, tenant, owner):
    client.force_login(owner)

    bibit_html = client.get(reverse("production-bibit")).content.decode()
    assert 'class="module-tabs"' in bibit_html
    assert "Bibit" in bibit_html

    baglog_html = client.get(reverse("production-dashboard")).content.decode()
    assert 'class="module-tabs"' in baglog_html
    tabs = baglog_html.split('class="module-tabs"', 1)[1].split("</nav>", 1)[0]
    assert "Bibit" in tabs
    assert reverse("production-bibit") in tabs


def test_form_inokulasi_hanya_menawarkan_bibit_f2(client, tenant, owner):
    variety = _variety(tenant)
    products = _products(tenant, variety)
    client.force_login(owner)
    response = client.get(reverse("production-inoculation-create"))
    assert response.status_code == 200
    form = response.context["allocation_form_template"]
    offered = set(form.fields["seed_material"].queryset.values_list("pk", flat=True))
    assert products["F2"].material_id in offered
    assert products["F0"].material_id not in offered
    assert products["F1"].material_id not in offered


def test_halaman_inokulasi_menampilkan_peringatan_varietas_dan_f2(client, tenant, owner):
    client.force_login(owner)
    response = client.get(reverse("production-inoculation-create"))
    html = response.content.decode()
    assert "Belum ada jenis jamur aktif" in html
    assert reverse("business-settings") in html

    variety = _variety(tenant)
    response = client.get(reverse("production-inoculation-create"))
    html = response.content.decode()
    assert "Stok Bibit F2 masih nol" in html
    assert reverse("production-bibit") in html

    products = _products(tenant, variety)
    _stock(tenant, owner, products["F2"].material, "2", "1000")
    response = client.get(reverse("production-inoculation-create"))
    html = response.content.decode()
    assert "Stok Bibit F2 masih nol" not in html


def test_ubah_batch_berjalan_hanya_tanggal_dan_catatan_dan_reject_berulang_permanen(
    client, tenant, owner
):
    variety = _variety(tenant)
    recipe = _recipe(tenant, owner)
    products = _products(tenant, variety)
    _stock(tenant, owner, products["F0"].material, "5", "1000")
    client.force_login(owner)
    client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F1",
            "source_quantity": "1",
            "bottle_count": "10",
            "note": "",
        },
    )
    batch = BibitBatch.objects.get(tenant=tenant)
    assert client.post(reverse("production-bibit-start", args=[batch.pk])).status_code == 302

    page = client.get(reverse("production-bibit-edit", args=[batch.pk]))
    assert page.status_code == 200
    html = page.content.decode()
    assert 'name="reject_incubation"' not in html

    revised_date = timezone.localdate() - timedelta(days=1)
    response = client.post(
        reverse("production-bibit-edit", args=[batch.pk]),
        {"process_date": revised_date.isoformat(), "note": "Catatan berjalan"},
    )
    assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.process_date == revised_date
    assert batch.note == "Catatan berjalan"

    for stage, quantity in (("sterilization", "2"), ("inoculation", "1"), ("incubation", "3")):
        response = client.post(
            reverse("production-bibit-reject", args=[batch.pk]),
            {"stage": stage, "quantity": quantity, "reason": "Reject permanen"},
        )
        assert response.status_code == 302
    batch.refresh_from_db()
    assert batch.reject_sterilization == 2
    assert batch.reject_inoculation == 1
    assert batch.reject_incubation == 3
    assert batch.reject_entries.count() == 3

    client.post(
        reverse("production-bibit-reject", args=[batch.pk]),
        {"stage": "incubation", "quantity": "5"},
    )
    batch.refresh_from_db()
    assert batch.reject_incubation == 3
    assert batch.reject_entries.count() == 3

def test_bibit_edit_draft_pesan_sebut_batch_dan_tahap_berikutnya(client, tenant, owner):
    variety = _variety(tenant)
    recipe = _recipe(tenant, owner)
    products = _products(tenant, variety)
    _stock(tenant, owner, products["F0"].material, "10", "1000")
    _stock(tenant, owner, products["F1"].material, "5", "2000")
    client.force_login(owner)
    client.post(
        reverse("production-bibit-create"),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F1",
            "source_quantity": "2",
            "bottle_count": "10",
            "note": "",
        },
    )
    batch = BibitBatch.objects.get(tenant=tenant)
    response = client.post(
        reverse("production-bibit-edit", args=[batch.pk]),
        {
            "process_date": timezone.localdate().isoformat(),
            "variety": variety.pk,
            "recipe": recipe.pk,
            "target_filial": "F2",
            "source_quantity": "2",
            "bottle_count": "12",
            "note": "Revisi draft",
            "edit-lines-0-phase": "",
            "edit-lines-0-material": "",
            "edit-lines-0-quantity": "",
        },
        follow=True,
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert f"Batch Produksi Bibit {batch.batch_number} diperbarui" in html
    assert "mulai inkubasi dari daftar batch" in html
