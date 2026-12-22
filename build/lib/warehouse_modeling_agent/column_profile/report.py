"""Export compact CSV and Markdown reports for column profiles."""

from __future__ import annotations

import csv
from io import StringIO
from typing import Any, Iterable, Mapping


_HEADERS = (
    "字段名",
    "推断类型",
    "总行数",
    "空值数",
    "空值比例",
    "唯一值数",
    "常见取值（频次）",
    "最小值",
    "最大值",
    "平均值/平均长度",
)
_KIND_LABELS = {
    "boolean": "布尔",
    "date": "日期",
    "empty": "空",
    "numeric": "数值",
    "text": "文本",
}


def _display(value: Any) -> str:
    return "" if value is None else str(value)


def _common_values(profile: Mapping[str, Any]) -> str:
    return "；".join(
        f"{_display(item['value'])}（{item['count']} 次，{item['rate']:.1%}）"
        for item in profile.get("common_values", [])
    )


def _row(profile: Mapping[str, Any]) -> list[str]:
    distribution = profile.get("distribution") or {}
    return [
        _display(profile.get("column")),
        _KIND_LABELS.get(profile.get("kind"), _display(profile.get("kind"))),
        _display(profile.get("row_count", 0)),
        _display(profile.get("null_count", 0)),
        f"{profile.get('null_ratio', 0):.1%}",
        _display(profile.get("unique_count", 0)),
        _common_values(profile),
        _display(distribution.get("min")),
        _display(distribution.get("max")),
        _display(distribution.get("average")),
    ]


def export_csv(profiles: Iterable[Mapping[str, Any]]) -> str:
    """Return a UTF-8-ready CSV report with original field names."""
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(_HEADERS)
    writer.writerows(_row(profile) for profile in profiles)
    return output.getvalue()


def _markdown_cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def export_markdown(
    profiles: Iterable[Mapping[str, Any]],
    dataset_name: str,
    row_count: int,
) -> str:
    """Return a Markdown overview that keeps each statistic tied to its field."""
    rows = [
        "| " + " | ".join(_HEADERS) + " |",
        "| " + " | ".join("---" for _ in _HEADERS) + " |",
    ]
    rows.extend(
        "| " + " | ".join(_markdown_cell(value) for value in _row(profile)) + " |"
        for profile in profiles
    )
    return f"# 字段概览：{dataset_name}\n\n数据行数：{row_count}\n\n" + "\n".join(rows) + "\n"
