from pathlib import Path

import pytest

from warehouse_modeling_agent.data_chart_export import build_chart_data


SALES_CSV = Path(__file__).resolve().parents[1] / "examples/pivot-explorer/sales.csv"


def test_selected_fields_aggregate_the_real_sales_csv():
    csv_text = SALES_CSV.read_text(encoding="utf-8")
    assert build_chart_data(csv_text, "Region", "Sales") == {
        "categories": ["North", "South"], "values": [440.0, 380.0],
    }
    assert build_chart_data(csv_text, "Month", "Sales") == {
        "categories": ["2025-01", "2025-02"], "values": [380.0, 440.0],
    }


def test_missing_or_non_numeric_field_cannot_generate_a_chart():
    csv_text = SALES_CSV.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="不存在"):
        build_chart_data(csv_text, "Missing", "Sales")
    with pytest.raises(ValueError, match="没有可绘制的数值"):
        build_chart_data(csv_text, "Region", "Channel")
