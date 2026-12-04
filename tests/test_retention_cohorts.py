import csv
from io import StringIO
from pathlib import Path

import pytest

from warehouse_modeling_agent.retention_cohorts import analyze_csv, export_matrix_csv, export_summary_csv


EXAMPLE = Path(__file__).parents[1] / "examples" / "retention_cohorts" / "activity.csv"


def _cell(result, cohort, age):
    return next(row for row in result["rows"] if row["cohort_period"] == cohort and row["age_period"] == age)


def test_weekly_counts_distinct_users_with_monday_boundaries_and_future_cells():
    result = analyze_csv(EXAMPLE.read_text(), "user_id", "event_at", "week")
    assert result["user_count"] == 4
    assert result["cutoff_period"] == "2024-02-12"
    first = _cell(result, "2024-01-01", 0)
    assert (first["cohort_size"], first["retained_users"], first["retention_rate"]) == (2, 2, 1.0)
    assert first["users"] == ["alice", "bob"]
    week_one = _cell(result, "2024-01-01", 1)
    assert week_one["retained_users"] == 2  # each user's duplicate rows still count once
    assert week_one["source_rows"] == [4, 6]
    assert _cell(result, "2024-01-01", 5)["retained_users"] == 1
    future = _cell(result, "2024-01-15", 2)
    assert future["activity_period"] == "2024-01-29"
    assert future["observed"] is True and future["retained_users"] == 0
    assert _cell(result, "2024-01-15", 5)["observed"] is False
    assert _cell(result, "2024-01-15", 5)["retained_users"] is None


def test_monthly_boundary_denominator_and_exports():
    source = "user,at\na,2024-01-31\na,2024-02-01\nb,2024-02-29\n"
    result = analyze_csv(source, "user", "at", "month", "feb.csv")
    jan = _cell(result, "2024-01", 0)
    feb = _cell(result, "2024-01", 1)
    assert jan["cohort_size"] == 1 and jan["retained_users"] == 1
    assert feb["retained_users"] == 1 and feb["retention_rate"] == 1.0
    assert _cell(result, "2024-02", 0)["cohort_size"] == 1
    assert _cell(result, "2024-02", 1)["observed"] is False
    example_monthly = analyze_csv(EXAMPLE.read_text(), "user_id", "event_at", "month")
    assert _cell(example_monthly, "2024-01", 1)["source_rows"] == [8, 9, 10]
    matrix = list(csv.DictReader(StringIO(export_matrix_csv(result))))
    assert matrix[0]["period_1_users"] == "1"
    assert matrix[1]["period_1_users"] == ""
    assert "Observation cutoff" in result["summary_text"]
    assert "cutoff_period,2024-02" in export_summary_csv(result)


def test_source_row_numbers_keep_blank_csv_records():
    result = analyze_csv("user,at\na,2024-01-01\n\na,2024-01-08\n", "user", "at")
    assert _cell(result, "2024-01-01", 1)["source_rows"] == [4]


def test_invalid_mapping_and_non_iso_timestamp_are_reported():
    with pytest.raises(ValueError, match="Unknown user column"):
        analyze_csv("user,at\na,not-a-date\n", "missing", "at")
    with pytest.raises(ValueError, match="Invalid timestamp in CSV row 2"):
        analyze_csv("user,at\na,not-a-date\n", "user", "at")
