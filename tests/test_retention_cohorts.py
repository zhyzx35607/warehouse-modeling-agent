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
    assert week_one["source_rows"] == [4, 6, 14]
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
    with pytest.raises(ValueError, match="未知时区"):
        analyze_csv(source, "user", "at", timezone_name="Mars/Olympus")
    with pytest.raises(ValueError, match="找不到用户标识字段"):
        analyze_csv(source, "missing", "at")
    with pytest.raises(ValueError, match="CSV 第 2 行的时间格式无效"):
        analyze_csv(source, "user", "at")
    with pytest.raises(ValueError, match="找不到注册时间字段"):
        analyze_csv(source, "user", "at", signup_column="missing")
    conflicting_signups = (
        "user,signup,activity\na,2025-01-01,2025-01-02\na,2025-02-01,2025-02-02\n"
    )
    with pytest.raises(ValueError, match="注册周期与该用户其他记录冲突"):
        analyze_csv(conflicting_signups, "user", "activity", signup_column="signup")


def test_event_retention_uses_first_acquisition_distinct_returns_and_unmatured_days():
    source = (
        "user,at,event\n"
        "alice,2025-01-02T08:00:00,signup\n"
        "alice,2025-01-01T08:00:00,signup\n"
        "alice,2025-01-01T09:00:00,return\n"
        "alice,2025-01-02T09:00:00,return\n"
        "alice,2025-01-02T09:00:00,return\n"
        "bob,2025-01-01T23:00:00,return\n"
        "bob,2025-01-02T08:00:00,signup\n"
        "bob,2025-01-02T09:00:00,return\n"
        "carol,2025-01-01,return\n"
        "dave,2025-01-05,signup\n"
    )
    result = analyze_csv(
        source, "user", "at", "day", event_column="event",
        new_user_event="signup", return_event="return",
    )
    jan1_age0 = _cell(result, "2025-01-01", 0)
    jan1_age1 = _cell(result, "2025-01-01", 1)
    jan2_age0 = _cell(result, "2025-01-02", 0)
    jan5_age0 = _cell(result, "2025-01-05", 0)
    assert result["user_count"] == 3  # Carol has no acquisition event.
    assert (jan1_age0["cohort_size"], jan1_age0["retained_users"]) == (1, 1)
    assert jan1_age1["retained_users"] == 1  # Alice's duplicate return is de-duplicated.
    assert jan1_age1["source_rows"] == [5, 6]  # Both rows are drillable even though one user is counted.
    assert (jan2_age0["cohort_size"], jan2_age0["retained_users"]) == (1, 1)
    assert jan5_age0["cohort_size"] == 1 and jan5_age0["retained_users"] == 0
    assert jan5_age0["retention_rate"] == 0
    future = _cell(result, "2025-01-05", 1)
    assert future["period_status"] == "future" and future["retained_users"] is None
    exported = list(csv.DictReader(StringIO(result["matrix_csv"])))
    dave = next(row for row in exported if row["cohort_period"] == "2025-01-05")
    assert dave["cohort_size"] == "1" and dave["period_0_users"] == "0"
    assert dave["period_0_retention_pct"] == "0.0" and dave["period_1_users"] == ""
    assert "event_type = 'signup'" in result["sql"]
    assert "event_type = 'return'" in result["sql"]
    assert "COUNT(DISTINCT c.user_id)" in result["sql"]
    assert "尚未到期" in result["sql"]
    assert "新增用户事件：signup" in result["summary_text"]


def test_event_retention_weekly_counts_selected_return_events_only():
    source = (
        "user,at,event\n"
        "alice,2025-01-06,signup\n"
        "alice,2025-01-07,return\n"
        "alice,2025-01-08,return\n"
        "alice,2025-01-13,return\n"
        "bob,2025-01-06,signup\n"
        "bob,2025-01-08,return\n"
        "bob,2025-01-08,view\n"
        "carol,2025-01-20,signup\n"
    )
    result = analyze_csv(
        source, "user", "at", "week", event_column="event",
        new_user_event="signup", return_event="return",
    )
    first_week = _cell(result, "2025-01-06", 0)
    second_week = _cell(result, "2025-01-06", 1)
    assert (first_week["cohort_size"], first_week["retained_users"]) == (2, 2)
    assert second_week["retained_users"] == 1
    assert second_week["retention_rate"] == 0.5
    assert second_week["source_rows"] == [5]
    assert _cell(result, "2025-01-20", 1)["period_status"] == "future"
    with pytest.raises(ValueError, match="必须选择不同"):
        analyze_csv(
            source, "user", "at", "week", event_column="event",
            new_user_event="signup", return_event="signup",
        )


def test_event_export_formats_percentages_like_the_heatmap():
    source = (
        "user,at,event\n"
        "alice,2025-01-06,signup\n"
        "alice,2025-01-13,return\n"
        "bob,2025-01-06,signup\n"
        "carol,2025-01-06,signup\n"
    )
    result = analyze_csv(
        source, "user", "at", "week", event_column="event",
        new_user_event="signup", return_event="return",
    )
    cell = _cell(result, "2025-01-06", 1)
    exported = next(
        row for row in csv.DictReader(StringIO(result["matrix_csv"]))
        if row["cohort_period"] == "2025-01-06"
    )
    assert result["summary"]["period_label"] == "按周（周一开始）"
    assert (cell["cohort_size"], cell["retained_users"], cell["retention_rate"]) == (3, 1, 1 / 3)
    assert exported["period_1_retention_pct"] == "33.3"


def test_displayed_duckdb_sql_matches_daily_and_weekly_event_grids():
    import duckdb

    with duckdb.connect() as connection:
        connection.register("activity_csv", connection.read_csv(str(EXAMPLE.resolve())))
        for period in ("day", "week"):
            result = analyze_csv(
                EXAMPLE.read_text(), "user_id", "event_at", period,
                event_column="event", new_user_event="signup", return_event="open",
            )
            sql_rows = connection.execute(result["sql"]).fetchall()
            sql_grid = {
                (cohort_period.date().isoformat(), age_period): (size, users, rate)
                for cohort_period, age_period, size, users, rate, _ in sql_rows
            }
            assert len(sql_grid) == len(result["rows"])
            for row in result["rows"]:
                key = (row["cohort_period"], row["age_period"])
                assert sql_grid[key] == (
                    row["cohort_size"], row["retained_users"], row["retention_rate"]
                )
