from __future__ import annotations

import pytest

from warehouse_modeling_agent.join_metric_impact.core import analyze_join_metric_impact


NORMAL_ORDERS = """order_id,customer_id,amount
N-1001,C101,100
N-1002,C102,150
N-1003,C103,80
"""

NORMAL_CUSTOMERS = """customer_id,customer_name,segment
C101,客户甲,standard
C102,客户乙,premium
C103,客户丙,standard
"""

FANOUT_ORDERS = """order_id,customer_id,amount
F-2001,C201,100
F-2002,C202,50
F-2003,C203,80
"""

FANOUT_CUSTOMERS = """customer_id,customer_name,segment
C201,客户甲-记录1,standard
C201,客户甲-记录2,priority
C202,客户乙,premium
C203,客户丙,standard
"""

UNMATCHED_ORDERS = """order_id,customer_id,amount
U-3001,C301,120
U-3002,C302,80
U-3003,C399,60
"""

UNMATCHED_CUSTOMERS = """customer_id,customer_name,segment
C301,客户甲,standard
C302,客户乙,premium
C303,客户丙,standard
"""


KEY = [{"left": "customer_id", "right": "customer_id"}]


def _analyze(left: str, right: str, join_type: str = "left") -> dict:
    return analyze_join_metric_impact(
        left,
        right,
        KEY,
        join_type=join_type,
        measure_side="left",
        measure_column="amount",
        left_name="orders.csv",
        right_name="customers.csv",
    )


def test_one_to_one_join_preserves_measure_total():
    result = _analyze(NORMAL_ORDERS, NORMAL_CUSTOMERS)

    assert result["measure"] == {"side": "left", "column": "amount"}
    assert result["left"] == {"row_count": 3, "sum": 330}
    assert result["right"] == {"row_count": 3, "sum": None}
    assert result["joined"] == {"row_count": 3, "sum": 330}
    assert result["delta"] == 0
    assert result["ratio"] == 1
    assert result["match_count_distribution"] == [{"matches": 1, "left_rows": 3}]
    assert result["duplicate_keys"] == []
    assert "verification_sql" in result


def test_duplicate_right_key_fanout_increases_joined_measure_total():
    result = _analyze(FANOUT_ORDERS, FANOUT_CUSTOMERS)

    assert result["left"] == {"row_count": 3, "sum": 230}
    assert result["joined"] == {"row_count": 4, "sum": 330}
    assert result["delta"] == 100
    assert result["ratio"] == pytest.approx(330 / 230)
    assert result["match_count_distribution"] == [
        {"matches": 1, "left_rows": 2},
        {"matches": 2, "left_rows": 1},
    ]
    assert result["duplicate_keys"] == [
        {"key": {"customer_id": "C201"}, "left_count": 1, "right_count": 2, "output_rows": 2}
    ]
    assert result["duplicate_key_count"] == 1
    assert result["expanded_left_rows"] == {
        "row_count": 1,
        "additional_rows": 1,
        "examples": [
            {"values": {"order_id": "F-2001", "customer_id": "C201", "amount": "100"}, "matches": 2}
        ],
    }
    assert result["impact_breakdown"]["duplicate_matches"] == {
        "source_rows": 1,
        "additional_rows": 1,
        "sum_delta": 100,
    }


def test_right_measure_is_summed_from_expanded_join_rows():
    left = """order_id,customer_id,amount
1,C101,10
2,C101,20
"""
    right = """customer_id,score
C101,7
"""

    result = analyze_join_metric_impact(
        left,
        right,
        KEY,
        measure_side="right",
        measure_column="score",
    )

    assert result["left"] == {"row_count": 2, "sum": None}
    assert result["right"] == {"row_count": 1, "sum": 7}
    assert result["joined"] == {"row_count": 2, "sum": 14}
    assert result["delta"] == 7
    assert result["ratio"] == 2


@pytest.mark.parametrize(
    ("join_type", "joined_row_count", "joined_sum", "delta", "ratio"),
    [
        ("left", 3, 260, 0, 1),
        ("inner", 2, 200, -60, 200 / 260),
    ],
)
def test_unmatched_left_key_changes_inner_join_measure_total(
    join_type: str, joined_row_count: int, joined_sum: int, delta: int, ratio: float
):
    result = _analyze(UNMATCHED_ORDERS, UNMATCHED_CUSTOMERS, join_type)

    assert result["left"] == {"row_count": 3, "sum": 260}
    assert result["joined"] == {"row_count": joined_row_count, "sum": joined_sum}
    assert result["delta"] == delta
    assert result["ratio"] == pytest.approx(ratio)
    assert result["match_count_distribution"] == [
        {"matches": 0, "left_rows": 1},
        {"matches": 1, "left_rows": 2},
    ]


def test_invalid_non_finite_measure_is_rejected():
    orders = "order_id,customer_id,amount\n1,C101,NaN\n"

    with pytest.raises(ValueError):
        _analyze(orders, NORMAL_CUSTOMERS)


@pytest.mark.parametrize("value", ["1e309", "-1e309"])
def test_measure_outside_finite_sqlite_range_is_rejected(value: str):
    orders = f"order_id,customer_id,amount\n1,C101,{value}\n"

    with pytest.raises(ValueError):
        _analyze(orders, NORMAL_CUSTOMERS)


@pytest.mark.parametrize("value", ["1e-400", "-1e-400"])
def test_measure_underflowing_in_sqlite_numeric_range_is_rejected(value: str):
    orders = f"order_id,customer_id,amount\n1,C101,{value}\n"

    with pytest.raises(ValueError, match="非有限数值或非数值"):
        _analyze(orders, NORMAL_CUSTOMERS)


def test_integer_sum_overflow_returns_clear_analysis_error():
    orders = (
        "order_id,customer_id,amount\n"
        "1,C101,9000000000000000000\n"
        "2,C101,9000000000000000000\n"
    )

    with pytest.raises(ValueError, match="指标合计超出 SQLite 整数范围"):
        _analyze(orders, NORMAL_CUSTOMERS)


def test_duplicate_key_count_covers_groups_beyond_report_example_limit():
    left = "order_id,customer_id,amount\n" + "".join(
        f"{index},C{index:03},1\n" for index in range(12)
    )
    right = "customer_id,label\n" + "".join(
        f"C{index:03},first\nC{index:03},second\n" for index in range(12)
    )

    result = _analyze(left, right)

    assert result["joined"] == {"row_count": 24, "sum": 24}
    assert result["duplicate_key_count"] == 12
    assert len(result["duplicate_keys"]) == 10
    assert result["expanded_left_rows"]["row_count"] == 12
    assert len(result["expanded_left_rows"]["examples"]) == 10
