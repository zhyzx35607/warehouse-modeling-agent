"""Generate editable dbt SQL and schema YAML drafts from an imported table."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import re
from typing import Any


_MODEL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SQL_TYPES = {
    "boolean": "BOOLEAN",
    "bool": "BOOLEAN",
    "integer": "BIGINT",
    "int": "BIGINT",
    "number": "NUMERIC",
    "numeric": "NUMERIC",
    "decimal": "NUMERIC",
    "float": "FLOAT",
    "date": "DATE",
    "datetime": "TIMESTAMP",
    "timestamp": "TIMESTAMP",
    "text": "VARCHAR",
    "string": "VARCHAR",
    "enum": "VARCHAR",
}


def _source_name(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 for char in value):
        raise ValueError("表名必须是非空文本且不能包含控制字符")
    name = value.strip()
    if name.casefold().endswith(".csv"):
        name = name[:-4]
    if not name:
        raise ValueError("表名不能为空")
    return name


def _model_name(value: str) -> str:
    if not isinstance(value, str) or not _MODEL_NAME.fullmatch(value):
        raise ValueError("模型名须以英文字母或下划线开头，且只包含英文字母、数字和下划线")
    return value


def _quote_identifier(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 for char in value):
        raise ValueError("字段名必须是非空文本且不能包含控制字符")
    return '"' + value.replace('"', '""') + '"'


def _yaml_string(value: str) -> str:
    # JSON strings are valid YAML quoted scalars and preserve Unicode and newlines.
    return json.dumps(value, ensure_ascii=False)


def _normalize_fields(fields: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    if isinstance(fields, (str, bytes)) or not isinstance(fields, Sequence) or not fields:
        raise ValueError("请至少选择一个字段")

    normalized = []
    seen = set()
    for field in fields:
        if not isinstance(field, Mapping):
            raise ValueError("字段信息格式无效")
        name = field.get("column", field.get("name"))
        quoted_name = _quote_identifier(name)
        if name.casefold() in seen:
            raise ValueError("字段名不能重复（忽略大小写）")
        seen.add(name.casefold())

        data_type = field.get("data_type", field.get("type", "text"))
        if not isinstance(data_type, str) or not data_type.strip():
            raise ValueError(f"字段“{name}”的类型无效")
        data_type = data_type.strip()
        sql_type = _SQL_TYPES.get(data_type.casefold(), "VARCHAR")
        if data_type.casefold() in {"number", "numeric", "decimal"}:
            precision = field.get("precision")
            scale = field.get("scale")
            if precision is not None and scale is not None:
                if (
                    isinstance(precision, bool)
                    or isinstance(scale, bool)
                    or not isinstance(precision, int)
                    or not isinstance(scale, int)
                    or precision < 1
                    or scale < 0
                    or scale > precision
                ):
                    raise ValueError(f"字段“{name}”的小数精度无效")
                sql_type = f"NUMERIC({precision}, {scale})"

        chinese_name = field.get("chinese_name", "")
        description = field.get("description", field.get("business_description", ""))
        if not isinstance(chinese_name, str) or not isinstance(description, str):
            raise ValueError(f"字段“{name}”的说明必须是文本")

        normalized.append({
            "name": name,
            "quoted_name": quoted_name,
            "data_type": data_type,
            "sql_type": sql_type,
            "chinese_name": chinese_name.strip(),
            "description": description.strip(),
        })
    return normalized


def generate_dbt_scaffold(
    table_name: str,
    fields: Sequence[Mapping[str, Any]],
    model_name: str,
    primary_key_candidates: Sequence[str] = (),
) -> dict[str, str]:
    """Return a pass-through dbt model and schema.yml draft.

    ``fields`` accepts the data-dictionary shape (``column``, ``data_type``,
    ``chinese_name``, ``description``) and the profiler shape (``name``,
    ``type``). ``primary_key_candidates`` may contain one field or a composite
    key. Returned source and model definitions are ready to edit for the target
    warehouse's physical schema.
    """
    source_table = _source_name(table_name)
    model = _model_name(model_name)
    columns = _normalize_fields(fields)
    if isinstance(primary_key_candidates, (str, bytes)) or not isinstance(primary_key_candidates, Sequence):
        raise ValueError("主键候选必须是字段名列表")

    field_names = {column["name"] for column in columns}
    primary_keys = list(primary_key_candidates)
    if len(set(primary_keys)) != len(primary_keys):
        raise ValueError("主键候选不能重复")
    unknown_keys = [name for name in primary_keys if name not in field_names]
    if unknown_keys:
        raise ValueError(f"主键候选必须来自已选择字段：{unknown_keys[0]}")

    selections = [
        f"    cast({column['quoted_name']} as {column['sql_type']}) as {column['quoted_name']}"
        for column in columns
    ]
    source_literal = "'" + source_table.replace("\\", "\\\\").replace("'", "\\'") + "'"
    sql = (
        f"-- {model}：由已导入表生成的可编辑 dbt 模型草稿\n"
        "-- 字段类型、字段说明和主键候选见同名 schema.yml。\n"
        "select\n"
        + ",\n".join(selections)
        + f"\nfrom {{{{ source('raw', {source_literal}) }}}}\n"
    )

    schema_lines = [
        "version: 2",
        "",
        "sources:",
        "  - name: raw",
        "    schema: raw",
        "    tables:",
        f"      - name: {_yaml_string(source_table)}",
        f"        description: {_yaml_string('从已导入数据表生成的来源定义，请按仓库实际位置修改 schema。')}",
        "",
        "models:",
        f"  - name: {_yaml_string(model)}",
        f"    description: {_yaml_string(f'基于来源表 {source_table} 生成的可编辑模型草稿。')}",
        "    meta:",
        "      primary_key_candidates:",
    ]
    if primary_keys:
        schema_lines.extend(f"        - {_yaml_string(name)}" for name in primary_keys)
    else:
        schema_lines.append("        []")
    schema_lines.extend([
        "      suggested_tests:",
        "        - not_null（候选主键与必填字段）",
        "        - unique（确认后的单字段主键）",
    ])
    schema_lines.append("    columns:")

    for column in columns:
        description_parts = []
        if column["chinese_name"]:
            description_parts.append(f"中文名：{column['chinese_name']}")
        if column["description"]:
            description_parts.append(f"业务说明：{column['description']}")
        if not description_parts:
            description_parts.append("待补充业务说明")
        description_parts.append(f"来源类型：{column['data_type']}")

        schema_lines.extend([
            f"      - name: {_yaml_string(column['name'])}",
            f"        description: {_yaml_string('。'.join(description_parts))}",
            "        meta:",
            f"          source_data_type: {_yaml_string(column['data_type'])}",
        ])
        if column["chinese_name"]:
            schema_lines.append(f"          chinese_name: {_yaml_string(column['chinese_name'])}")
        if column["description"]:
            schema_lines.append(f"          business_description: {_yaml_string(column['description'])}")
        if column["name"] in primary_keys:
            schema_lines.append("          primary_key_candidate: true")
            schema_lines.extend(["        tests:", "          - not_null"])
            if len(primary_keys) == 1:
                schema_lines.append("          - unique")

    if len(primary_keys) > 1:
        schema_lines.extend([
            "    # 联合唯一性测试可在安装 dbt-utils 后启用：",
            "    # tests:",
            "    #   - dbt_utils.unique_combination_of_columns:",
            "    #       combination_of_columns:",
            *(f"    #         - {_yaml_string(name)}" for name in primary_keys),
        ])

    return {"sql": sql, "schema_yml": "\n".join(schema_lines) + "\n"}


__all__ = ["generate_dbt_scaffold"]
