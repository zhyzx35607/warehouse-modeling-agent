"""Saved CSV datasets and join operations for the offline warehouse lab."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from warehouse_modeling_agent.join_preview import export_csv, export_sql, preview_csv
from warehouse_modeling_agent.join_workbench.core import MAX_JOIN_ROWS, _read_csv
from warehouse_demo.sources import MAX_SOURCE_BYTES

_IDENTIFIER = re.compile(r"^[a-f0-9]{32}$")


def _paths(data_directory: Path, identifier: str) -> tuple[Path, Path]:
    if not _IDENTIFIER.fullmatch(identifier):
        raise ValueError("Invalid dataset ID")
    directory = data_directory / "join-workbench" / "datasets"
    return directory / f"{identifier}.csv", directory / f"{identifier}.json"


def _safe_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip() or len(name) > 256:
        raise ValueError("Dataset name must be 1 to 256 characters")
    name = name.strip().replace("\\", "/").rsplit("/", 1)[-1]
    if '"' in name or any(ord(character) < 32 for character in name):
        raise ValueError("Dataset name contains unsupported characters")
    if not name.lower().endswith(".csv"):
        name += ".csv"
    return name


def _save_dataset(
    data_directory: Path,
    name: str,
    csv_text: str,
    *,
    identifier: str | None = None,
) -> dict:
    name = _safe_name(name)
    columns, rows = _read_csv(csv_text, name)
    identifier = identifier or uuid4().hex
    csv_path, metadata_path = _paths(data_directory, identifier)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "id": identifier,
        "name": name,
        "columns": columns,
        "row_count": len(rows),
        "sample_rows": rows[:3],
    }
    write_id = uuid4().hex
    csv_temp = csv_path.with_name(f"{csv_path.name}.{write_id}.tmp")
    metadata_temp = metadata_path.with_name(f"{metadata_path.name}.{write_id}.tmp")
    csv_temp.write_text(csv_text, encoding="utf-8", newline="")
    metadata_temp.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    csv_temp.replace(csv_path)
    metadata_temp.replace(metadata_path)
    return metadata


def _read_metadata(metadata_path: Path) -> dict:
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FileNotFoundError("Dataset not found") from exc
    if not isinstance(metadata, dict):
        raise FileNotFoundError("Dataset not found")
    return metadata


def list_datasets(data_directory: Path) -> list[dict]:
    directory = data_directory / "join-workbench" / "datasets"
    if not directory.exists():
        return []
    datasets = []
    for metadata_path in directory.glob("*.json"):
        try:
            metadata = _read_metadata(metadata_path)
            csv_path, _ = _paths(data_directory, metadata.get("id", ""))
            if csv_path.is_file():
                if "sample_rows" not in metadata:
                    _, rows = _read_csv(csv_path.read_text(encoding="utf-8"), metadata["name"])
                    metadata["sample_rows"] = rows[:3]
                datasets.append({
                    key: metadata[key]
                    for key in ("id", "name", "columns", "row_count", "sample_rows")
                    if key in metadata
                })
        except (FileNotFoundError, ValueError):
            continue
    return sorted(datasets, key=lambda dataset: (dataset["name"].casefold(), dataset["id"]))


def _dataset_paths(data_directory: Path, identifier: str) -> tuple[dict, Path]:
    csv_path, metadata_path = _paths(data_directory, identifier)
    metadata = _read_metadata(metadata_path)
    if metadata.get("id") != identifier or not csv_path.is_file():
        raise FileNotFoundError("Dataset not found")
    return metadata, csv_path


def get_dataset(data_directory: Path, identifier: str) -> dict:
    metadata, csv_path = _dataset_paths(data_directory, identifier)
    csv_text = csv_path.read_text(encoding="utf-8")
    if "sample_rows" not in metadata:
        _, rows = _read_csv(csv_text, metadata["name"])
        metadata["sample_rows"] = rows[:3]
    return {
        "dataset": {key: metadata[key] for key in ("id", "name", "columns", "row_count", "sample_rows")},
        "csv_text": csv_text,
    }


def dataset_csv(data_directory: Path, identifier: str) -> tuple[dict, bytes]:
    metadata, csv_path = _dataset_paths(data_directory, identifier)
    return metadata, csv_path.read_bytes()


def replace_dataset_csv(data_directory: Path, identifier: str, csv_text: str) -> dict:
    """Replace a saved dataset's CSV while keeping its identity and metadata."""
    metadata, csv_path = _dataset_paths(data_directory, identifier)
    columns, rows = _read_csv(csv_text, metadata["name"])
    updated_metadata = {
        **metadata,
        "columns": columns,
        "row_count": len(rows),
        "sample_rows": rows[:3],
    }
    metadata_path = csv_path.with_suffix(".json")
    write_id = uuid4().hex
    csv_temp = csv_path.with_name(f"{csv_path.name}.{write_id}.tmp")
    metadata_temp = metadata_path.with_name(f"{metadata_path.name}.{write_id}.tmp")
    try:
        csv_temp.write_text(csv_text, encoding="utf-8", newline="")
        metadata_temp.write_text(json.dumps(updated_metadata, ensure_ascii=False), encoding="utf-8")
        csv_temp.replace(csv_path)
        metadata_temp.replace(metadata_path)
    finally:
        csv_temp.unlink(missing_ok=True)
        metadata_temp.unlink(missing_ok=True)
    return updated_metadata


def upload_dataset(data_directory: Path, name: str, csv_text: str) -> dict:
    if not isinstance(csv_text, str):
        raise ValueError("CSV content must be text")
    if len(csv_text.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("CSV must be UTF-8 text no larger than 4 MiB")
    return {"dataset": _save_dataset(data_directory, name, csv_text)}


def load_examples(data_directory: Path, examples_directory: Path) -> dict:
    datasets = {}
    for key in ("customers", "orders"):
        name = f"{key}.csv"
        example_id = uuid5(NAMESPACE_URL, f"warehouse-lab/join-workbench/{key}").hex
        csv_text = (examples_directory / name).read_text(encoding="utf-8")
        datasets[key] = _save_dataset(
            data_directory,
            name,
            csv_text,
            identifier=example_id,
        )
    return datasets


def _joined_result(data_directory: Path, payload: dict, *, include_rows: bool = True) -> dict:
    expected = {
        "left_dataset_id", "right_dataset_id", "key_pairs", "join_type", "suffixes",
        "output_columns",
    }
    if set(payload) - expected or not {"left_dataset_id", "right_dataset_id", "key_pairs"} <= set(payload):
        raise ValueError("Provide two dataset IDs and at least one key pair")
    if not isinstance(payload["left_dataset_id"], str) or not isinstance(payload["right_dataset_id"], str):
        raise ValueError("Dataset IDs must be text")
    if not isinstance(payload["key_pairs"], list):
        raise ValueError("Key pairs must be a list")
    join_type = payload.get("join_type", "inner")
    suffixes = payload.get("suffixes", {"left": "_left", "right": "_right"})
    if not isinstance(join_type, str) or not isinstance(suffixes, dict):
        raise ValueError("Join type and suffixes have invalid types")

    left = get_dataset(data_directory, payload["left_dataset_id"])
    right = get_dataset(data_directory, payload["right_dataset_id"])
    return preview_csv(
        left["csv_text"],
        right["csv_text"],
        left_name=left["dataset"]["name"],
        right_name=right["dataset"]["name"],
        key_pairs=payload["key_pairs"],
        join_type=join_type,
        suffixes=suffixes,
        output_columns=payload.get("output_columns"),
        preview_limit=100,
        include_rows=include_rows,
    )


def preview_join(data_directory: Path, payload: dict) -> dict:
    result = _joined_result(data_directory, payload, include_rows=False)
    return {
        "columns": result["columns"],
        "rows": result["preview_rows"],
        "preview_rows": result["preview_rows"],
        "stats": result["stats"],
        "expansion_examples": result["expansion_examples"],
        "unmatched_left_examples": result["unmatched_left_examples"],
        "unmatched_right_examples": result["unmatched_right_examples"],
        "key_pairs": result["key_pairs"],
        "output_key_pairs": result["output_key_pairs"],
        "suffixes": result["suffixes"],
        "join_type": result["join_type"],
        "selected_columns": result["selected_columns"],
        "sql": export_sql(result),
    }


def save_join(data_directory: Path, payload: dict) -> dict:
    allowed = {
        "left_dataset_id", "right_dataset_id", "key_pairs", "join_type", "suffixes", "name",
        "output_columns",
    }
    required = {"left_dataset_id", "right_dataset_id", "key_pairs", "name"}
    if set(payload) - allowed or not required <= set(payload):
        raise ValueError("Provide join settings and a name for the saved dataset")
    result = _joined_result(data_directory, {key: value for key, value in payload.items() if key != "name"})
    if not result["rows"]:
        raise ValueError("The join has no rows to save")
    dataset = _save_dataset(
        data_directory,
        payload["name"],
        export_csv(result),
    )
    return {"dataset": dataset}


def export_join_csv(data_directory: Path, payload: dict) -> str:
    return export_csv(_joined_result(data_directory, payload))


def export_join_sql(data_directory: Path, payload: dict) -> str:
    return export_sql(_joined_result(data_directory, payload, include_rows=False))


def execute_join(data_directory: Path, payload: dict) -> dict:
    """Execute the generated join SQL against the two uploaded CSV datasets.

    SQL is built from validated join settings; callers cannot submit SQL. The
    in-memory SQLite database is populated from the saved CSVs and switched to
    query-only mode before the SELECT runs.
    """
    result = _joined_result(data_directory, payload, include_rows=False)
    if result["stats"]["output_row_count"] > MAX_JOIN_ROWS:
        raise ValueError(f"关联结果超过 {MAX_JOIN_ROWS:,} 行执行上限")

    left = get_dataset(data_directory, payload["left_dataset_id"])
    right = get_dataset(data_directory, payload["right_dataset_id"])
    table_names = [
        _sqlite_table_name(left["dataset"]["name"]),
        _sqlite_table_name(right["dataset"]["name"]),
    ]
    if table_names[0].casefold() == table_names[1].casefold():
        raise ValueError("两份 CSV 的文件名去掉 .csv 后必须不同，才能执行 SQL")

    sources = [left, right]
    connection = sqlite3.connect(":memory:")
    try:
        for table_name, source in zip(table_names, sources):
            columns, rows = _read_csv(source["csv_text"], source["dataset"]["name"])
            folded = [column.casefold() for column in columns]
            if len(folded) != len(set(folded)):
                raise ValueError(
                    f"{source['dataset']['name']} 含有大小写不同但 SQLite 视为同名的字段，无法执行 SQL"
                )
            quoted_table = _quote_sqlite_identifier(table_name)
            quoted_columns = ", ".join(
                f"{_quote_sqlite_identifier(column)} TEXT" for column in columns
            )
            connection.execute(f"CREATE TABLE {quoted_table} ({quoted_columns})")
            if rows:
                placeholders = ", ".join("?" for _ in columns)
                insert = (
                    f"INSERT INTO {quoted_table} VALUES ({placeholders})"
                )
                connection.executemany(
                    insert,
                    [tuple(row[column] for column in columns) for row in rows],
                )

        connection.execute("PRAGMA query_only = ON")
        sql = export_sql(result)
        cursor = connection.execute(sql)
        columns = [description[0] for description in cursor.description or ()]
        rows = []
        row_count = 0
        for values in cursor:
            if row_count < 100:
                rows.append(dict(zip(columns, values)))
            row_count += 1
        if row_count != result["stats"]["output_row_count"]:
            raise ValueError(
                "SQL 执行结果行数与关联预览不一致，请检查当前 SQLite SQL 兼容性"
            )
        stats = dict(result["stats"])
        stats["output_row_count"] = row_count
        return {
            "columns": columns,
            "rows": rows,
            "stats": stats,
            "sql": sql,
            "truncated": row_count > len(rows),
        }
    finally:
        connection.close()


def _sqlite_table_name(dataset_name: str) -> str:
    return dataset_name[:-4] if dataset_name.lower().endswith(".csv") else dataset_name


def _quote_sqlite_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'
