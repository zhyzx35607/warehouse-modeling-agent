import csv
from pathlib import Path

from warehouse_modeling_agent.column_profile import profile_values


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
