"""Regresi konsolidasi CSS: komponen inti hanya didefinisikan sekali."""

import re
from pathlib import Path

from django.conf import settings

# Catatan: `.data-table th` dan `.data-table td` sengaja tidak ada di daftar —
# keduanya punya override density sah di luar layer (sticky header + padding
# `--ledger-row-padding-y`) sehingga definisinya memang lebih dari satu.
CANONICAL_COMPONENTS = [
    ".table-wrap",
    ".data-table",
    ".btn-primary",
    ".btn-secondary",
    ".btn-danger",
    ".btn-ghost",
    ".btn-sm",
    ".form-alert",
    ".pagination-link",
    ".pagination-current",
    ".metric-card",
    ".metric-icon",
    ".menu-item",
    ".icon-button",
    ".context-bar__avatar",
    ".context-bar__user-role",
]


def _definition_count(css, selector):
    escaped = re.escape(selector)
    return len(re.findall(rf"^\s*{escaped}\s*\{{", css, re.M))


def test_komponen_inti_hanya_didefinisikan_satu_kali():
    css = (Path(settings.BASE_DIR) / "static/css/input.css").read_text(encoding="utf-8")
    for selector in CANONICAL_COMPONENTS:
        assert _definition_count(css, selector) == 1, selector


def test_override_density_data_table_tetap_ada():
    css = (Path(settings.BASE_DIR) / "static/css/input.css").read_text(encoding="utf-8")
    assert ".data-table th" in css and "--ledger-row-padding-y" in css
    assert "position: sticky" in css