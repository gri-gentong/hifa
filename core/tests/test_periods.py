from datetime import date

from core.periods import month_label, month_value, parse_month, shift_month


def test_parse_month_valid_and_default():
    assert parse_month("2026-12") == date(2026, 12, 1)
    assert parse_month("2026-02-15") == date(2026, 2, 1)
    today = date(2026, 12, 24)
    assert parse_month("", today=today) == date(2026, 12, 1)
    assert parse_month(None, today=today) == date(2026, 12, 1)
    assert parse_month("bukan-bulan", today=today) == date(2026, 12, 1)
    assert parse_month("2026-13", today=today) == date(2026, 12, 1)


def test_shift_month_crosses_year_boundaries():
    assert shift_month(date(2026, 12, 1), 1) == date(2027, 1, 1)
    assert shift_month(date(2026, 1, 1), -1) == date(2025, 12, 1)
    assert shift_month(date(2026, 3, 1), -14) == date(2025, 1, 1)
    assert shift_month(date(2026, 12, 1), 0) == date(2026, 12, 1)


def test_month_value_and_label():
    assert month_value(date(2026, 12, 1)) == "2026-12"
    assert month_value(date(2027, 1, 1)) == "2027-01"
    assert month_label(date(2026, 12, 1)) == "Desember 2026"
    assert month_label(date(2026, 1, 1)) == "Januari 2026"
