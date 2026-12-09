"""将模型查询结果写入 Excel 工作簿。"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any


_INVALID_SHEET_CHARACTERS = re.compile(r"[\\/*?:\[\]]")
_MAX_ROWS = 1_048_576
_MAX_COLUMNS = 16_384


def _sheet_title(name: Any, used: set[str], index: int) -> str:
    base = name.strip() if isinstance(name, str) else ""
    base = _INVALID_SHEET_CHARACTERS.sub("_", base).strip("'") or f"结果集 {index}"
    base = base[:31].rstrip("'") or f"结果集 {index}"
    title = base
    suffix_index = 2
    while title.casefold() in used:
        suffix = f" ({suffix_index})"
        title = f"{base[:31 - len(suffix)].rstrip()}{suffix}"
        suffix_index += 1
    used.add(title.casefold())
    return title


def _type_hint(column_types: Any, column: str, index: int) -> str:
    value = None
    if isinstance(column_types, Mapping):
        value = column_types.get(column)
    elif isinstance(column_types, Sequence) and not isinstance(column_types, (str, bytes)):
        if index < len(column_types):
            value = column_types[index]
    if isinstance(value, Mapping):
        value = value.get("data_type", value.get("type"))
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def _infer_type(values: Sequence[Any]) -> str:
    labels = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool):
            labels.add("布尔")
        elif isinstance(value, int):
            labels.add("整数")
        elif isinstance(value, (float, Decimal)):
            labels.add("数值")
        elif isinstance(value, datetime):
            labels.add("日期时间")
        elif isinstance(value, date):
            labels.add("日期")
        else:
            labels.add("文本")
    if not labels:
        return "未提供"
    return labels.pop() if len(labels) == 1 else "混合"


def _excel_value(value: Any) -> Any:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.isoformat()
    if isinstance(value, (str, int, float, bool, date, datetime)) or value is None:
        return value
    if isinstance(value, Decimal):
        return value
    return str(value)


def export_results_xlsx(results: Iterable[Mapping[str, Any]]) -> bytes:
    """导出一组查询结果并返回 XLSX 文件字节。

    每个结果集需包含 ``columns`` 和 ``rows``，可选 ``name`` 与
    ``column_types``。行可为以列名为键的映射，也可为按列顺序排列的序列。
    数据类型提示写入列标题批注，查询值则以 Excel 原生值保存。
    """
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill

    result_sets = list(results)
    if not result_sets:
        raise ValueError("至少需要一个查询结果集")

    workbook = Workbook()
    workbook.remove(workbook.active)
    used_titles: set[str] = set()

    for result_index, result in enumerate(result_sets, start=1):
        if not isinstance(result, Mapping):
            raise ValueError(f"第 {result_index} 个结果集格式无效")
        columns = result.get("columns")
        rows = result.get("rows")
        if (not isinstance(columns, Sequence) or isinstance(columns, (str, bytes)) or not columns
                or any(not isinstance(column, str) or not column for column in columns)):
            raise ValueError(f"第 {result_index} 个结果集缺少有效列名")
        columns = list(columns)
        if len(columns) > _MAX_COLUMNS:
            raise ValueError(f"第 {result_index} 个结果集的列数超过 Excel 限制")
        if len(set(columns)) != len(columns):
            raise ValueError(f"第 {result_index} 个结果集的列名重复")
        if not isinstance(rows, Iterable) or isinstance(rows, (str, bytes, Mapping)):
            raise ValueError(f"第 {result_index} 个结果集的行数据格式无效")

        worksheet = workbook.create_sheet(_sheet_title(result.get("name"), used_titles, result_index))
        worksheet.freeze_panes = "A2"
        worksheet.append(columns)
        for cell in worksheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(fill_type="solid", fgColor="285B63")

        materialized_rows = list(rows)
        if len(materialized_rows) + 1 > _MAX_ROWS:
            raise ValueError(f"第 {result_index} 个结果集的行数超过 Excel 限制")

        for row_index, row in enumerate(materialized_rows, start=1):
            if isinstance(row, Mapping):
                values = [row.get(column) for column in columns]
            elif isinstance(row, Sequence) and not isinstance(row, (str, bytes)):
                if len(row) != len(columns):
                    raise ValueError(f"第 {result_index} 个结果集第 {row_index} 行的列数不匹配")
                values = list(row)
            else:
                raise ValueError(f"第 {result_index} 个结果集第 {row_index} 行格式无效")
            worksheet.append([_excel_value(value) for value in values])

        for column_index, column in enumerate(columns, start=1):
            hint = _type_hint(result.get("column_types"), column, column_index - 1)
            if not hint:
                values = [row.get(column) if isinstance(row, Mapping) else row[column_index - 1]
                          for row in materialized_rows]
                hint = _infer_type(values)
            worksheet.cell(row=1, column=column_index).comment = Comment(
                f"数据类型：{hint}", "模型结果导出"
            )
            worksheet.column_dimensions[worksheet.cell(row=1, column=column_index).column_letter].width = min(
                max(len(column) + 3, 12), 36
            )

        if materialized_rows:
            worksheet.auto_filter.ref = worksheet.dimensions
        for row in worksheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
