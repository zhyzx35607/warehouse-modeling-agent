import csv
import io

from warehouse_modeling_agent.customer_segments import analyze_orders, export_csv


ORDERS = """customer_id,order_id,order_date,order_value
A,order-1,2025-01-01,100
A,order-2,2025-01-11,50
A,order-2,2025-01-11,-10
A,order-3,2025-01-11,200
B,order-4,2025-01-20,80
C,order-5,2025-01-21,900
"""


def _analyze(*, recency_days=9, min_frequency=3, min_monetary_value="300", analysis_date="2025-01-20"):
    return analyze_orders(
        ORDERS, "customer_id", "order_id", "order_date", "order_value",
        analysis_date, recency_days, min_frequency, min_monetary_value,
    )


def test_repeat_orders_recency_boundary_refunds_and_segment_reconciliation():
    result = _analyze()
    customer_a = next(row for row in result["customers"] if row["customer_id"] == "A")
    assert (customer_a["recency_days"], customer_a["frequency"], customer_a["monetary_value"]) == (9, 3, "340")
    assert result["excluded_future_row_count"] == 1
    assert result["eligible_order_count"] == 4
    assert result["customer_count"] == 2
    assert sum(segment["customer_count"] for segment in result["segments"]) == len({row["customer_id"] for row in result["customers"]}) == result["customer_count"]
    assert {segment["name"]: segment["customer_count"] for segment in result["segments"]} == {
        "High value": 1, "Frequent": 0, "Recent": 1, "Lapsed": 0,
    }
    assert result["total_monetary_value"] == "420"


def test_recency_threshold_and_exported_membership_change():
    assert next(row for row in _analyze(recency_days=8)["customers"] if row["customer_id"] == "A")["segment"] == "Lapsed"
    result = _analyze(min_monetary_value="400")
    assert next(row for row in result["customers"] if row["customer_id"] == "A")["segment"] == "Frequent"
    exported = list(csv.DictReader(io.StringIO(export_csv(
        ORDERS, "customer_id", "order_id", "order_date", "order_value",
        "2025-01-20", "High value", 9, 3, "400",
    ))))
    assert exported == []
