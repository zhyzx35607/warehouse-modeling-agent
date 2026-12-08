"""Profile saved CSV columns and export a small, editable data dictionary."""
from __future__ import annotations

import csv
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import StringIO
from typing import Any, Mapping, Sequence


_BOOLEAN_VALUES = {"true", "false", "yes", "no", "y", "n", "是", "否"}
_INTEGER = re.compile(r"^[+-]?\d+$")
_DATA_TYPE_LABELS = {
    "boolean": "布尔",
    "integer": "整数",
    "number": "数值",
    "date": "日期",
    "datetime": "日期时间",
    "text": "文本",
}
_EXPORT_COLUMNS = ("中文名", "字段名", "字段类型", "空值数", "空值比例", "示例值", "业务说明")


def _read_csv(csv_text: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV 内容不能为空")
    try:
        reader = csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True)
        header = next(reader, None)
    except csv.Error as exc:
        raise ValueError(f"无法读取 CSV：{exc}") from exc
    if header is None:
        raise ValueError("CSV 必须包含表头")

    # Keep the exact field names used by the importer and dataset metadata.
    # Whitespace-only headers are still invalid, while meaningful surrounding
    # whitespace is part of the column name and must remain addressable.
    columns = header
    if not columns or any(not column.strip() for column in columns):
        raise ValueError("CSV 字段名不能为空")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV 字段名不能重复")

    rows: list[dict[str, str]] = []
    try:
        for row_number, row in enumerate(reader, start=2):
            if not row or all(not value.strip() for value in row):
                continue
            if len(row) != len(columns):
                raise ValueError(
                    f"CSV 第 {row_number} 行有 {len(row)} 个值，预期为 {len(columns)} 个"
                )
            rows.append(dict(zip(columns, row)))
    except csv.Error as exc:
        raise ValueError(f"无法读取 CSV：{exc}") from exc
    return columns, rows


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value.strip())
        return True
    except ValueError:
        return False


def _is_datetime(value: str) -> bool:
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        datetime.fromisoformat(text)
        return True
    except ValueError:
        return False


def _infer_type(values: Sequence[str]) -> str:
    populated = [value.strip() for value in values if value.strip()]
    if not populated:
        return "text"
    folded = [value.casefold() for value in populated]
    if all(value in _BOOLEAN_VALUES for value in folded):
        return "boolean"
    if all(_INTEGER.fullmatch(value) for value in populated):
        return "integer"
    if all(_is_date(value) for value in populated):
        return "date"
    if all(_is_datetime(value) for value in populated):
        return "datetime"
    try:
        if all(Decimal(value).is_finite() for value in populated):
            return "number"
    except (InvalidOperation, ValueError):
        pass
    return "text"


def normalize_fields(fields: list[dict], columns: Sequence[str]) -> dict[str, dict[str, str]]:
    """Validate edits and return a complete column-to-description mapping."""
    if not isinstance(fields, list):
        raise ValueError("字段说明必须是列表")
    known_columns = list(columns)
    if any(not isinstance(column, str) for column in known_columns):
        raise ValueError("字段名必须是文本")
    if len(set(known_columns)) != len(known_columns):
        raise ValueError("字段名不能重复")

    normalized = {column: {"chinese_name": "", "description": ""} for column in known_columns}
    seen: set[str] = set()
    for field in fields:
        if not isinstance(field, dict) or set(field) - {"column", "chinese_name", "description"}:
            raise ValueError("每项字段说明只能包含字段名、中文名和业务说明")
        column = field.get("column")
        if not isinstance(column, str) or column not in normalized:
            raise ValueError(f"未知字段：{column}")
        if column in seen:
            raise ValueError(f"字段说明重复：{column}")
        seen.add(column)
        chinese_name = field.get("chinese_name", "")
        description = field.get("description", "")
        if not isinstance(chinese_name, str) or len(chinese_name) > 100:
            raise ValueError(f"字段“{column}”的中文名不能超过 100 个字符")
        if not isinstance(description, str) or len(description) > 1000:
            raise ValueError(f"字段“{column}”的业务说明不能超过 1000 个字符")
        normalized[column] = {
            "chinese_name": chinese_name.strip(),
            "description": description.strip(),
        }
    return normalized


def _saved_field_list(saved_fields: dict | None) -> list[dict]:
    if saved_fields is None:
        return []
    if isinstance(saved_fields, list):
        return saved_fields
    if not isinstance(saved_fields, dict):
        raise ValueError("已保存的字段说明格式无效")
    # Persisted metadata may hold either {column: {chinese_name, description}}
    # or the submitted {fields: [...]} payload.
    if set(saved_fields) == {"fields"}:
        if not isinstance(saved_fields["fields"], list):
            raise ValueError("已保存的字段说明格式无效")
        return saved_fields["fields"]
    result = []
    for column, values in saved_fields.items():
        if not isinstance(values, dict):
            raise ValueError("已保存的字段说明格式无效")
        result.append({"column": column, **values})
    return result


def build_dictionary(
    csv_text: str,
    dataset: dict,
    saved_fields: dict | None = None,
) -> dict[str, Any]:
    """Build a field profile and attach saved Chinese names and descriptions."""
    if not isinstance(dataset, Mapping):
        raise ValueError("数据表信息格式无效")
    columns, rows = _read_csv(csv_text)
    descriptions = normalize_fields(_saved_field_list(saved_fields), columns)
    fields = []
    for column in columns:
        values = [row[column] for row in rows]
        null_count = sum(not value.strip() for value in values)
        examples = []
        for value in values:
            if value.strip() and value not in examples:
                examples.append(value)
                if len(examples) == 3:
                    break
        fields.append({
            "column": column,
            "data_type": _infer_type(values),
            "null_count": null_count,
            "null_ratio": null_count / len(rows) if rows else 0.0,
            "examples": examples,
            **descriptions[column],
        })
    return {
        "dataset": {
            "id": dataset.get("id", ""),
            "name": dataset.get("name", ""),
            "row_count": len(rows),
        },
        "fields": fields,
    }


def _export_rows(dictionary: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for field in dictionary.get("fields", []):
        rows.append({
            "中文名": field.get("chinese_name", ""),
            "字段名": field.get("column", ""),
            "字段类型": _DATA_TYPE_LABELS.get(field.get("data_type"), field.get("data_type", "")),
            "空值数": field.get("null_count", 0),
            "空值比例": f"{field.get('null_ratio', 0):.1%}",
            "示例值": "、".join(str(value) for value in field.get("examples", [])),
            "业务说明": field.get("description", ""),
        })
    return rows


def export_csv(dictionary: Mapping[str, Any]) -> str:
    """Export a spreadsheet-friendly CSV (the caller may add a UTF-8 BOM)."""
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=_EXPORT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(_export_rows(dictionary))
    return output.getvalue()


def export_markdown(dictionary: Mapping[str, Any]) -> str:
    """Render the dictionary as a Markdown table with escaped cell content."""
    def escape(value: Any) -> str:
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")

    lines = [
        "| " + " | ".join(_EXPORT_COLUMNS) + " |",
        "| " + " | ".join("---" for _ in _EXPORT_COLUMNS) + " |",
    ]
    for row in _export_rows(dictionary):
        lines.append("| " + " | ".join(escape(row[column]) for column in _EXPORT_COLUMNS) + " |")
    return "\n".join(lines) + "\n"

