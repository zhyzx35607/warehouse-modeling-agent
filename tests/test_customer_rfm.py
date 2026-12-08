import csv
import io

import pytest

from warehouse_modeling_agent.customer_rfm import analyze_orders, export_csv


ORDERS = """customer_id,order_id,order_date,order_value
A,order-1,2025-01-01,100
A,order-2,2025-01-11,50
A,order-2,2025-01-11,-10
A,order-3,2025-01-11,200
B,order-4,2025-01-20,80
,,2025-01-21,not-an-amount
"""


def _analyze(recency_days=9, min_frequency=3, min_monetary_value="300"):
    return analyze_orders(
        ORDERS, "customer_id", "order_id", "order_date", "order_value",
        "2025-01-20", recency_days, min_frequency, min_monetary_value,
    )


def test_line_items_roll_up_before_customer_rfm_and_future_rows_are_excluded():
    result = _analyze()
    customer_a = next(row for row in result["customers"] if row["customer_id"] == "A")
    order_two = next(row for row in result["order_preview"] if row["order_id"] == "order-2")
    assert (customer_a["recency_days"], customer_a["frequency"], customer_a["monetary_value"]) == (9, 3, "340")
    assert (order_two["line_count"], order_two["monetary_value"]) == (2, "40")
    assert (result["source_row_count"], result["eligible_row_count"], result["eligible_order_count"], result["excluded_future_row_count"]) == (6, 5, 4, 1)
    assert {segment["name"]: segment["customer_count"] for segment in result["segments"]} == {
        "High value": 1, "Frequent": 0, "Recent": 1, "Lapsed": 0,
    }


def test_threshold_changes_group_and_export_contains_date_rule_and_current_members():
    assert next(row for row in _analyze(min_monetary_value="400")["customers"] if row["customer_id"] == "A")["segment"] == "Frequent"
    exported = export_csv(
        ORDERS, "customer_id", "order_id", "order_date", "order_value",
        "2025-01-20", "High value", 9, 3, "400",
    )
    assert "# 统计日期,2025-01-20" in exported
    assert "# 分组规则," in exported
    rows = list(csv.DictReader(io.StringIO(exported.split("# 分组规则,", 1)[1].split("\n", 1)[1])))
    assert rows == []
    recent_export = export_csv(
        ORDERS, "customer_id", "order_id", "order_date", "order_value",
        "2025-01-20", "Frequent", 9, 3, "400",
    )
    data = list(csv.DictReader(io.StringIO(recent_export.split("# 分组规则,", 1)[1].split("\n", 1)[1])))
    assert [row["customer_id"] for row in data] == ["A"]
    assert data[0]["segment"] == "高频"


def test_order_with_conflicting_dates_is_rejected():
    csv_text = "customer,order,date,amount\nA,one,2025-01-01,10\nA,one,2025-01-02,5\n"
    with pytest.raises(ValueError, match="日期不一致"):
        analyze_orders(csv_text, "customer", "order", "date", "amount", "2025-01-03")
