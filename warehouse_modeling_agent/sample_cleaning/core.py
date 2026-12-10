"""CSV sample quality checks and opt-in cleanup operations."""

from __future__ import annotations

import csv
import re
from collections import Counter
from io import StringIO
from typing import Any, Sequence

_MISSING_MARKERS = {"", "na", "n/a", "null", "none", "?"}
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_SLASH_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}\Z")
_DASH_DATE = re.compile(r"\d{1,2}-\d{1,2}-\d{4}\Z")
_ALLOWED_RULES = {
    "remove_incomplete_rows",
    "remove_duplicate_rows",
    "trim_whitespace",
    "normalize_missing_values",
}


def _read_csv(csv_text: str) -> tuple[list[str], list[list[str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV 内容不能为空")
    try:
        records = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True))
    except csv.Error as exc:
        raise ValueError(f"CSV 解析失败：{exc}") from exc
    if not records or not records[0]:
        raise ValueError("CSV 必须包含表头")

    columns = records[0]
    if any(not column.strip() for column in columns):
        raise ValueError("CSV 列名不能为空")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV 列名必须唯一")

    rows: list[list[str]] = []
    for row_number, row in enumerate(records[1:], start=2):
        if not row or all(value and not value.strip() for value in row):
            continue
        if len(row) != len(columns):
            raise ValueError(f"CSV 第 {row_number} 条数据有 {len(row)} 个值，应为 {len(columns)} 个")
        rows.append(row)
    return columns, rows


def is_missing_value(value: str) -> bool:
    return value.strip().casefold() in _MISSING_MARKERS


def _value_format(value: str) -> str:
    value = value.strip()
    if _NUMBER.fullmatch(value):
        return "数字"
    if _ISO_DATE.fullmatch(value):
        return "ISO 日期"
    if _SLASH_DATE.fullmatch(value):
        return "斜杠日期"
    if _DASH_DATE.fullmatch(value):
        return "短横线日期"
    if value.casefold() in {"true", "false"}:
        return "布尔值"
    return "文本"


def _analyze_rows(
    columns: list[str], rows: list[list[str]], source_name: str
) -> dict[str, Any]:
    missing_by_column = []
    format_issues: list[dict[str, Any]] = []

    for column_index, column in enumerate(columns):
        values = [row[column_index] for row in rows]
        missing_rows = [index for index, value in enumerate(values, start=1) if is_missing_value(value)]
        missing_by_column.append({"column": column, "count": len(missing_rows), "rows": missing_rows[:5]})

        whitespace_rows = [
            index for index, value in enumerate(values, start=1)
            if value and value != value.strip()
        ]
        if whitespace_rows:
            format_issues.append({
                "type": "surrounding_whitespace",
                "column": column,
                "count": len(whitespace_rows),
                "example_rows": whitespace_rows[:5],
            })

        present_values = [
            (index, value) for index, value in enumerate(values, start=1)
            if not is_missing_value(value)
        ]
        formats = Counter(_value_format(value) for _, value in present_values)
        if len(formats) > 1:
            dominant = formats.most_common(1)[0][0]
            inconsistent_rows = [
                index for index, value in present_values if _value_format(value) != dominant
            ]
            issue_type = "mixed_date_formats" if all(
                kind in {"ISO 日期", "斜杠日期", "短横线日期"} for kind in formats
            ) else "mixed_value_formats"
            format_issues.append({
                "type": issue_type,
                "column": column,
                "count": len(inconsistent_rows),
                "example_rows": inconsistent_rows[:5],
                "formats": dict(formats),
            })

    first_rows: set[tuple[str, ...]] = set()
    duplicate_row_numbers = []
    for index, row in enumerate(rows, start=1):
        key = tuple(row)
        if key in first_rows:
            duplicate_row_numbers.append(index)
        else:
            first_rows.add(key)

    return {
        "source": source_name,
        "rows": len(rows),
        "columns": columns,
        "missing_cells": sum(item["count"] for item in missing_by_column),
        "missing_by_column": missing_by_column,
        "duplicate_count": len(duplicate_row_numbers),
        "duplicate_rows": duplicate_row_numbers[:5],
        "format_issues": format_issues,
        "row_numbering": "行号从表头后的第一条数据记录开始",
    }


def analyze_csv(csv_text: str, source_name: str = "sample.csv") -> dict[str, Any]:
    """Summarize missing cells, repeated rows, and detectable format issues."""
    columns, rows = _read_csv(csv_text)
    return _analyze_rows(columns, rows, source_name)


def clean_csv(csv_text: str, rules: Sequence[str] = ()) -> dict[str, Any]:
    """Apply selected cleanup rules and return the cleaned CSV and preview rows."""
    if not isinstance(rules, (list, tuple)) or any(not isinstance(rule, str) for rule in rules):
        raise ValueError("清理规则必须为字符串列表")
    selected = set(rules)
    unknown = selected - _ALLOWED_RULES
    if unknown:
        raise ValueError(f"不支持的清理规则：{', '.join(sorted(unknown))}")

    columns, source_rows = _read_csv(csv_text)
    rows = [row.copy() for row in source_rows]
    trimmed_cells = 0
    normalized_cells = 0
    removed_incomplete_rows = 0
    removed_duplicate_rows = 0

    if "trim_whitespace" in selected:
        for row in rows:
            for index, value in enumerate(row):
                cleaned = value.strip()
                if cleaned != value:
                    trimmed_cells += 1
                    row[index] = cleaned

    if "normalize_missing_values" in selected:
        for row in rows:
            for index, value in enumerate(row):
                if value and is_missing_value(value):
                    normalized_cells += 1
                    row[index] = ""

    if "remove_incomplete_rows" in selected:
        kept_rows = [row for row in rows if not any(is_missing_value(value) for value in row)]
        removed_incomplete_rows = len(rows) - len(kept_rows)
        rows = kept_rows

    if "remove_duplicate_rows" in selected:
        unique_rows = []
        seen_rows: set[tuple[str, ...]] = set()
        for row in rows:
            key = tuple(row)
            if key in seen_rows:
                removed_duplicate_rows += 1
                continue
            seen_rows.add(key)
            unique_rows.append(row)
        rows = unique_rows

    output = StringIO(newline="")
    # A one-column empty record would otherwise serialize as a blank line and
    # be read as no record by CSV consumers.
    quote_all = len(columns) == 1 and any(not row[0] for row in rows)
    writer = csv.writer(
        output,
        lineterminator="\n",
        quoting=csv.QUOTE_ALL if quote_all else csv.QUOTE_MINIMAL,
    )
    writer.writerow(columns)
    writer.writerows(rows)
    return {
        "columns": columns,
        "rows": [dict(zip(columns, row)) for row in rows],
        "row_count": len(rows),
        "quality": _analyze_rows(columns, rows, "cleaned.csv"),
        "csv": output.getvalue(),
        "removed_incomplete_rows": removed_incomplete_rows,
        "removed_duplicate_rows": removed_duplicate_rows,
        "trimmed_cells": trimmed_cells,
        "normalized_missing_cells": normalized_cells,
    }
