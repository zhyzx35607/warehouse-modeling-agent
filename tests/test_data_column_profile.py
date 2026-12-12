import csv
from io import StringIO
from pathlib import Path

from warehouse_modeling_agent.column_profile import export_csv, export_markdown, profile_values


EXAMPLES = Path(__file__).parents[1] / "examples"


def _csv_column(path: Path, column: str) -> list[str]:
    with path.open(newline="", encoding="utf-8-sig") as source:
        return [row[column] for row in csv.DictReader(source)]


def test_profiles_real_numeric_date_and_categorical_csv_columns():
    sales = EXAMPLES / "retail" / "sales.csv"
    funnel = EXAMPLES / "conversion_funnels" / "events.csv"

    amount = profile_values(_csv_column(sales, "sales_amount"), "sales_amount")
    assert amount["kind"] == "numeric"
    assert amount["row_count"] == 6
    assert amount["non_null_rate"] == 1
    assert amount["null_ratio"] == 0
    assert amount["unique_count"] == 5
    assert amount["distribution"] == {
        "type": "numeric_range", "min": 20.0, "max": 120.0, "average": 395 / 6,
    }

    sold_at = profile_values(_csv_column(sales, "sold_at"), "sold_at")
    assert sold_at["kind"] == "date"
    assert sold_at["distribution"]["min"] == "2025-01-05"
    assert sold_at["distribution"]["max"] == "2025-03-21"

    event = profile_values(_csv_column(funnel, "event_name"), "event_name")
    assert event["kind"] == "text"
    assert event["row_count"] == 25
    assert event["null_count"] == 1
    assert event["null_ratio"] == 1 / 25
    assert event["common_values"][0] == {"value": "访问", "count": 8, "rate": 8 / 24}
    assert event["distribution"]["type"] == "text_length"
    assert event["distribution"]["common_lengths"]


def test_profile_matches_cleaning_missing_markers_and_boolean_bounds():
    markers = profile_values(["", "  ", "NA", " n/a ", "NULL", "None", "?", "yes"])
    assert markers["null_count"] == 7
    assert markers["non_null_count"] == 1

    boolean = profile_values([" true ", "0", "1", "false"], declared_type="BOOLEAN")
    assert boolean["kind"] == "boolean"
    assert profile_values([0, 2], declared_type="BOOLEAN")["kind"] == "text"
    assert profile_values([" 1 ", "0"], declared_type="BOOLEAN")["kind"] == "boolean"


def test_column_profile_reports_preserve_field_names_and_summary_values():
    profiles = [
        profile_values(["organic", "organic", "paid", "", "organic"], "channel"),
        profile_values(["8.5", "12", "", "32"], "amount"),
    ]

    rows = list(csv.DictReader(StringIO(export_csv(profiles))))
    assert rows[0]["字段名"] == "channel"
    assert rows[0]["空值比例"] == "20.0%"
    assert "organic（3 次，75.0%）" in rows[0]["常见取值（频次）"]
    assert rows[1]["字段名"] == "amount"
    assert rows[1]["最小值"] == "8.5"
    assert rows[1]["最大值"] == "32"
    markdown = export_markdown(profiles, "样例表", 5)
    assert "# 字段概览：样例表" in markdown
    assert "| channel |" in markdown
    assert "| amount | 数值 | 4 | 1 | 25.0% |" in markdown


def test_all_missing_column_has_no_common_values_or_range():
    profile = profile_values([None, "", "NA"], "备注")
    assert profile["kind"] == "empty"
    assert profile["null_ratio"] == 1
    assert profile["unique_count"] == 0
    assert profile["common_values"] == []
    assert profile["distribution"] == {"type": "none"}

    row = next(csv.DictReader(StringIO(export_csv([profile]))))
    assert row["空值比例"] == "100.0%"
    assert row["常见取值（频次）"] == row["最小值"] == row["最大值"] == ""


def test_reports_preserve_chinese_names_and_values_with_delimiters():
    profiles = [profile_values(["北京|海淀,中关村"], "城市|区,街道")]
    row = next(csv.DictReader(StringIO(export_csv(profiles))))
    assert row["字段名"] == "城市|区,街道"
    assert row["常见取值（频次）"] == "北京|海淀,中关村（1 次，100.0%）"

    markdown = export_markdown(profiles, "地址表", 1)
    assert r"| 城市\|区,街道 |" in markdown
    assert r"| 北京\|海淀,中关村（1 次，100.0%） |" in markdown
