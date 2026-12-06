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
    if period == "day":
        return day
    if period == "week":
        return day - timedelta(days=day.weekday())
    return date(day.year, day.month, 1)


def _period_label(value: date, period: str) -> str:
    return value.strftime("%Y-%m") if period == "month" else value.isoformat()


def _period_age(start: date, end: date, period: str) -> int:
    if period == "day":
        return (end - start).days
    if period == "week":
        return (end - start).days // 7
    return (end.year - start.year) * 12 + end.month - start.month


def _period_at(start: date, age: int, period: str) -> date:
    if period == "day":
        return start + timedelta(days=age)
    if period == "week":
        return start + timedelta(weeks=age)
    index = start.year * 12 + start.month - 1 + age
    return date(index // 12, index % 12 + 1, 1)


def summarize(result: dict[str, Any]) -> dict[str, Any]:
    """Return the definition and observation bounds for an analysis."""
    timezone_name = result["timezone_name"]
    signup_column = result.get("signup_column")
    new_user_event = result.get("new_user_event")
    if new_user_event is not None:
        cohort_definition = (
            f"每位用户首次发生事件字段 {result['event_column']!r}={new_user_event!r} 的日期所属周期，"
            f"时间按 {timezone_name} 解释。"
        )
        retained_definition = (
            f"每位用户在新增事件之后，每个周期内至少发生一次 {result['return_event']!r} 回访事件时计数一次。"
        )
    else:
        cohort_definition = (
            f"Each customer's cohort is the calendar period containing their signup timestamp in "
            f"the {signup_column!r} column, interpreted in {timezone_name}."
            if signup_column else
            "Each customer's cohort is the calendar period containing their earliest observed "
            f"activity timestamp in this file, interpreted in {timezone_name}."
        )
        retained_definition = "A customer is counted once in a period when they have one or more activity rows in that period."
    summary = {
        "source_name": result["source_name"],
        "period": result["period"],
        "period_label": result["period_label"],
        "timezone_name": timezone_name,
        "cohort_definition": cohort_definition,
        "signup_column": signup_column,
        "retained_user_definition": retained_definition,
        "user_count": result["user_count"],
        "cohort_count": len(result["cohort_periods"]),
        "cutoff": result["cutoff"],
        "cutoff_period": result["cutoff_period"],
        "source_row_count": result["source_row_count"],
    }
    if new_user_event is not None:
        summary.update({
            "event_column": result["event_column"],
            "new_user_event": new_user_event,
            "return_event": result["return_event"],
        })
    return summary


def _summary_text(summary: dict[str, Any]) -> str:
    if summary.get("new_user_event") is not None:
        period_label = "每日" if summary["period"] == "day" else "每周（周一开始）"
        return "\n".join([
            "留存队列计算说明",
            f"数据文件：{summary['source_name']}",
            f"新增用户事件：{summary['new_user_event']}（字段 {summary['event_column']}）",
            f"回访事件：{summary['return_event']}",
            f"队列规则：每位用户首次发生新增用户事件的日期所属{period_label}队列",
            f"回访口径：每位用户在每个观察期内最多计数一次",
            f"时区：{summary['timezone_name']}",
            f"用户数：{summary['user_count']}",
            f"队列数：{summary['cohort_count']}",
            f"观察截止：{summary['cutoff']}（{summary['cutoff_period']}）",
            f"事件明细行数：{summary['source_row_count']}",
            "观察截止期之后的单元格尚未到期；截止期为部分观察期。",
        ])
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


def _sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _retention_sql(
    user_column: str,
    timestamp_column: str,
    event_column: str,
    new_user_event: str,
    return_event: str,
    period: str,
    timezone_name: str,
) -> str:
    """Render the DuckDB query that corresponds to the event-based cohort calculation."""
    grain = "day" if period == "day" else "week"
    interval = "day" if period == "day" else "week"
    user = _sql_identifier(user_column)
    timestamp = _sql_identifier(timestamp_column)
    event = _sql_identifier(event_column)
    zone = _sql_literal(timezone_name)
    has_offset = "regexp_matches(CAST(" + timestamp + " AS VARCHAR), '([Zz]|[+-][0-9]{2}(:?[0-9]{2})?)$')"
    local_timestamp = (
        "TIMEZONE(" + zone + ", CASE WHEN " + has_offset
        + " THEN CAST(" + timestamp + " AS TIMESTAMPTZ)"
        + " ELSE CAST(" + timestamp + " AS TIMESTAMP) AT TIME ZONE " + zone + " END)"
    )
    new_event = _sql_literal(new_user_event)
    returning_event = _sql_literal(return_event)
    age_unit = _sql_literal(grain)
    return f"""-- 以 activity_csv 表示已导入的 CSV；按所选时区解释无时区时间，并将带偏移时间换算到该时区。
WITH source_events AS (
    SELECT CAST({user} AS VARCHAR) AS user_id,
           {local_timestamp} AS event_at,
           CAST({event} AS VARCHAR) AS event_type
    FROM activity_csv
), first_new_event AS (
    SELECT user_id, MIN(event_at) AS cohort_at
    FROM source_events
    WHERE event_type = {new_event}
    GROUP BY user_id
), cohort_users AS (
    SELECT user_id, cohort_at,
           DATE_TRUNC('{grain}', cohort_at) AS cohort_period
    FROM first_new_event
), cohort_sizes AS (
    SELECT cohort_period, COUNT(DISTINCT user_id) AS cohort_size
    FROM cohort_users
    GROUP BY cohort_period
), cutoff AS (
    SELECT DATE_TRUNC('{grain}', MAX(event_at)) AS cutoff_period
    FROM source_events
), max_age AS (
    SELECT COALESCE(DATE_DIFF({age_unit}, MIN(cohort_period), cutoff_period), 0) AS age_period
    FROM cohort_sizes CROSS JOIN cutoff
    GROUP BY cutoff_period
), period_grid AS (
    SELECT s.cohort_period, ages.age_period,
           s.cohort_period + ages.age_period * INTERVAL '1 {interval}' AS activity_period,
           s.cohort_size
    FROM cohort_sizes AS s
    CROSS JOIN max_age AS m
    CROSS JOIN generate_series(0, m.age_period) AS ages(age_period)
), return_counts AS (
    SELECT c.cohort_period,
           DATE_DIFF({age_unit}, c.cohort_period, DATE_TRUNC('{grain}', e.event_at)) AS age_period,
           COUNT(DISTINCT c.user_id) AS retained_users
    FROM cohort_users AS c
    JOIN source_events AS e
      ON e.user_id = c.user_id
     AND e.event_type = {returning_event}
     AND e.event_at > c.cohort_at
    GROUP BY c.cohort_period, age_period
)
SELECT g.cohort_period, g.age_period, g.cohort_size,
       CASE WHEN g.activity_period > c.cutoff_period THEN NULL
            ELSE COALESCE(r.retained_users, 0) END AS retained_users,
       CASE WHEN g.activity_period > c.cutoff_period THEN NULL
            ELSE COALESCE(r.retained_users, 0)::DOUBLE / g.cohort_size END AS retention_rate,
       CASE WHEN g.activity_period > c.cutoff_period THEN '尚未到期'
            WHEN g.activity_period < c.cutoff_period THEN '已完成'
            ELSE '观察中' END AS period_status
FROM period_grid AS g
CROSS JOIN cutoff AS c
LEFT JOIN return_counts AS r
  ON r.cohort_period = g.cohort_period AND r.age_period = g.age_period
ORDER BY g.cohort_period, g.age_period;"""


def analyze_csv(
    csv_text: str,
    user_column: str,
    timestamp_column: str,
    period: str = "week",
    source_name: str = "activity.csv",
    timezone_name: str = "UTC",
    signup_column: str | None = None,
    event_column: str | None = None,
    new_user_event: str | None = None,
    return_event: str | None = None,
) -> dict[str, Any]:
    """Build a long-form retention grid from an activity CSV.

    If event mappings are provided, the earliest ``new_user_event`` per customer
    defines their cohort and distinct ``return_event`` users populate each period.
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
    if period not in {"day", "week", "month"}:
        raise ValueError("Period must be 'day', 'week', or 'month'")
    event_mode = any(value is not None for value in (event_column, new_user_event, return_event))
    if event_mode:
        if period not in {"day", "week"}:
            raise ValueError("事件留存仅支持日粒度或周粒度")
        if not all(value is not None for value in (event_column, new_user_event, return_event)):
            raise ValueError("请选择事件类型字段、新增用户事件和回访事件")
        if signup_column is not None:
            raise ValueError("请使用事件类型生成队列，不要同时指定注册时间字段")
        if not isinstance(new_user_event, str) or not new_user_event.strip():
            raise ValueError("请选择新增用户事件")
        if not isinstance(return_event, str) or not return_event.strip():
            raise ValueError("请选择回访事件")
        new_user_event = new_user_event.strip()
        return_event = return_event.strip()
        if new_user_event == return_event:
            raise ValueError("新增用户事件和回访事件必须选择不同的事件类型")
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
    if event_mode:
        if event_column not in columns:
            raise ValueError(f"找不到事件类型字段：{event_column}")
        if event_column in {user_column, timestamp_column}:
            raise ValueError("用户标识、事件时间和事件类型必须映射到不同字段")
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
            "event_type": record[event_column].strip() if event_mode else None,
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
            if event_mode:
                preview_row["event_type"] = activity["event_type"]
            date_preview.append(preview_row)
        key = _time_key(timestamp)
        if latest is None or key > latest[0]:
            latest = (key, timestamp)

    assert latest is not None
    cohort_start: dict[str, date] = {}
    cohort_timestamp: dict[str, datetime] = {}
    cohort_users: dict[date, set[str]] = {}
    period_user_rows: dict[tuple[str, date], list[int]] = {}
    records_by_row: dict[int, dict[str, str]] = {}
    if event_mode:
        for activity in activities:
            if activity["event_type"] != new_user_event:
                continue
            user = activity["user_id"]
            current = cohort_timestamp.get(user)
            if current is None or _time_key(activity["timestamp"]) < _time_key(current):
                cohort_timestamp[user] = activity["timestamp"]
        if not cohort_timestamp:
            raise ValueError(f"没有用户发生所选新增用户事件：{new_user_event}")
        if not any(activity["event_type"] == return_event for activity in activities):
            raise ValueError(f"没有明细行包含所选回访事件：{return_event}")
        for user, timestamp in cohort_timestamp.items():
            cohort_start[user] = _period_start(timestamp, period)
        for activity in activities:
            user = activity["user_id"]
            if user not in cohort_timestamp:
                continue
            if activity["event_type"] != return_event:
                continue
            if _time_key(activity["timestamp"]) <= _time_key(cohort_timestamp[user]):
                continue
            period_user_rows.setdefault((user, activity["period_start"]), []).append(activity["row_number"])
            records_by_row[activity["row_number"]] = activity["record"]
    else:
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
        "period_label": "Daily" if period == "day" else "Weekly (Monday start)" if period == "week" else "Monthly",
        "timezone_name": timezone_name,
        "user_count": len(cohort_start),
        "cutoff": latest[1].isoformat(),
        "cutoff_date": cutoff_date.isoformat(),
        "cutoff_period": _period_label(cutoff_start, period),
        "cohort_periods": [_period_label(start, period) for start in starts],
        "source_row_count": len(activities),
        "event_column": event_column,
        "new_user_event": new_user_event,
        "return_event": return_event,
        "rows": rows,
    }
    if event_mode:
        result["sql"] = _retention_sql(
            user_column, timestamp_column, event_column, new_user_event,
            return_event, period, timezone_name,
        )
    result["matrix_csv"] = export_matrix_csv(result)
    result["csv"] = result["matrix_csv"]
    result["summary"] = summarize(result)
    result["summary_text"] = _summary_text(result["summary"])
    result["summary_csv"] = export_summary_csv(result)
    return result
