"""Summarize one column from values read from a real table."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timezone
import math
import re
from typing import Any

from warehouse_modeling_agent.sample_cleaning import is_missing_value


_INTEGER = re.compile(r"[+-]?(?:0|[1-9][0-9]*)\Z")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_NUMERIC_TYPES = ("int", "integer", "real", "numeric", "decimal", "float", "double")
_DATE_TYPES = ("date", "time", "timestamp")
_BOOLEAN_VALUES = {"true", "false"}


def _is_null(value: Any) -> bool:
    return value is None or isinstance(value, str) and is_missing_value(value)


def _parse_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if _INTEGER.fullmatch(text):
        try:
            return int(text)
        except ValueError:
            return None
    if not _DECIMAL.fullmatch(text):
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _parse_date(value: Any) -> date | datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) < 8 or not text[:4].isdigit() or text[4] not in "-\\/":
        return None
    try:
        if "/" in text:
            text = text.replace("/", "-", 2)
        if len(text) == 10:
            return date.fromisoformat(text)
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _value_key(value: Any) -> tuple[str, Any]:
    if isinstance(value, bytes):
        return ("bytes", value)
    try:
        hash(value)
    except TypeError:
        return (type(value).__name__, repr(value))
    return (type(value).__name__, value)


def _json_value(value: Any) -> str | int | float | bool | None:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _kind(present: list[Any], declared_type: str) -> str:
    type_name = declared_type.casefold()
    if not present:
        return "empty"
    if "bool" in type_name:
        is_boolean = all(
            isinstance(value, bool)
            or isinstance(value, int) and value in (0, 1)
            or isinstance(value, str) and value.strip().casefold() in _BOOLEAN_VALUES | {"0", "1"}
            for value in present
        )
        return "boolean" if is_boolean else "text"
    if any(token in type_name for token in _DATE_TYPES) and all(
        _parse_date(value) is not None for value in present
    ):
        return "date"
    if present and all(_parse_date(value) is not None for value in present):
        return "date"
    if any(token in type_name for token in _NUMERIC_TYPES) and all(
        _parse_number(value) is not None for value in present
    ):
        return "numeric"
    if all(_parse_number(value) is not None for value in present):
        return "numeric"
    if all(
        isinstance(value, bool) or isinstance(value, str) and value.strip().casefold() in _BOOLEAN_VALUES
        for value in present
    ):
        return "boolean"
    return "text"


def _date_order_key(value: date | datetime) -> datetime:
    timestamp = value if isinstance(value, datetime) else datetime.combine(value, time.min)
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def profile_values(
    values: Iterable[Any],
    column_name: str = "",
    declared_type: str = "",
) -> dict[str, Any]:
    """Return counts, common values and a type-appropriate distribution.

    ``values`` should contain all rows from the selected column. Common textual
    missing markers count as nulls, matching sample cleaning.
    """
    materialized = list(values)
    present = [value for value in materialized if not _is_null(value)]
    kind = _kind(present, declared_type)
    value_counts: Counter[tuple[str, Any]] = Counter(_value_key(value) for value in present)
    values_by_key = {_value_key(value): value for value in present}
    non_null_count = len(present)

    common_values = [
        {
            "value": _json_value(values_by_key[key]),
            "count": count,
            "rate": count / non_null_count,
        }
        for key, count in value_counts.most_common(10)
    ] if non_null_count else []

    distribution: dict[str, Any] = {"type": "none"}
    if kind == "numeric" and present:
        numbers = [_parse_number(value) for value in present]
        normalized = [number for number in numbers if number is not None]
        average = sum(normalized) / len(normalized)
        distribution = {
            "type": "numeric_range",
            "min": min(normalized),
            "max": max(normalized),
            "average": average,
        }
    elif kind == "date" and present:
        dates = [_parse_date(value) for value in present]
        normalized_dates = [value for value in dates if value is not None]
        minimum = min(normalized_dates, key=_date_order_key)
        maximum = max(normalized_dates, key=_date_order_key)
        distribution = {
            "type": "date_range",
            "min": minimum.isoformat(),
            "max": maximum.isoformat(),
        }
    elif kind == "text" and present:
        lengths = [len(str(value)) for value in present]
        length_counts = Counter(lengths)
        distribution = {
            "type": "text_length",
            "min": min(lengths),
            "max": max(lengths),
            "average": sum(lengths) / len(lengths),
            "common_lengths": [
                {"length": length, "count": count}
                for length, count in length_counts.most_common(5)
            ],
        }

    row_count = len(materialized)
    return {
        "column": column_name,
        "kind": kind,
        "declared_type": declared_type or None,
        "inferred_type": kind,
        "row_count": row_count,
        "non_null_count": non_null_count,
        "null_count": row_count - non_null_count,
        "null_ratio": (row_count - non_null_count) / row_count if row_count else 0.0,
        "non_null_rate": non_null_count / row_count if row_count else 0.0,
        "unique_count": len(value_counts),
        "common_values": common_values,
        "distribution": distribution,
    }


def profile_columns(
    columns: Iterable[str], rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Profile all rows in the original CSV column order."""
    return [profile_values((row[column] for row in rows), column) for column in columns]
