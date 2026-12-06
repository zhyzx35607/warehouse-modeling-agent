"""Sequential conversion funnels from user event CSV files."""
from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
from typing import Any


def _read_csv(csv_text: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV 内容不能为空")
    try:
        values = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline="")))
    except csv.Error as exc:
        raise ValueError(f"无法读取 CSV：{exc}") from exc
    if not values:
        raise ValueError("CSV 必须包含表头")
    columns = [value.strip() for value in values[0]]
    if len(columns) < 2 or any(not value for value in columns):
        raise ValueError("CSV 列名不能为空")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV 列名必须唯一")

    records = []
    for row_number, row in enumerate(values[1:], start=2):
        if not row or all(not value.strip() for value in row):
            continue
        if len(row) != len(columns):
            raise ValueError(f"CSV 第 {row_number} 行有 {len(row)} 个值，预期 {len(columns)} 个")
        records.append((row_number, dict(zip(columns, row))))
    if not records:
        raise ValueError("CSV 至少需要一条事件记录")
    return columns, records


def _parse_timestamp(value: str, row_number: int) -> datetime:
    text = value.strip()
    try:
        if len(text) == 10:
            parsed = datetime.combine(date.fromisoformat(text), time.min)
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"CSV 第 {row_number} 行时间无效：{text!r}，请使用 ISO 日期或时间"
        ) from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def preview_csv(csv_text: str, event_column: str | None = None) -> dict[str, Any]:
    """Return preview rows and, when mapped, distinct event values from all rows."""
    columns, records = _read_csv(csv_text)
    result = {
        "columns": columns,
        "preview": [record for _, record in records[:10]],
        "row_count": len(records),
    }
    if event_column is not None:
        if event_column not in columns:
            raise ValueError(f"CSV 中不存在列：{event_column}")
        result["event_values"] = list(dict.fromkeys(
            record[event_column].strip()
            for _, record in records
            if record[event_column].strip()
        ))
    return result


def _step_rows(counts: list[int]) -> list[dict[str, Any]]:
    entry_users = counts[0]
    steps = []
    previous_users: int | None = None
    for index, reached_users in enumerate(counts):
        step_conversion_rate = (
            1.0
            if previous_users is None
            else reached_users / previous_users if previous_users > 0 else None
        )
        steps.append({
            "step": index + 1,
            "event": "",
            "reached_users": reached_users,
            "step_conversion_rate": step_conversion_rate,
            "overall_conversion_rate": reached_users / entry_users if entry_users else None,
            "dropoff_users": 0 if previous_users is None else previous_users - reached_users,
        })
        previous_users = reached_users
    return steps


def analyze_csv(
    csv_text: str,
    user_column: str,
    event_column: str,
    timestamp_column: str,
    steps: list[str],
    window_hours: int = 24,
    dimension_column: str | None = None,
    source_name: str = "events.csv",
) -> dict[str, Any]:
    """Calculate a sequential funnel, with an optional entry-event grouping.

    The first matching event is the user's entry and starts the time window.
    Each later step must occur after the previously matched event and no later
    than ``window_hours`` after entry. Repeated event rows never increase a
    user's count. A user is assigned to the dimension value on their earliest
    entry event and appears in only that group.
    """
    if not isinstance(steps, list) or len(steps) < 2:
        raise ValueError("至少选择两个漏斗步骤")
    if any(not isinstance(step, str) or not step.strip() for step in steps):
        raise ValueError("漏斗步骤名称不能为空")
    steps = [step.strip() for step in steps]
    if len(set(steps)) != len(steps):
        raise ValueError("漏斗步骤不能重复")
    if isinstance(window_hours, bool) or not isinstance(window_hours, int) or window_hours < 1:
        raise ValueError("转化时间窗口必须是正整数小时")

    columns, records = _read_csv(csv_text)
    mapped_columns = [user_column, event_column, timestamp_column]
    if dimension_column:
        mapped_columns.append(dimension_column)
    for column in mapped_columns:
        if column not in columns:
            raise ValueError(f"CSV 中不存在列：{column}")
    if len(set(mapped_columns)) != len(mapped_columns):
        raise ValueError("用户、事件、时间和分组列必须各自独立")

    events_by_user: dict[str, list[dict[str, Any]]] = {}
    valid_event_rows = 0
    for row_number, record in records:
        user = record[user_column].strip()
        event = record[event_column].strip()
        timestamp_text = record[timestamp_column].strip()
        if not user or not event or not timestamp_text:
            continue
        timestamp = _parse_timestamp(timestamp_text, row_number)
        events_by_user.setdefault(user, []).append({
            "event": event,
            "timestamp": timestamp,
            "row_number": row_number,
            "dimension": record[dimension_column].strip() if dimension_column else None,
        })
        valid_event_rows += 1
    if not valid_event_rows:
        raise ValueError("CSV 中没有用户、事件和时间均完整的记录")

    for events in events_by_user.values():
        events.sort(key=lambda event: (event["timestamp"], event["row_number"]))

    entry_event = steps[0]
    window = timedelta(hours=window_hours)
    counts: dict[str | None, list[int]] = {}
    for events in events_by_user.values():
        entry_index = next((i for i, event in enumerate(events) if event["event"] == entry_event), None)
        if entry_index is None:
            continue

        entry = events[entry_index]
        segment = entry["dimension"] or "（空）" if dimension_column else None
        reached = [entry_event]
        last_match = entry
        deadline = entry["timestamp"] + window
        for next_step in steps[1:]:
            match = next((
                event for event in events[entry_index + 1:]
                if event["event"] == next_step
                and (event["timestamp"], event["row_number"])
                > (last_match["timestamp"], last_match["row_number"])
                and event["timestamp"] <= deadline
            ), None)
            if match is None:
                break
            reached.append(next_step)
            last_match = match

        user_counts = counts.setdefault(segment, [0] * len(steps))
        for index in range(len(reached)):
            user_counts[index] += 1

    total_counts = [sum(group_counts[index] for group_counts in counts.values()) for index in range(len(steps))]
    total_step_rows = _step_rows(total_counts)
    for row, event in zip(total_step_rows, steps):
        row["event"] = event

    group_rows = []
    if dimension_column:
        for dimension in sorted(counts, key=lambda value: str(value).casefold()):
            rows = _step_rows(counts[dimension])
            for row, event in zip(rows, steps):
                row["event"] = event
            group_rows.append({"dimension": dimension, "steps": rows})

    return {
        "source_name": source_name,
        "user_column": user_column,
        "event_column": event_column,
        "timestamp_column": timestamp_column,
        "dimension_column": dimension_column,
        "steps": total_step_rows,
        "groups": group_rows,
        "window_hours": window_hours,
        "entry_users": total_counts[0],
        "source_row_count": len(records),
        "analyzed_row_count": valid_event_rows,
        "conversion_window_definition": "时间窗口从用户首次匹配的首步事件开始计算，后续步骤需在窗口内按时间递进。",
        "duplicate_event_rule": "同一用户在每个步骤最多计数一次；重复事件行不增加人数，按首次满足顺序和窗口条件的事件匹配下一步。",
        "grouping_definition": "按用户最早匹配的首步事件所在行的分组值归类，每个用户只进入一个分组。" if dimension_column else None,
    }


def export_csv(result: dict[str, Any]) -> str:
    """Export overall and grouped counts with Chinese headers."""
    fields = ["分组", "步骤序号", "事件名", "到达人数", "上步转化率（%）", "首步转化率（%）", "流失人数"]
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    groups = [{"dimension": "全部", "steps": result["steps"]}, *result.get("groups", [])]
    for group in groups:
        for step in group["steps"]:
            step_rate = step["step_conversion_rate"]
            overall_rate = step["overall_conversion_rate"]
            writer.writerow({
                "分组": group["dimension"] or "（空）",
                "步骤序号": step["step"],
                "事件名": step["event"],
                "到达人数": step["reached_users"],
                "上步转化率（%）": round(step_rate * 100, 2) if step_rate is not None else "",
                "首步转化率（%）": round(overall_rate * 100, 2) if overall_rate is not None else "",
                "流失人数": step["dropoff_users"],
            })
    return output.getvalue()
