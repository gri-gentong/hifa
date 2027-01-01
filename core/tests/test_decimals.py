"""Tes helper desimal bersama (semantik inventory/pricing, pesan verbatim)."""

from decimal import Decimal

import pytest

from core.decimals import parse_decimal


def test_kosong_jadi_nol():
    assert parse_decimal(None, "jumlah") == Decimal("0")
    assert parse_decimal("", "jumlah") == Decimal("0")


def test_string_desimal_diterima():
    assert parse_decimal("5000.5", "jumlah") == Decimal("5000.5")
    assert parse_decimal(Decimal("3"), "jumlah") == Decimal("3")


def test_nilai_tidak_valid_pesan_verbatim():
    with pytest.raises(ValueError) as exc:
        parse_decimal("abc", "jumlah")
    assert str(exc.value) == "Nilai jumlah tidak valid."


def test_non_finite_ditolak():
    with pytest.raises(ValueError) as exc:
        parse_decimal(Decimal("Infinity"), "jumlah")
    assert str(exc.value) == "Nilai jumlah tidak valid."


def test_bool_ditolak():
    with pytest.raises(ValueError):
        parse_decimal(True, "jumlah")