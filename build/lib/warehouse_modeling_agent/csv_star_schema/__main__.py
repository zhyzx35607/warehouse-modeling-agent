"""Run the local CSV-to-star-schema workflow."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..data_quality.core import profile_csv, render_summary, write_findings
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
    parser.add_argument(
        "--findings-out",
        type=Path,
        help="Write machine-readable data-quality findings to this file",
    )
    parser.add_argument(
        "--quality-only",
        action="store_true",
        help="Print the data-quality report and exit without proposing a model",
    )
    args = parser.parse_args()

    include = (
        [name.strip() for name in args.tables.split(",") if name.strip()]
        if args.tables
        else None
    )
    try:
        profiles = profile_csvs(args.csv_dir, include)
        quality_reports = [profile_csv(profile["path"]) for profile in profiles]
        quality_report = {"files": quality_reports}
        print(render_summary(quality_report))
        if args.findings_out:
            write_findings(quality_report, args.findings_out)
            print(f"Machine-readable findings written to {args.findings_out.resolve()}")
        if args.quality_only:
            return 0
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
