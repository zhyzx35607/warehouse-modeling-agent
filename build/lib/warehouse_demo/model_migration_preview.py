"""Render a conservative PostgreSQL migration draft from model diffs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any


_TYPE_PATTERN = re.compile(
    r"(?P<base>[A-Z]+(?:\s+[A-Z]+)*)(?:\(\s*(?P<first>\d+)"
    r"(?:\s*,\s*(?P<second>\d+))?\s*\))?"
)
_TEMPORAL_PATTERN = re.compile(
    r"(?P<base>TIME|TIMESTAMP)(?:\(\s*(?P<precision>\d+)\s*\))?"
    r"(?:\s+(?P<zone>WITH|WITHOUT)\s+TIME\s+ZONE)?"
)
_SIMPLE_TYPES = {
    "BIGINT",
    "BIGSERIAL",
    "BIT",
    "BOOLEAN",
    "BOOL",
    "BYTEA",
    "CHAR",
    "CHARACTER",
    "DATE",
    "DEC",
    "DECIMAL",
    "DOUBLE PRECISION",
    "FLOAT",
    "FLOAT4",
    "FLOAT8",
    "INET",
    "INT",
    "INT2",
    "INT4",
    "INT8",
    "INTEGER",
    "JSON",
    "JSONB",
    "MONEY",
    "NUMERIC",
    "OID",
    "REAL",
    "SERIAL",
    "SMALLINT",
    "TEXT",
    "UUID",
    "VARBIT",
    "XML",
}
_LENGTH_TYPES = {
    "BIT",
    "BIT VARYING",
    "CHAR",
    "CHARACTER",
    "CHARACTER VARYING",
    "NCHAR",
    "NCHAR VARYING",
    "VARBIT",
    "VARCHAR",
}
_NUMERIC_TYPES = {"DEC", "DECIMAL", "NUMERIC"}
_TYPE_ALIASES = {"STRING": "TEXT"}
_IDENTIFIER_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_NESTED_COLUMNS = {"columns", "fields"}


def build_migration_preview(report: Mapping[str, Any]) -> dict[str, Any]:
    """Build a PostgreSQL DDL draft and summarize destructive changes.

    The renderer intentionally handles only field additions, field removals,
    field type changes, and nullability changes. Table- and relationship-level
    changes are surfaced as warnings rather than being guessed at.
    """

    if not isinstance(report, Mapping):
        raise TypeError("report must be a mapping")

    warnings: list[str] = []
    destructive_operations: list[str] = []
    additions: list[str] = []
    modifications: list[str] = []
    removals: list[str] = []

    table_changes = _report_entries(report, "tables")
    unsupported_tables: set[str] = set()
    for change in table_changes:
        kind = change.get("change")
        table_name = change.get("name")
        if kind in {"added", "removed"}:
            if isinstance(table_name, str):
                unsupported_tables.add(table_name)
            warnings.append(
                f"表级变更暂不生成迁移 SQL（{_display(kind)}表：{_display(table_name)}）。"
            )
        elif kind == "modified":
            changed_properties = change.get("changed_properties", [])
            unsupported_properties = sorted(
                property_name
                for property_name in changed_properties
                if property_name not in _NESTED_COLUMNS
            ) if isinstance(changed_properties, Sequence) and not isinstance(
                changed_properties, (str, bytes)
            ) else []
            if unsupported_properties:
                warnings.append(
                    f"表级属性变更暂不生成迁移 SQL（{_display(table_name)}："
                    f"{', '.join(unsupported_properties)}）。"
                )
            if not changed_properties and change.get("changes"):
                warnings.append(
                    f"表级变更暂不生成迁移 SQL（{_display(table_name)}）。"
                )

    relationship_changes = _report_entries(report, "relationships")
    if relationship_changes:
        warnings.append(
            f"检测到 {len(relationship_changes)} 项关系变更；外键/关系迁移暂不支持，未生成 SQL。"
        )

    for field_change in _report_entries(report, "field_contracts"):
        kind = field_change.get("change")
        table_name = field_change.get("table")
        field_name = field_change.get("field")
        if table_name in unsupported_tables:
            continue
        if kind not in {"added", "removed", "modified"}:
            warnings.append(
                f"字段变更类型不受支持，未生成 SQL（{_display(table_name)}."
                f"{_display(field_name)}）。"
            )
            continue

        table_identifier = _quote_identifier(table_name, "table")
        field_identifier = _quote_identifier(field_name, "field")
        qualified_table = table_identifier

        if kind == "added":
            after = field_change.get("after")
            if not isinstance(after, Mapping):
                warnings.append(
                    f"新增字段缺少字段定义，未生成 SQL（{_display(table_name)}."
                    f"{_display(field_name)}）。"
                )
                continue
            sql_type = _validated_type(after.get("type"))
            nullability = after.get("nullable")
            nullability_clause = " NOT NULL" if nullability is False else ""
            additions.append(
                f"ALTER TABLE {qualified_table} ADD COLUMN {field_identifier} {sql_type}"
                f"{nullability_clause};"
            )
            if nullability is False:
                warnings.append(
                    f"新增非空字段 {table_name}.{field_name} 未提供默认值；"
                    "若目标表已有数据，执行前需评估回填方案。"
                )
            continue

        if kind == "removed":
            removals.append(
                "-- 破坏性操作：此语句将永久删除字段及其数据，请确认备份后再执行。\n"
                f"ALTER TABLE {qualified_table} DROP COLUMN {field_identifier};"
            )
            destructive_operations.append(
                f"删除字段 {table_name}.{field_name}（将永久删除该字段中的数据）"
            )
            continue

        before = field_change.get("before")
        after = field_change.get("after")
        if not isinstance(before, Mapping) or not isinstance(after, Mapping):
            warnings.append(
                f"字段变更缺少前后定义，未生成 SQL（{_display(table_name)}."
                f"{_display(field_name)}）。"
            )
            continue

        change_types = field_change.get("change_types", [])
        if not isinstance(change_types, Sequence) or isinstance(change_types, (str, bytes)):
            raise TypeError("field change_types must be a sequence")

        if "type" in change_types and before.get("type") != after.get("type"):
            sql_type = _validated_type(after.get("type"))
            modifications.append(
                "-- 审阅提示：请确认现有数据可转换为新类型；必要时补充 USING 表达式。\n"
                f"ALTER TABLE {qualified_table} ALTER COLUMN {field_identifier} "
                f"TYPE {sql_type};"
            )

        if "nullable" in change_types and before.get("nullable") != after.get("nullable"):
            old_nullable = before.get("nullable")
            new_nullable = after.get("nullable")
            if new_nullable is False:
                modifications.append(
                    f"ALTER TABLE {qualified_table} ALTER COLUMN {field_identifier} SET NOT NULL;"
                )
            elif new_nullable is True:
                modifications.append(
                    f"ALTER TABLE {qualified_table} ALTER COLUMN {field_identifier} DROP NOT NULL;"
                )
            else:
                warnings.append(
                    f"字段可空性变更值不明确，未生成可空性 SQL（{table_name}.{field_name}）。"
                )
            if old_nullable is True and new_nullable is False:
                warnings.append(
                    f"字段 {table_name}.{field_name} 将改为非空；执行前需检查并处理现存 NULL。"
                )

        unsupported_field_properties = [
            property_name
            for property_name in change_types
            if property_name not in {"type", "nullable"}
        ]
        if unsupported_field_properties:
            warnings.append(
                f"字段 {table_name}.{field_name} 的元数据变更未生成 SQL："
                f"{', '.join(map(str, unsupported_field_properties))}。"
            )

    return {
        "sql": "\n".join(additions + modifications + removals),
        "destructive_operations": destructive_operations,
        "warnings": warnings,
    }


def _report_entries(report: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    entries = report.get(key, [])
    if entries is None:
        return []
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        raise TypeError(f"report {key} must be a sequence")
    if any(not isinstance(entry, Mapping) for entry in entries):
        raise TypeError(f"report {key} entries must be mappings")
    return list(entries)


def _quote_identifier(value: Any, kind: str) -> str:
    if not isinstance(value, str) or not value.strip() or _IDENTIFIER_CONTROL.search(value):
        raise ValueError(f"{kind} identifier must be a non-empty string without control characters")
    return '"' + value.replace('"', '""') + '"'


def _validated_type(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("PostgreSQL column type must be a non-empty string")
    normalized = re.sub(r"\s+", " ", value.strip().upper())
    normalized = _TYPE_ALIASES.get(normalized, normalized)

    temporal_match = _TEMPORAL_PATTERN.fullmatch(normalized)
    if temporal_match:
        base = temporal_match.group("base")
        precision_text = temporal_match.group("precision")
        zone = temporal_match.group("zone")
        if precision_text is not None and int(precision_text) > 6:
            raise ValueError(f"unsupported PostgreSQL type: {value}")
        sql_type = base
        if precision_text is not None:
            sql_type += f"({int(precision_text)})"
        if zone:
            sql_type += f" {zone} TIME ZONE"
        return sql_type

    match = _TYPE_PATTERN.fullmatch(normalized)
    if not match:
        raise ValueError(f"unsupported PostgreSQL type: {value}")
    base = match.group("base")
    first_text = match.group("first")
    second_text = match.group("second")

    aliases = {
        "CHAR VARYING": "CHARACTER VARYING",
        "NCHAR VARYING": "NCHAR VARYING",
    }
    base = aliases.get(base, base)
    allowed_types = _SIMPLE_TYPES | _LENGTH_TYPES | _NUMERIC_TYPES | {
        "BIT VARYING",
        "CHARACTER VARYING",
        "NCHAR",
        "NCHAR VARYING",
        "VARCHAR",
    }
    if base not in allowed_types:
        raise ValueError(f"unsupported PostgreSQL type: {value}")

    first = int(first_text) if first_text is not None else None
    second = int(second_text) if second_text is not None else None
    if first is not None:
        if base in _NUMERIC_TYPES:
            if first < 1 or first > 1000 or (second is not None and not 0 <= second <= first):
                raise ValueError(f"unsupported PostgreSQL type: {value}")
        elif base in _LENGTH_TYPES or base in {"BIT VARYING", "NCHAR VARYING"}:
            if second is not None or first < 1 or first > 10_000_000:
                raise ValueError(f"unsupported PostgreSQL type: {value}")
        elif base == "FLOAT":
            if second is not None or not 1 <= first <= 53:
                raise ValueError(f"unsupported PostgreSQL type: {value}")
        else:
            raise ValueError(f"unsupported PostgreSQL type: {value}")
    elif second is not None:
        raise ValueError(f"unsupported PostgreSQL type: {value}")

    if first is None:
        return base
    if second is None:
        return f"{base}({first})"
    return f"{base}({first}, {second})"


def _display(value: Any) -> str:
    return value if isinstance(value, str) and value else "未知"


__all__ = ["build_migration_preview"]
