"""Small, local CSV checks that surface common modeling risks."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

_EXAMPLE_LIMIT = 5
_ID_COLUMN = re.compile(r"(?:^|[^a-z0-9])(id|uuid|key|identifier)(?:$|[^a-z0-9])", re.I)
_PLACEHOLDERS = {"?", "n/a", "na", "none", "null", "unknown", "undefined"}
_INTEGER = re.compile(r"[+-]?(?:0|[1-9][0-9]*)\Z")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


def _value_type(value: str) -> str:
    if _INTEGER.fullmatch(value) or _NUMBER.fullmatch(value):
        return "number"
    if value.casefold() in {"true", "false"}:
        return "boolean"
    try:
        if "T" in value or " " in value:
            datetime.fromisoformat(value)
        else:
            date.fromisoformat(value)
        return "date/time"
    except ValueError:
        return "text"


def _is_identifier(column: str) -> bool:
    return bool(_ID_COLUMN.search(column.replace("-", "_").replace(" ", "_")))


def _report_for(path: Path, headers: list[str], rows: list[list[str]]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    column_profiles = []

    for index, name in enumerate(headers):
        values = [row[index] for row in rows]
        non_missing = [(row_number, value.strip()) for row_number, value in enumerate(values, start=1) if value.strip()]
        missing_rows = [row_number for row_number, value in enumerate(values, start=1) if not value.strip()]
        categories = [(_value_type(value), row_number) for row_number, value in non_missing]
        type_counts = Counter(kind for kind, _ in categories)
        inferred_type = type_counts.most_common(1)[0][0] if type_counts else "empty"
        column_profiles.append({
            "name": name,
            "inferred_type": inferred_type,
            "missing_count": len(missing_rows),
            "distinct_count": len({value for _, value in non_missing}),
        })

        if missing_rows:
            issues.append({
                "type": "missing_values",
                "column": name,
                "columns": [name],
                "count": len(missing_rows),
                "example_rows": missing_rows[:_EXAMPLE_LIMIT],
                "message": f"{len(missing_rows)} blank value(s) in {name}.",
            })

        if len(type_counts) > 1:
            expected = type_counts.most_common(1)[0][0]
            inconsistent_rows = [row_number for kind, row_number in categories if kind != expected]
            issues.append({
                "type": "inconsistent_types",
                "column": name,
                "columns": [name],
                "count": len(inconsistent_rows),
                "example_rows": inconsistent_rows[:_EXAMPLE_LIMIT],
                "message": f"{name} contains mixed value types: {', '.join(sorted(type_counts))}.",
                "type_counts": dict(sorted(type_counts.items())),
            })

        if _is_identifier(name):
            seen: dict[str, int] = {}
            suspicious_rows: list[int] = []
            reasons: set[str] = set()
            for row_number, raw_value in enumerate(values, start=1):
                value = raw_value.strip()
                if not value:
                    continue
                if value.casefold() in _PLACEHOLDERS:
                    suspicious_rows.append(row_number)
                    reasons.add("placeholder_value")
                if value in seen:
                    suspicious_rows.append(row_number)
                    reasons.add("duplicate_identifier")
                else:
                    seen[value] = row_number
            if suspicious_rows:
                unique_rows = sorted(set(suspicious_rows))
                labels = {
                    "duplicate_identifier": "duplicate values",
                    "placeholder_value": "placeholder values",
                }
                reason_text = " and ".join(labels[reason] for reason in sorted(reasons))
                issues.append({
                    "type": "suspicious_identifier",
                    "column": name,
                    "columns": [name],
                    "count": len(suspicious_rows),
                    "example_rows": unique_rows[:_EXAMPLE_LIMIT],
                    "message": f"{name} has {reason_text}.",
                    "reasons": sorted(reasons),
                })

    first_rows: dict[tuple[str, ...], int] = {}
    duplicate_rows: list[int] = []
    for row_number, row in enumerate(rows, start=1):
        key = tuple(row)
        if key in first_rows:
            duplicate_rows.append(row_number)
        else:
            first_rows[key] = row_number
    if duplicate_rows:
        issues.append({
            "type": "duplicate_rows",
            "columns": headers,
            "count": len(duplicate_rows),
            "example_rows": duplicate_rows[:_EXAMPLE_LIMIT],
            "message": f"{len(duplicate_rows)} row(s) repeat an earlier complete row.",
        })

    return {
        "source": path.name,
        "rows": len(rows),
        "columns": headers,
        "column_profiles": column_profiles,
        "issues": issues,
        "row_numbering": "example_rows are one-based data-record numbers after the header, not physical file line numbers",
    }


def profile_csv(path: str | Path) -> dict[str, Any]:
    """Profile one CSV. Example row numbers start at 1 after the header."""
    source_path = Path(path)
    try:
        with source_path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            headers = next(reader, None)
            if not headers:
                raise ValueError("CSV must include a header row")
            if any(not header.strip() for header in headers):
                raise ValueError("CSV column names must not be blank")
            if len({header.casefold() for header in headers}) != len(headers):
                raise ValueError("CSV column names must be unique")
            rows = []
            for record_number, row in enumerate(reader, start=1):
                if len(row) != len(headers):
                    raise ValueError(
                        f"CSV data record {record_number} has {len(row)} fields; expected {len(headers)}"
                    )
                rows.append(row)
    except csv.Error as exc:
        raise ValueError(f"Could not read CSV: {exc}") from exc
    return _report_for(source_path, headers, rows)


def _reports(report: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(report, list):
        return report
    if isinstance(report, dict) and isinstance(report.get("files"), list):
        return report["files"]
    return [report]


def render_summary(report: dict[str, Any] | list[dict[str, Any]]) -> str:
    """Render one or more findings reports as a concise terminal summary."""
    lines = ["CSV data quality report"]
    for item in _reports(report):
        issues = item.get("issues", [])
        lines.extend(["", f"{item.get('source', 'CSV')}: {item.get('rows', 0)} rows, {len(item.get('columns', []))} columns"])
        if not issues:
            lines.append("  No common quality issues found.")
            continue
        for issue in issues:
            location = ", ".join(issue.get("columns", []))
            examples = issue.get("example_rows", [])
            suffix = f" (example data rows: {', '.join(map(str, examples))})" if examples else ""
            lines.append(f"  - {issue['message']} Columns: {location}.{suffix}")
    return "\n".join(lines)


def write_findings(
    report: dict[str, Any] | list[dict[str, Any]], path: str | Path
) -> None:
    """Write a single report, a list, or a {files: [...]} envelope as JSON."""
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
