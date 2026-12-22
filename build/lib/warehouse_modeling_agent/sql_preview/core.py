"""Read-only SQL previews over the current workspace's imported CSV data."""

from __future__ import annotations

from collections.abc import Mapping
import json
import re
import sqlite3
import time
from typing import Any

from warehouse_demo.schema_profiler import profile_csv
from warehouse_demo.sources import MAX_SOURCE_BYTES
from warehouse_modeling_agent.dbt_scaffold.core import _dbt_name

_MAX_PREVIEW_ROWS = 100
_MAX_SQL_BYTES = 65_536
_MAX_SQLITE_VALUE_BYTES = MAX_SOURCE_BYTES + 65_536
_MAX_PREVIEW_RESULT_BYTES = 4 * 1024 * 1024
_QUERY_TIMEOUT_SECONDS = 2.0
_SOURCE_MACRO = re.compile(
    r"\{\{\s*source\s*\(\s*"
    r"(?P<source_quote>['\"])(?P<source>[A-Za-z0-9_]+)(?P=source_quote)\s*,\s*"
    r"(?P<table_quote>['\"])(?P<table>[A-Za-z0-9_]+)(?P=table_quote)\s*\)\s*\}\}"
)
_QUERY_START = re.compile(
    r"\s*(?:(?:--[^\r\n]*(?:\r?\n|$))|(?:/\*.*?\*/\s*))*"
    r"(?:select|with)\b",
    re.IGNORECASE | re.DOTALL,
)


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _sqlite_value(value: str | None, logical_type: str) -> Any:
    if value is None:
        return None
    if logical_type == "integer":
        return int(value)
    if logical_type == "decimal":
        return float(value)
    if logical_type == "boolean":
        return int(value.casefold() == "true")
    return value


def _result_type(values: list[Any]) -> str:
    observed = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, int):
            observed.add("INTEGER")
        elif isinstance(value, float):
            observed.add("REAL")
        elif isinstance(value, str):
            observed.add("TEXT")
        elif isinstance(value, bytes):
            observed.add("BLOB")
        else:
            observed.add("MIXED")
    if not observed:
        return "NULL" if values else "UNKNOWN"
    if observed <= {"INTEGER", "REAL"}:
        return "REAL" if "REAL" in observed else "INTEGER"
    return next(iter(observed)) if len(observed) == 1 else "MIXED"


def _compile_sources(sql: str, table_names: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        if match.group("source") != "imported_data":
            raise ValueError(f"未知数据源：{match.group('source')}")
        table = table_names.get(match.group("table"))
        if table is None:
            raise ValueError(f"当前工作区中没有数据表：{match.group('table')}")
        return _quote_identifier(table)

    compiled = _SOURCE_MACRO.sub(replace, sql)
    if re.search(r"\{\{|\}\}|\{%|%\}", compiled):
        raise ValueError("SQL 预览只支持 source('imported_data', '表名') 数据源宏")
    return compiled


def _load_tables(connection: sqlite3.Connection, dataset: Any) -> set[str]:
    logical_types = {
        table["name"]: {column["name"]: column["type"] for column in table["columns"]}
        for table in dataset.profile["tables"]
    }
    for table_name, table in dataset._tables.items():
        definitions = []
        for column in table.columns:
            logical_type = logical_types[table_name][column]
            sqlite_type = {
                "integer": "INTEGER",
                "decimal": "REAL",
                "boolean": "INTEGER",
                "blob": "BLOB",
            }.get(logical_type, "TEXT")
            definitions.append(f"{_quote_identifier(column)} {sqlite_type}")
        connection.execute(
            f"CREATE TABLE {_quote_identifier(table_name)} ({', '.join(definitions)})"
        )
        if table.rows:
            placeholders = ", ".join("?" for _ in table.columns)
            columns = ", ".join(map(_quote_identifier, table.columns))
            insert = f"INSERT INTO {_quote_identifier(table_name)} ({columns}) VALUES ({placeholders})"
            connection.executemany(
                insert,
                (
                    tuple(
                        _sqlite_value(value, logical_types[table_name][column])
                        for column, value in zip(table.columns, row)
                    )
                    for row in table.rows
                ),
            )
    return set(dataset._tables)


def preview_sql(
    sql: str,
    tables: Mapping[str, str],
    *,
    limit: int = _MAX_PREVIEW_ROWS,
) -> dict[str, Any]:
    """Execute a single read-only query against CSV tables and return a small sample.

    ``tables`` maps the original CSV filename (or table name) to its CSV text.
    dbt ``source('imported_data', '<table>')`` macros resolve to the imported
    table after applying the same identifier normalization as model generation.
    """
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("请填写要预览的 SQL")
    if len(sql.encode("utf-8")) > _MAX_SQL_BYTES:
        raise ValueError("SQL 预览内容不能超过 64 KiB")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= _MAX_PREVIEW_ROWS:
        raise ValueError(f"预览行数必须在 1 到 {_MAX_PREVIEW_ROWS} 之间")
    if not _QUERY_START.match(sql):
        raise ValueError("SQL 预览只支持 SELECT 或 WITH 查询")

    dataset = profile_csv(tables)
    source_names: dict[str, str] = {}
    for table_name in dataset._tables:
        source_name = _dbt_name(table_name, "source table")
        if source_name in source_names:
            raise ValueError(f"数据表名称映射冲突：{source_name}")
        source_names[source_name] = table_name
    compiled_sql = _compile_sources(sql, source_names)
    if not _QUERY_START.match(compiled_sql):
        raise ValueError("SQL 预览只支持 SELECT 或 WITH 查询")

    connection = sqlite3.connect(":memory:")
    try:
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_SQLITE_VALUE_BYTES)
        connection.execute("PRAGMA trusted_schema = OFF")
        table_names = _load_tables(connection, dataset)
        connection.execute("PRAGMA query_only = ON")

        def authorize(action: int, arg1: str | None, arg2: str | None,
                      database: str | None, _source: str | None) -> int:
            allowed = {
                sqlite3.SQLITE_SELECT,
                sqlite3.SQLITE_READ,
                sqlite3.SQLITE_FUNCTION,
            }
            if hasattr(sqlite3, "SQLITE_RECURSIVE"):
                allowed.add(sqlite3.SQLITE_RECURSIVE)
            if action not in allowed:
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_READ and (database != "main" or arg1 not in table_names):
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION and "load_extension" in {
                (arg1 or "").casefold(), (arg2 or "").casefold()
            }:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        connection.set_authorizer(authorize)
        deadline = time.monotonic() + _QUERY_TIMEOUT_SECONDS
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        cursor = connection.execute(compiled_sql)
        if cursor.description is None:
            raise ValueError("SQL 预览只支持返回结果集的查询")
        column_names = [description[0] for description in cursor.description]
        rows = []
        json_rows = []
        result_bytes = 0
        truncated = False
        for _ in range(limit + 1):
            row = cursor.fetchone()
            if row is None:
                break
            if len(rows) == limit:
                truncated = True
                break
            json_row = [value.hex() if isinstance(value, bytes) else value for value in row]
            result_bytes += len(json.dumps(json_row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if result_bytes > _MAX_PREVIEW_RESULT_BYTES:
                raise ValueError("SQL 预览结果超过 4 MiB，请减少返回列或筛选结果")
            rows.append(row)
            json_rows.append(json_row)
        columns = [
            {
                "name": name,
                "type": _result_type([row[index] for row in rows]),
            }
            for index, name in enumerate(column_names)
        ]
        return {
            "columns": columns,
            "rows": json_rows,
            "row_count": len(json_rows),
            "truncated": truncated,
        }
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc).casefold():
            raise ValueError("SQL 预览超过 2 秒，请简化查询后重试") from exc
        if "not authorized" in str(exc).casefold():
            raise ValueError("SQL 预览只能读取当前工作区的数据表") from exc
        raise ValueError(f"SQL 预览失败：{exc}") from exc
    except sqlite3.Error as exc:
        raise ValueError(f"SQL 预览失败：{exc}") from exc
    finally:
        connection.close()
