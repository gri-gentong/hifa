from decimal import Decimal

import pytest

from core.angka import format_angka, format_rupiah, parse_angka


@pytest.mark.parametrize(
    ("teks", "expected"),
    [
        ("1.234", Decimal("1234")),
        ("1.234,5", Decimal("1234.5")),
        ("0,5", Decimal("0.5")),
        ("0.5", Decimal("0.5")),
        ("-12.345,25", Decimal("-12345.25")),
        ("  ", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_angka_valid(teks, expected):
    assert parse_angka(teks) == expected


@pytest.mark.parametrize("teks", ["1,2,3", "1.23", "abc", "1.234.56", "12 34"])
def test_parse_angka_tidak_valid(teks):
    with pytest.raises(ValueError):
        parse_angka(teks)


@pytest.mark.parametrize(
    ("nilai", "expected"),
    [
        (Decimal("1234"), "1.234"),
        (Decimal("1234.5"), "1.234,5"),
        (Decimal("1234.500"), "1.234,5"),
        (-0.0, "0"),
        (None, ""),
    ],
)
def test_format_angka(nilai, expected):
    assert format_angka(nilai) == expected


def test_format_angka_desimal_dan_pembulatan():
    assert format_angka(Decimal("1234.567"), 2) == "1.234,57"
    assert format_angka(Decimal("1000000"), 0) == "1.000.000"


def test_format_rupiah_bulat_tanpa_desimal():
    assert format_rupiah(Decimal("12500.25")) == "Rp 12.500"
    assert format_rupiah(Decimal("12500.75")) == "Rp 12.501"
    assert format_rupiah(Decimal("-1500.5")) == "-Rp 1.501"
    assert format_rupiah(None) == ""
