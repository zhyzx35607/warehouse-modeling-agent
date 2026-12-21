"""Measure how an equality join changes a numeric metric."""
from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from warehouse_demo.join_workbench import (
    _SQLITE_WHITESPACE,
    _populate_sqlite_sources,
    _quote_sqlite_identifier as _quote_identifier,
    _sqlite_key_expression as _key_expression,
)
from warehouse_modeling_agent.join_workbench.core import MAX_JOIN_ROWS, _read_csv, join_csv

_REPORT_EXAMPLE_LIMIT = 10
_NUMERIC_TEXT = re.compile(
    r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)"
    r"(?:[eE][+-]?[0-9]+)?\Z"
)


def analyze_join_metric_impact(
    left_csv_text: str,
    right_csv_text: str,
    key_pairs: Mapping[str, str] | Sequence[Mapping[str, str]],
    join_type: str = "left",
    measure_side: str = "left",
    measure_column: str | None = None,
    left_name: str = "left.csv",
    right_name: str = "right.csv",
) -> dict[str, Any]:
    """Summarize the impact of a join on one numeric field.

    Keys use the join workbench's trimmed text semantics and rows with a blank
    key component do not match. Blank measure cells contribute no value to
    sums. The SQL returned in ``verification_sql`` can be executed against
    tables named after ``left_name`` and ``right_name`` with a trailing CSV
    suffix removed. ``impact_breakdown`` counts rows from the selected measure
    source and reports the signed sum changes from repeated matches and
    unmatched rows. Empty contributions in the breakdown are zero.
    """
    if join_type not in {"left", "inner"}:
        raise ValueError("关联方式必须是 inner 或 left")
    if measure_side not in {"left", "right"}:
        raise ValueError("指标来源必须是 left 或 right")
    if not isinstance(measure_column, str) or not measure_column:
        raise ValueError("请选择一个指标字段")

    normalized_pairs = _normalize_key_pairs(key_pairs)
    left_columns, left_rows = _read_csv(left_csv_text, "Left")
    right_columns, right_rows = _read_csv(right_csv_text, "Right")
    measure_columns = left_columns if measure_side == "left" else right_columns
    measure_rows = left_rows if measure_side == "left" else right_rows
    if measure_column not in measure_columns:
        side_label = "左表" if measure_side == "left" else "右表"
        raise ValueError(f"{side_label}中不存在指标字段 {measure_column!r}")
    _validate_measure(measure_rows, measure_column, measure_side)
    for columns in (left_columns, right_columns):
        if any("\x00" in column for column in columns):
            raise ValueError("CSV 字段名不能包含空字符")
    sources = (
        {
            "dataset": {"name": _source_name(left_name, "left"), "columns": left_columns},
            "csv_text": left_csv_text,
        },
        {
            "dataset": {"name": _source_name(right_name, "right"), "columns": right_columns},
            "csv_text": right_csv_text,
        },
    )

    join_result = join_csv(
        left_csv_text,
        right_csv_text,
        left_name=left_name,
        right_name=right_name,
        key_pairs=normalized_pairs,
        join_type=join_type,
        preview_limit=0,
        include_rows=False,
    )
    if join_result["stats"]["output_row_count"] > MAX_JOIN_ROWS:
        raise ValueError(
            f"关联结果超过建模支持的 {MAX_JOIN_ROWS:,} 行上限"
        )

    connection = sqlite3.connect(":memory:")
    try:
        left_table, right_table = _populate_sqlite_sources(connection, sources)
        verification_sql = _verification_sql(
            left_table,
            right_table,
            normalized_pairs,
            join_type,
            measure_side,
            measure_column,
        )
        connection.execute("PRAGMA query_only = ON")
        joined_row_count, joined_sum = connection.execute(verification_sql).fetchone()
        if joined_row_count != join_result["stats"]["output_row_count"]:
            raise ValueError(
                "指标分析行数与关联预览不一致，请检查 SQLite SQL 兼容性"
            )

        left_row_count, left_sum = _source_totals(
            connection, left_table, measure_column if measure_side == "left" else None
        )
        right_row_count, right_sum = _source_totals(
            connection, right_table, measure_column if measure_side == "right" else None
        )
        _require_finite_numbers(joined_sum, left_sum, right_sum)
        distribution = _match_count_distribution(
            connection, left_table, right_table, normalized_pairs
        )
        duplicate_keys, duplicate_key_count = _duplicate_keys(
            connection, left_table, right_table, normalized_pairs
        )
        expanded_examples = _expanded_left_examples(
            connection, left_table, right_table, normalized_pairs, left_columns
        )
        impact_breakdown = _impact_breakdown(
            connection,
            left_table,
            right_table,
            normalized_pairs,
            join_type,
            measure_side,
            measure_column,
        )

        source_sum = left_sum if measure_side == "left" else right_sum
        delta = None
        ratio = None
        if joined_sum is not None and source_sum is not None:
            delta = joined_sum - source_sum
            if source_sum != 0:
                ratio = joined_sum / source_sum
        _require_finite_numbers(delta, ratio)

        return {
            "measure": {"side": measure_side, "column": measure_column},
            "join_type": join_type,
            "key_pairs": [dict(pair) for pair in normalized_pairs],
            "left": {"row_count": left_row_count, "sum": left_sum},
            "right": {"row_count": right_row_count, "sum": right_sum},
            "joined": {"row_count": joined_row_count, "sum": joined_sum},
            "delta": delta,
            "ratio": ratio,
            "match_count_distribution": distribution,
            "duplicate_keys": duplicate_keys,
            "duplicate_key_count": duplicate_key_count,
            "unmatched_left_rows": {
                "row_count": join_result["stats"]["unmatched_left_rows"],
                "action": "retained" if join_type == "left" else "dropped",
                "examples": join_result["unmatched_left_examples"],
            },
            "expanded_left_rows": {
                "row_count": join_result["stats"]["expanded_left_rows"],
                "additional_rows": join_result["stats"]["extra_output_rows_from_duplicates"],
                "examples": expanded_examples,
            },
            "impact_breakdown": impact_breakdown,
            "verification_sql": verification_sql,
        }
    except sqlite3.OperationalError as exc:
        if "integer overflow" in str(exc).casefold():
            raise ValueError("指标合计超出 SQLite 整数范围") from exc
        raise
    finally:
        connection.close()


def _normalize_key_pairs(
    key_pairs: Mapping[str, str] | Sequence[Mapping[str, str]],
) -> list[dict[str, str]]:
    if isinstance(key_pairs, Mapping):
        pairs: Sequence[Any] = [key_pairs]
    elif isinstance(key_pairs, Sequence) and not isinstance(key_pairs, (str, bytes)):
        pairs = key_pairs
    else:
        raise ValueError("请至少提供一组关联字段")
    if not pairs:
        raise ValueError("请至少提供一组关联字段")

    normalized = []
    for pair in pairs:
        if not isinstance(pair, Mapping):
            raise ValueError("每组关联字段都需要指定左表和右表字段")
        left_key = pair.get("left")
        right_key = pair.get("right")
        if not isinstance(left_key, str) or not left_key:
            raise ValueError("每组关联字段都需要指定左表和右表字段")
        if not isinstance(right_key, str) or not right_key:
            raise ValueError("每组关联字段都需要指定左表和右表字段")
        if "\x00" in left_key or "\x00" in right_key:
            raise ValueError("关联字段名不能包含空字符")
        normalized.append({"left": left_key, "right": right_key})
    if len({pair["left"] for pair in normalized}) != len(normalized):
        raise ValueError("左表关联字段不能重复")
    if len({pair["right"] for pair in normalized}) != len(normalized):
        raise ValueError("右表关联字段不能重复")
    return normalized


def _validate_measure(
    rows: list[dict[str, str]], column: str, side: str
) -> None:
    has_number = False
    side_label = "左表" if side == "left" else "右表"
    for row_number, row in enumerate(rows, start=2):
        value = row[column].strip()
        if not value:
            continue
        numeric_text = value.replace(",", "")
        try:
            number = Decimal(numeric_text)
        except InvalidOperation as exc:
            raise ValueError(
                f"{side_label}指标字段 {column!r} 第 {row_number} 行含有非有限数值或非数值 {value!r}"
            ) from exc
        try:
            numeric_value = float(number)
            representable = math.isfinite(numeric_value) and (
                number.is_zero() or numeric_value != 0.0
            )
        except (OverflowError, ValueError):
            representable = False
        if (
            not number.is_finite()
            or not representable
            or not _NUMERIC_TEXT.fullmatch(value)
        ):
            raise ValueError(
                f"{side_label}指标字段 {column!r} 第 {row_number} 行含有非有限数值或非数值 {value!r}"
            )
        has_number = True
    if not has_number:
        raise ValueError(f"{side_label}指标字段 {column!r} 没有数值")


def _require_finite_numbers(*values: int | float | None) -> None:
    if any(value is not None and not math.isfinite(value) for value in values):
        raise ValueError("指标计算结果超出 SQLite 支持的有限数值范围")


def _source_name(value: str, fallback: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("来源名称必须是非空文本，且不能包含空字符")
    name = value.strip()
    return fallback if name.casefold() == ".csv" else name


def _measure_expression(alias: str, column: str) -> str:
    field = f"{alias}.{_quote_identifier(column)}"
    trimmed = f"TRIM(CAST({field} AS TEXT), {_SQLITE_WHITESPACE})"
    numeric_text = f"NULLIF(REPLACE({trimmed}, ',', ''), '')"
    return f"CAST({numeric_text} AS NUMERIC)"


def _join_conditions(key_pairs: Sequence[Mapping[str, str]]) -> str:
    return " AND ".join(
        f"{_key_expression('l', pair['left'])} = "
        f"{_key_expression('r', pair['right'])}"
        for pair in key_pairs
    )


def _verification_sql(
    left_table: str,
    right_table: str,
    key_pairs: Sequence[Mapping[str, str]],
    join_type: str,
    measure_side: str,
    measure_column: str,
) -> str:
    keyword = "LEFT JOIN" if join_type == "left" else "INNER JOIN"
    alias = "l" if measure_side == "left" else "r"
    measure = _measure_expression(alias, measure_column)
    return (
        "SELECT COUNT(*) AS joined_row_count, "
        f"SUM({measure}) AS joined_sum\n"
        f"FROM {_quote_identifier(left_table)} AS l\n"
        f"{keyword} {_quote_identifier(right_table)} AS r\n"
        f"  ON {_join_conditions(key_pairs)};"
    )


def _source_totals(
    connection: sqlite3.Connection, table_name: str, measure_column: str | None
) -> tuple[int, int | float | None]:
    sum_expression = (
        "NULL" if measure_column is None else _measure_expression("source", measure_column)
    )
    return connection.execute(
        f"SELECT COUNT(*), SUM({sum_expression}) FROM {_quote_identifier(table_name)} AS source"
    ).fetchone()


def _grouped_key_query(
    table_name: str,
    alias: str,
    key_pairs: Sequence[Mapping[str, str]],
    side: str,
    count_alias: str,
) -> str:
    keys = [pair[side] for pair in key_pairs]
    expressions = [_key_expression(alias, key) for key in keys]
    selections = [
        f"{expression} AS {_quote_identifier(f'key_{index}')}"
        for index, expression in enumerate(expressions)
    ]
    selections.append(f"COUNT(*) AS {_quote_identifier(count_alias)}")
    valid_keys = " AND ".join(f"{expression} IS NOT NULL" for expression in expressions)
    return (
        f"SELECT {', '.join(selections)}\n"
        f"FROM {_quote_identifier(table_name)} AS {alias}\n"
        f"WHERE {valid_keys}\n"
        f"GROUP BY {', '.join(expressions)}"
    )


def _match_count_distribution(
    connection: sqlite3.Connection,
    left_table: str,
    right_table: str,
    key_pairs: Sequence[Mapping[str, str]],
) -> list[dict[str, int]]:
    right_group = _grouped_key_query(
        right_table, "r", key_pairs, "right", "right_count"
    )
    conditions = " AND ".join(
        f"{_key_expression('l', pair['left'])} = rg.{_quote_identifier(f'key_{index}')}"
        for index, pair in enumerate(key_pairs)
    )
    query = (
        "SELECT COALESCE(rg.\"right_count\", 0) AS matches, COUNT(*) AS left_rows\n"
        f"FROM {_quote_identifier(left_table)} AS l\n"
        f"LEFT JOIN ({right_group}) AS rg ON {conditions}\n"
        "GROUP BY matches ORDER BY matches"
    )
    return [
        {"matches": matches, "left_rows": left_rows}
        for matches, left_rows in connection.execute(query)
    ]


def _impact_breakdown(
    connection: sqlite3.Connection,
    left_table: str,
    right_table: str,
    key_pairs: Sequence[Mapping[str, str]],
    join_type: str,
    measure_side: str,
    measure_column: str,
) -> dict[str, dict[str, int | float]]:
    source_table = left_table if measure_side == "left" else right_table
    other_table = right_table if measure_side == "left" else left_table
    other_side = "right" if measure_side == "left" else "left"
    other_groups = _grouped_key_query(
        other_table, "other", key_pairs, other_side, "match_count"
    )
    conditions = " AND ".join(
        f"{_key_expression('source', pair[measure_side])} = "
        f"other_keys.{_quote_identifier(f'key_{index}')}"
        for index, pair in enumerate(key_pairs)
    )
    measure = _measure_expression("source", measure_column)
    query = (
        "WITH source_matches AS (\n"
        f"SELECT {measure} AS measure_value, "
        'COALESCE(other_keys."match_count", 0) AS matches\n'
        f"FROM {_quote_identifier(source_table)} AS source\n"
        f"LEFT JOIN ({other_groups}) AS other_keys ON {conditions}\n"
        ")\n"
        "SELECT COUNT(CASE WHEN matches > 1 THEN 1 END), "
        "COALESCE(SUM(CASE WHEN matches > 1 THEN matches - 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN matches > 1 "
        "THEN measure_value * (matches - 1) ELSE 0 END), 0), "
        "COUNT(CASE WHEN matches = 0 THEN 1 END), "
        "COALESCE(SUM(CASE WHEN matches = 0 THEN measure_value ELSE 0 END), 0)\n"
        "FROM source_matches"
    )
    repeated_rows, additional_rows, repeated_delta, unmatched_rows, unmatched_sum = (
        connection.execute(query).fetchone()
    )
    _require_finite_numbers(repeated_delta, unmatched_sum)
    removes_unmatched = join_type == "inner" or measure_side == "right"
    return {
        "duplicate_matches": {
            "source_rows": repeated_rows,
            "additional_rows": additional_rows,
            "sum_delta": repeated_delta,
        },
        "unmatched_rows": {
            "source_rows": unmatched_rows,
            "removed_rows": unmatched_rows if removes_unmatched else 0,
            "sum_delta": -unmatched_sum if removes_unmatched else 0,
        },
    }


def _expanded_left_examples(
    connection: sqlite3.Connection,
    left_table: str,
    right_table: str,
    key_pairs: Sequence[Mapping[str, str]],
    left_columns: Sequence[str],
) -> list[dict[str, Any]]:
    right_group = _grouped_key_query(
        right_table, "r", key_pairs, "right", "right_count"
    )
    conditions = " AND ".join(
        f"{_key_expression('l', pair['left'])} = rg.{_quote_identifier(f'key_{index}')}"
        for index, pair in enumerate(key_pairs)
    )
    columns = ", ".join(f"l.{_quote_identifier(column)}" for column in left_columns)
    query = (
        f'SELECT {columns}, rg."right_count"\n'
        f"FROM {_quote_identifier(left_table)} AS l\n"
        f"INNER JOIN ({right_group}) AS rg ON {conditions}\n"
        'WHERE rg."right_count" > 1\n'
        f"ORDER BY l.rowid LIMIT {_REPORT_EXAMPLE_LIMIT}"
    )
    return [
        {"values": dict(zip(left_columns, values[:-1])), "matches": values[-1]}
        for values in connection.execute(query)
    ]


def _duplicate_keys(
    connection: sqlite3.Connection,
    left_table: str,
    right_table: str,
    key_pairs: Sequence[Mapping[str, str]],
) -> tuple[list[dict[str, Any]], int]:
    left_group = _grouped_key_query(left_table, "l", key_pairs, "left", "left_count")
    right_group = _grouped_key_query(right_table, "r", key_pairs, "right", "right_count")
    key_aliases = [_quote_identifier(f"key_{index}") for index in range(len(key_pairs))]
    conditions = " AND ".join(
        f"lg.{alias} = rg.{alias}" for alias in key_aliases
    )
    selected_keys = ", ".join(f"lg.{alias}" for alias in key_aliases)
    query = (
        "WITH left_groups AS (" + left_group + "), right_groups AS (" + right_group + ")\n"
        f"SELECT {selected_keys}, lg.\"left_count\", rg.\"right_count\", "
        "lg.\"left_count\" * rg.\"right_count\" AS output_rows, "
        "COUNT(*) OVER () AS duplicate_key_count\n"
        "FROM left_groups AS lg INNER JOIN right_groups AS rg ON " + conditions + "\n"
        "WHERE lg.\"left_count\" > 1 OR rg.\"right_count\" > 1\n"
        f"ORDER BY output_rows DESC, {selected_keys}\n"
        f"LIMIT {_REPORT_EXAMPLE_LIMIT}"
    )
    summaries = []
    duplicate_key_count = 0
    for values in connection.execute(query):
        key_values = values[:len(key_pairs)]
        left_count, right_count, output_rows, duplicate_key_count = values[len(key_pairs):]
        summaries.append({
            "key": {
                pair["left"]: value
                for pair, value in zip(key_pairs, key_values)
            },
            "left_count": left_count,
            "right_count": right_count,
            "output_rows": output_rows,
        })
    return summaries, duplicate_key_count


__all__ = ["analyze_join_metric_impact"]
