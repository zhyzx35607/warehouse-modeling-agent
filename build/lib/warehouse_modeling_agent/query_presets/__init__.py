"""按数据集保存并应用 CSV 行筛选方案。"""

from __future__ import annotations

import csv
import json
import re
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any, Mapping, Sequence
from uuid import uuid4

from warehouse_modeling_agent.join_workbench.core import _read_csv
from warehouse_modeling_agent.sample_cleaning import is_missing_value

_IDENTIFIER = re.compile(r"^[a-f0-9]{32}$")
_OPERATORS = {"eq", "ne", "contains", "gt", "gte", "lt", "lte", "empty", "not_empty"}


def _presets_path(data_directory: str | Path, dataset_id: str) -> Path:
    if not isinstance(dataset_id, str) or not _IDENTIFIER.fullmatch(dataset_id):
        raise ValueError("数据集 ID 无效")
    return Path(data_directory) / "query-presets" / f"{dataset_id}.json"


def _safe_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise ValueError("方案名称需要为 1 到 80 个字符")
    name = name.strip()
    if any(ord(character) < 32 for character in name):
        raise ValueError("方案名称不能包含控制字符")
    return name


def _number(value: str) -> Decimal | None:
    try:
        number = Decimal(value.strip())
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _normalize_conditions(conditions: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    if isinstance(conditions, (str, bytes)) or not isinstance(conditions, Sequence) or not conditions:
        raise ValueError("至少需要一条筛选条件")
    normalized = []
    for condition in conditions:
        if not isinstance(condition, Mapping) or set(condition) - {"field", "operator", "value"}:
            raise ValueError("筛选条件需要包含字段、操作符和值")
        field = condition.get("field")
        operator = condition.get("operator")
        value = condition.get("value", "")
        if not isinstance(field, str) or not field.strip():
            raise ValueError("筛选字段不能为空")
        if not isinstance(operator, str) or operator not in _OPERATORS:
            raise ValueError("筛选操作符无效")
        if not isinstance(value, str):
            raise ValueError("筛选值必须是文本")
        if operator not in {"empty", "not_empty"} and not value.strip():
            raise ValueError("筛选值不能为空")
        clean_value = value.strip()
        if operator in {"gt", "gte", "lt", "lte"} and _number(clean_value) is None:
            raise ValueError("数值比较条件的匹配值必须为有效数字")
        normalized.append({"field": field, "operator": operator, "value": clean_value})
    return normalized


def _read_presets(path: Path) -> list[dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as exc:
        raise ValueError("筛选方案文件无法读取") from exc
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError("筛选方案文件格式无效")
    return value


def _write_presets(path: Path, presets: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    temporary_path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(path)


def _unique_name(presets: Sequence[Mapping[str, Any]], name: str, except_id: str | None = None) -> None:
    if any(
        preset.get("id") != except_id
        and isinstance(preset.get("name"), str)
        and preset["name"].casefold() == name.casefold()
        for preset in presets
    ):
        raise ValueError("同一数据集内已有同名筛选方案")


def list_presets(data_directory: str | Path, dataset_id: str) -> list[dict[str, Any]]:
    """列出指定数据集的已保存方案。"""
    path = _presets_path(data_directory, dataset_id)
    return _read_presets(path)


def create_preset(
    data_directory: str | Path,
    dataset_id: str,
    name: str,
    conditions: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """保存按 AND 组合的字段筛选条件。"""
    path = _presets_path(data_directory, dataset_id)
    presets = _read_presets(path)
    clean_name = _safe_name(name)
    _unique_name(presets, clean_name)
    preset = {
        "id": uuid4().hex,
        "name": clean_name,
        "conditions": _normalize_conditions(conditions),
    }
    presets.append(preset)
    _write_presets(path, presets)
    return preset


def rename_preset(
    data_directory: str | Path,
    dataset_id: str,
    preset_id: str,
    name: str,
) -> dict[str, Any]:
    """重命名方案并保留其筛选条件。"""
    path = _presets_path(data_directory, dataset_id)
    presets = _read_presets(path)
    preset = next((item for item in presets if item.get("id") == preset_id), None)
    if preset is None:
        raise FileNotFoundError("筛选方案不存在")
    clean_name = _safe_name(name)
    _unique_name(presets, clean_name, except_id=preset_id)
    preset["name"] = clean_name
    _write_presets(path, presets)
    return preset


def delete_preset(data_directory: str | Path, dataset_id: str, preset_id: str) -> None:
    """删除指定数据集中的方案。"""
    path = _presets_path(data_directory, dataset_id)
    presets = _read_presets(path)
    remaining = [item for item in presets if item.get("id") != preset_id]
    if len(remaining) == len(presets):
        raise FileNotFoundError("筛选方案不存在")
    _write_presets(path, remaining)


def _matches(row: Mapping[str, str], conditions: Sequence[Mapping[str, str]]) -> bool:
    for condition in conditions:
        field = condition["field"]
        actual = row[field]
        expected = condition["value"]
        operator = condition["operator"]
        is_empty = is_missing_value(actual)
        if operator == "empty":
            matched = is_empty
        elif operator == "not_empty":
            matched = not is_empty
        elif operator == "eq":
            matched = actual == expected
        elif operator == "ne":
            matched = actual != expected
        elif operator == "contains":
            matched = expected.casefold() in actual.casefold()
        else:
            actual_number = _number(actual)
            expected_number = _number(expected)
            matched = actual_number is not None and {
                "gt": actual_number > expected_number,
                "gte": actual_number >= expected_number,
                "lt": actual_number < expected_number,
                "lte": actual_number <= expected_number,
            }[operator]
        if not matched:
            return False
    return True


def apply_preset(
    csv_text: str,
    preset: Mapping[str, Any],
    preview_limit: int = 100,
) -> dict[str, Any]:
    """应用方案并返回真实筛选行、预览行数和完整 CSV 导出内容。"""
    if type(preview_limit) is not int or preview_limit < 0:
        raise ValueError("预览行数必须是非负整数")
    if not isinstance(preset, Mapping):
        raise ValueError("筛选方案格式无效")
    columns, rows = _read_csv(csv_text, "Dataset")
    conditions = _normalize_conditions(preset.get("conditions", []))
    for condition in conditions:
        if condition["field"] not in columns:
            raise ValueError(f"数据表中不存在字段：{condition['field']}")
    filtered_rows = [row for row in rows if _matches(row, conditions)]
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(filtered_rows)
    return {
        "columns": columns,
        "rows": filtered_rows[:preview_limit],
        "row_count": len(filtered_rows),
        "csv": output.getvalue(),
    }


__all__ = [
    "apply_preset",
    "create_preset",
    "delete_preset",
    "list_presets",
    "rename_preset",
]
