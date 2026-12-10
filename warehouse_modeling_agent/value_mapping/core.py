"""Preview and apply value mappings to a CSV column."""

from __future__ import annotations

import csv
from collections import Counter
from io import StringIO
from typing import Any, Mapping

from warehouse_modeling_agent.sample_cleaning.core import _read_csv


def common_column_values(
    csv_text: str, column: str, limit: int = 50
) -> list[dict[str, Any]]:
    """Return the most frequent distinct values in a column, in frequency order."""
    columns, rows = _read_csv(csv_text)
    if column not in columns:
        raise ValueError(f"CSV 中没有字段：{column}")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("取值数量必须为正整数")

    counts = Counter(row[columns.index(column)] for row in rows)
    return [
        {"value": value, "count": count}
        for value, count in counts.most_common(limit)
    ]


def preview_value_mapping(
    csv_text: str,
    column: str,
    mapping: Mapping[str, str],
    preview_limit: int = 20,
) -> dict[str, Any]:
    """Preview mapped records and return the complete mapped CSV result."""
    columns, source_rows = _read_csv(csv_text)
    if column not in columns:
        raise ValueError(f"CSV 中没有字段：{column}")
    if not isinstance(mapping, Mapping) or any(
        not isinstance(source, str) or not isinstance(target, str)
        for source, target in mapping.items()
    ):
        raise ValueError("取值映射必须是字符串到字符串的字典")
    if isinstance(preview_limit, bool) or not isinstance(preview_limit, int) or preview_limit < 1:
        raise ValueError("预览行数必须为正整数")

    column_index = columns.index(column)
    rows = [row.copy() for row in source_rows]
    changes: list[dict[str, Any]] = []
    for row_number, (source, row) in enumerate(zip(source_rows, rows), start=1):
        old_value = source[column_index]
        if old_value not in mapping or mapping[old_value] == old_value:
            continue
        row[column_index] = mapping[old_value]
        changes.append({
            "row_number": row_number,
            "old_value": old_value,
            "new_value": mapping[old_value],
            "before": dict(zip(columns, source)),
            "after": dict(zip(columns, row)),
        })

    output = StringIO(newline="")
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
        "affected_rows": len(changes),
        "preview": changes[:preview_limit],
        "csv": output.getvalue(),
    }


def apply_value_mapping(
    csv_text: str, column: str, mapping: Mapping[str, str]
) -> dict[str, Any]:
    """Apply the mapping and return the complete cleaned table result."""
    return preview_value_mapping(csv_text, column, mapping, preview_limit=20)
