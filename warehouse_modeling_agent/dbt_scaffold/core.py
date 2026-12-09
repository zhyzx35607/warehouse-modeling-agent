"""Build a dbt SQL model and schema properties file from selected fields."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any


def _dbt_name(value: str, label: str) -> str:
    """Return a dbt-friendly identifier for a model, source, schema, or table."""
    value = value.strip()
    if not value:
        raise ValueError(f"{label} is required")
    if not value.isascii():
        # Encode the full UTF-8 name so separate non-ASCII table names cannot
        # collapse to the same ASCII slug after their Unicode characters drop.
        return f"u_{value.encode('utf-8').hex()}"

    name = re.sub(r"[^a-zA-Z0-9_]+", "_", value).strip("_").lower()
    if not name:
        raise ValueError(f"{label} must contain a letter, number, or underscore")
    if name[0].isdigit():
        name = f"_{name}"
    if re.fullmatch(r"u_[0-9a-f]+", name):
        name = f"ascii_{name}"
    return name


def _yaml_string(value: str) -> str:
    """Use JSON quoting, which is also valid YAML and preserves Unicode."""
    return json.dumps(value, ensure_ascii=False)


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _field_value(field: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = field.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _normalize_fields(fields: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for field in fields:
        if not isinstance(field, Mapping):
            raise ValueError("each field must be an object")
        name = _field_value(field, "name", "column", "column_name")
        if not name:
            raise ValueError("each field must have a name")
        if name in seen:
            raise ValueError(f"field names must be unique: {name}")
        seen.add(name)
        normalized.append(
            {
                "name": name,
                "data_type": _field_value(field, "data_type", "type", "inferred_type") or "unknown",
                "description": _field_value(field, "business_description", "description", "comment"),
            }
        )
    if not normalized:
        raise ValueError("select at least one field")
    return normalized


def generate_dbt_scaffold(
    model_name: str,
    fields: Iterable[Mapping[str, Any]],
    primary_key: str | Iterable[str] | None = None,
    *,
    source_name: str = "imported_data",
    source_schema: str = "main",
    source_table: str | None = None,
) -> dict[str, Any]:
    """Generate an editable dbt model and schema.yml for selected table fields.

    ``fields`` should contain only the fields selected for the model. Field
    objects accept ``name``/``column``/``column_name``, ``type``/``data_type``
    and ``description``/``business_description`` keys.
    """
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model name is required")
    try:
        normalized_fields = _normalize_fields(fields)
    except TypeError as exc:
        raise ValueError("fields must be an iterable of field objects") from exc

    model = _dbt_name(model_name, "model name")
    source = _dbt_name(source_name, "source name")
    schema = _dbt_name(source_schema, "source schema")
    table = _dbt_name(source_table, "source table") if source_table else model

    if primary_key is None:
        primary_keys: list[str] = []
    elif isinstance(primary_key, str):
        primary_keys = [primary_key] if primary_key else []
    else:
        primary_keys = list(dict.fromkeys(primary_key))
    field_names = {field["name"] for field in normalized_fields}
    unknown_keys = [key for key in primary_keys if key not in field_names]
    if unknown_keys:
        raise ValueError(f"primary key fields must be selected: {', '.join(unknown_keys)}")

    sql_fields = ",\n".join(f"    {_sql_identifier(field['name'])}" for field in normalized_fields)
    sql = (
        f"select\n{sql_fields}\n"
        f"from {{{{ source({_sql_string(source)}, {_sql_string(table)}) }}}}\n"
    )

    yaml_lines = [
        "version: 2",
        "",
        "sources:",
        f"  - name: {source}",
        f"    schema: {_yaml_string(schema)}",
        "    tables:",
        f"      - name: {table}",
        "",
        "models:",
        f"  - name: {model}",
        f"    description: {_yaml_string('由导入数据表生成的可编辑 dbt 模型草稿。')}",
    ]
    if primary_keys:
        yaml_lines.extend(["    meta:", "      primary_key_candidate:"])
        yaml_lines.extend(f"        - {_yaml_string(key)}" for key in primary_keys)
    yaml_lines.append("    columns:")
    for field in normalized_fields:
        yaml_lines.extend(
            [
                f"      - name: {_yaml_string(field['name'])}",
                f"        data_type: {_yaml_string(field['data_type'])}",
                f"        description: {_yaml_string(field['description'])}",
            ]
        )
        if field["name"] in primary_keys:
            yaml_lines.extend(["        meta:", "          primary_key_candidate: true", "        tests:"])
            yaml_lines.append("          - not_null")
            if len(primary_keys) == 1:
                yaml_lines.append("          - unique")

    schema_yml = "\n".join(yaml_lines) + "\n"
    return {
        "model_name": model,
        "source_name": source,
        "source_schema": schema,
        "source_table": table,
        "sql": sql,
        "schema_yml": schema_yml,
        "files": {f"{model}.sql": sql, "schema.yml": schema_yml},
    }
