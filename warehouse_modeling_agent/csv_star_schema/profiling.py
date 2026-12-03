"""Small local CSV profiles and conservative exact-name relationship candidates."""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from pathlib import Path

_INTEGER = re.compile(r"(?:0|-[1-9][0-9]*|[1-9][0-9]*)\Z")
_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")


def _column_type(values: list[str]) -> str:
    """Infer a broadly useful DuckDB type without interpreting padded IDs as numbers."""
    if not values:
        return "VARCHAR"
    if all(_INTEGER.fullmatch(value) for value in values):
        return "BIGINT"
    if all(_DECIMAL.fullmatch(value) for value in values):
        return "DOUBLE"
    if all(value.casefold() in {"true", "false"} for value in values):
        return "BOOLEAN"
    try:
        for value in values:
            if "T" in value or " " in value:
                datetime.fromisoformat(value)
            else:
                date.fromisoformat(value)
        return (
            "TIMESTAMP"
            if any("T" in value or " " in value for value in values)
            else "DATE"
        )
    except ValueError:
        return "VARCHAR"


def profile_csvs(
    directory: str | Path, include: list[str] | tuple[str, ...] | None = None
) -> list[dict]:
    """Profile selected CSVs in a directory; names in ``include`` are file stems."""
    root = Path(directory)
    paths = sorted(path for path in root.glob("*.csv") if path.is_file())
    by_name = {path.stem: path for path in paths}
    if include is not None:
        requested = list(include)
        missing = sorted(set(requested) - by_name.keys())
        if missing:
            raise ValueError(f"CSV selection not found: {', '.join(missing)}")
        if len(requested) != len(set(requested)):
            raise ValueError("CSV selection contains duplicate names")
        paths = [by_name[name] for name in requested]
    if not paths:
        raise ValueError(f"No CSV files found in {root}")

    profiles = []
    for path in paths:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source)
            try:
                headers = next(reader)
            except StopIteration as exc:
                raise ValueError(f"CSV is empty: {path.name}") from exc
            if not headers or any(not name.strip() for name in headers):
                raise ValueError(f"CSV has an empty column name: {path.name}")
            if len({name.casefold() for name in headers}) != len(headers):
                raise ValueError(f"CSV has duplicate column names: {path.name}")

            values = [[] for _ in headers]
            null_counts = [0 for _ in headers]
            row_count = 0
            for row_number, row in enumerate(reader, start=2):
                if len(row) != len(headers):
                    raise ValueError(
                        f"CSV row {row_number} has {len(row)} fields; expected {len(headers)}: {path.name}"
                    )
                row_count += 1
                for index, value in enumerate(row):
                    if value == "":
                        null_counts[index] += 1
                    else:
                        values[index].append(value)

        columns = []
        candidate_keys = []
        for index, name in enumerate(headers):
            distinct_count = len(set(values[index]))
            columns.append(
                {
                    "name": name,
                    "type": _column_type(values[index]),
                    "null_count": null_counts[index],
                    "distinct_count": distinct_count,
                }
            )
            if row_count and null_counts[index] == 0 and distinct_count == row_count:
                candidate_keys.append(name)
        profiles.append(
            {
                "name": path.stem,
                "path": str(path.resolve()),
                "row_count": row_count,
                "columns": columns,
                "candidate_keys": candidate_keys,
            }
        )
    return profiles


def infer_relationships(profiles: list[dict]) -> tuple[list[dict], list[str]]:
    """Match column names to another table's observed candidate key, with no fuzzy guesses."""
    key_owners: dict[str, list[tuple[str, str]]] = {}
    for table in profiles:
        for key in table["candidate_keys"]:
            key_owners.setdefault(key.casefold(), []).append((table["name"], key))

    relationships = []
    warnings = []
    for source in profiles:
        for column in source["columns"]:
            candidates = [
                (table_name, key_name)
                for table_name, key_name in key_owners.get(
                    column["name"].casefold(), []
                )
                if table_name != source["name"]
            ]
            if len(candidates) > 1:
                destinations = ", ".join(f"{table}.{key}" for table, key in candidates)
                warnings.append(
                    f"Ambiguous relationship for {source['name']}.{column['name']}: "
                    f"candidate keys match {destinations}; no relationship was asserted."
                )
            elif len(candidates) == 1:
                target, key = candidates[0]
                relationships.append(
                    {
                        "from_table": source["name"],
                        "from_column": column["name"],
                        "to_table": target,
                        "to_column": key,
                        "confidence": "exact_name_and_observed_unique_key",
                    }
                )
    return relationships, warnings
