"""Validated specifications for SQLite slowly changing dimensions."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping


_RESERVED_OUTPUT_COLUMNS = frozenset({"valid_from", "valid_to", "is_deleted"})


def quote_identifier(identifier: str) -> str:
    """Return a SQLite-quoted identifier, escaping embedded double quotes."""

    if not isinstance(identifier, str):
        raise ValueError("SQLite identifiers must be strings")
    if not identifier or "\x00" in identifier:
        raise ValueError("SQLite identifiers must be non-empty and contain no NUL")
    return '"' + identifier.replace('"', '""') + '"'


def _identifier(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string identifier")
    if not value or "\x00" in value:
        raise ValueError(f"{field_name} must be non-empty and contain no NUL")
    return value


def _identifier_tuple(value: Any, field_name: str, *, required: bool) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)):
        raise ValueError(f"{field_name} must be a tuple or list of identifiers")
    result = tuple(_identifier(item, f"{field_name} entry") for item in value)
    if required and not result:
        raise ValueError(f"{field_name} must contain at least one identifier")
    normalized = [item.casefold() for item in result]
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field_name} contains duplicate identifiers")
    return result


def _sqlite_scalar(value: Any) -> bool:
    if isinstance(value, float) and math.isnan(value):
        return False
    return value is None or isinstance(value, (str, int, float, bytes, bool))


@dataclass(frozen=True)
class DimensionSpec:
    """Input and output columns for one SCD2 history table.

    ``source_order`` is mandatory. For rows with the same effective timestamp,
    the compiler orders by these source columns in ascending lexicographic
    order, with the greatest value tuple taking precedence.
    """

    source_table: str
    history_table: str
    business_keys: tuple[str, ...]
    tracked_attributes: tuple[str, ...]
    effective_at: str
    source_order: tuple[str, ...]
    tombstone_column: str | None = None
    tombstone_value: Any = True

    def __post_init__(self) -> None:
        source_table = _identifier(self.source_table, "source_table")
        history_table = _identifier(self.history_table, "history_table")
        if source_table.casefold() == history_table.casefold():
            raise ValueError("source_table and history_table must be different")

        business_keys = _identifier_tuple(self.business_keys, "business_keys", required=True)
        tracked_attributes = _identifier_tuple(
            self.tracked_attributes, "tracked_attributes", required=True
        )
        effective_at = _identifier(self.effective_at, "effective_at")
        source_order = _identifier_tuple(self.source_order, "source_order", required=True)
        tombstone_column = (
            None
            if self.tombstone_column is None
            else _identifier(self.tombstone_column, "tombstone_column")
        )

        declared = (*business_keys, *tracked_attributes, effective_at)
        normalized_declared = [name.casefold() for name in declared]
        if len(set(normalized_declared)) != len(normalized_declared):
            raise ValueError(
                "business_keys, tracked_attributes, and effective_at must be distinct"
            )

        source_columns = (*declared, *source_order)
        if tombstone_column is not None:
            source_columns += (tombstone_column,)
        reserved = _RESERVED_OUTPUT_COLUMNS.intersection(
            name.casefold() for name in source_columns
        )
        if reserved:
            column = sorted(reserved)[0]
            raise ValueError(f"source column {column!r} collides with a reserved output column")

        if tombstone_column is not None and tombstone_column.casefold() in {
            name.casefold() for name in declared
        }:
            raise ValueError("tombstone_column must be distinct from business and tracked columns")

        if not _sqlite_scalar(self.tombstone_value):
            raise ValueError("tombstone_value must be a SQLite scalar value")

        object.__setattr__(self, "source_table", source_table)
        object.__setattr__(self, "history_table", history_table)
        object.__setattr__(self, "business_keys", business_keys)
        object.__setattr__(self, "tracked_attributes", tracked_attributes)
        object.__setattr__(self, "effective_at", effective_at)
        object.__setattr__(self, "source_order", source_order)
        object.__setattr__(self, "tombstone_column", tombstone_column)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DimensionSpec":
        """Build and validate a specification from a mapping."""

        if not isinstance(value, Mapping):
            raise ValueError("dimension specification must be a mapping")
        allowed = {
            "source_table",
            "history_table",
            "business_keys",
            "tracked_attributes",
            "effective_at",
            "source_order",
            "tombstone_column",
            "tombstone_value",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"unknown dimension specification fields: {', '.join(sorted(unknown))}")
        required = allowed - {"tombstone_column", "tombstone_value"}
        missing = required - set(value)
        if missing:
            raise ValueError(f"missing dimension specification fields: {', '.join(sorted(missing))}")
        return cls(
            source_table=value["source_table"],
            history_table=value["history_table"],
            business_keys=value["business_keys"],
            tracked_attributes=value["tracked_attributes"],
            effective_at=value["effective_at"],
            source_order=value["source_order"],
            tombstone_column=value.get("tombstone_column"),
            tombstone_value=value.get("tombstone_value", True),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly mapping representation."""

        return {
            "source_table": self.source_table,
            "history_table": self.history_table,
            "business_keys": list(self.business_keys),
            "tracked_attributes": list(self.tracked_attributes),
            "effective_at": self.effective_at,
            "source_order": list(self.source_order),
            "tombstone_column": self.tombstone_column,
            "tombstone_value": self.tombstone_value,
        }
