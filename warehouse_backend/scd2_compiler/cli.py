"""Command-line interface for compiling and applying SCD2 specifications."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .compiler import compile_sql
from .engine import apply_changes
from .model import DimensionSpec, quote_identifier


def _read_json(path: str) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not read JSON file {path!r}: {exc}") from exc


def _json_default(value: Any) -> Any:
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return {"base64": __import__("base64").b64encode(value).decode("ascii")}
    raise TypeError(f"value of type {type(value).__name__} is not JSON serializable")


def _compile_command(spec_path: str, output_path: str | None) -> None:
    raw_spec = _read_json(spec_path)
    if not isinstance(raw_spec, dict):
        raise ValueError("specification JSON must be an object")
    spec = DimensionSpec.from_dict(raw_spec)
    sql = compile_sql(spec)
    if output_path:
        Path(output_path).write_text(sql, encoding="utf-8")
    else:
        sys.stdout.write(sql)
        if not sql.endswith("\n"):
            sys.stdout.write("\n")


def _execute_command(spec_path: str, changes_path: str, database_path: str) -> None:
    raw_spec = _read_json(spec_path)
    if not isinstance(raw_spec, dict):
        raise ValueError("specification JSON must be an object")
    spec = DimensionSpec.from_dict(raw_spec)

    changes = _read_json(changes_path)
    if not isinstance(changes, list) or any(not isinstance(change, dict) for change in changes):
        raise ValueError("changes JSON must be an array of objects")

    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    try:
        apply_changes(connection, spec, changes)
        key_order = ", ".join(quote_identifier(name) for name in spec.business_keys)
        valid_from = quote_identifier("valid_from")
        history_table = quote_identifier(spec.history_table)
        rows = connection.execute(
            f"SELECT * FROM {history_table} ORDER BY {key_order}, {valid_from}"
        ).fetchall()
        result = [dict(row) for row in rows]
        sys.stdout.write(json.dumps(result, ensure_ascii=False, default=_json_default) + "\n")
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scd2-compiler")
    commands = parser.add_subparsers(dest="command", required=True)

    compile_parser = commands.add_parser("compile", help="compile a JSON dimension specification to SQL")
    compile_parser.add_argument("spec", help="path to a JSON dimension specification")
    compile_parser.add_argument("--output", help="write SQL to this path instead of stdout")

    execute_parser = commands.add_parser("execute", help="apply a JSON change batch to SQLite")
    execute_parser.add_argument("spec", help="path to a JSON dimension specification")
    execute_parser.add_argument("changes", help="path to a JSON array of source change objects")
    execute_parser.add_argument(
        "--database",
        default=":memory:",
        help="SQLite database path (default: an in-memory database)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            _compile_command(args.spec, args.output)
        else:
            _execute_command(args.spec, args.changes, args.database)
    except (ValueError, sqlite3.Error, OSError, TypeError) as exc:
        print(f"scd2-compiler: {exc}", file=sys.stderr)
        return 2
    return 0
