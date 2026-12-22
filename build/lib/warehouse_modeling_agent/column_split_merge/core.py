"""按分隔符拆列，并按指定顺序拼接 CSV 字段。"""

from __future__ import annotations

import csv
from io import StringIO
from typing import Any, Sequence

from warehouse_modeling_agent.sample_cleaning.core import _read_csv


def _preview_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("预览行数必须为正整数")
    return value


def _field_name(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}不能为空")
    return value.strip()


def _names(values: Sequence[str], count: int, columns: list[str]) -> list[str]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError("新字段名称必须是字段名称列表")
    if len(values) != count:
        raise ValueError("新字段名称数量必须与拆分列数一致")
    names = [_field_name(value, "新字段名称") for value in values]
    folded = [name.casefold() for name in names]
    if len(set(folded)) != len(folded):
        raise ValueError("新字段名称不能重复")
    existing = {column.casefold() for column in columns}
    if any(name in existing for name in folded):
        raise ValueError("新字段名称不能与现有字段重名")
    return names


def _serialize(columns: list[str], rows: list[list[str]]) -> str:
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue()


def _result(
    before_columns: list[str],
    before_rows: list[list[str]],
    columns: list[str],
    rows: list[list[str]],
    preview_limit: int,
    **details: Any,
) -> dict[str, Any]:
    preview = [
        {
            "row_number": row_number,
            "before": dict(zip(before_columns, before)),
            "after": dict(zip(columns, after)),
        }
        for row_number, (before, after) in enumerate(zip(before_rows, rows), start=1)
    ]
    return {
        "columns": columns,
        "rows": [dict(zip(columns, row)) for row in rows],
        "row_count": len(rows),
        "affected_rows": len(rows),
        "preview": preview[:preview_limit],
        "csv": _serialize(columns, rows),
        **details,
    }


def preview_split(
    csv_text: str,
    column: str,
    delimiter: str,
    max_columns: int,
    new_columns: Sequence[str],
    preview_limit: int = 20,
) -> dict[str, Any]:
    """预览拆列结果；不足的部分补空，多余部分保留在最后一列。"""
    columns, source_rows = _read_csv(csv_text)
    preview_limit = _preview_limit(preview_limit)
    if not isinstance(column, str) or column not in columns:
        raise ValueError(f"CSV 中没有字段：{column}")
    if not isinstance(delimiter, str) or not delimiter or any(
        character in delimiter for character in "\r\n\x00"
    ):
        raise ValueError("拆分分隔符不能为空或包含换行符")
    if isinstance(max_columns, bool) or not isinstance(max_columns, int) or max_columns < 1:
        raise ValueError("拆分列数必须为正整数")
    names = _names(new_columns, max_columns, columns)

    source_index = columns.index(column)
    output_columns = columns[:source_index + 1] + names + columns[source_index + 1:]
    output_rows: list[list[str]] = []
    short_row_count = 0
    overflow_row_count = 0
    for source in source_rows:
        raw = source[source_index]
        parts = raw.split(delimiter, max_columns - 1)
        if len(parts) < max_columns:
            short_row_count += 1
            parts.extend([""] * (max_columns - len(parts)))
        elif raw.count(delimiter) >= max_columns:
            overflow_row_count += 1
        output_rows.append(source[:source_index + 1] + parts + source[source_index + 1:])

    return _result(
        columns,
        source_rows,
        output_columns,
        output_rows,
        preview_limit,
        source_column=column,
        new_columns=names,
        short_row_count=short_row_count,
        overflow_row_count=overflow_row_count,
        short_row_behavior="缺少的拆分值以空字符串补齐",
        overflow_row_behavior="多余内容连同分隔符保留在最后一列",
    )


def apply_split(
    csv_text: str,
    column: str,
    delimiter: str,
    max_columns: int,
    new_columns: Sequence[str],
) -> dict[str, Any]:
    """应用拆列并返回完整 CSV 与样本预览。"""
    return preview_split(csv_text, column, delimiter, max_columns, new_columns)


def preview_merge(
    csv_text: str,
    columns: Sequence[str],
    separator: str,
    new_column: str,
    skip_empty: bool,
    preview_limit: int = 20,
) -> dict[str, Any]:
    """按传入字段顺序拼接值，并在第一个来源字段后插入新字段。"""
    source_columns, source_rows = _read_csv(csv_text)
    preview_limit = _preview_limit(preview_limit)
    if isinstance(columns, (str, bytes)) or not isinstance(columns, Sequence):
        raise ValueError("请选择要拼接的多个字段")
    if len(columns) < 2:
        raise ValueError("拼接至少需要两个字段")
    selected = [_field_name(value, "来源字段") for value in columns]
    if len(set(selected)) != len(selected):
        raise ValueError("拼接字段不能重复")
    missing = next((column for column in selected if column not in source_columns), None)
    if missing is not None:
        raise ValueError(f"CSV 中没有字段：{missing}")
    if not isinstance(separator, str):
        raise ValueError("连接文字必须是文本")
    if not isinstance(skip_empty, bool):
        raise ValueError("跳过空值选项必须是布尔值")
    new_column = _field_name(new_column, "新字段名称")
    if new_column.casefold() in {column.casefold() for column in source_columns}:
        raise ValueError("新字段名称不能与现有字段重名")

    selected_indices = [source_columns.index(column) for column in selected]
    insertion_index = selected_indices[0] + 1
    output_columns = source_columns[:insertion_index] + [new_column] + source_columns[insertion_index:]
    output_rows: list[list[str]] = []
    for source in source_rows:
        values = [source[index] for index in selected_indices]
        if skip_empty:
            values = [value for value in values if value != ""]
        merged = separator.join(values)
        output_rows.append(source[:insertion_index] + [merged] + source[insertion_index:])

    return _result(
        source_columns,
        source_rows,
        output_columns,
        output_rows,
        preview_limit,
        source_columns=selected,
        new_column=new_column,
        separator=separator,
        skip_empty=skip_empty,
    )


def apply_merge(
    csv_text: str,
    columns: Sequence[str],
    separator: str,
    new_column: str,
    skip_empty: bool,
) -> dict[str, Any]:
    """应用多字段拼接并返回完整 CSV 与样本预览。"""
    return preview_merge(csv_text, columns, separator, new_column, skip_empty)
