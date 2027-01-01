"""Regresi kontrak UI Fase 0 + Fase 1.

Tes ini menjaga bug kritis dan kontrak form/modal/feedback yang disepakati di
`docs/RENCANA-PERBAIKAN-FORM-MODAL.md` agar tidak kembali saat refactor.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.forms import CharField, Form
from django.template.loader import render_to_string

pytestmark = pytest.mark.django_db


ROOT = Path(settings.BASE_DIR)


def _template(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def test_pembelian_memiliki_host_shared_modal_bukan_dialog_per_record():
    html = _template("inventory/templates/inventory/purchases.html")
    assert 'id="hifa-shared-modal"' in html
    assert "data-modal-content" in html
    assert 'data-modal-template="receive-template-' in html
    # Template per record tetap inert dan tidak membuat dialog bersarang.
    receive_blocks = re.findall(
        r'<template id="receive-template-[^>]+>.*?</template>', html, re.S
    )
    assert receive_blocks
    assert all("<dialog" not in block for block in receive_blocks)


def test_bibit_header_tabel_sejajar_module_tabs_dan_konfirmasi_hapus():
    html = _template("production/templates/production/bibit.html")
    first_table = html.split("<table", 1)[1].split("</table>", 1)[0]
    thead = first_table.split("<thead>", 1)[1].split("</thead>", 1)[0]
    first_row = first_table.split("<tbody>", 1)[1].split("</tr>", 1)[0]
    assert thead.count("<th") == first_row.count("<td") == 9
    assert "module_tabs.html" in html
    delete_form = html.split("production-bibit-delete", 1)[1].split("</form>", 1)[0]
    assert "data-confirm-submit" in delete_form


def test_tutup_periode_nonaktifkan_periode_tutup_dan_pakai_konfirmasi():
    html = _template("finance/templates/finance/close_period.html")
    assert "disabled" in html
    assert "data-confirm-submit" in html
    assert "Tutup periode" in html
    assert "empty_state.html" in html


def test_jurnal_saldo_awal_koreksi_harga_menjadi_form_page_bukan_dialog_auto_open():
    for relative in (
        "finance/templates/finance/journal_form.html",
        "finance/templates/finance/opening_form.html",
        "inventory/templates/inventory/price_correction.html",
        "pricing/templates/pricing/price_form.html",
    ):
        html = _template(relative)
        assert 'class="form-page"' in html, relative
        assert "data-open-on-load" not in html, relative
    app_js = _template("static/js/app.js")
    assert "dialog.classList.remove('mp-form-dialog--narrow'" not in app_js


def test_form_field_menghubungkan_error_dan_aria_ke_widget():
    class SampleForm(Form):
        nama = CharField(label="Nama")

    form = SampleForm(data={"nama": ""})
    assert not form.is_valid()
    html = render_to_string(
        "tenancy/partials/form_field.html", {"field": form["nama"]}
    )
    assert 'aria-invalid="true"' in html
    assert 'aria-describedby="id_nama_error"' in html
    assert 'id="id_nama_error"' in html


def test_semua_form_post_memakai_novalidate():
    offenders = []
    tag_pattern = re.compile(r"<form\b[^>]*>", re.S)
    for path in sorted(ROOT.glob("*/templates/**/*.html")):
        content = path.read_text(encoding="utf-8")
        for match in tag_pattern.finditer(content):
            tag = match.group(0)
            if not re.search(r'method=["\']post["\']', tag, re.I):
                continue
            if "novalidate" not in tag:
                line = content[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(ROOT)}:{line}")
    assert not offenders, offenders


def test_konfirmasi_submit_global_accessible_dan_bukan_window_confirm():
    base = _template("templates/base.html")
    app_js = _template("static/js/app.js")
    assert 'id="hifa-confirm-dialog"' in base
    assert "data-confirm-submit" in app_js
    assert "window.confirm" not in app_js
    assert "hifaConfirm" in app_js


def test_toast_error_persisten_dan_command_palette_bebas_race():
    app_js = _template("static/js/app.js")
    base = _template("templates/base.html")
    assert "AbortController" in app_js
    assert "aria-activedescendant" in base
    assert "persistent" in app_js or "toast.dataset.toastTone === 'danger'" in app_js
    assert "window.HifaUxMetrics" in app_js
    assert (ROOT / "docs/UX-METRIK.md").exists()


def test_aksi_destruktif_utama_memakai_data_confirm_submit():
    targets = [
        "finance/templates/finance/close_period.html",
        "finance/templates/finance/opening_detail.html",
        "inventory/templates/inventory/purchase_detail.html",
        "production/templates/production/bibit.html",
        "hr/templates/hr/payroll_detail.html",
        "hr/templates/hr/attendance.html",
        "hr/templates/hr/device_detail.html",
        "iot/templates/iot/device_detail.html",
    ]
    for relative in targets:
        html = _template(relative)
        if relative in (
            "finance/templates/finance/opening_detail.html",
            "inventory/templates/inventory/purchase_detail.html",
        ):
            # Halaman ini sudah memakai dialog konfirmasi eksplisit dengan tombol danger.
            assert "btn-danger" in html and "<dialog" in html, relative
        else:
            assert "data-confirm-submit" in html, relative


def test_empty_state_mendukung_action_url_custom_dan_tombol_buka_form():
    partial = _template("tenancy/templates/tenancy/partials/empty_state.html")
    assert "action_url" in partial
    assert "action_open_modal" in partial

def test_tombol_aksi_form_selalu_diratakan_ke_kanan():
    css = _template("static/css/input.css")
    for selector in (".form-page__footer", ".mp-form-dialog__footer"):
        block = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
        assert block, selector
        assert "justify-content: flex-end" in block.group(1), selector

    for path in ROOT.glob("*/templates/**/*.html"):
        if ".venv" in path.parts:
            continue
        html = path.read_text(encoding="utf-8")
        for form_block in re.findall(r"<form\b.*?</form>", html, re.S):
            for match in re.finditer(
                r'class="(mt-[45] flex flex-wrap items-center[^"]*gap-2[^"]*)"',
                form_block,
            ):
                assert "justify-end" in match.group(1), path

    invite_actions = _template("portal/templates/portal/manage/request_detail.html")
    assert 'class="flex flex-wrap items-center justify-end gap-2"' in invite_actions
    cancel_form = _template("portal/templates/portal/request_detail.html")
    assert 'class="flex justify-end" data-no-modal' in cancel_form

