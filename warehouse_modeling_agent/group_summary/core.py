"""CSV 分组汇总与导出。"""
from __future__ import annotations

import csv
import io
import math
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any


_AGGREGATIONS = {
    "count": "count",
    "数量": "count",
    "计数": "count",
    "记录数": "count",
    "sum": "sum",
    "求和": "sum",
    "合计": "sum",
    "总和": "sum",
    "avg": "avg",
    "average": "avg",
    "平均": "avg",
    "平均值": "avg",
    "max": "max",
    "最大": "max",
    "最大值": "max",
    "min": "min",
    "最小": "min",
    "最小值": "min",
}
_AGGREGATION_LABELS = {
    "count": "记录数",
    "sum": "求和",
    "avg": "平均值",
    "max": "最大值",
    "min": "最小值",
}


def _read_csv(csv_text: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV 内容不能为空")
    try:
        values = list(csv.reader(io.StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True))
    except csv.Error as exc:
        raise ValueError(f"CSV 格式无效：{exc}") from exc
    if not values:
        raise ValueError("CSV 必须包含表头")

    columns = [value.strip() for value in values[0]]
    if not columns or any(not column for column in columns):
        raise ValueError("CSV 字段名不能为空")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV 字段名不能重复")

    records: list[dict[str, str]] = []
    for row_number, row in enumerate(values[1:], start=2):
        if not row:
            continue
        if all(not value.strip() for value in row):
            continue
        if len(row) != len(columns):
            raise ValueError(f"CSV 第 {row_number} 行有 {len(row)} 个值，应为 {len(columns)} 个")
        records.append(dict(zip(columns, row)))
    return columns, records


def _normalize_group_fields(group_fields: str | Sequence[str]) -> list[str]:
    if isinstance(group_fields, str):
        fields = [group_fields]
    elif isinstance(group_fields, Sequence):
        fields = list(group_fields)
    else:
        raise TypeError("分组字段必须是字段名或字段名序列")
    fields = [field.strip() for field in fields if isinstance(field, str) and field.strip()]
    if not fields:
        raise ValueError("至少指定一个分组字段")
    if len(set(fields)) != len(fields):
        raise ValueError("分组字段不能重复")
    return fields


def _normalize_aggregation(aggregation: str) -> str:
    if not isinstance(aggregation, str):
        raise TypeError("聚合方式必须是文本")
    normalized = _AGGREGATIONS.get(aggregation.strip().lower())
    if normalized is None:
        raise ValueError("聚合方式仅支持 count、sum、avg、max、min")
    return normalized


def _decimal_value(value: str, field: str, row_number: int) -> Decimal | None:
    text = value.strip()
    if not text:
        return None
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"统计字段包含非数字值：{field}（第 {row_number} 行：{value}）") from exc
    if not number.is_finite():
        raise ValueError(f"统计字段包含非数字值：{field}（第 {row_number} 行：{value}）")
    return number


def _number(value: Decimal | int) -> int | float | str:
    if isinstance(value, int):
        return value
    if value == value.to_integral_value():
        return int(value)
    result = float(value)
    return result if math.isfinite(result) else str(value)


def _decimal_text(value: Decimal | int | float | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        if value == 0:
            return "0"
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return str(value)


def _safe_csv_group(value: str | None) -> str:
    text = value or ""
    formula = text.lstrip(" \t\r\n")
    if formula.startswith(("=", "+", "@")):
        return "'" + text
    if formula.startswith("-"):
        try:
            Decimal(formula.replace(",", ""))
        except InvalidOperation:
            return "'" + text
    return text


def _csv_text(columns: list[str], rows: list[list[Any]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([_safe_csv_group(column) for column in columns])
    writer.writerows(rows)
    return output.getvalue()


def preview_csv(csv_text: str) -> dict[str, Any]:
    """返回上传表格的字段、样例和记录数，空表仅保留表头也可预览。"""
    columns, records = _read_csv(csv_text)
    return {"columns": columns, "preview": records[:12], "row_count": len(records)}


def summarize_csv(
    csv_text: str,
    group_fields: str | Sequence[str],
    stat_field: str | None = None,
    aggregation: str = "count",
) -> dict[str, Any]:
    """按一个或多个字段分组，返回统计行、记录数及可下载的 CSV。"""
    columns, records = _read_csv(csv_text)
    groups = _normalize_group_fields(group_fields)
    missing_group = next((field for field in groups if field not in columns), None)
    if missing_group is not None:
        raise ValueError(f"CSV 中不存在分组字段：{missing_group}")
    aggregate = _normalize_aggregation(aggregation)
    if aggregate != "count":
        if not isinstance(stat_field, str) or not stat_field.strip():
            raise ValueError("该聚合方式需要统计字段")
        stat_field = stat_field.strip()
        if stat_field not in columns:
            raise ValueError(f"CSV 中不存在统计字段：{stat_field}")
    else:
        stat_field = stat_field.strip() if isinstance(stat_field, str) and stat_field.strip() else None

    grouped: dict[tuple[str | None, ...], dict[str, Any]] = {}
    for row_number, record in enumerate(records, start=2):
        key = tuple(value if value.strip() else None for value in (record[field] for field in groups))
        group = grouped.setdefault(key, {"record_count": 0, "values": []})
        group["record_count"] += 1
        if aggregate != "count":
            value = _decimal_value(record[stat_field], stat_field, row_number)
            if value is not None:
                group["values"].append(value)

    rows: list[dict[str, Any]] = []
    csv_rows: list[list[Any]] = []
    statistic_column = (
        "记录数" if aggregate == "count"
        else f"{_AGGREGATION_LABELS[aggregate]}（{stat_field}）"
    )
    output_columns = [*groups, statistic_column]
    if aggregate != "count":
        output_columns.append("记录数")

    for key, group in grouped.items():
        if aggregate == "count":
            exact_value: Decimal | int | None = group["record_count"]
        else:
            values = group["values"]
            if not values:
                exact_value = Decimal(0) if aggregate == "sum" else None
            elif aggregate == "sum":
                exact_value = sum(values, Decimal(0))
            elif aggregate == "avg":
                exact_value = sum(values, Decimal(0)) / len(values)
            elif aggregate == "max":
                exact_value = max(values)
            else:
                exact_value = min(values)

        group_value: str | None | list[str | None]
        group_value = key[0] if len(key) == 1 else list(key)
        result_row: dict[str, Any] = {field: value for field, value in zip(groups, key)}
        result_row.update({
            "group_value": group_value,
            "stat_value": _number(exact_value) if exact_value is not None else None,
            "record_count": group["record_count"],
        })
        rows.append(result_row)
        csv_rows.append([
            *[_safe_csv_group(value) for value in key],
            _decimal_text(exact_value),
        ] + ([] if aggregate == "count" else [group["record_count"]]))

    return {
        "columns": output_columns,
        "group_fields": groups,
        "stat_field": stat_field,
        "aggregation": aggregate,
        "rows": rows,
        "record_count": len(records),
        "row_count": len(rows),
        "group_count": len(rows),
        "csv": _csv_text(output_columns, csv_rows),
    }


def export_csv(
    csv_text: str,
    group_fields: str | Sequence[str],
    stat_field: str | None = None,
    aggregation: str = "count",
) -> str:
    """导出与汇总预览一致的 CSV。"""
    return summarize_csv(csv_text, group_fields, stat_field, aggregation)["csv"]
