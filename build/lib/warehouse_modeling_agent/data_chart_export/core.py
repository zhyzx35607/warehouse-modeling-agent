"""Build chart points from a selected pair of CSV columns."""

from __future__ import annotations

import csv
import io
import math
import re


_NUMBER = re.compile(
    r"^[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


def _number(value: str) -> float | None:
    """Parse plain or correctly grouped decimal values; reject malformed numbers."""
    normalized = value.strip()
    if not _NUMBER.fullmatch(normalized):
        return None
    try:
        result = float(normalized.replace(",", ""))
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def build_chart_data(csv_text: str, category_field: str, value_field: str) -> dict[str, list]:
    """Sum a numeric CSV field by category, preserving first-seen category order.

    Blank categories and values that are blank or non-numeric are skipped. The
    returned categories and values are aligned for direct use by a chart.
    """
    if not csv_text.strip():
        raise ValueError("CSV 内容不能为空")

    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    fields = reader.fieldnames or []
    if category_field not in fields:
        raise ValueError(f"CSV 中不存在分类字段：{category_field}")
    if value_field not in fields:
        raise ValueError(f"CSV 中不存在数值字段：{value_field}")

    totals: dict[str, float] = {}
    for row in reader:
        category = (row.get(category_field) or "").strip()
        raw_value = (row.get(value_field) or "").strip()
        if not category or not raw_value:
            continue
        value = _number(raw_value)
        if value is None:
            continue
        totals[category] = totals.get(category, 0.0) + value

    if not totals:
        raise ValueError(f"字段“{value_field}”中没有可绘制的数值，请选择包含数字的字段")

    return {"categories": list(totals), "values": list(totals.values())}
