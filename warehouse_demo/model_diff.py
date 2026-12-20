"""Deterministic, JSON-ready diffs for reviewed warehouse blueprints.

The studio stores a model as a blueprint with ``tables`` and
``relationships`` arrays.  A table owns a ``columns`` array.  This module
compares two such snapshots without relying on their array order and keeps
field changes separate from table changes.  The returned report contains only
plain JSON values, so callers can pass it directly to ``json.dump`` or an HTTP
JSON response.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
import json
from decimal import Decimal
from typing import Any


_MISSING = object()
_TABLE_COLUMNS_KEYS = ("columns", "fields")
_SOURCE_TABLE_KEYS = ("source_table", "from_table", "source", "from")
_TARGET_TABLE_KEYS = ("target_table", "to_table", "target", "to")
_SOURCE_COLUMN_KEYS = ("source_columns", "source_column", "from_columns", "from_column")
_TARGET_COLUMN_KEYS = ("target_columns", "target_column", "to_columns", "to_column")


def compare_models(before: Any, after: Any) -> dict[str, Any]:
    """Compare two model snapshots and return a serializable change report.

    ``before`` and ``after`` are normally blueprint dictionaries with the
    shape ``{"tables": [...], "relationships": [...]}``.  A model object
    exposing ``blueprint()`` or ``to_dict()`` is accepted as a convenience for
    callers that already hold a :class:`~warehouse_demo.schema_profiler.Dataset`.
    ``None`` and an empty mapping represent an empty model, which makes an
    initial model import easy to report.

    The report has five top-level keys.  ``tables``, ``fields`` and
    ``relationships`` contain only added, removed or modified entries.
    ``field_contracts`` contains a normalized, field-level view of additions,
    removals, and type/nullability/description/source changes.  ``summary`` contains
    aggregate counts and the same counts by entity kind.  Every change
    includes ``before`` and ``after`` snapshots.  A modified change also
    includes ``changed_properties`` and a ``changes`` mapping with the old and
    new value for each property.
    """

    before_model = _normalise_model(before)
    after_model = _normalise_model(after)

    before_tables = _table_records(before_model)
    after_tables = _table_records(after_model)
    table_changes = _diff_named_records(before_tables, after_tables, kind="table")

    before_fields = _field_records(before_tables)
    after_fields = _field_records(after_tables)
    field_changes = _diff_named_records(before_fields, after_fields, kind="field")
    field_contract_changes = _diff_field_contracts(
        _field_contract_records(before_tables, before_fields),
        _field_contract_records(after_tables, after_fields),
    )

    before_relationships = _relationship_records(before_model)
    after_relationships = _relationship_records(after_model)
    relationship_changes = _diff_relationships(before_relationships, after_relationships)

    counts = {
        "tables": _counts(table_changes, len(before_tables), len(after_tables)),
        "fields": _counts(field_changes, len(before_fields), len(after_fields)),
        "relationships": _counts(
            relationship_changes, len(before_relationships), len(after_relationships)
        ),
    }
    added = sum(item["added"] for item in counts.values())
    removed = sum(item["removed"] for item in counts.values())
    modified = sum(item["modified"] for item in counts.values())
    change_count = added + removed + modified
    summary = {
        "added": added,
        "removed": removed,
        "modified": modified,
        "total": change_count,
        "change_count": change_count,
        "tables": counts["tables"],
        "fields": counts["fields"],
        "relationships": counts["relationships"],
        # These are useful to a version browser and make the meaning of the
        # ``total`` change count explicit without changing the compact report.
        "before": {
            "tables": len(before_tables),
            "fields": len(before_fields),
            "relationships": len(before_relationships),
        },
        "after": {
            "tables": len(after_tables),
            "fields": len(after_fields),
            "relationships": len(after_relationships),
        },
    }
    return _json_value(
        {
            "summary": summary,
            "tables": table_changes,
            "fields": field_changes,
            "field_contracts": field_contract_changes,
            "relationships": relationship_changes,
        }
    )


def serialize_report(report: Mapping[str, Any], *, indent: int | None = None) -> str:
    """Serialize a report using stable UTF-8 JSON settings.

    ``compare_models`` already returns JSON-compatible values.  This helper is
    provided for version persistence and download handlers that need a string.
    ``sort_keys`` keeps generated reports deterministic across runs.
    """

    if not isinstance(report, Mapping):
        raise TypeError("report must be a mapping")
    return json.dumps(
        _json_value(report),
        ensure_ascii=False,
        sort_keys=True,
        indent=indent,
        separators=None if indent is not None else (",", ":"),
    )


def _normalise_model(model: Any) -> dict[str, Any]:
    """Return a plain model mapping with validated top-level collections."""

    if model is None:
        model = {}
    elif not isinstance(model, Mapping):
        for method_name in ("blueprint", "to_dict", "as_dict"):
            method = getattr(model, method_name, None)
            if callable(method):
                model = method()
                break
    if not isinstance(model, Mapping):
        raise TypeError("model snapshot must be a mapping")

    # Version records may wrap the reviewed blueprint.  Do not unwrap a
    # regular blueprint that happens to contain a metadata key named model.
    if "tables" not in model and "relationships" not in model:
        for wrapper in ("blueprint", "model", "snapshot"):
            candidate = model.get(wrapper)
            if isinstance(candidate, Mapping):
                model = candidate
                break

    tables = model.get("tables", [])
    relationships = model.get("relationships", [])
    if tables is None:
        tables = []
    if relationships is None:
        relationships = []
    if not _is_collection(tables):
        raise TypeError("model tables must be a sequence or mapping")
    if not _is_collection(relationships):
        raise TypeError("model relationships must be a sequence or mapping")
    return {"tables": tables, "relationships": relationships}


def _table_records(model: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for fallback_name, raw_table in _entries(model["tables"]):
        table = _plain_mapping(raw_table, "table")
        name = table.get("name", fallback_name)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("every table must have a non-empty name")
        if name in records:
            raise ValueError(f"duplicate table name: {name}")
        records[name] = _json_value(table)
    return records


def _field_records(tables: Mapping[str, Mapping[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for table_name, table in tables.items():
        raw_columns = _first_present(table, _TABLE_COLUMNS_KEYS, default=[])
        if raw_columns is None:
            raw_columns = []
        if not _is_collection(raw_columns):
            raise TypeError(f"table {table_name} columns must be a sequence or mapping")
        for fallback_name, raw_column in _entries(raw_columns):
            column = _plain_mapping(raw_column, "column")
            name = column.get("name", fallback_name)
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"table {table_name} has a column without a name")
            key = (table_name, name)
            if key in records:
                raise ValueError(f"duplicate column name: {table_name}.{name}")
            records[key] = _json_value(column)
    return records


def _field_contract_records(
    tables: Mapping[str, Mapping[str, Any]],
    fields: Mapping[tuple[str, str], Mapping[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    records = {}
    for (table_name, field_name), field in fields.items():
        table = tables[table_name]
        records[(table_name, field_name)] = {
            "type": _normalised_contract_type(_first_present(field, ("type", "data_type"))),
            "nullable": _normalised_nullable(_first_present(field, ("nullable", "is_nullable"))),
            "description": _normalised_contract_description(field.get("description")),
            "source": _normalised_field_source(table, field),
        }
    return records


def _diff_field_contracts(
    before: Mapping[tuple[str, str], Mapping[str, Any]],
    after: Mapping[tuple[str, str], Mapping[str, Any]],
) -> list[dict[str, Any]]:
    changes = []
    for key in sorted(set(before) | set(after), key=_stable_key):
        old = before.get(key, _MISSING)
        new = after.get(key, _MISSING)
        table_name, field_name = key
        if old is _MISSING:
            changes.append({
                "table": table_name,
                "field": field_name,
                "change": "added",
                "change_types": ["added"],
                "before": None,
                "after": deepcopy(new),
            })
            continue
        if new is _MISSING:
            changes.append({
                "table": table_name,
                "field": field_name,
                "change": "removed",
                "change_types": ["removed"],
                "before": deepcopy(old),
                "after": None,
            })
            continue

        change_types = [
            name for name in ("type", "nullable", "description", "source") if old[name] != new[name]
        ]
        if change_types:
            changes.append({
                "table": table_name,
                "field": field_name,
                "change": "modified",
                "change_types": change_types,
                "before": deepcopy(old),
                "after": deepcopy(new),
            })
    return changes


def _normalised_contract_type(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value.upper() if value else None
    return _json_value(value)


def _normalised_nullable(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalised = value.strip().casefold()
        if normalised in {"true", "yes", "y", "1"}:
            return True
        if normalised in {"false", "no", "n", "0"}:
            return False
        return value.strip() or None
    return _json_value(value)


def _normalised_contract_description(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip() or None
    return _json_value(value)


def _normalised_field_source(table: Mapping[str, Any], field: Mapping[str, Any]) -> dict[str, Any] | None:
    source_table = _first_present(field, ("source_table",), default=_MISSING)
    if source_table is _MISSING:
        source_table = _first_present(table, ("source_table", "source"))

    source_values = {
        "source": _first_present(field, ("source",)),
        "source_table": source_table,
        "source_column": _first_present(field, ("source_column",)),
        "expression": _first_present(field, ("expression",)),
    }
    source = {}
    for name, value in source_values.items():
        if value is _MISSING or value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        source[name] = _json_value(value)
    return source or None


def _relationship_records(model: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = []
    seen: set[tuple[Any, ...]] = set()
    for _, raw_relationship in _entries(model["relationships"]):
        relationship = _plain_mapping(raw_relationship, "relationship")
        canonical = _relationship_identity(relationship)
        full_key = canonical["key"]
        if full_key in seen:
            raise ValueError("duplicate relationship in model snapshot")
        seen.add(full_key)
        records.append({"snapshot": _json_value(relationship), **canonical})
    records.sort(key=lambda item: _stable_key(item["key"]))
    return records


def _diff_named_records(
    before: Mapping[Any, Mapping[str, Any]],
    after: Mapping[Any, Mapping[str, Any]],
    *,
    kind: str,
) -> list[dict[str, Any]]:
    changes = []
    for key in sorted(set(before) | set(after), key=_stable_key):
        old = before.get(key, _MISSING)
        new = after.get(key, _MISSING)
        identity = _named_identity(key, kind)
        if old is _MISSING:
            changes.append({"change": "added", **identity, "before": None, "after": deepcopy(new)})
        elif new is _MISSING:
            changes.append({"change": "removed", **identity, "before": deepcopy(old), "after": None})
        else:
            old_compare = _without_nested_collection(old, kind)
            new_compare = _without_nested_collection(new, kind)
            if old_compare == new_compare:
                continue
            property_changes = _property_changes(old_compare, new_compare, kind)
            changes.append(
                {
                    "change": "modified",
                    **identity,
                    "before": deepcopy(old),
                    "after": deepcopy(new),
                    "changed_properties": sorted(property_changes),
                    "changes": property_changes,
                }
            )
    return changes


def _diff_relationships(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Diff relationships and pair endpoint edits as modifications where clear."""

    before_by_key = {item["key"]: item for item in before}
    after_by_key = {item["key"]: item for item in after}
    changes: list[dict[str, Any]] = []
    unmatched_before = [item for item in before if item["key"] not in after_by_key]
    unmatched_after = [item for item in after if item["key"] not in before_by_key]
    matched_before: set[tuple[Any, ...]] = set()
    matched_after: set[tuple[Any, ...]] = set()

    # A declared relationship name is the strongest identity. Pair it only
    # when it occurs once on both sides, so duplicate names cannot cause two
    # old relationships to consume the same new relationship.
    before_named: dict[Any, list[dict[str, Any]]] = {}
    after_named: dict[Any, list[dict[str, Any]]] = {}
    for item in unmatched_before:
        if item.get("name") is not None:
            before_named.setdefault(item["name"], []).append(item)
    for item in unmatched_after:
        if item.get("name") is not None:
            after_named.setdefault(item["name"], []).append(item)
    for name, old_matches in before_named.items():
        new_matches = after_named.get(name, [])
        if len(old_matches) == 1 and len(new_matches) == 1:
            old, new = old_matches[0], new_matches[0]
            changes.append(_relationship_change("modified", old, new))
            matched_before.add(old["key"])
            matched_after.add(new["key"])

    # For unnamed relationships, a stable source or target endpoint usually
    # identifies the link being edited.  Pair only an unambiguous candidate.
    remaining_before = [item for item in unmatched_before if item["key"] not in matched_before]
    remaining_after = [item for item in unmatched_after if item["key"] not in matched_after]
    before_candidates = {
        old["key"]: [new for new in remaining_after if _relation_anchor_matches(old, new)]
        for old in remaining_before
    }
    after_candidates = {
        new["key"]: [old for old in remaining_before if _relation_anchor_matches(old, new)]
        for new in remaining_after
    }
    for old in remaining_before:
        candidates = before_candidates[old["key"]]
        if len(candidates) != 1:
            continue
        new = candidates[0]
        if len(after_candidates[new["key"]]) != 1:
            continue
        changes.append(_relationship_change("modified", old, new))
        matched_before.add(old["key"])
        matched_after.add(new["key"])

    for key in sorted(set(before_by_key) & set(after_by_key), key=_stable_key):
        old, new = before_by_key[key], after_by_key[key]
        if old["snapshot"] == new["snapshot"]:
            continue
        changes.append(_relationship_change("modified", old, new))

    for old in unmatched_before:
        if old["key"] in matched_before:
            continue
        changes.append(_relationship_change("removed", old, None))
    for new in unmatched_after:
        if new["key"] in matched_after:
            continue
        changes.append(_relationship_change("added", None, new))
    return sorted(changes, key=_stable_change_key)


def _relationship_change(kind: str, old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    current = new or old
    assert current is not None
    identity = _relationship_public_identity(current)
    result = {
        "change": kind,
        **identity,
        "before": None if old is None else deepcopy(old["snapshot"]),
        "after": None if new is None else deepcopy(new["snapshot"]),
    }
    if kind == "modified":
        old_snapshot, new_snapshot = old["snapshot"], new["snapshot"]
        property_changes = _property_changes(old_snapshot, new_snapshot, "relationship")
        result["changed_properties"] = sorted(property_changes)
        result["changes"] = property_changes
        if old and new and old["key"] != new["key"]:
            result["before_identity"] = _relationship_public_identity(old)
            result["after_identity"] = _relationship_public_identity(new)
    return result


def _relationship_identity(relationship: Mapping[str, Any]) -> dict[str, Any]:
    source_table = _first_present(relationship, _SOURCE_TABLE_KEYS)
    target_table = _first_present(relationship, _TARGET_TABLE_KEYS)
    source_columns = _columns_value(_first_present(relationship, _SOURCE_COLUMN_KEYS))
    target_columns = _columns_value(_first_present(relationship, _TARGET_COLUMN_KEYS))
    name = relationship.get("name")
    key = (
        _json_value(source_table),
        tuple(_json_value(item) for item in source_columns),
        _json_value(target_table),
        tuple(_json_value(item) for item in target_columns),
    )
    return {
        "key": key,
        "name": name,
        "source_table": _json_value(source_table),
        "source_columns": _json_value(list(source_columns)),
        "target_table": _json_value(target_table),
        "target_columns": _json_value(list(target_columns)),
    }


def _relationship_public_identity(record: Mapping[str, Any]) -> dict[str, Any]:
    identity = {
        "source_table": record.get("source_table"),
        "source_columns": deepcopy(record.get("source_columns", [])),
        "target_table": record.get("target_table"),
        "target_columns": deepcopy(record.get("target_columns", [])),
    }
    if record.get("name") is not None:
        identity["name"] = deepcopy(record["name"])
    return identity


def _relation_anchor_matches(old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    if old.get("name") is not None or new.get("name") is not None:
        return False
    same_source = (
        old.get("source_table") == new.get("source_table")
        and old.get("source_columns") == new.get("source_columns")
    )
    same_target = (
        old.get("target_table") == new.get("target_table")
        and old.get("target_columns") == new.get("target_columns")
    )
    # An endpoint edit with one stable side is identifiable.  Requiring a
    # single candidate in the caller avoids guessing among parallel links.
    return same_source or same_target


def _named_identity(key: Any, kind: str) -> dict[str, Any]:
    if kind == "table":
        return {"name": key}
    table, name = key
    return {"table": table, "name": name}


def _without_nested_collection(record: Mapping[str, Any], kind: str) -> dict[str, Any]:
    result = dict(record)
    if kind == "table":
        for key in _TABLE_COLUMNS_KEYS:
            result.pop(key, None)
    return _json_value(result)


def _property_changes(old: Mapping[str, Any], new: Mapping[str, Any], kind: str) -> dict[str, dict[str, Any]]:
    ignored = set() if kind == "relationship" else {"name"}
    changed = {}
    for property_name in sorted(set(old) | set(new)):
        if property_name in ignored:
            continue
        old_value = old.get(property_name, _MISSING)
        new_value = new.get(property_name, _MISSING)
        if old_value == new_value:
            continue
        changed[property_name] = {
            "before": None if old_value is _MISSING else deepcopy(old_value),
            "after": None if new_value is _MISSING else deepcopy(new_value),
        }
    return changed


def _counts(changes: Sequence[Mapping[str, Any]], before: int, after: int) -> dict[str, int]:
    result = {
        "added": sum(change.get("change") == "added" for change in changes),
        "removed": sum(change.get("change") == "removed" for change in changes),
        "modified": sum(change.get("change") == "modified" for change in changes),
    }
    result.update(
        total=sum(result.values()),
        change_count=sum(result.values()),
        before=before,
        after=after,
    )
    return result


def _entries(value: Any) -> list[tuple[Any, Any]]:
    if isinstance(value, Mapping):
        return list(value.items())
    return [(None, item) for item in value]


def _is_collection(value: Any) -> bool:
    return isinstance(value, Mapping) or (
        isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))
    )


def _plain_mapping(value: Any, kind: str) -> dict[str, Any]:
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    elif hasattr(value, "to_dict") and callable(value.to_dict):
        value = value.to_dict()
    if not isinstance(value, Mapping):
        raise TypeError(f"every {kind} must be a mapping")
    return dict(value)


def _first_present(mapping: Mapping[str, Any], keys: Sequence[str], default: Any = None) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return default


def _columns_value(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return tuple(value)
    return (value,)


def _stable_key(value: Any) -> str:
    return json.dumps(_json_value(value), ensure_ascii=False, sort_keys=True, default=str)


def _stable_change_key(change: Mapping[str, Any]) -> str:
    return _stable_key(
        (
            change.get("change"),
            change.get("table", ""),
            change.get("name", ""),
            change.get("source_table", ""),
            change.get("source_columns", ()),
            change.get("target_table", ""),
            change.get("target_columns", ()),
        )
    )


def _json_value(value: Any) -> Any:
    """Convert common Python values into values accepted by ``json.dumps``."""

    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_json_value(item) for item in value), key=_stable_key)
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _json_value(value.to_dict())
    return str(value)


__all__ = ["compare_models", "serialize_report"]
