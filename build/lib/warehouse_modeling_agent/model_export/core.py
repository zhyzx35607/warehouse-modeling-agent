"""将模型查询结果写入 Excel 工作簿。"""

from __future__ import annotations

import csv
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO, StringIO
from typing import Any


_INVALID_SHEET_CHARACTERS = re.compile(r"[\\/*?:\[\]]")
_MAX_ROWS = 1_048_576
_MAX_COLUMNS = 16_384
_SQL_TYPE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]*(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?(?:\s+UNSIGNED)?$",
    re.IGNORECASE,
)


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


def _required_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}必须是非空文本")
    if any(ord(character) < 32 for character in value):
        raise ValueError(f"{label}不能包含控制字符")
    return value.strip()


def _optional_text(value: Any, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本")
    if any(ord(character) < 32 and character not in "\n\r\t" for character in value):
        raise ValueError(f"{label}不能包含控制字符")
    return value.strip()


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe_value(item) for item in value]
    return str(value)


def _field_dictionary_field(field: Any, index: int) -> dict[str, Any]:
    if not isinstance(field, Mapping):
        raise ValueError(f"第 {index} 个字段格式无效")
    name = _required_text(field.get("name"), f"第 {index} 个字段名")
    data_type = field.get("type", field.get("dtype", "TEXT"))
    data_type = _required_text(data_type, f"字段 {name} 的类型")
    if not _SQL_TYPE.fullmatch(data_type):
        raise ValueError(f"字段 {name} 的 SQL 类型无效")

    comment = field.get("comment", field.get("description", ""))
    primary_key = field.get("primary_key", False)
    nullable = field.get("nullable", True)
    if not isinstance(primary_key, bool) or not isinstance(nullable, bool):
        raise ValueError(f"字段 {name} 的 nullable 和 primary_key 必须是布尔值")
    default_value_present = field.get(
        "default_value_present",
        "default_value" in field or "default" in field,
    )
    if not isinstance(default_value_present, bool):
        raise ValueError(f"字段 {name} 的 default_value_present 必须是布尔值")

    normalized = {
        "name": name,
        "type": data_type,
        "comment": _optional_text(comment, f"字段 {name} 的说明"),
        "source_table": _optional_text(field.get("source_table"), f"字段 {name} 的来源表"),
        "source_column": _optional_text(field.get("source_column"), f"字段 {name} 的来源列"),
        "source_expr": _optional_text(field.get("source_expr"), f"字段 {name} 的来源表达式"),
        "nullable": nullable and not primary_key,
        "primary_key": primary_key,
    }
    if default_value_present:
        normalized["default_value_present"] = True
        normalized["default_value"] = _json_safe_value(
            field.get("default_value", field.get("default"))
        )
    return normalized


def _field_dictionary_relationship(relationship: Any, index: int) -> dict[str, Any]:
    if not isinstance(relationship, Mapping):
        raise ValueError(f"第 {index} 个关联关系格式无效")
    left_table = _required_text(relationship.get("left_table"), f"第 {index} 个关联的左表")
    right_table = _required_text(relationship.get("right_table"), f"第 {index} 个关联的右表")
    join_type = _required_text(relationship.get("join_type", "LEFT"), f"第 {index} 个关联类型")
    join_type = re.sub(r"\s+JOIN$", "", join_type.upper())
    if join_type not in {"LEFT", "INNER"}:
        raise ValueError(f"第 {index} 个关联类型必须是 LEFT 或 INNER")

    keys = relationship.get("keys", [])
    if not isinstance(keys, Sequence) or isinstance(keys, (str, bytes)) or not keys:
        raise ValueError(f"第 {index} 个关联至少需要一组关联字段")
    normalized_keys = []
    for key_index, key in enumerate(keys, start=1):
        if not isinstance(key, Mapping):
            raise ValueError(f"第 {index} 个关联的第 {key_index} 组字段映射无效")
        normalized_keys.append({
            "left_column": _required_text(
                key.get("left_column"), f"第 {index} 个关联的左字段"
            ),
            "right_column": _required_text(
                key.get("right_column"), f"第 {index} 个关联的右字段"
            ),
        })
    return {
        "left_table": left_table,
        "right_table": right_table,
        "join_type": join_type,
        "keys": normalized_keys,
        "note": _optional_text(relationship.get("note"), f"第 {index} 个关联说明"),
    }


def build_field_dictionary(model: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a compact model object into a JSON-safe field dictionary.

    The canonical input uses ``name``, ``description``, ``fields`` and
    ``relationships``. Each field has ``name`` and optional ``type`` (or
    ``dtype``), ``comment``, ``default_value`` (or ``default``), lineage,
    nullability, and primary-key metadata.
    Relationship keys use ``left_table``, ``right_table``, ``join_type``,
    ``keys`` (with ``left_column`` and ``right_column``), and optional ``note``.
    """
    if not isinstance(model, Mapping):
        raise ValueError("模型必须是对象")
    name = _required_text(model.get("name"), "模型名称")
    description = _optional_text(model.get("description"), "模型说明")
    fields = model.get("fields", [])
    if not isinstance(fields, Sequence) or isinstance(fields, (str, bytes)):
        raise ValueError("字段必须是列表")
    normalized_fields = [
        _field_dictionary_field(field, index)
        for index, field in enumerate(fields, start=1)
    ]
    field_names = [field["name"].casefold() for field in normalized_fields]
    if len(field_names) != len(set(field_names)):
        raise ValueError("字段名不能重复")

    relationships = model.get("relationships", [])
    if not isinstance(relationships, Sequence) or isinstance(relationships, (str, bytes)):
        raise ValueError("关联关系必须是列表")
    normalized_relationships = []
    for index, relationship in enumerate(relationships, start=1):
        normalized_relationship = _field_dictionary_relationship(relationship, index)
        normalized_relationships.append(normalized_relationship)
    return {
        "name": name,
        "description": description,
        "fields": normalized_fields,
        "relationships": normalized_relationships,
    }


def render_dictionary_json(model: Mapping[str, Any]) -> str:
    """Return the normalized field dictionary as readable UTF-8 JSON text."""
    return json.dumps(build_field_dictionary(model), ensure_ascii=False, indent=2)


def _markdown_cell(value: Any) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r\n", "<br>")
        .replace("\n", "<br>")
        .replace("\r", "<br>")
    )


def _field_source(
    field: Mapping[str, Any], *, missing_display: str = "（未提供）"
) -> str:
    source_parts = []
    if field["source_table"]:
        source_parts.append(field["source_table"])
    if field["source_column"]:
        source_parts.append(field["source_column"])
    source = ".".join(source_parts)
    if field["source_expr"]:
        source = (
            f"{source}（{field['source_expr']}）"
            if source
            else field["source_expr"]
        )
    return source or missing_display


def _field_default_display(
    field: Mapping[str, Any], *, missing_display: str = "（无默认值）"
) -> str:
    if not field.get("default_value_present", False):
        return missing_display
    value = field.get("default_value")
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def render_dictionary_markdown(dictionary: Mapping[str, Any]) -> str:
    """Render a canonical model or field dictionary as a Markdown reference."""
    normalized = build_field_dictionary(dictionary)
    lines = [f"# {_markdown_cell(normalized['name'])}"]
    if normalized["description"]:
        lines.extend(["", _markdown_cell(normalized["description"])])
    lines.extend([
        "",
        "## 字段字典",
        "",
        "| 字段名 | 类型 | 可空 | 默认值 | 说明 | 来源位置 |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    if normalized["fields"]:
        for field in normalized["fields"]:
            lines.append(
                "| " + " | ".join(_markdown_cell(value) for value in (
                    field["name"],
                    field["type"],
                    "是" if field["nullable"] else "否",
                    _field_default_display(field),
                    field["comment"] or "（未提供）",
                    _field_source(field),
                )) + " |"
            )
    else:
        lines.append("| （暂无字段） |  |  |  |  |  |")

    lines.extend(["", "## 关联关系"])
    relationships = normalized["relationships"]
    if not relationships:
        lines.extend(["", "（暂无关联关系）"])
    for relationship in relationships:
        conditions = " AND ".join(
            f"{key['left_column']} = {key['right_column']}"
            for key in relationship["keys"]
        )
        line = (
            f"- {relationship['left_table']} {relationship['join_type']} JOIN "
            f"{relationship['right_table']} ON {conditions}"
        )
        if relationship["note"]:
            line += f"；{relationship['note']}"
        lines.extend(["", _markdown_cell(line)])
    return "\n".join(lines) + "\n"


def render_dictionary_csv_models(models: Sequence[Mapping[str, Any]]) -> str:
    """Render multiple canonical model dictionaries as one UTF-8 CSV table.

    Each model contributes one row per field. Model and field order are kept
    exactly as supplied. Inputs may be raw model objects or dictionaries that
    have already been normalized with :func:`build_field_dictionary`.
    """
    if not isinstance(models, Sequence) or isinstance(models, (str, bytes)):
        raise ValueError("模型列表必须是对象列表")
    if not models:
        raise ValueError("至少需要一个模型")

    normalized_models = [build_field_dictionary(model) for model in models]
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"))
    for normalized in normalized_models:
        for field in normalized["fields"]:
            writer.writerow((
                normalized["name"],
                field["name"],
                field["type"],
                "是" if field["nullable"] else "否",
                _field_default_display(field, missing_display=""),
                field["comment"],
                _field_source(field, missing_display=""),
            ))
    return output.getvalue()


def render_dictionary_csv(dictionary: Mapping[str, Any]) -> str:
    """Render a canonical model or field dictionary as UTF-8 CSV text."""
    return render_dictionary_csv_models([dictionary])


def _quote_sql_identifier(value: str) -> str:
    if not value or any(ord(character) < 32 for character in value):
        raise ValueError("SQL 表名和字段名必须是有效标识符")
    return '"' + value.replace('"', '""') + '"'


def render_create_table_sql(model: Mapping[str, Any]) -> str:
    """Render executable SQLite CREATE TABLE SQL from a model or dictionary."""
    normalized = build_field_dictionary(model)
    if not normalized["fields"]:
        raise ValueError("生成建表 SQL 至少需要一个字段")

    definitions = []
    primary_keys = []
    for field in normalized["fields"]:
        column = _quote_sql_identifier(field["name"])
        data_type = field["type"]
        definition = f"  {column} {data_type}"
        if not field["nullable"]:
            definition += " NOT NULL"
        definitions.append(definition)
        if field["primary_key"]:
            primary_keys.append(column)
    if primary_keys:
        definitions.append(f"  PRIMARY KEY ({', '.join(primary_keys)})")

    return (
        f"CREATE TABLE IF NOT EXISTS {_quote_sql_identifier(normalized['name'])} (\n"
        + ",\n".join(definitions)
        + "\n);"
    )


def render_ordered_create_table_sql(models: Sequence[Mapping[str, Any]]) -> str:
    """Render model CREATE TABLE statements in stable dependency order."""
    if not isinstance(models, Sequence) or isinstance(models, (str, bytes)):
        raise ValueError("模型列表必须是对象列表")
    if not models:
        raise ValueError("至少需要一个模型")

    normalized_models = [build_field_dictionary(model) for model in models]
    indexes_by_name = {}
    for index, model in enumerate(normalized_models):
        key = model["name"].casefold()
        if key in indexes_by_name:
            raise ValueError(f"模型名称重复：{model['name']}")
        indexes_by_name[key] = index

    dependencies = []
    for index, model in enumerate(models):
        model_dependencies = model.get("depends_on", [])
        if not isinstance(model_dependencies, Sequence) or isinstance(
            model_dependencies, (str, bytes)
        ):
            raise ValueError(f"模型 {normalized_models[index]['name']} 的 depends_on 必须是列表")
        model_name = normalized_models[index]["name"]
        model_dependency_indexes = set()
        for value in model_dependencies:
            dependency = _required_text(value, f"模型 {model_name} 的依赖")
            dependency_key = dependency.casefold()
            if dependency_key not in indexes_by_name:
                continue
            model_dependency_indexes.add(indexes_by_name[dependency_key])
        dependencies.append(model_dependency_indexes)

    remaining = set(range(len(models)))
    ordered_indexes = []
    while remaining:
        ready = [
            index
            for index in range(len(models))
            if index in remaining and not dependencies[index] & remaining
        ]
        if not ready:
            states = [0] * len(models)
            stack = []

            def find_cycle(index: int) -> list[int] | None:
                states[index] = 1
                stack.append(index)
                for dependency in sorted(dependencies[index]):
                    if dependency not in remaining:
                        continue
                    if states[dependency] == 0:
                        cycle = find_cycle(dependency)
                        if cycle is not None:
                            return cycle
                    elif states[dependency] == 1:
                        start = stack.index(dependency)
                        return [*stack[start:], dependency]
                stack.pop()
                states[index] = 2
                return None

            cycle = next(
                (cycle for index in sorted(remaining) if states[index] == 0
                 if (cycle := find_cycle(index)) is not None),
                [],
            )
            names = " → ".join(normalized_models[index]["name"] for index in cycle)
            raise ValueError(f"模型依赖形成循环：{names}")
        ordered_indexes.extend(ready)
        remaining.difference_update(ready)

    return "\n\n".join(render_create_table_sql(models[index]) for index in ordered_indexes)


