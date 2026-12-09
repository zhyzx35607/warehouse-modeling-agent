"""Preview and export joins between two uploaded CSV datasets."""
from __future__ import annotations

import csv
from collections import defaultdict
from io import StringIO
from typing import Any, Mapping, Sequence

MAX_JOIN_ROWS = 100_000


def _read_csv(csv_text: str, label: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError(f"{label} CSV content is required")
    try:
        reader = csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True)
        header = next(reader, None)
    except csv.Error as exc:
        raise ValueError(f"Could not read {label} CSV: {exc}") from exc
    if header is None:
        raise ValueError(f"{label} CSV must include a header row")

    # Keep source identifiers intact so generated SQL addresses the same names
    # that CSV importers create in the query engine.
    columns = header
    if not columns or any(not column.strip() for column in columns):
        raise ValueError(f"{label} CSV column names must not be blank")
    if len(set(columns)) != len(columns):
        raise ValueError(f"{label} CSV column names must be unique")

    records = []
    try:
        for row_number, row in enumerate(reader, start=2):
            if not row or all(value and not value.strip() for value in row):
                continue
            if len(row) != len(columns):
                raise ValueError(
                    f"{label} CSV row {row_number} has {len(row)} values, expected {len(columns)}"
                )
            if len(records) == MAX_JOIN_ROWS:
                raise ValueError(f"{label} CSV exceeds the {MAX_JOIN_ROWS:,}-row modeling limit")
            records.append(dict(zip(columns, row)))
    except csv.Error as exc:
        raise ValueError(f"Could not read {label} CSV: {exc}") from exc
    return columns, records


def _unique_column_names(
    left_columns: Sequence[str], right_columns: Sequence[str], suffixes: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    # SQLite resolves identifiers without case sensitivity, so output aliases
    # must be unique under casefold even when the source CSV headers differ
    # only by capitalization.
    left_folded = {column.casefold() for column in left_columns}
    right_folded = {column.casefold() for column in right_columns}
    overlap = left_folded & right_folded
    used: set[str] = set()

    def allocate(columns: Sequence[str], side: str) -> list[str]:
        names = []
        for column in columns:
            candidate = column + suffixes[side] if column.casefold() in overlap else column
            base = candidate
            index = 2
            while candidate.casefold() in used:
                candidate = f"{base}_{index}"
                index += 1
            used.add(candidate.casefold())
            names.append(candidate)
        return names

    return allocate(left_columns, "left"), allocate(right_columns, "right")


def join_csv(
    left_csv_text: str,
    right_csv_text: str,
    left_name: str = "left.csv",
    right_name: str = "right.csv",
    key_pairs: Sequence[Mapping[str, str]] = (),
    join_type: str = "inner",
    suffixes: Mapping[str, str] | None = None,
    preview_limit: int = 100,
    include_rows: bool = True,
) -> dict[str, Any]:
    """Join two CSV strings and return rows, preview rows, and diagnostics.

    Key values are compared as strings after trimming surrounding whitespace.
    Any key tuple containing a blank value is treated as missing and does not
    match another missing key. Result rows retain the original source values.
    Set ``include_rows=False`` to return only the bounded preview while keeping
    full output counts and duplicate-key examples.
    """
    if join_type not in {"inner", "left"}:
        raise ValueError("Join type must be 'inner' or 'left'")
    if type(preview_limit) is not int or preview_limit < 0:
        raise ValueError("Preview limit must be a non-negative whole number")
    if type(include_rows) is not bool:
        raise ValueError("include_rows must be a boolean")
    if not key_pairs:
        raise ValueError("At least one key pair is required")

    left_columns, left_rows = _read_csv(left_csv_text, "Left")
    right_columns, right_rows = _read_csv(right_csv_text, "Right")

    normalized_pairs = []
    for pair in key_pairs:
        if not isinstance(pair, Mapping):
            raise ValueError("Each key pair must name a left and right column")
        left_key, right_key = pair.get("left"), pair.get("right")
        if left_key not in left_columns:
            raise ValueError(f"Unknown left join column: {left_key}")
        if right_key not in right_columns:
            raise ValueError(f"Unknown right join column: {right_key}")
        normalized_pairs.append((left_key, right_key))
    if len({left for left, _ in normalized_pairs}) != len(normalized_pairs):
        raise ValueError("Left join columns must be unique")
    if len({right for _, right in normalized_pairs}) != len(normalized_pairs):
        raise ValueError("Right join columns must be unique")

    actual_suffixes = {"left": "_left", "right": "_right"}
    if suffixes is not None:
        for side in actual_suffixes:
            value = suffixes.get(side)
            if not isinstance(value, str):
                raise ValueError("Left and right suffixes must be strings")
            actual_suffixes[side] = value

    left_output_columns, right_output_columns = _unique_column_names(
        left_columns, right_columns, actual_suffixes
    )
    output_columns = left_output_columns + right_output_columns
    output_keys = [
        {"left": left_output_columns[left_columns.index(left)],
         "right": right_output_columns[right_columns.index(right)]}
        for left, right in normalized_pairs
    ]

    def row_key(row: Mapping[str, str], side: str) -> tuple[str, ...] | None:
        indices = [left for left, _ in normalized_pairs] if side == "left" else [right for _, right in normalized_pairs]
        values = tuple(row[column].strip() for column in indices)
        return values if all(values) else None

    left_index: dict[tuple[str, ...], list[int]] = defaultdict(list)
    right_index: dict[tuple[str, ...], list[int]] = defaultdict(list)
    left_keys = [row_key(row, "left") for row in left_rows]
    right_keys = [row_key(row, "right") for row in right_rows]
    for index, key in enumerate(left_keys):
        if key is not None:
            left_index[key].append(index)
    for index, key in enumerate(right_keys):
        if key is not None:
            right_index[key].append(index)

    matched_left_rows = 0
    matched_right_indices: set[int] = set()
    expanded_left_rows = 0
    extra_output_rows = 0
    output_row_count = 0

    for left_index_value, key in enumerate(left_keys):
        matching_right_indices = right_index.get(key, []) if key is not None else []
        if matching_right_indices:
            matched_left_rows += 1
            matched_right_indices.update(matching_right_indices)
            output_row_count += len(matching_right_indices)
            if len(matching_right_indices) > 1:
                expanded_left_rows += 1
                extra_output_rows += len(matching_right_indices) - 1
        elif join_type == "left":
            output_row_count += 1

    if include_rows and output_row_count > MAX_JOIN_ROWS:
        raise ValueError(
            f"Joined result exceeds the {MAX_JOIN_ROWS:,}-row modeling limit"
        )

    joined_rows: list[dict[str, str | None]] = []
    expansion_examples = []

    for left_index_value, left_row in enumerate(left_rows):
        if not include_rows and len(joined_rows) >= preview_limit:
            break
        key = left_keys[left_index_value]
        matching_right_indices = right_index.get(key, []) if key is not None else []
        if matching_right_indices:
            for right_index_value in matching_right_indices:
                right_row = right_rows[right_index_value]
                joined_rows.append({
                    **{name: left_row[column] for name, column in zip(left_output_columns, left_columns)},
                    **{name: right_row[column] for name, column in zip(right_output_columns, right_columns)},
                })
                if not include_rows and len(joined_rows) >= preview_limit:
                    break
        elif join_type == "left":
            joined_rows.append({
                **{name: left_row[column] for name, column in zip(left_output_columns, left_columns)},
                **{name: None for name in right_output_columns},
            })

    # Show concrete Cartesian matches for every duplicate key in the matched data.
    for key, left_indices in left_index.items():
        right_indices = right_index.get(key, [])
        if not right_indices or (len(left_indices) == 1 and len(right_indices) == 1):
            continue
        example_matches = []
        for left_row_index in left_indices:
            for right_row_index in right_indices:
                example_matches.append({
                    "left_row_number": left_row_index + 2,
                    "right_row_number": right_row_index + 2,
                    "row": {
                        **{name: left_rows[left_row_index][column] for name, column in zip(left_output_columns, left_columns)},
                        **{name: right_rows[right_row_index][column] for name, column in zip(right_output_columns, right_columns)},
                    },
                })
                if len(example_matches) == 8:
                    break
            if len(example_matches) == 8:
                break
        expansion_examples.append({
            "key": {left: value for (left, _), value in zip(normalized_pairs, key)},
            "left_count": len(left_indices),
            "right_count": len(right_indices),
            "output_row_count": len(left_indices) * len(right_indices),
            "left_rows": [
                {"row_number": index + 2, "values": left_rows[index]}
                for index in left_indices[:4]
            ],
            "right_rows": [
                {"row_number": index + 2, "values": right_rows[index]}
                for index in right_indices[:4]
            ],
            "joined_rows": example_matches,
        })
        if len(expansion_examples) == 10:
            break

    left_duplicate_groups = sum(len(indices) > 1 for indices in left_index.values())
    right_duplicate_groups = sum(len(indices) > 1 for indices in right_index.values())
    unmatched_left_examples = [
        {"row_number": index + 2, "values": row}
        for index, (key, row) in enumerate(zip(left_keys, left_rows))
        if key is None or key not in right_index
    ][:5]
    unmatched_right_examples = [
        {"row_number": index + 2, "values": row}
        for index, (key, row) in enumerate(zip(right_keys, right_rows))
        if index not in matched_right_indices
    ][:5]
    result = {
        "left_name": left_name,
        "right_name": right_name,
        "join_type": join_type,
        "key_pairs": [dict(left=left, right=right) for left, right in normalized_pairs],
        "output_key_pairs": output_keys,
        "suffixes": actual_suffixes,
        "columns": output_columns,
        "rows": joined_rows,
        "preview_rows": joined_rows[:preview_limit],
        "stats": {
            "left_row_count": len(left_rows),
            "right_row_count": len(right_rows),
            "output_row_count": output_row_count,
            "matched_left_rows": matched_left_rows,
            "unmatched_left_rows": len(left_rows) - matched_left_rows,
            "matched_right_rows": len(matched_right_indices),
            "unmatched_right_rows": len(right_rows) - len(matched_right_indices),
            "left_duplicate_key_groups": left_duplicate_groups,
            "right_duplicate_key_groups": right_duplicate_groups,
            "many_to_many_key_groups": sum(
                len(left_indices) > 1 and len(right_index.get(key, [])) > 1
                for key, left_indices in left_index.items()
            ),
            "expanded_left_rows": expanded_left_rows,
            "extra_output_rows_from_duplicates": extra_output_rows,
            "missing_left_key_rows": sum(key is None for key in left_keys),
            "missing_right_key_rows": sum(key is None for key in right_keys),
        },
        "expansion_examples": expansion_examples,
        "unmatched_left_examples": unmatched_left_examples,
        "unmatched_right_examples": unmatched_right_examples,
    }
    return result


def export_csv(result: Mapping[str, Any]) -> str:
    """Serialize a join result as UTF-8-compatible CSV text."""
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=result["columns"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(result["rows"])
    return output.getvalue()
