"""SQLite SQL generation for deterministic, late-arriving SCD2 changes."""

from __future__ import annotations

import hashlib
from typing import Any

from .model import DimensionSpec, quote_identifier


def _unique(names: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        normalized = name.casefold()
        if normalized not in seen:
            seen.add(normalized)
            result.append(name)
    return tuple(result)


def _internal_names(spec: DimensionSpec) -> dict[str, str]:
    digest = hashlib.sha256(spec.history_table.casefold().encode("utf-8")).hexdigest()[:16]
    names = {
        suffix: f"__scd2_{digest}_{suffix}"
        for suffix in (
            "events",
            "stage",
            "guard",
            "affected",
            "winners",
            "collapsed",
            "rank",
            "previous",
            "changed",
        )
    }
    configured = {spec.source_table.casefold(), spec.history_table.casefold()}
    configured.update(
        name.casefold()
        for name in (
            *spec.business_keys,
            *spec.tracked_attributes,
            spec.effective_at,
            *spec.source_order,
        )
    )
    if spec.tombstone_column is not None:
        configured.add(spec.tombstone_column.casefold())
    collisions = [name for name in names.values() if name.casefold() in configured]
    if collisions:
        raise ValueError("a configured table name collides with a reserved SCD2 internal table")
    return names


def _qualified_temp(name: str) -> str:
    return f"temp.{quote_identifier(name)}"


def _qualified_main(name: str) -> str:
    return f"main.{quote_identifier(name)}"


def _columns(names: tuple[str, ...] | list[str]) -> str:
    return ", ".join(quote_identifier(name) for name in names)


def _same_key(left: str, right: str, keys: tuple[str, ...]) -> str:
    return " AND ".join(
        f"{left}.{quote_identifier(key)} = {right}.{quote_identifier(key)}" for key in keys
    )


def _stage_statement(spec: DimensionSpec, stage_table: str) -> tuple[str, tuple[Any, ...]]:
    inputs = _unique(
        [*spec.business_keys, *spec.tracked_attributes, spec.effective_at, *spec.source_order]
        + ([spec.tombstone_column] if spec.tombstone_column is not None else [])
    )
    selections = [
        f"{quote_identifier(name)} AS {quote_identifier(name)}" for name in inputs
    ]
    if spec.tombstone_column is None:
        selections.append(f"0 AS {quote_identifier('is_deleted')}")
        params: tuple[Any, ...] = ()
    else:
        selections.append(
            f"CASE WHEN {quote_identifier(spec.tombstone_column)} IS ? THEN 1 ELSE 0 END "
            f"AS {quote_identifier('is_deleted')}"
        )
        params = (spec.tombstone_value,)
    sql = (
        f"CREATE TEMP TABLE {quote_identifier(stage_table)} AS\n"
        f"SELECT {', '.join(selections)}\n"
        f"FROM {quote_identifier(spec.source_table)}"
    )
    return sql, params


def compile_statements(spec: DimensionSpec) -> list[tuple[str, tuple[Any, ...]]]:
    """Return executable SQL statements paired with their bound parameters.

    The configured source table must contain the current batch. The first
    statement stages it into a private temporary table. Remaining statements
    persist events, validate ordering, and replace histories for staged keys.
    """

    names = _internal_names(spec)
    events = names["events"]
    stage = names["stage"]
    guard = names["guard"]
    affected = names["affected"]
    winners = names["winners"]
    collapsed = names["collapsed"]
    rank_column = names["rank"]
    previous_column = names["previous"]
    changed_column = names["changed"]

    keys = spec.business_keys
    attributes = spec.tracked_attributes
    identity = _unique([*keys, spec.effective_at, *spec.source_order])
    state = (*attributes, "is_deleted")
    event_columns = _unique([*identity, *attributes, "is_deleted"])

    statements: list[tuple[str, tuple[Any, ...]]] = [
        (f"DROP TABLE IF EXISTS {_qualified_temp(stage)}", ()),
        _stage_statement(spec, stage),
        (f"DROP TABLE IF EXISTS {_qualified_temp(guard)}", ()),
    ]

    event_definitions = []
    identity_names = {name.casefold() for name in identity}
    for column in event_columns:
        quoted = quote_identifier(column)
        if column.casefold() == "is_deleted":
            event_definitions.append(f"{quoted} INTEGER NOT NULL")
        elif column.casefold() in identity_names:
            event_definitions.append(f"{quoted} NOT NULL")
        else:
            event_definitions.append(quoted)
    event_definitions.append(f"PRIMARY KEY ({_columns(identity)})")
    statements.append(
        (
            f"CREATE TABLE IF NOT EXISTS {_qualified_main(events)} "
            f"({', '.join(event_definitions)})",
            (),
        )
    )

    staged_and_saved = (
        f"SELECT {_columns(event_columns)} FROM {_qualified_temp(stage)} "
        f"UNION ALL SELECT {_columns(event_columns)} FROM {_qualified_main(events)}"
    )
    grouped_states = (
        f"SELECT {_columns(identity)}, {_columns(state)} FROM ({staged_and_saved}) "
        f"GROUP BY {_columns(identity)}, {_columns(state)}"
    )
    ambiguous = (
        f"SELECT 1 FROM ({grouped_states}) GROUP BY {_columns(identity)} "
        f"HAVING COUNT(*) > 1 LIMIT 1"
    )
    invalid_identity = " OR ".join(
        [
            f"{quote_identifier(name)} IS NULL"
            for name in _unique([*keys, spec.effective_at, *spec.source_order])
        ]
    )
    event_timestamp = quote_identifier(spec.effective_at)
    timestamp_sources = (
        f"SELECT {event_timestamp} FROM {_qualified_temp(stage)} "
        f"UNION ALL SELECT {event_timestamp} FROM {_qualified_main(events)}"
    )
    invalid_timestamp_type = (
        f"SELECT 1 FROM ({timestamp_sources}) AS timestamps "
        f"WHERE typeof({event_timestamp}) NOT IN ('integer', 'real', 'text') LIMIT 1"
    )
    mixed_timestamp_types = (
        "SELECT 1 FROM ("
        "SELECT COUNT(DISTINCT category) AS category_count FROM ("
        f"SELECT CASE WHEN typeof({event_timestamp}) IN ('integer', 'real') "
        f"THEN 'numeric' ELSE 'text' END AS category FROM ({timestamp_sources})"
        ")"
        ") WHERE category_count > 1 LIMIT 1"
    )

    statements.append(
        (
            f"CREATE TEMP TABLE {quote_identifier(guard)} "
            "(ok INTEGER NOT NULL CHECK (ok = 1))",
            (),
        )
    )
    statements.append(
        (
            f"INSERT INTO {_qualified_temp(guard)} (ok) "
            f"SELECT 0 WHERE EXISTS (SELECT 1 FROM {_qualified_temp(stage)} "
            f"WHERE {invalid_identity}) OR EXISTS ({ambiguous}) "
            f"OR EXISTS ({invalid_timestamp_type}) OR EXISTS ({mixed_timestamp_types})",
            (),
        )
    )

    key_definitions = ", ".join(
        f"{quote_identifier(key)} NOT NULL" for key in keys
    )
    statements.append(
        (
            f"DROP TABLE IF EXISTS {_qualified_temp(affected)}",
            (),
        )
    )
    statements.append(
        (
            f"CREATE TEMP TABLE {quote_identifier(affected)} ({key_definitions}, "
            f"PRIMARY KEY ({_columns(keys)}))",
            (),
        )
    )
    statements.append(
        (
            f"INSERT INTO {_qualified_temp(affected)} ({_columns(keys)}) "
            f"SELECT DISTINCT {_columns(keys)} FROM {_qualified_temp(stage)}",
            (),
        )
    )
    statements.append(
        (
            f"INSERT INTO {_qualified_main(events)} ({_columns(event_columns)}) "
            f"SELECT {_columns(event_columns)} FROM {_qualified_temp(stage)} WHERE 1 "
            f"ON CONFLICT ({_columns(identity)}) DO NOTHING",
            (),
        )
    )

    history_columns = (*keys, *attributes, "valid_from", "valid_to", "is_deleted")
    history_definitions = [
        *(f"{quote_identifier(name)} NOT NULL" for name in keys),
        *(quote_identifier(name) for name in attributes),
        f"{quote_identifier('valid_from')} NOT NULL",
        quote_identifier("valid_to"),
        f"{quote_identifier('is_deleted')} INTEGER NOT NULL",
        f"PRIMARY KEY ({_columns([*keys, 'valid_from'])})",
        f"CHECK ({quote_identifier('valid_to')} IS NULL OR "
        f"{quote_identifier('valid_to')} > {quote_identifier('valid_from')})",
    ]
    statements.append(
        (
            f"CREATE TABLE IF NOT EXISTS {_qualified_main(spec.history_table)} "
            f"({', '.join(history_definitions)})",
            (),
        )
    )

    key_join = _same_key("e", "a", keys)
    order_by_effective = quote_identifier(spec.effective_at)
    order_by_precedence = ", ".join(
        f"e.{quote_identifier(column)} DESC" for column in spec.source_order
    )
    statements.append(
        (
            f"DROP TABLE IF EXISTS {_qualified_temp(winners)}",
            (),
        )
    )
    ranked = (
        f"SELECT e.*, ROW_NUMBER() OVER (PARTITION BY "
        f"{', '.join('e.' + quote_identifier(key) for key in keys)}, "
        f"e.{order_by_effective} ORDER BY {order_by_precedence}) AS "
        f"{quote_identifier(rank_column)} "
        f"FROM {_qualified_main(events)} AS e "
        f"JOIN {_qualified_temp(affected)} AS a ON {key_join}"
    )
    statements.append(
        (
            f"CREATE TEMP TABLE {quote_identifier(winners)} AS "
            f"SELECT * FROM ({ranked}) WHERE {quote_identifier(rank_column)} = 1",
            (),
        )
    )

    statements.append((f"DROP TABLE IF EXISTS {_qualified_temp(collapsed)}", ()))
    state_difference = " OR ".join(
        [
            f"{quote_identifier(name)} IS NOT "
            f"LAG({quote_identifier(name)}) OVER (PARTITION BY "
            f"{_columns(keys)} ORDER BY {quote_identifier(spec.effective_at)})"
            for name in state
        ]
    )
    previous_timestamp = (
        f"LAG({quote_identifier(spec.effective_at)}) OVER (PARTITION BY "
        f"{_columns(keys)} ORDER BY {quote_identifier(spec.effective_at)})"
    )
    # Winner rows are already partitioned by key and effective time. LAG must
    # compare timeline events after precedence has removed equal-time losers.
    collapsed_select = (
        f"SELECT {', '.join(quote_identifier(name) for name in (*keys, *attributes, spec.effective_at, 'is_deleted'))} "
        f"FROM (SELECT *, {previous_timestamp} AS {quote_identifier(previous_column)}, "
        f"{state_difference} AS {quote_identifier(changed_column)} "
        f"FROM {_qualified_temp(winners)} WHERE {quote_identifier(rank_column)} = 1) "
        f"WHERE {quote_identifier(previous_column)} IS NULL "
        f"OR {quote_identifier(changed_column)}"
    )
    statements.append(
        (
            f"CREATE TEMP TABLE {quote_identifier(collapsed)} AS {collapsed_select}",
            (),
        )
    )
    delete_predicate = _same_key("h", "a", keys)
    statements.append(
        (
            f"DELETE FROM {_qualified_main(spec.history_table)} AS h "
            f"WHERE EXISTS (SELECT 1 FROM {_qualified_temp(affected)} AS a "
            f"WHERE {delete_predicate})",
            (),
        )
    )
    valid_to = (
        f"LEAD({quote_identifier(spec.effective_at)}) OVER (PARTITION BY "
        f"{_columns(keys)} ORDER BY {quote_identifier(spec.effective_at)})"
    )
    final_select = (
        f"SELECT {', '.join(quote_identifier(key) for key in keys)}, "
        f"{', '.join(quote_identifier(name) for name in attributes)}, "
        f"{quote_identifier(spec.effective_at)} AS {quote_identifier('valid_from')}, "
        f"{valid_to} AS {quote_identifier('valid_to')}, "
        f"{quote_identifier('is_deleted')} "
        f"FROM {_qualified_temp(collapsed)}"
    )
    statements.append(
        (
            f"INSERT INTO {_qualified_main(spec.history_table)} ({_columns(history_columns)}) "
            f"{final_select}",
            (),
        )
    )
    return statements


def compile_sql(spec: DimensionSpec) -> str:
    """Compile a complete transactional SQLite history-maintenance script.

    The script reads the current change batch from ``source_table``. If a
    tombstone column is configured, bind ``spec.tombstone_value`` to the sole
    ``?`` placeholder in the staging statement.
    """

    statements = compile_statements(spec)
    body = ";\n".join(sql for sql, _ in statements) + ";"
    return f"SAVEPOINT \"__scd2_compiler_apply\";\n{body}\nRELEASE SAVEPOINT \"__scd2_compiler_apply\";\n"
