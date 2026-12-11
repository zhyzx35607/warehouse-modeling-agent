import csv
import io
from pathlib import Path

import pytest

from warehouse_modeling_agent.group_summary import export_csv, summarize_csv


SALES_CSV = Path(__file__).resolve().parents[1] / "examples/group-summary/sales.csv"


def test_real_sales_csv_counts_aggregates_blank_group_and_download_rows():
    csv_text = SALES_CSV.read_text(encoding="utf-8")
    counts = summarize_csv(csv_text, "地区", aggregation="count")
    assert counts["record_count"] == 9
    assert counts["group_count"] == 4
    assert [(row["group_value"], row["stat_value"], row["record_count"]) for row in counts["rows"]] == [
        ("华东", 3, 3),
        ("华南", 2, 2),
        (None, 2, 2),
        ("华北", 2, 2),
    ]

    sums = summarize_csv(csv_text, "地区", "销售额", "sum")
    averages = summarize_csv(csv_text, "地区", "销售额", "avg")
    maximums = summarize_csv(csv_text, "地区", "销售额", "max")
    minimums = summarize_csv(csv_text, "地区", "销售额", "min")
    assert [row["stat_value"] for row in sums["rows"]] == [300, 350, 120, 200]
    assert [row["stat_value"] for row in averages["rows"]] == [100, 175, 60, 100]
    assert [row["stat_value"] for row in maximums["rows"]] == [120, 200, 70, 110]
    assert [row["stat_value"] for row in minimums["rows"]] == [80, 150, 50, 90]

    downloaded = list(csv.DictReader(io.StringIO(export_csv(csv_text, "地区", "销售额", "sum"))))
    assert [(row["地区"], row["求和（销售额）"], row["记录数"]) for row in downloaded] == [
        ("华东", "300", "3"),
        ("华南", "350", "2"),
        ("", "120", "2"),
        ("华北", "200", "2"),
    ]


def test_non_numeric_stat_field_and_empty_input_have_clear_results():
    csv_text = SALES_CSV.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="数字|数值"):
        summarize_csv(csv_text, "地区", "渠道", "sum")
    empty = summarize_csv("地区,销售额\n", "地区", "销售额", "sum")
    assert empty["rows"] == []
    assert empty["row_count"] == 0
    assert empty["group_count"] == 0
