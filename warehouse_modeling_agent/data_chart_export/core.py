"""Build chart points from a selected pair of CSV columns."""

from __future__ import annotations

import csv
import io
import math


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
        raw_value = (row.get(value_field) or "").strip().replace(",", "")
        if not category or not raw_value:
            continue
        try:
            value = float(raw_value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        totals[category] = totals.get(category, 0.0) + value

    if not totals:
        raise ValueError(f"字段“{value_field}”中没有可绘制的数值")

    return {"categories": list(totals), "values": list(totals.values())}
