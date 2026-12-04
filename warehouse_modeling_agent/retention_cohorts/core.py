"""Small, dependency-free retention cohort calculations for uploaded CSV data."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from pathlib import PurePath
from typing import Any


def _read_csv(csv_text: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV content is required")
    try:
        values = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline="")))
    except csv.Error as exc:
        raise ValueError(f"Could not read CSV: {exc}") from exc
    if not values:
        raise ValueError("CSV must include a header row")
    columns = [value.strip() for value in values[0]]
    if len(columns) < 2 or any(not value for value in columns):
        raise ValueError("CSV column names must not be blank")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV column names must be unique")
    records = []
    for row_number, row in enumerate(values[1:], start=2):
        if not row or all(not value.strip() for value in row):
            continue
        if len(row) != len(columns):
            raise ValueError(f"CSV row {row_number} has {len(row)} values, expected {len(columns)}")
        records.append((row_number, {column: value for column, value in zip(columns, row)}))
    if not records:
        raise ValueError("CSV must include at least one activity row")
    return columns, records


def _parse_timestamp(value: str, row_number: int) -> datetime:
    text = value.strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), datetime.min.time())
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid timestamp in CSV row {row_number}: {text!r}; use an ISO date or timestamp") from exc


def _time_key(value: datetime) -> float:
    """Compare aware and naive timestamps consistently; naive values are UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.timestamp()


def _period_start(value: datetime, period: str) -> date:
    day = value.date()
    if period == "week":
        return day - timedelta(days=day.weekday())
    return date(day.year, day.month, 1)


def _period_label(value: date, period: str) -> str:
    return value.isoformat() if period == "week" else value.strftime("%Y-%m")


def _period_age(start: date, end: date, period: str) -> int:
    if period == "week":
        return (end - start).days // 7
    return (end.year - start.year) * 12 + end.month - start.month


def _period_at(start: date, age: int, period: str) -> date:
    if period == "week":
        return start + timedelta(weeks=age)
    index = start.year * 12 + start.month - 1 + age
    return date(index // 12, index % 12 + 1, 1)


def summarize(result: dict[str, Any]) -> dict[str, Any]:
    """Return the concise definition and observation bounds for an analysis."""
    return {
        "source_name": result["source_name"],
        "period": result["period"],
        "period_label": result["period_label"],
        "cohort_definition": "A user's cohort is the calendar period of their first observed activity in this file.",
        "retained_user_definition": "A user is counted once in a period when they have one or more activity rows in that period.",
        "user_count": result["user_count"],
        "cohort_count": len(result["cohort_periods"]),
        "cutoff": result["cutoff"],
        "cutoff_period": result["cutoff_period"],
        "source_row_count": result["source_row_count"],
    }


def _summary_text(summary: dict[str, Any]) -> str:
    return "\n".join([
        "Retention cohort calculation",
        f"Source: {summary['source_name']}",
        f"Cohort definition: {summary['cohort_definition']}",
        f"Retention count: {summary['retained_user_definition']}",
        f"Period: {summary['period_label']}",
        f"Unique users: {summary['user_count']}",
        f"Cohorts: {summary['cohort_count']}",
        f"Observation cutoff: {summary['cutoff']} ({summary['cutoff_period']})",
        f"Activity rows: {summary['source_row_count']}",
        "Future periods after the cutoff are unobserved and are left blank in the matrix.",
    ])


def export_matrix_csv(result: dict[str, Any]) -> str:
    """Export each cohort as a wide matrix with both counts and rates."""
    rows = result["rows"]
    max_age = max((row["age_period"] for row in rows), default=0)
    fields = ["cohort_period", "cohort_size"]
    for age in range(max_age + 1):
        fields.extend((f"period_{age}_users", f"period_{age}_retention"))
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    cohorts = {row["cohort_period"] for row in rows}
    for cohort in sorted(cohorts):
        cohort_rows = [row for row in rows if row["cohort_period"] == cohort]
        record: dict[str, Any] = {"cohort_period": cohort, "cohort_size": cohort_rows[0]["cohort_size"]}
        for row in cohort_rows:
            if row["observed"]:
                record[f"period_{row['age_period']}_users"] = row["retained_users"]
                record[f"period_{row['age_period']}_retention"] = row["retention_rate"]
            else:
                record[f"period_{row['age_period']}_users"] = ""
                record[f"period_{row['age_period']}_retention"] = ""
        writer.writerow(record)
    return output.getvalue()


def export_summary_csv(result: dict[str, Any]) -> str:
    """Export the calculation definition and observation cutoff as two-column CSV."""
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["item", "value"])
    writer.writerows(summarize(result).items())
    return output.getvalue()


def analyze_csv(
    csv_text: str,
    user_column: str,
    timestamp_column: str,
    period: str = "week",
    source_name: str = "activity.csv",
) -> dict[str, Any]:
    """Build a long-form retention grid from an activity CSV.

    Calendar periods use the date written in the timestamp: weeks start Monday,
    and months start on the first. CSV data row references are one-based after
    the header (the first record is row 2).
    """
    if period not in {"week", "month"}:
        raise ValueError("Period must be 'week' or 'month'")
    columns, records = _read_csv(csv_text)
    if user_column not in columns:
        raise ValueError(f"Unknown user column: {user_column}")
    if timestamp_column not in columns:
        raise ValueError(f"Unknown timestamp column: {timestamp_column}")
    if user_column == timestamp_column:
        raise ValueError("User and timestamp columns must be different")

    activities: list[dict[str, Any]] = []
    latest: tuple[float, datetime] | None = None
    for row_number, record in records:
        user = record[user_column].strip()
        if not user:
            raise ValueError(f"CSV row {row_number} has a blank user ID")
        timestamp = _parse_timestamp(record[timestamp_column], row_number)
        start = _period_start(timestamp, period)
        activities.append({"user_id": user, "timestamp": timestamp, "period_start": start, "row_number": row_number})
        key = _time_key(timestamp)
        if latest is None or key > latest[0]:
            latest = (key, timestamp)

    assert latest is not None
    cohort_start: dict[str, date] = {}
    cohort_users: dict[date, set[str]] = {}
    period_users: dict[tuple[str, date], dict[str, list[int]]] = {}
    for activity in activities:
        user, start = activity["user_id"], activity["period_start"]
        if user not in cohort_start or start < cohort_start[user]:
            cohort_start[user] = start
        period_users.setdefault((user, start), {}).setdefault(user, []).append(activity["row_number"])
    for user, start in cohort_start.items():
        cohort_users.setdefault(start, set()).add(user)

    cutoff_date = latest[1].date()
    cutoff_start = _period_start(latest[1], period)
    starts = sorted(cohort_users)
    max_age = max((_period_age(start, cutoff_start, period) for start in starts), default=0)
    rows: list[dict[str, Any]] = []
    for cohort in starts:
        size = len(cohort_users[cohort])
        for age in range(max_age + 1):
            activity_start = _period_at(cohort, age, period)
            observed = activity_start <= cutoff_start
            contributors: list[dict[str, Any]] = []
            if observed:
                for user in sorted(cohort_users[cohort]):
                    source_rows = period_users.get((user, activity_start), {}).get(user, [])
                    if source_rows:
                        contributors.append({"user_id": user, "source_rows": source_rows})
            retained = len(contributors) if observed else None
            source_rows = sorted(
                row_number
                for contributor in contributors
                for row_number in contributor["source_rows"]
            )
            rows.append({
                "cohort_period": _period_label(cohort, period),
                "activity_period": _period_label(activity_start, period),
                "age_period": age,
                "cohort_size": size,
                "retained_users": retained,
                "retention_rate": (retained / size) if observed and size else None,
                "observed": observed,
                "users": [item["user_id"] for item in contributors] if observed else None,
                "source_rows": source_rows if observed else None,
                "contributors": contributors if observed else None,
            })

    display_name = PurePath(source_name.replace("\\", "/")).name or "activity.csv"
    result: dict[str, Any] = {
        "columns": columns,
        "preview": [record for _, record in records[:12]],
        "source_name": display_name,
        "user_column": user_column,
        "timestamp_column": timestamp_column,
        "period": period,
        "period_label": "Weekly (Monday start)" if period == "week" else "Monthly",
        "user_count": len(cohort_start),
        "cutoff": latest[1].isoformat(),
        "cutoff_date": cutoff_date.isoformat(),
        "cutoff_period": _period_label(cutoff_start, period),
        "cohort_periods": [_period_label(start, period) for start in starts],
        "source_row_count": len(activities),
        "rows": rows,
    }
    result["matrix_csv"] = export_matrix_csv(result)
    result["csv"] = result["matrix_csv"]
    result["summary"] = summarize(result)
    result["summary_text"] = _summary_text(result["summary"])
    result["summary_csv"] = export_summary_csv(result)
    return result
