"""按用户和事件时间计算 CSV 转化漏斗。"""
from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
from typing import Any


def _read_csv(csv_text: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV 内容不能为空")
    try:
        rows = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline="")))
    except csv.Error as exc:
        raise ValueError(f"无法读取 CSV：{exc}") from exc
    if not rows:
        raise ValueError("CSV 必须包含表头")
    columns = [value.strip() for value in rows[0]]
    if len(columns) < 2 or any(not value for value in columns):
        raise ValueError("CSV 列名不能为空")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV 列名必须唯一")

    records = []
    for row_number, row in enumerate(rows[1:], start=2):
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
        parsed = datetime.combine(date.fromisoformat(text), time.min) if len(text) == 10 else datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"CSV 第 {row_number} 行时间无效：{text!r}，请使用 ISO 日期或时间") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _timestamp_micros(timestamp: datetime) -> int:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = timestamp - epoch
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def preview_csv(csv_text: str, event_column: str | None = None) -> dict[str, Any]:
    """预览 CSV，可选返回事件列中的去重值。"""
    columns, records = _read_csv(csv_text)
    result: dict[str, Any] = {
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


def _summary_rows(counts: list[int], steps: list[str]) -> list[dict[str, Any]]:
    first_count = counts[0]
    rows = []
    for index, (event, count) in enumerate(zip(steps, counts)):
        previous = counts[index - 1] if index else None
        rows.append({
            "step": index + 1,
            "event": event,
            "reached_users": count,
            "step_conversion_rate": 1.0 if index == 0 else count / previous if previous else None,
            "overall_conversion_rate": count / first_count if first_count else None,
            "dropoff_users": 0 if index == 0 else previous - count,
        })
    return rows


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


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
    """计算顺序漏斗，同一用户每步最多计数一次。"""
    if not isinstance(steps, list) or not 2 <= len(steps) <= 5:
        raise ValueError("漏斗步骤数量必须为二至五步")
    if any(not isinstance(step, str) or not step.strip() for step in steps):
        raise ValueError("漏斗步骤名称不能为空")
    steps = [step.strip() for step in steps]
    if len(set(steps)) != len(steps):
        raise ValueError("漏斗步骤不能重复")
    if isinstance(window_hours, bool) or not isinstance(window_hours, int) or window_hours < 1:
        raise ValueError("整体转化时限必须为正整数小时")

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
    valid_events: list[dict[str, Any]] = []
    missing_field_counts = {column: 0 for column in (user_column, event_column, timestamp_column)}
    missing_required_row_count = 0
    for row_number, record in records:
        user = record[user_column].strip()
        event = record[event_column].strip()
        timestamp_text = record[timestamp_column].strip()
        missing = False
        for column, value in ((user_column, user), (event_column, event), (timestamp_column, timestamp_text)):
            if not value:
                missing_field_counts[column] += 1
                missing = True
        if missing:
            missing_required_row_count += 1
            continue

        timestamp = _parse_timestamp(timestamp_text, row_number)
        item = {
            "user": user,
            "event": event,
            "timestamp": timestamp,
            "timestamp_text": timestamp.isoformat().replace("+00:00", "Z"),
            "timestamp_micros": _timestamp_micros(timestamp),
            "row_number": row_number,
            "dimension": record[dimension_column].strip() if dimension_column else None,
        }
        events_by_user.setdefault(user, []).append(item)
        valid_events.append(item)
    if not valid_events:
        raise ValueError("CSV 中没有用户、事件和时间均完整的记录")

    for events in events_by_user.values():
        events.sort(key=lambda event: (event["timestamp"], event["row_number"]))

    window = timedelta(hours=window_hours)
    user_results = []
    for user, events in events_by_user.items():
        entry_index = next((index for index, event in enumerate(events) if event["event"] == steps[0]), None)
        if entry_index is None:
            continue
        entry = events[entry_index]
        segment = (entry["dimension"] or "（空）") if dimension_column else None
        matched = [entry]
        deadline = entry["timestamp"] + window
        last_match = entry
        for next_step in steps[1:]:
            match = next((
                event for event in events[entry_index + 1:]
                if event["event"] == next_step
                and (event["timestamp"], event["row_number"]) > (last_match["timestamp"], last_match["row_number"])
                and event["timestamp"] <= deadline
            ), None)
            if match is None:
                break
            matched.append(match)
            last_match = match
        user_results.append({
            "user_id": user,
            "dimension": segment,
            "matched": matched,
        })

    user_results.sort(key=lambda result: result["user_id"].casefold())
    group_counts: dict[str | None, list[int]] = {}
    user_step_details = []
    for user_result in user_results:
        segment = user_result["dimension"]
        counts = group_counts.setdefault(segment, [0] * len(steps))
        matched = user_result["matched"]
        for index, event in enumerate(matched):
            counts[index] += 1
            user_step_details.append({
                "user_id": user_result["user_id"],
                "dimension": segment,
                "step": index + 1,
                "event": steps[index],
                "status": "到达",
                "event_time": event["timestamp_text"],
            })
        if len(matched) < len(steps):
            next_index = len(matched)
            user_step_details.append({
                "user_id": user_result["user_id"],
                "dimension": segment,
                "step": next_index + 1,
                "event": steps[next_index],
                "status": "流失",
                "event_time": "",
            })

    total_counts = [sum(group[index] for group in group_counts.values()) for index in range(len(steps))]
    total_step_rows = _summary_rows(total_counts, steps)

    group_rows = []
    if dimension_column:
        for segment in sorted(group_counts, key=lambda value: str(value).casefold()):
            group_rows.append({
                "dimension": segment,
                "steps": _summary_rows(group_counts[segment], steps),
            })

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
        "analyzed_row_count": len(valid_events),
        "missing_required_row_count": missing_required_row_count,
        "missing_field_counts": missing_field_counts,
        "user_step_details": user_step_details,
        "conversion_window_definition": "时间窗口从用户首次匹配的首步事件开始计算，后续步骤需在窗口内按时间递进。",
        "duplicate_event_rule": "以用户为统计单位；同一用户每步最多计数一次，按首次满足顺序和窗口条件的事件匹配下一步。",
        "grouping_definition": "按用户最早匹配的首步事件所在行的分组值归类，每个用户只进入一个分组。" if dimension_column else None,
        "detail_status_definition": "每位进入漏斗的用户逐步记录到达步骤；首个未满足的后续步骤记为流失。",
    }


def export_csv(result: dict[str, Any]) -> str:
    """导出总览与分组汇总 CSV。"""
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


def export_users_csv(result: dict[str, Any]) -> str:
    """导出每位进入漏斗用户在各步骤的到达或流失明细。"""
    fields = ["用户标识", "分组", "步骤序号", "事件名", "状态", "事件时间"]
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for detail in result["user_step_details"]:
        writer.writerow({
            "用户标识": detail["user_id"],
            "分组": detail["dimension"] or "",
            "步骤序号": detail["step"],
            "事件名": detail["event"],
            "状态": detail["status"],
            "事件时间": detail["event_time"],
        })
    return output.getvalue()


def export_sql(
    csv_text: str,
    user_column: str,
    event_column: str,
    timestamp_column: str,
    steps: list[str],
    window_hours: int = 24,
    dimension_column: str | None = None,
) -> str:
    """生成可在 SQLite 执行的汇总查询，输入数据以 VALUES 写入 SQL。"""
    if not isinstance(steps, list) or not 2 <= len(steps) <= 5:
        raise ValueError("漏斗步骤数量必须为二至五步")
    if any(not isinstance(step, str) or not step.strip() for step in steps):
        raise ValueError("漏斗步骤名称不能为空")
    steps = [step.strip() for step in steps]
    if len(set(steps)) != len(steps):
        raise ValueError("漏斗步骤不能重复")
    if isinstance(window_hours, bool) or not isinstance(window_hours, int) or window_hours < 1:
        raise ValueError("整体转化时限必须为正整数小时")
    columns, records = _read_csv(csv_text)
    mapped_columns = [user_column, event_column, timestamp_column]
    if dimension_column:
        mapped_columns.append(dimension_column)
    for column in mapped_columns:
        if column not in columns:
            raise ValueError(f"CSV 中不存在列：{column}")
    if len(set(mapped_columns)) != len(mapped_columns):
        raise ValueError("用户、事件、时间和分组列必须各自独立")
    values = []
    for row_number, record in records:
        user = record[user_column].strip()
        event = record[event_column].strip()
        timestamp_text = record[timestamp_column].strip()
        if not user or not event or not timestamp_text:
            continue
        timestamp = _parse_timestamp(timestamp_text, row_number)
        segment = record[dimension_column].strip() if dimension_column else ""
        values.append(
            f"({_sql_literal(user)}, {_sql_literal(event)}, {_timestamp_micros(timestamp)}, "
            f"{row_number}, {_sql_literal(segment)})"
        )
    if not values:
        raise ValueError("CSV 中没有用户、事件和时间均完整的记录")

    steps_values = ", ".join(f"({index}, {_sql_literal(event)})" for index, event in enumerate(steps, 1))
    ctes = [
        "source(user_id, event_name, event_time_us, source_row, dimension) AS (\n    VALUES\n        "
        + ",\n        ".join(values)
        + "\n)",
        f"step_definitions(step, event_name) AS (VALUES {steps_values})",
        "first_entry AS (\n"
        "    SELECT s.user_id, s.event_time_us AS step_1_time, s.source_row AS step_1_row, s.dimension,\n"
        "           ROW_NUMBER() OVER (PARTITION BY s.user_id ORDER BY s.event_time_us, s.source_row) AS entry_rank\n"
        "    FROM source AS s\n"
        f"    WHERE s.event_name = {_sql_literal(steps[0])}\n"
        ")",
        "entry AS (SELECT user_id, step_1_time, step_1_row, dimension FROM first_entry WHERE entry_rank = 1)",
    ]
    previous = "entry"
    deadline_us = window_hours * 3_600_000_000
    for index, event in enumerate(steps[1:], 2):
        previous_step = index - 1
        ctes.append(
            f"step_{index}_match AS (\n"
            f"    SELECT prior.*, picked.event_time_us AS step_{index}_time, picked.source_row AS step_{index}_row\n"
            f"    FROM {previous} AS prior\n"
            "    LEFT JOIN source AS picked ON picked.source_row = (\n"
            "        SELECT candidate.source_row FROM source AS candidate\n"
            "        WHERE candidate.user_id = prior.user_id\n"
            f"          AND candidate.event_name = {_sql_literal(event)}\n"
            f"          AND candidate.event_time_us <= prior.step_1_time + {deadline_us}\n"
            f"          AND (candidate.event_time_us > prior.step_{previous_step}_time\n"
            f"               OR (candidate.event_time_us = prior.step_{previous_step}_time AND candidate.source_row > prior.step_{previous_step}_row))\n"
            "        ORDER BY candidate.event_time_us, candidate.source_row\n"
            "        LIMIT 1\n"
            "    )\n"
            ")"
        )
        previous = f"step_{index}_match"

    flat_rows = []
    for index, event in enumerate(steps, 1):
        flat_rows.append(
            f"SELECT user_id, dimension, {index} AS step, {_sql_literal(event)} AS event_name, "
            f"CASE WHEN step_{index}_time IS NULL THEN 0 ELSE 1 END AS reached "
            f"FROM {previous}"
        )
    ctes.append("user_step_counts AS (\n    " + "\n    UNION ALL\n    ".join(flat_rows) + "\n)")
    overall_counts = (
        "SELECT '全部' AS group_name, d.step, d.event_name,\n"
        "       COALESCE(SUM(u.reached), 0) AS reached_users\n"
        "FROM step_definitions AS d\n"
        "LEFT JOIN user_step_counts AS u ON u.step = d.step\n"
        "GROUP BY d.step, d.event_name"
    )
    if dimension_column:
        grouped_counts = (
            "SELECT CASE WHEN dimensions.dimension = '' THEN '（空）' ELSE dimensions.dimension END AS group_name,\n"
            "       d.step, d.event_name, COALESCE(SUM(u.reached), 0) AS reached_users\n"
            "FROM step_definitions AS d\n"
            "CROSS JOIN (SELECT DISTINCT dimension FROM user_step_counts) AS dimensions\n"
            "LEFT JOIN user_step_counts AS u ON u.step = d.step AND u.dimension = dimensions.dimension\n"
            "GROUP BY dimensions.dimension, d.step, d.event_name"
        )
        count_query = overall_counts + "\nUNION ALL\n" + grouped_counts
    else:
        count_query = overall_counts
    ctes.extend([
        "step_counts AS (\n    " + count_query + "\n)",
        "rates AS (\n"
        "    SELECT group_name, step, event_name, reached_users,\n"
        "           LAG(reached_users) OVER (PARTITION BY group_name ORDER BY step) AS previous_users,\n"
        "           FIRST_VALUE(reached_users) OVER (PARTITION BY group_name ORDER BY step ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS entry_users\n"
        "    FROM step_counts\n"
        ")",
    ])
    return (
        "-- 以用户为统计单位，重复事件不重复计数；后续步骤须按时间递进且位于整体时限内。\n"
        "-- SQL 使用 SQLite 语法，事件明细已编码在 source VALUES 中。\n"
        "WITH\n" + ",\n".join(ctes) + "\n"
        "SELECT group_name, step, event_name AS event, reached_users,\n"
        "       CASE WHEN step = 1 THEN 1.0 WHEN previous_users > 0 THEN 1.0 * reached_users / previous_users END AS step_conversion_rate,\n"
        "       CASE WHEN entry_users > 0 THEN 1.0 * reached_users / entry_users END AS overall_conversion_rate,\n"
        "       CASE WHEN step = 1 THEN 0 ELSE previous_users - reached_users END AS dropoff_users\n"
        "FROM rates\nORDER BY CASE WHEN group_name = '全部' THEN 0 ELSE 1 END, group_name, step;\n"
    )
