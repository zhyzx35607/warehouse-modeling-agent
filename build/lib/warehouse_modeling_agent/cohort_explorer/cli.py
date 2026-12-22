"""Command-line interface for customer cohort exploration."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import duckdb

from .core import analyze_orders_file
from .report import render_html


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a monthly customer retention cohort report from an orders CSV")
    parser.add_argument("input", help="orders CSV file")
    parser.add_argument("--customer", required=True, help="customer ID column")
    parser.add_argument("--date", required=True, help="order date column")
    parser.add_argument("--value", help="order value column for repeat-purchase revenue")
    parser.add_argument("--out", required=True, help="standalone HTML report path")
    parser.add_argument("--csv-out", help="optional cohort table CSV path")
    parser.add_argument("--sql-out", help="optional DuckDB SQL path")
    args = parser.parse_args(argv)
    try:
        result = analyze_orders_file(args.input, args.customer, args.date, args.value)
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(render_html(result), encoding="utf-8")
        if args.csv_out:
            Path(args.csv_out).write_text(result["csv"], encoding="utf-8")
        if args.sql_out:
            Path(args.sql_out).write_text(result["sql"] + ";\n", encoding="utf-8")
    except (OSError, ValueError, duckdb.Error) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
