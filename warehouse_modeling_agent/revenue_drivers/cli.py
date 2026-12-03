"""Command-line interface for revenue contribution analysis."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import analyze_csv, export_csv, export_html


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Break down a revenue change by one CSV dimension.")
    parser.add_argument("input", type=Path, help="Revenue CSV file")
    parser.add_argument("--amount-column", required=True)
    parser.add_argument("--period-column", required=True)
    parser.add_argument("--dimension-column", required=True)
    parser.add_argument("--baseline-period", required=True)
    parser.add_argument("--current-period", required=True)
    parser.add_argument("--format", choices=("json", "csv", "html"), default="json")
    parser.add_argument("--output", type=Path, help="Write the export to a file instead of stdout")
    args = parser.parse_args(argv)

    try:
        csv_text = args.input.read_text(encoding="utf-8-sig")
        options = (
            csv_text,
            args.amount_column,
            args.period_column,
            args.dimension_column,
            args.baseline_period,
            args.current_period,
        )
        if args.format == "csv":
            output = export_csv(*options)
        elif args.format == "html":
            output = export_html(*options)
        else:
            output = json.dumps(analyze_csv(*options), ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(output, encoding="utf-8")
        else:
            sys.stdout.write(output)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
