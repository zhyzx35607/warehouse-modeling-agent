"""Run the local CSV-to-star-schema workflow."""

from __future__ import annotations

import argparse
from pathlib import Path

from .modeling import build_proposal, confirm_proposal, run_preview
from .profiling import infer_relationships, profile_csvs


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Profile related CSVs, review a one-fact star schema, and build a DuckDB preview."
    )
    parser.add_argument(
        "csv_dir", type=Path, help="Directory containing the source CSV files"
    )
    parser.add_argument(
        "--out", type=Path, default=Path("warehouse-preview"), help="Output directory"
    )
    parser.add_argument(
        "--tables",
        help="Comma-separated CSV file stems to include (default: all CSVs in the directory)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Approve the displayed proposal without prompting",
    )
    args = parser.parse_args()

    include = (
        [name.strip() for name in args.tables.split(",") if name.strip()]
        if args.tables
        else None
    )
    try:
        profiles = profile_csvs(args.csv_dir, include)
        relationships, relationship_warnings = infer_relationships(profiles)
        proposal = build_proposal(profiles, relationships, relationship_warnings)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(proposal["summary"])
    if not confirm_proposal(args.yes):
        print("Proposal declined; no output was written.")
        return 1

    try:
        results = run_preview(profiles, proposal, args.out)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"DuckDB preview created at {args.out.resolve()}")
    for title, rows in results:
        print(f"\n{title}")
        for row in rows:
            print("  " + " | ".join(str(value) for value in row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
