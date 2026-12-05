"""Sequential conversion funnels over an uploaded event CSV."""
from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
from typing import Any, Sequence

MAX_CSV_BYTES = 4 * 1024 * 1024


def _read_csv(csv_text: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV content is required")
    if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("CSV must be 4 MiB or smaller")
    try:
        rows = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline="")))
    except csv.Error as exc:
        raise ValueError(f"Could not read CSV: {exc}") from exc
    if not rows:
        raise ValueError("CSV must include a header row")
    columns = [column.strip() for column in rows[0]]
    if len(columns) < 3 or any(not column for column in columns):
        raise ValueError("CSV must have at least three non-blank column names")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV column names must be unique")
    records = []
    for row_number, values in enumerate(rows[1:], start=2):
        if not values or all(not value.strip() for value in values):
            continue
        if len(values) != len(columns):
            raise ValueError(f"CSV row {row_number} has {len(values)} values, expected {len(columns)}")
        records.append((row_number, dict(zip(columns, values))))
    if not records:
        raise ValueError("CSV must include at least one event row")
    return columns, records


def preview_csv(csv_text: str) -> dict[str, Any]:
    """Return the upload's mapped-column choices and a small source preview."""
    columns, records = _read_csv(csv_text)
    return {"columns": columns, "preview": [values for _, values in records[:12]], "row_count": len(records)}


def _parse_date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must use YYYY-MM-DD") from exc


def _parse_timestamp(value: str, row_number: int) -> datetime:
    text = value.strip()
    try:
        parsed = (datetime.combine(date.fromisoformat(text), time.min)
                  if len(text) == 10 else datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError as exc:
        raise ValueError(f"Invalid timestamp in CSV row {row_number}: {text!r}; use an ISO date or timestamp") from exc
    # Treat timestamps without an offset as UTC; convert offset timestamps to
    # the same instant so event ordering works across mixed CSV formats.
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


def analyze_funnel(
    csv_text: str,
    user_column: str,
    event_column: str,
    timestamp_column: str,
    steps: Sequence[str],
    start_date: str,
    end_date: str,
    completion_window_days: int | None = None,
    source_name: str = "upload.csv",
) -> dict[str, Any]:
    """Count users completing an ordered event sequence in an inclusive date range.

    Each user contributes at most once to a step. Matching events are selected
    in timestamp order (source row number breaks timestamp ties), and later
    repetitions remain available for later funnel steps. A completion window,
    when set, runs from the user's first step and includes its exact boundary.
    """
    columns, records = _read_csv(csv_text)
    mapping = (user_column, event_column, timestamp_column)
    if any(column not in columns for column in mapping):
        missing = next(column for column in mapping if column not in columns)
        raise ValueError(f"Unknown mapped column: {missing}")
    if len(set(mapping)) != 3:
        raise ValueError("User, event, and timestamp columns must be different")
    if isinstance(steps, (str, bytes)) or not isinstance(steps, Sequence):
        raise ValueError("Choose an ordered list of at least two event names")
    event_steps = [str(step).strip() for step in steps]
    if len(event_steps) < 2 or any(not step for step in event_steps):
        raise ValueError("Choose at least two non-blank funnel steps")
    if len(event_steps) > 20:
        raise ValueError("A funnel can have at most 20 steps")
    if completion_window_days is not None and (type(completion_window_days) is not int or completion_window_days < 0):
        raise ValueError("Completion window must be a non-negative whole number of days")
    first_day = _parse_date(start_date, "Start date")
    last_day = _parse_date(end_date, "End date")
    if last_day < first_day:
        raise ValueError("End date must be on or after start date")
    range_start = datetime.combine(first_day, time.min, tzinfo=timezone.utc)
    range_end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=timezone.utc)

    users: dict[str, list[dict[str, Any]]] = {}
    in_range_rows = []
    for row_number, values in records:
        user_id = values[user_column].strip()
        event_name = values[event_column].strip()
        if not user_id or not event_name:
            raise ValueError(f"CSV row {row_number} needs a user ID and event name")
        timestamp = _parse_timestamp(values[timestamp_column], row_number)
        if range_start <= timestamp < range_end:
            row = {
                "row_number": row_number,
                "timestamp": timestamp.isoformat(),
                "event_name": event_name,
                "values": values,
            }
            users.setdefault(user_id, []).append(row)
            in_range_rows.append(row)

    for user_events in users.values():
        user_events.sort(key=lambda row: (row["timestamp"], row["row_number"]))

    journeys: list[dict[str, Any]] = []
    for user_id in sorted(users, key=lambda value: (value.casefold(), value)):
        events = users[user_id]
        matched_steps: list[dict[str, Any]] = []
        cursor = 0
        entry_time: datetime | None = None
        for step_number, event_name in enumerate(event_steps, start=1):
            matched = None
            for event_index in range(cursor, len(events)):
                candidate = events[event_index]
                candidate_time = datetime.fromisoformat(candidate["timestamp"])
                if entry_time is not None and completion_window_days is not None:
                    if candidate_time > entry_time + timedelta(days=completion_window_days):
                        break
                if candidate["event_name"] == event_name:
                    matched = candidate
                    cursor = event_index + 1
                    if entry_time is None:
                        entry_time = candidate_time
                    break
            matched_steps.append({
                "step_number": step_number,
                "event_name": event_name,
                "matched": matched is not None,
                "row_number": matched["row_number"] if matched else None,
                "timestamp": matched["timestamp"] if matched else None,
            })
            if matched is None:
                matched_steps.extend({
                    "step_number": later_number,
                    "event_name": later_event,
                    "matched": False,
                    "row_number": None,
                    "timestamp": None,
                } for later_number, later_event in enumerate(event_steps[step_number:], start=step_number + 1))
                break

        reached_step = sum(step["matched"] for step in matched_steps)
        if reached_step == 0:
            continue
        window_observation = "complete"
        if completion_window_days is not None:
            deadline = entry_time + timedelta(days=completion_window_days)
            window_observation = "complete" if deadline < range_end else "incomplete"
        journeys.append({
            "user_id": user_id,
            "reached_step": reached_step,
            "completed": reached_step == len(event_steps),
            "entry_timestamp": entry_time.isoformat(),
            "window_observation": window_observation,
            "steps": matched_steps,
            "source_rows": [row for row in events],
        })

    journey_by_user = {journey["user_id"]: journey for journey in journeys}
    entrant_users = [journey["user_id"] for journey in journeys if journey["reached_step"] >= 1]
    entrant_count = len(entrant_users)
    step_results = []
    for step_index, event_name in enumerate(event_steps):
        step_number = step_index + 1
        converted = [journey["user_id"] for journey in journeys if journey["reached_step"] >= step_number]
        if step_number == 1:
            dropped = []
            prior_count = None
            conversion_rate = None
        else:
            dropped = [journey["user_id"] for journey in journeys if journey["reached_step"] == step_number - 1]
            prior_count = sum(journey["reached_step"] >= step_number - 1 for journey in journeys)
            conversion_rate = _rate(len(converted), prior_count)
        dropped_journeys = [journey_by_user[user_id] for user_id in dropped]
        step_results.append({
            "step_number": step_number,
            "event_name": event_name,
            "user_count": len(converted),
            "step_conversion_rate": conversion_rate,
            "overall_conversion_rate": _rate(len(converted), entrant_count),
            "drop_off_count": len(dropped),
            "confirmed_drop_off_count": sum(item["window_observation"] == "complete" for item in dropped_journeys),
            "incomplete_window_count": sum(item["window_observation"] == "incomplete" for item in dropped_journeys),
            "converted_users": converted,
            "dropped_off_users": dropped,
        })

    completed_count = len(step_results[-1]["converted_users"])
    definition = {
        "source_name": source_name,
        "user_column": user_column,
        "event_column": event_column,
        "timestamp_column": timestamp_column,
        "steps": event_steps,
        "start_date": first_day.isoformat(),
        "end_date": last_day.isoformat(),
        "completion_window_days": completion_window_days,
    }
    return {
        "definition": definition,
        "source_columns": columns,
        "source_row_count": len(records),
        "observation_row_count": len(in_range_rows),
        "entrant_count": entrant_count,
        "completed_user_count": completed_count,
        "overall_conversion_rate": _rate(completed_count, entrant_count),
        "steps": step_results,
        "journeys": journeys,
    }


def export_counts_csv(result: dict[str, Any]) -> str:
    """Export the funnel definition and per-step counts as CSV."""
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "step_number", "event_name", "users", "step_conversion_pct", "overall_conversion_pct",
        "drop_off_users", "confirmed_drop_off_users", "incomplete_window_users",
    ])
    for step in result["steps"]:
        writer.writerow([
            step["step_number"], step["event_name"], step["user_count"],
            "" if step["step_conversion_rate"] is None else round(step["step_conversion_rate"] * 100, 2),
            round(step["overall_conversion_rate"] * 100, 2), step["drop_off_count"],
            step["confirmed_drop_off_count"], step["incomplete_window_count"],
        ])
    return output.getvalue()


def export_journey_csv(
    result: dict[str, Any],
    step_number: int,
    journey_type: str,
    user_ids: Sequence[str] | None = None,
) -> str:
    """Export original source rows for the selected step's converted or dropped users."""
    if type(step_number) is not int or not 1 <= step_number <= len(result["steps"]):
        raise ValueError("Choose a valid funnel step")
    if journey_type not in {"converted", "dropped_off"}:
        raise ValueError("Journey type must be converted or dropped_off")
    step = result["steps"][step_number - 1]
    available = step["converted_users"] if journey_type == "converted" else step["dropped_off_users"]
    selected = set(available if user_ids is None else user_ids) & set(available)
    journeys = {journey["user_id"]: journey for journey in result["journeys"]}
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "source_row_number", *result["source_columns"], "funnel_step_number", "funnel_step_event",
        "journey_type", "reached_step", "window_observation",
    ])
    for user_id in available:
        if user_id not in selected:
            continue
        journey = journeys[user_id]
        for row in journey["source_rows"]:
            writer.writerow([
                row["row_number"], *[row["values"][column] for column in result["source_columns"]],
                step_number, step["event_name"], journey_type, journey["reached_step"],
                journey["window_observation"],
            ])
    return output.getvalue()
