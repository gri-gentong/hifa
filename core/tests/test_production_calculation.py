from decimal import Decimal

import pytest

from core.inoculation import inoculation_costs, weighted_source_unit_cost
from core.sterilization import allocate_reject_proportionally, sterilization_cost


def test_alokasi_reject_proporsional_metode_sisa_terbesar_dan_seri_fifo():
    assert allocate_reject_proportionally([5, 3, 2], 4) == [2, 1, 1]
    assert allocate_reject_proportionally([1, 1, 1], 1) == [1, 0, 0]
    assert allocate_reject_proportionally([10, 5], 0) == [0, 0]
    assert sum(allocate_reject_proportionally([7, 11, 13], 9)) == 9

    with pytest.raises(ValueError, match="positif"):
        allocate_reject_proportionally([0, 2], 1)
    with pytest.raises(ValueError, match="antara nol"):
        allocate_reject_proportionally([2], 3)
    with pytest.raises(ValueError, match="antara nol"):
        allocate_reject_proportionally([2], -1)


def test_biaya_sterilisasi_snapshot_input_bahan_reject_dan_hpp():
    result = sterilization_cost(
        contribution_quantities=[10, 5],
        contribution_unit_costs=[Decimal("10000"), Decimal("12000")],
        material_cost=Decimal("5000"),
        reject_count=3,
    )
    assert result["loaded_count"] == 15
    assert result["reject_count"] == 3
    assert result["good_count"] == 12
    assert result["input_cost"] == Decimal("160000.0000")
    assert result["total_cost"] == Decimal("165000.0000")
    assert result["reject_memo"] == Decimal("33000.0000")
    assert result["cost_per_baglog"] == Decimal("13750.0000")

    with pytest.raises(ValueError, match="cocok"):
        sterilization_cost(
            contribution_quantities=[1, 1], contribution_unit_costs=[Decimal("1")]
        )
    with pytest.raises(ValueError, match="antara nol"):
        sterilization_cost(
            contribution_quantities=[1],
            contribution_unit_costs=[Decimal("1")],
            reject_count=2,
        )


def test_biaya_inokulasi_membagi_bahan_penunjang_dan_sisa_pembulatan():
    weighted = weighted_source_unit_cost(
        [
            {"quantity": 10, "unit_cost": Decimal("3000")},
            {"quantity": 5, "unit_cost": Decimal("6000")},
        ]
    )
    assert weighted["quantity"] == 15
    assert weighted["total_cost"] == Decimal("60000.0000")
    assert weighted["unit_cost"] == Decimal("4000.00000000")

    rows = inoculation_costs(
        source_unit_cost=Decimal("4000"),
        allocations=[
            {"input_count": 10, "reject_count": 1, "seed_cost": Decimal("10000")},
            {"input_count": 5, "reject_count": 0, "seed_cost": Decimal("5000")},
        ],
        shared_material_cost=Decimal("14000"),
    )
    assert [row["source_cost"] for row in rows] == [
        Decimal("40000.0000"),
        Decimal("20000.0000"),
    ]
    assert [row["shared_material_cost"] for row in rows] == [
        Decimal("9000.0000"),
        Decimal("5000.0000"),
    ]
    assert [row["total_cost"] for row in rows] == [
        Decimal("59000.0000"),
        Decimal("30000.0000"),
    ]
    assert rows[0]["reject_memo"] == Decimal("5900.0000")
    assert rows[0]["cost_per_baglog"] == Decimal("6555.5556")
    assert rows[1]["cost_per_baglog"] == Decimal("6000.0000")

    rounded = inoculation_costs(
        source_unit_cost=Decimal("0"),
        allocations=[
            {"input_count": 1, "reject_count": 0, "seed_cost": Decimal("0")},
            {"input_count": 1, "reject_count": 0, "seed_cost": Decimal("0")},
            {"input_count": 1, "reject_count": 0, "seed_cost": Decimal("0")},
        ],
        shared_material_cost=Decimal("100"),
    )
    assert [row["shared_material_cost"] for row in rounded] == [
        Decimal("33.3333"),
        Decimal("33.3333"),
        Decimal("33.3334"),
    ]

    with pytest.raises(ValueError, match="minimal satu lot"):
        weighted_source_unit_cost([])
    with pytest.raises(ValueError, match="baglog baik"):
        inoculation_costs(
            source_unit_cost=Decimal("1"),
            allocations=[{"input_count": 1, "reject_count": 1}],
        )
