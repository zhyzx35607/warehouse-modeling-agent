"""Retention cohorts from customer activity CSV files."""
from __future__ import annotations

import csv
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from pathlib import PurePath
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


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
        records.append((row_number, dict(zip(columns, row))))
    if not records:
        raise ValueError("CSV must include at least one activity row")
    return columns, records


def _parse_timestamp(value: str, row_number: int) -> datetime:
    text = value.strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), datetime.min.time())
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"Invalid timestamp in CSV row {row_number}: {text!r}; use an ISO date or timestamp"
        ) from exc


def _in_timezone(value: datetime, zone: ZoneInfo) -> datetime:
    """Interpret naive values in the chosen zone and convert aware values to it."""
    if value.tzinfo is None:
        return value.replace(tzinfo=zone)
    return value.astimezone(zone)


def _time_key(value: datetime) -> float:
    """Compare timestamps by instant, including ambiguous local DST times."""
    return value.astimezone(UTC).timestamp()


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
    """Return the definition and observation bounds for an analysis."""
    timezone_name = result["timezone_name"]
    signup_column = result.get("signup_column")
    cohort_definition = (
        f"Each customer's cohort is the calendar period containing their signup timestamp in "
        f"the {signup_column!r} column, interpreted in {timezone_name}."
        if signup_column else
        "Each customer's cohort is the calendar period containing their earliest observed "
        f"activity timestamp in this file, interpreted in {timezone_name}."
    )
    return {
        "source_name": result["source_name"],
        "period": result["period"],
        "period_label": result["period_label"],
        "timezone_name": timezone_name,
        "cohort_definition": cohort_definition,
        "signup_column": signup_column,
        "retained_user_definition": "A customer is counted once in a period when they have one or more activity rows in that period.",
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
        f"Timezone: {summary['timezone_name']}",
        f"Unique customers: {summary['user_count']}",
        f"Cohorts: {summary['cohort_count']}",
        f"Observation cutoff: {summary['cutoff']} ({summary['cutoff_period']})",
        f"Activity rows: {summary['source_row_count']}",
        "Cells for periods after the cutoff are unobserved and left blank in the matrix.",
        "Counts for the cutoff period may be partial.",
    ])


def export_matrix_csv(result: dict[str, Any]) -> str:
    """Export cohort sizes, retained counts, and retention percentages."""
    rows = result["rows"]
    max_age = max((row["age_period"] for row in rows), default=0)
    fields = ["cohort_period", "cohort_size"]
    for age in range(max_age + 1):
        fields.extend((f"period_{age}_users", f"period_{age}_retention_pct", f"period_{age}_status"))
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    cohorts = {row["cohort_period"] for row in rows}
    for cohort in sorted(cohorts):
        cohort_rows = [row for row in rows if row["cohort_period"] == cohort]
        record: dict[str, Any] = {
            "cohort_period": cohort,
            "cohort_size": cohort_rows[0]["cohort_size"],
        }
        for row in cohort_rows:
            record[f"period_{row['age_period']}_status"] = row["period_status"]
            if row["observed"]:
                record[f"period_{row['age_period']}_users"] = row["retained_users"]
                rate = row["retention_rate"]
                record[f"period_{row['age_period']}_retention_pct"] = rate * 100 if rate is not None else ""
            else:
                record[f"period_{row['age_period']}_users"] = ""
                record[f"period_{row['age_period']}_retention_pct"] = ""
        writer.writerow(record)
    return output.getvalue()


def export_summary_csv(result: dict[str, Any]) -> str:
    """Export the calculation definition and observation cutoff as CSV."""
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
    timezone_name: str = "UTC",
    signup_column: str | None = None,
) -> dict[str, Any]:
    """Build a long-form retention grid from an activity CSV.

    If ``signup_column`` is provided, its calendar period defines each customer's
    cohort and ``timestamp_column`` supplies their activity timestamps. Signup
    values must map a customer to one consistent period, and no activity can
    precede that customer's signup timestamp. Without it, the cohort is the
    customer's earliest observed activity period for backwards compatibility.
    Weeks start Monday and months start on the first in ``timezone_name``.
    Offset timestamps are converted to that zone; naive timestamps and date-only
    values are interpreted there. CSV source row numbers count from the first
    data row as row 2.
    """
    if period not in {"week", "month"}:
        raise ValueError("Period must be 'week' or 'month'")
    if not isinstance(timezone_name, str) or not timezone_name.strip():
        raise ValueError("Choose an IANA timezone such as UTC or America/Los_Angeles")
    timezone_name = timezone_name.strip()
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown IANA timezone: {timezone_name}") from exc

    columns, records = _read_csv(csv_text)
    if user_column not in columns:
        raise ValueError(f"Unknown user column: {user_column}")
    if timestamp_column not in columns:
        raise ValueError(f"Unknown timestamp column: {timestamp_column}")
    if user_column == timestamp_column:
        raise ValueError("User and timestamp columns must be different")
    if signup_column is not None:
        if signup_column not in columns:
            raise ValueError(f"Unknown signup column: {signup_column}")
        if signup_column in {user_column, timestamp_column}:
            raise ValueError("Customer, signup, and activity columns must be different")

    activities: list[dict[str, Any]] = []
    date_preview = []
    latest: tuple[float, datetime] | None = None
    signup_periods: dict[str, date] = {}
    for row_number, record in records:
        user = record[user_column].strip()
        if not user:
            raise ValueError(f"CSV row {row_number} has a blank user ID")
        original_timestamp = record[timestamp_column]
        timestamp = _in_timezone(_parse_timestamp(original_timestamp, row_number), zone)
        start = _period_start(timestamp, period)
        signup_timestamp = None
        signup_start = None
        if signup_column is not None:
            original_signup = record[signup_column]
            if not original_signup.strip():
                raise ValueError(f"CSV row {row_number} has a blank signup timestamp")
            signup_timestamp = _in_timezone(_parse_timestamp(original_signup, row_number), zone)
            signup_start = _period_start(signup_timestamp, period)
            prior_signup_start = signup_periods.setdefault(user, signup_start)
            if prior_signup_start != signup_start:
                raise ValueError(
                    f"CSV row {row_number} gives customer {user!r} a signup period that "
                    "conflicts with their earlier rows"
                )
            if _time_key(timestamp) < _time_key(signup_timestamp):
                raise ValueError(
                    f"CSV row {row_number} has activity before customer {user!r}'s signup timestamp"
                )
        activity = {
            "user_id": user,
            "timestamp": timestamp,
            "period_start": start,
            "signup_period": signup_start,
            "row_number": row_number,
            "record": record,
        }
        activities.append(activity)
        if len(date_preview) < 12:
            preview_row = {
                "row_number": row_number,
                "user_id": user,
                "original_timestamp": original_timestamp,
                "interpreted_timestamp": timestamp.isoformat(),
                "period": _period_label(start, period),
            }
            if signup_column is not None:
                preview_row.update({
                    "original_signup_timestamp": original_signup,
                    "interpreted_signup_timestamp": signup_timestamp.isoformat(),
                    "cohort_period": _period_label(signup_start, period),
                })
            date_preview.append(preview_row)
        key = _time_key(timestamp)
        if latest is None or key > latest[0]:
            latest = (key, timestamp)

    assert latest is not None
    cohort_start: dict[str, date] = {}
    cohort_users: dict[date, set[str]] = {}
    period_user_rows: dict[tuple[str, date], list[int]] = {}
    records_by_row: dict[int, dict[str, str]] = {}
    for activity in activities:
        user = activity["user_id"]
        start = activity["period_start"]
        candidate_cohort = activity["signup_period"] or start
        if signup_column:
            cohort_start[user] = candidate_cohort
        else:
            cohort_start[user] = min(start, cohort_start.get(user, start))
        period_user_rows.setdefault((user, start), []).append(activity["row_number"])
        records_by_row[activity["row_number"]] = activity["record"]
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
            complete = observed and activity_start < cutoff_start
            period_status = "future" if not observed else "complete" if complete else "incomplete"
            contributors: list[dict[str, Any]] = []
            contributing_rows: list[int] = []
            if observed:
                for user in sorted(cohort_users[cohort]):
                    user_rows = period_user_rows.get((user, activity_start), [])
                    if user_rows:
                        contributors.append({"user_id": user, "source_rows": user_rows})
                        contributing_rows.extend(user_rows)
            contributing_rows.sort()
            retained = len(contributors) if observed else None
            rows.append({
                "cohort_period": _period_label(cohort, period),
                "activity_period": _period_label(activity_start, period),
                "age_period": age,
                "cohort_size": size,
                "retained_users": retained,
                "retention_rate": (retained / size) if observed and size else None,
                "observed": observed,
                "complete": complete,
                "period_status": period_status,
                "users": [item["user_id"] for item in contributors] if observed else None,
                "source_rows": contributing_rows if observed else None,
                "source_row_details": [
                    {"row_number": row_number, "values": records_by_row[row_number]}
                    for row_number in contributing_rows
                ] if observed else None,
                "contributors": contributors if observed else None,
            })

    display_name = PurePath(source_name.replace("\\", "/")).name or "activity.csv"
    result: dict[str, Any] = {
        "columns": columns,
        "preview": [record for _, record in records[:12]],
        "date_preview": date_preview,
        "source_name": display_name,
        "user_column": user_column,
        "timestamp_column": timestamp_column,
        "signup_column": signup_column,
        "period": period,
        "period_label": "Weekly (Monday start)" if period == "week" else "Monthly",
        "timezone_name": timezone_name,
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
