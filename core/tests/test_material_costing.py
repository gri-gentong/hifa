from decimal import Decimal

import pytest

from core.material_costing import post_stock_change


def test_mutasi_masuk_dan_keluar_memakai_rata_rata_tertimbang():
    qty, value, average, cost = post_stock_change(0, 0, Decimal("10"), Decimal("10000"))
    assert (qty, value, average, cost) == (
        Decimal("10"),
        Decimal("100000.00000000"),
        Decimal("10000"),
        Decimal("10000"),
    )

    qty, value, average, cost = post_stock_change(
        qty, value, Decimal("10"), Decimal("12000")
    )
    assert qty == Decimal("20")
    assert value == Decimal("220000.00000000")
    assert average == Decimal("11000")
    assert cost == Decimal("12000")

    qty, value, average, cost = post_stock_change(qty, value, Decimal("-5"), Decimal("0"))
    assert qty == Decimal("15")
    assert value == Decimal("165000.00000000")
    assert cost == Decimal("11000")
    assert average == Decimal("11000")


def test_mutasi_keluar_melebihi_stok_ditolak():
    with pytest.raises(ValueError, match="Stok tidak cukup"):
        post_stock_change(Decimal("2"), Decimal("2000"), Decimal("-3"))


def test_mutasi_nol_negatif_dan_nilai_negatif_ditolak():
    with pytest.raises(ValueError, match="tidak boleh negatif"):
        post_stock_change(Decimal("-1"), Decimal("0"), Decimal("1"))
    with pytest.raises(ValueError, match="Jumlah mutasi"):
        post_stock_change(Decimal("1"), Decimal("100"), Decimal("0"))
    with pytest.raises(ValueError, match="Biaya satuan"):
        post_stock_change(Decimal("1"), Decimal("100"), Decimal("1"), Decimal("-1"))
