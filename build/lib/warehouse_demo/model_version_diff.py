"""Combined model-version diffs and table-level downstream impact estimates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .model_dependencies import model_dependencies
from .model_diff import compare_models


_RELATIONSHIP_TABLE_KEYS = (
    "source_table",
    "target_table",
    "from_table",
    "to_table",
    "source",
    "target",
    "from",
    "to",
)


def compare_model_versions(before: dict, after: dict) -> dict[str, Any]:
    """Compare snapshots and add source changes and version-specific impacts.

    The base table, field, field-contract, relationship, and summary fields are
    exactly those returned by :func:`compare_models`. ``dependencies`` reports
    effective table-source changes, treating ODS sources as external. Each
    ``downstream_impacts`` entry estimates downstream tables from the before
    and after source graphs independently; it is a table-level estimate, not
    field-level lineage.
    """

    report = compare_models(before, after)
    before_blueprint = _dependency_blueprint(before)
    after_blueprint = _dependency_blueprint(after)
    before_tables = _tables_by_name(before_blueprint)
    after_tables = _tables_by_name(after_blueprint)

    dependency_changes = []
    for table_name in sorted(set(before_tables) | set(after_tables)):
        before_source = _effective_source(before_tables.get(table_name))
        after_source = _effective_source(after_tables.get(table_name))
        if before_source != after_source:
            dependency_changes.append({
                "table": table_name,
                "before": before_source,
                "after": after_source,
            })

    affected_tables = {
        item["name"]
        for item in report["tables"]
        if isinstance(item.get("name"), str)
    }
    affected_tables.update(
        item["table"]
        for item in report["fields"]
        if isinstance(item.get("table"), str)
    )
    affected_tables.update(item["table"] for item in dependency_changes)
    existing_tables = set(before_tables) | set(after_tables)
    for dependency in dependency_changes:
        affected_tables.update(
            source
            for source in (dependency["before"], dependency["after"])
            if isinstance(source, str) and source in existing_tables
        )
    for change in report["relationships"]:
        for side in ("before", "after"):
            snapshot = change.get(side)
            if not isinstance(snapshot, Mapping):
                continue
            for key in _RELATIONSHIP_TABLE_KEYS:
                table_name = snapshot.get(key)
                if isinstance(table_name, str) and table_name in existing_tables:
                    affected_tables.add(table_name)

    downstream_impacts = []
    for table_name in sorted(affected_tables):
        before_impact = (
            model_dependencies(before_blueprint, table_name)
            if table_name in before_tables
            else None
        )
        after_impact = (
            model_dependencies(after_blueprint, table_name)
            if table_name in after_tables
            else None
        )
        downstream_impacts.append({
            "table": table_name,
            "before": [] if before_impact is None else before_impact["downstream"],
            "after": [] if after_impact is None else after_impact["downstream"],
            "unresolved": {
                "before": [] if before_impact is None else before_impact["unresolved"],
                "after": [] if after_impact is None else after_impact["unresolved"],
            },
        })

    report["dependencies"] = dependency_changes
    report["downstream_impacts"] = downstream_impacts
    return report


def _dependency_blueprint(snapshot: dict) -> dict[str, Any]:
    if not isinstance(snapshot, Mapping):
        raise TypeError("model snapshot must be a mapping")
    blueprint: Mapping[str, Any] = snapshot
    if "tables" not in blueprint and "relationships" not in blueprint:
        for wrapper in ("blueprint", "model", "snapshot"):
            candidate = blueprint.get(wrapper)
            if isinstance(candidate, Mapping):
                blueprint = candidate
                break

    raw_tables = blueprint.get("tables", [])
    if raw_tables is None:
        raw_tables = []
    if isinstance(raw_tables, Mapping):
        tables = []
        for fallback_name, raw_table in raw_tables.items():
            table = _table_mapping(raw_table)
            if "name" not in table:
                table["name"] = fallback_name
            tables.append(table)
    elif isinstance(raw_tables, Sequence) and not isinstance(
        raw_tables, (str, bytes, bytearray)
    ):
        tables = [_table_mapping(raw_table) for raw_table in raw_tables]
    else:
        raise TypeError("model tables must be a sequence or mapping")
    return {"tables": tables}


def _table_mapping(table: Any) -> dict[str, Any]:
    if isinstance(table, Mapping):
        return dict(table)
    to_dict = getattr(table, "to_dict", None)
    if callable(to_dict):
        converted = to_dict()
        if isinstance(converted, Mapping):
            return dict(converted)
    raise TypeError("every table must be a mapping")


def _tables_by_name(blueprint: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    tables = {}
    for table in blueprint["tables"]:
        name = table.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("every table must have a non-empty name")
        tables[name] = table
    return tables


def _effective_source(table: Mapping[str, Any] | None) -> str | None:
    if table is None or table.get("layer") == "ODS":
        return None
    source = table.get("source")
    if source is None:
        return None
    if not isinstance(source, str) or not source.strip():
        raise ValueError("来源表名必须是非空文本")
    return source


__all__ = ["compare_model_versions"]
