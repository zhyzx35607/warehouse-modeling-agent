"""Deterministic diffs for small warehouse schema snapshots.

The schema-diff command accepts the two snapshot formats used by the local
warehouse tools.  A snapshot can contain ``models`` with ``fields`` or
``tables`` with ``columns``.  A single model/table object is accepted too.
Snapshots split across JSON files in a directory are merged in filename order
before comparison.

The public report intentionally has a small shape so it is useful to both the
terminal command and callers that need to persist a machine-readable result.
It contains a sorted ``changes`` list and aggregate ``summary`` counts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from typing import Any


# ``SchemaSnapshot`` (the persisted snapshot model used by wren_agent) uses
# ``table_name`` while the CLI examples use ``name``.  Keep both spellings in
# the normaliser so callers can pass a model dump directly without rewriting
# its keys first.
_MODEL_NAME_KEYS = ("name", "model", "table", "table_name")
_FIELD_NAME_KEYS = ("name", "field", "column")
_TYPE_KEYS = ("type", "data_type", "datatype", "dtype")
_FIELD_COLLECTION_KEYS = ("fields", "columns")


def compare_schema_paths(before: str | Path, after: str | Path) -> dict[str, Any]:
    """Load and compare two schema snapshots from files or directories.

    Directories are read in stable filename order and every ``*.json`` file is
    merged.  Duplicate model/field records are permitted when their declared
    types agree.  Conflicting duplicate records are rejected so a typo in a
    split snapshot cannot silently change a report.
    """

    before_path = _path(before, "before")
    after_path = _path(after, "after")
    before_schema = _load_path(before_path)
    after_schema = _load_path(after_path)
    return compare_schemas(before_schema, after_schema)


def compare_schemas(before: Any, after: Any) -> dict[str, Any]:
    """Compare two already-loaded schema snapshots.

    ``before`` and ``after`` may be a snapshot mapping, a list of model
    objects, or a single model/table object.  The returned ``before_type`` and
    ``after_type`` values preserve the declared type text, while field names
    and model names are sorted for deterministic output.
    """

    before_schema = _normalise_snapshot(before, source="before")
    after_schema = _normalise_snapshot(after, source="after")
    changes: list[dict[str, Any]] = []

    for model_name in sorted(
        set(before_schema) | set(after_schema), key=_sort_key
    ):
        before_fields = before_schema.get(model_name, {})
        after_fields = after_schema.get(model_name, {})
        for field_name in sorted(
            set(before_fields) | set(after_fields), key=_sort_key
        ):
            before_type = before_fields.get(field_name)
            after_type = after_fields.get(field_name)
            if field_name not in before_fields:
                change = "added"
            elif field_name not in after_fields:
                change = "removed"
            elif before_type != after_type:
                change = "modified"
            else:
                continue
            changes.append(
                {
                    "model": model_name,
                    "field": field_name,
                    "change": change,
                    "before_type": before_type,
                    "after_type": after_type,
                }
            )

    summary = {
        "added": sum(item["change"] == "added" for item in changes),
        "removed": sum(item["change"] == "removed" for item in changes),
        "modified": sum(item["change"] == "modified" for item in changes),
        "total": len(changes),
    }
    return {"summary": summary, "changes": changes}


# This name reads naturally to callers that keep the snapshots in mappings.
compare_schema_snapshots = compare_schemas


def _path(value: str | Path, label: str) -> Path:
    if isinstance(value, Path):
        path = value
    elif isinstance(value, str) and value.strip():
        path = Path(value)
    else:
        raise TypeError(f"{label} snapshot path must be a path")
    return path.expanduser().resolve(strict=False)


def _load_path(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        raise ValueError(f"schema snapshot path does not exist: {path}")
    if path.is_file():
        return _load_json_file(path)
    if not path.is_dir():
        raise ValueError(f"schema snapshot path is not a file or directory: {path}")
    files = sorted(
        (candidate for candidate in path.iterdir() if candidate.is_file()),
        key=lambda candidate: (candidate.name.casefold(), candidate.name),
    )
    files = [candidate for candidate in files if candidate.suffix.casefold() == ".json"]
    if not files:
        raise ValueError(f"schema snapshot directory has no JSON files: {path}")
    merged: dict[str, dict[str, Any]] = {}
    for candidate in files:
        _merge_schema(merged, _load_json_file(candidate), source=str(candidate))
    return merged


def _load_json_file(path: Path) -> dict[str, dict[str, Any]]:
    try:
        # ``utf-8-sig`` accepts ordinary UTF-8 as well as snapshots exported
        # by tools that prepend a UTF-8 byte-order mark.
        with path.open("r", encoding="utf-8-sig") as handle:
            value = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"invalid JSON in schema snapshot {path} "
            f"(line {exc.lineno}, column {exc.colno}): {exc.msg}"
        ) from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"schema snapshot is not UTF-8 JSON: {path}") from exc
    except OSError as exc:
        raise ValueError(f"cannot read schema snapshot {path}: {exc}") from exc
    return _normalise_snapshot(value, source=str(path))


def _normalise_snapshot(value: Any, *, source: str) -> dict[str, dict[str, Any]]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        models = value
    elif isinstance(value, Mapping):
        models = _snapshot_models(value, source)
    else:
        raise ValueError(f"schema snapshot must be an object or array: {source}")

    result: dict[str, dict[str, Any]] = {}
    _add_models(result, models, source=source)
    return result


def _snapshot_models(value: Mapping[str, Any], source: str) -> Any:
    # The common document forms have an explicit collection.
    has_models = "models" in value
    has_tables = "tables" in value
    if has_models and has_tables:
        raise ValueError(f"schema snapshot cannot contain both models and tables: {source}")
    if has_models:
        return value["models"]
    if has_tables:
        return value["tables"]

    # A model object may be provided directly, such as
    # {"name": "orders", "fields": [...]}.  Wrappers are convenient for
    # version records and are harmless to support here.
    if _has_field_collection(value):
        return [value]
    for wrapper in ("model", "table", "snapshot", "blueprint"):
        nested = value.get(wrapper)
        if isinstance(nested, Mapping) and _has_field_collection(nested):
            return [nested]

    # Finally accept a mapping keyed by model/table name.  This makes directory
    # snapshots easy to author while retaining strict validation of each value.
    if value:
        return [
            _model_from_named_mapping(name, model, source)
            for name, model in value.items()
        ]
    return []


def _has_field_collection(value: Mapping[str, Any]) -> bool:
    return any(key in value for key in _FIELD_COLLECTION_KEYS)


def _model_from_named_mapping(name: Any, value: Any, source: str) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"model names must be non-empty strings: {source}")
    if isinstance(value, Mapping):
        if _has_field_collection(value):
            model = dict(value)
            model.setdefault("name", name)
            return model
        # A field mapping, e.g. {"orders": {"id": "BIGINT"}}.
        return {"name": name, "fields": value}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return {"name": name, "fields": value}
    raise ValueError(f"model {name!r} must be an object or field collection: {source}")


def _add_models(
    result: dict[str, dict[str, Any]], models: Any, *, source: str
) -> None:
    if isinstance(models, Mapping):
        models = [
            _model_from_named_mapping(name, model, source)
            for name, model in models.items()
        ]
    if not isinstance(models, Sequence) or isinstance(models, (str, bytes, bytearray)):
        raise ValueError(f"schema model collection must be an array or object: {source}")

    for index, raw_model in enumerate(models):
        if not isinstance(raw_model, Mapping):
            raise ValueError(f"model {index} must be an object: {source}")
        model_name = _name(raw_model, _MODEL_NAME_KEYS, "model", source)
        collection_key = _collection_key(raw_model, source, model_name)
        fields = _normalise_fields(raw_model[collection_key], model_name, source)
        existing = result.get(model_name)
        if existing is None:
            result[model_name] = fields
            continue
        for field_name, field_type in fields.items():
            if field_name in existing and existing[field_name] != field_type:
                raise ValueError(
                    f"conflicting type for {model_name}.{field_name} in {source}"
                )
            existing[field_name] = field_type


def _collection_key(model: Mapping[str, Any], source: str, model_name: str) -> str:
    present = [key for key in _FIELD_COLLECTION_KEYS if key in model]
    if not present:
        raise ValueError(
            f"model {model_name!r} must contain fields or columns: {source}"
        )
    if len(present) > 1:
        raise ValueError(
            f"model {model_name!r} cannot contain both fields and columns: {source}"
        )
    return present[0]


def _normalise_fields(value: Any, model_name: str, source: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        entries = list(value.items())
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        entries = list(enumerate(value))
    else:
        raise ValueError(
            f"fields for model {model_name!r} must be an array or object: {source}"
        )

    fields: dict[str, Any] = {}
    for fallback_name, raw_field in entries:
        if isinstance(raw_field, Mapping):
            declared_name = _declared_name(raw_field, _FIELD_NAME_KEYS, "field", source)
            if declared_name is None:
                if not isinstance(fallback_name, str):
                    raise ValueError(
                        f"field {fallback_name!r} in model {model_name!r} must have a name: {source}"
                    )
                field_name = _validate_name(fallback_name, "field", source)
            else:
                field_name = _validate_name(declared_name, "field", source)
                if isinstance(fallback_name, str):
                    fallback_field_name = _validate_name(fallback_name, "field", source)
                    if field_name != fallback_field_name:
                        raise ValueError(
                            f"conflicting field names for {model_name}.{fallback_field_name}: {source}"
                        )
            field_type = _field_type(raw_field, field_name, source)
        elif isinstance(fallback_name, str):
            field_name = _validate_name(fallback_name, "field", source)
            field_type = _validate_type(raw_field, field_name, source)
        else:
            raise ValueError(
                f"field {fallback_name!r} in model {model_name!r} must be an object: {source}"
            )
        if field_name in fields:
            raise ValueError(
                f"duplicate field {model_name}.{field_name} in schema snapshot: {source}"
            )
        fields[field_name] = field_type
    return fields


def _field_type(value: Mapping[str, Any], field_name: str, source: str) -> Any:
    present = [key for key in _TYPE_KEYS if key in value]
    if not present:
        return None
    declared = value[present[0]]
    if len(present) > 1:
        for key in present[1:]:
            if value[key] != declared:
                raise ValueError(
                    f"conflicting type declarations for field {field_name}: {source}"
                )
    return _validate_type(declared, field_name, source)


def _validate_type(value: Any, field_name: str, source: str) -> Any:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"type for field {field_name!r} must be text or null: {source}")
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"type for field {field_name!r} cannot be empty: {source}")
        return value.strip()
    return value


def _name(value: Mapping[str, Any], keys: tuple[str, ...], kind: str, source: str) -> str:
    declared = _declared_name(value, keys, kind, source)
    if declared is None:
        raise ValueError(f"every {kind} must have a non-empty name: {source}")
    return _validate_name(declared, kind, source)


def _declared_name(
    value: Mapping[str, Any], keys: tuple[str, ...], kind: str, source: str
) -> Any:
    """Return a consistent explicitly-declared name, if one is present."""

    present = [key for key in keys if key in value]
    if not present:
        return None
    declared = value[present[0]]
    if any(value[key] != declared for key in present[1:]):
        raise ValueError(f"conflicting {kind} names: {source}")
    return declared


def _validate_name(value: Any, kind: str, source: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{kind} names must be non-empty strings: {source}")
    return value.strip()


def _merge_schema(
    target: dict[str, dict[str, Any]], source_schema: dict[str, dict[str, Any]], *, source: str
) -> None:
    for model_name, fields in source_schema.items():
        existing = target.setdefault(model_name, {})
        for field_name, field_type in fields.items():
            if field_name in existing and existing[field_name] != field_type:
                raise ValueError(
                    f"conflicting type for {model_name}.{field_name} in {source}"
                )
            existing[field_name] = field_type


def _sort_key(value: str) -> tuple[str, str]:
    return value.casefold(), value


__all__ = [
    "compare_schema_paths",
    "compare_schemas",
    "compare_schema_snapshots",
]
