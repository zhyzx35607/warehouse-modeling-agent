"""Transactional execution support for generated SCD2 SQL."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterable, Mapping
from typing import Any

from .compiler import compile_statements
from .model import DimensionSpec, quote_identifier


def _unique(names: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        normalized = name.casefold()
        if normalized not in seen:
            seen.add(normalized)
            result.append(name)
    return tuple(result)


def _input_columns(spec: DimensionSpec) -> tuple[str, ...]:
    return _unique(
        [*spec.business_keys, *spec.tracked_attributes, spec.effective_at, *spec.source_order]
        + ([spec.tombstone_column] if spec.tombstone_column is not None else [])
    )


def _validate_change(change: Mapping[str, Any], columns: tuple[str, ...], index: int) -> tuple[Any, ...]:
    missing = [column for column in columns if column not in change]
    if missing:
        raise ValueError(
            f"change {index} is missing required source columns: {', '.join(missing)}"
        )
    values = tuple(change[column] for column in columns)
    for column, value in zip(columns, values):
        if value is not None and not isinstance(value, (str, int, float, bytes, bool)):
            raise ValueError(
                f"change {index} column {column!r} is not a SQLite scalar value"
            )
        if isinstance(value, float) and math.isnan(value):
            raise ValueError(f"change {index} column {column!r} cannot be NaN")
    return values


def _create_source_stage(
    connection: sqlite3.Connection,
    spec: DimensionSpec,
    changes: Iterable[Mapping[str, Any]],
) -> None:
    source = quote_identifier(spec.source_table)
    connection.execute(f"DROP TABLE IF EXISTS temp.{source}")
    columns = _input_columns(spec)
    definitions = ", ".join(quote_identifier(column) for column in columns)
    connection.execute(f"CREATE TEMP TABLE {source} ({definitions})")

    rows = []
    for index, change in enumerate(changes):
        if not isinstance(change, Mapping):
            raise ValueError(f"change {index} must be a mapping")
        rows.append(_validate_change(change, columns, index))
    if rows:
        placeholders = ", ".join("?" for _ in columns)
        connection.executemany(
            f"INSERT INTO temp.{source} ({', '.join(quote_identifier(column) for column in columns)}) "
            f"VALUES ({placeholders})",
            rows,
        )


def _read_history(connection: sqlite3.Connection, spec: DimensionSpec) -> list[dict[str, Any]]:
    order_by = ", ".join(
        quote_identifier(column) for column in (*spec.business_keys, "valid_from")
    )
    cursor = connection.execute(
        f"SELECT * FROM main.{quote_identifier(spec.history_table)} ORDER BY {order_by}"
    )
    column_names = [description[0] for description in cursor.description or ()]
    return [dict(zip(column_names, row)) for row in cursor.fetchall()]


def apply_changes(
    connection: sqlite3.Connection,
    spec: DimensionSpec,
    changes: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Apply one source batch and return the complete current history.

    The raw event ledger is durable and idempotent. It retains events that are
    currently redundant so a future late arrival at the same timestamp can be
    resolved with the original precedence values.
    """

    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("connection must be a sqlite3.Connection")
    if not isinstance(spec, DimensionSpec):
        raise TypeError("spec must be a DimensionSpec")

    owns_transaction = not connection.in_transaction
    savepoint = "__scd2_apply_changes"
    if owns_transaction:
        connection.execute("BEGIN IMMEDIATE")
    else:
        connection.execute(f"SAVEPOINT {quote_identifier(savepoint)}")

    try:
        _create_source_stage(connection, spec, changes)
        for statement, parameters in compile_statements(spec):
            connection.execute(statement, parameters)

        if owns_transaction:
            connection.commit()
        else:
            connection.execute(f"RELEASE SAVEPOINT {quote_identifier(savepoint)}")
    except sqlite3.IntegrityError as exc:
        if owns_transaction:
            connection.rollback()
        else:
            connection.execute(f"ROLLBACK TO SAVEPOINT {quote_identifier(savepoint)}")
            connection.execute(f"RELEASE SAVEPOINT {quote_identifier(savepoint)}")
        if "CHECK constraint failed: ok = 1" in str(exc):
            raise ValueError(
                "source batch contains null identity/order values, ambiguous source ordering, "
                "or incompatible effective timestamp types"
            ) from exc
        raise
    except BaseException:
        if owns_transaction:
            connection.rollback()
        else:
            connection.execute(f"ROLLBACK TO SAVEPOINT {quote_identifier(savepoint)}")
            connection.execute(f"RELEASE SAVEPOINT {quote_identifier(savepoint)}")
        raise

    return _read_history(connection, spec)
