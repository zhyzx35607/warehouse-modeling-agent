import csv
from io import StringIO
from pathlib import Path

import pytest

from warehouse_modeling_agent.retention_cohorts import (
    analyze_csv,
    export_matrix_csv,
    export_summary_csv,
)

EXAMPLE = Path(__file__).parents[1] / "examples" / "retention_cohorts" / "activity.csv"


def _cell(result, cohort, age):
    return next(row for row in result["rows"] if row["cohort_period"] == cohort and row["age_period"] == age)


def test_distinct_weekly_returners_and_source_row_drillthrough():
    result = analyze_csv(
        EXAMPLE.read_text(), "user_id", "event_at", "week", signup_column="signup_date"
    )
    assert result["user_count"] == 5
    assert result["cutoff_period"] == "2024-02-12"
    boundary = result["date_preview"][-1]
    assert boundary["original_timestamp"] == "2024-02-01T00:30:00+02:00"
    assert boundary["interpreted_timestamp"] == "2024-01-31T22:30:00+00:00"
    assert boundary["period"] == "2024-01-29"
    assert boundary["original_signup_timestamp"] == "2024-02-01T00:30:00+02:00"
    assert boundary["interpreted_signup_timestamp"] == "2024-01-31T22:30:00+00:00"
    assert boundary["cohort_period"] == "2024-01-29"
    week_boundary = result["date_preview"][-2]
    assert week_boundary["interpreted_timestamp"] == "2024-01-07T22:30:00+00:00"
    assert week_boundary["period"] == "2024-01-01"
    first = _cell(result, "2024-01-01", 0)
    assert (first["cohort_size"], first["retained_users"], first["retention_rate"]) == (2, 2, 1.0)
    week_one = _cell(result, "2024-01-01", 1)
    assert week_one["retained_users"] == 2  # repeated activity still counts each customer once
    assert week_one["source_rows"] == [4, 6]
    assert week_one["source_row_details"][0] == {
        "row_number": 4,
        "values": {
            "user_id": "alice",
            "signup_date": "2024-01-01T08:00:00Z",
            "event_at": "2024-01-08T08:00:00Z",
            "event": "open",
        },
    }
    assert _cell(result, "2024-01-29", 0)["cohort_size"] == 2


def test_monthly_midmonth_cohort_sizes_and_count_percent_export():
    source = "customer,signup,at\na,2024-01-31,2024-01-31\na,2024-01-31,2024-02-01\nb,2024-02-29,2024-02-29\n"
    result = analyze_csv(source, "customer", "at", "month", "feb.csv", signup_column="signup")
    jan = _cell(result, "2024-01", 0)
    feb = _cell(result, "2024-01", 1)
    assert jan["cohort_size"] == 1 and jan["retained_users"] == 1
    assert feb["retained_users"] == 1 and feb["retention_rate"] == 1.0
    assert _cell(result, "2024-02", 0)["cohort_size"] == 1
    matrix = list(csv.DictReader(StringIO(export_matrix_csv(result))))
    assert matrix[0]["period_1_users"] == "1"
    assert matrix[0]["period_1_retention_pct"] == "100.0"
    assert matrix[1]["period_1_users"] == ""
    assert matrix[1]["period_1_retention_pct"] == ""
    assert "Each customer's cohort" in result["summary"]["cohort_definition"]
    assert "timezone_name,UTC" in export_summary_csv(result)


def test_signup_date_defines_cohort_before_first_activity():
    source = (
        "customer,signup_date,activity_date\n"
        "a,2025-01-01,2025-01-07\n"
        "b,2025-01-02,2025-01-08\n"
        "c,2025-01-07,2025-01-08\n"
    )
    result = analyze_csv(source, "customer", "activity_date", signup_column="signup_date")
    assert result["cohort_periods"] == ["2024-12-30", "2025-01-06"]
    assert _cell(result, "2024-12-30", 0)["cohort_size"] == 2
    assert _cell(result, "2024-12-30", 0)["retained_users"] == 0
    assert _cell(result, "2024-12-30", 1)["retained_users"] == 2


def test_timezone_converts_offset_timestamps_before_assigning_week():
    source = "customer,at\nwest,2025-01-06T00:30:00+02:00\nnaive,2025-01-06\n"
    result = analyze_csv(source, "customer", "at", timezone_name="America/Los_Angeles")
    assert result["timezone_name"] == "America/Los_Angeles"
    assert result["cohort_periods"] == ["2024-12-30", "2025-01-06"]
    assert result["date_preview"][0] == {
        "row_number": 2,
        "user_id": "west",
        "original_timestamp": "2025-01-06T00:30:00+02:00",
        "interpreted_timestamp": "2025-01-05T14:30:00-08:00",
        "period": "2024-12-30",
    }
    assert result["date_preview"][1]["interpreted_timestamp"] == "2025-01-06T00:00:00-08:00"


def test_cutoff_period_is_partial_and_later_periods_are_unobserved():
    source = "customer,at\na,2025-01-01\nb,2025-02-05\n"
    result = analyze_csv(source, "customer", "at", "week")
    zero = _cell(result, "2024-12-30", 1)
    current = _cell(result, "2024-12-30", 5)
    future = _cell(result, "2025-02-03", 1)
    assert zero["observed"] and zero["complete"] and zero["period_status"] == "complete" and zero["retained_users"] == 0
    assert current["observed"] and not current["complete"] and current["period_status"] == "incomplete" and current["retained_users"] == 0
    assert not future["observed"] and not future["complete"] and future["period_status"] == "future" and future["retained_users"] is None
    matrix = list(csv.DictReader(StringIO(result["matrix_csv"])))
    assert matrix[0]["period_5_users"] == "0"
    assert matrix[0]["period_5_status"] == "incomplete"
    assert matrix[1]["period_1_users"] == ""
    assert matrix[1]["period_1_status"] == "future"


def test_invalid_timezone_mapping_and_timestamps_are_clear():
    source = "user,at\na,not-a-date\n"
    with pytest.raises(ValueError, match="Unknown IANA timezone"):
        analyze_csv(source, "user", "at", timezone_name="Mars/Olympus")
    with pytest.raises(ValueError, match="Unknown user column"):
        analyze_csv(source, "missing", "at")
    with pytest.raises(ValueError, match="Invalid timestamp in CSV row 2"):
        analyze_csv(source, "user", "at")
    with pytest.raises(ValueError, match="Unknown signup column"):
        analyze_csv(source, "user", "at", signup_column="missing")
    conflicting_signups = (
        "user,signup,activity\na,2025-01-01,2025-01-02\na,2025-02-01,2025-02-02\n"
    )
    with pytest.raises(ValueError, match="signup period that conflicts"):
        analyze_csv(conflicting_signups, "user", "activity", signup_column="signup")
