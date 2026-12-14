"""Saved CSV datasets and join operations for the offline warehouse lab."""
from __future__ import annotations

import json
import re
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from warehouse_modeling_agent.join_preview import export_csv, export_sql, preview_csv
from warehouse_modeling_agent.join_workbench.core import MAX_JOIN_ROWS, _read_csv
from warehouse_demo.sources import MAX_SOURCE_BYTES

_IDENTIFIER = re.compile(r"^[a-f0-9]{32}$")
_SQLITE_WHITESPACE = (
    "CHAR(9,10,11,12,13,28,29,30,31,32,133,160,5760,"
    "8192,8193,8194,8195,8196,8197,8198,8199,8200,8201,8202,"
    "8232,8233,8239,8287,12288)"
)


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
    connection = sqlite3.connect(":memory:")
    try:
        table_names = _populate_sqlite_sources(connection, (left, right))
        connection.execute("PRAGMA query_only = ON")
        sql = export_sql(result, left_table=table_names[0], right_table=table_names[1])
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


def analyze_join_fanout(data_directory: Path, payload: dict) -> dict:
    """Summarize how the selected numeric measure changes through a join."""
    allowed = {
        "left_dataset_id", "right_dataset_id", "key_pairs", "join_type", "suffixes",
        "output_columns", "measure_side", "measure_column", "measure",
    }
    if set(payload) - allowed:
        raise ValueError("关联扇出分析请求包含不支持的字段")

    if "measure" in payload:
        if "measure_side" in payload or "measure_column" in payload:
            raise ValueError("数值字段请使用 measure 或 measure_side 和 measure_column")
        measure = payload["measure"]
        if not isinstance(measure, dict) or set(measure) != {"side", "column"}:
            raise ValueError("measure 需要包含来源表 side 和字段 column")
        measure_side, measure_column = measure["side"], measure["column"]
    else:
        measure_side = payload.get("measure_side")
        measure_column = payload.get("measure_column")
    if measure_side not in {"left", "right"}:
        raise ValueError("数值字段来源必须是 left 或 right")
    if not isinstance(measure_column, str) or not measure_column:
        raise ValueError("请选择一个数值字段")

    join_payload = {
        key: value for key, value in payload.items()
        if key in {
            "left_dataset_id", "right_dataset_id", "key_pairs", "join_type", "suffixes",
            "output_columns",
        }
    }
    result = _joined_result(data_directory, join_payload, include_rows=False)
    measure_payload = {
        **join_payload,
        "output_columns": [{"side": measure_side, "column": measure_column}],
    }
    measure_result = _joined_result(data_directory, measure_payload, include_rows=False)
    selected_measure = measure_result["selected_columns"][0]["column"]

    left = get_dataset(data_directory, join_payload["left_dataset_id"])
    right = get_dataset(data_directory, join_payload["right_dataset_id"])
    measure_source = left if measure_side == "left" else right
    _, measure_rows = _read_csv(measure_source["csv_text"], measure_source["dataset"]["name"])
    if not _is_numeric_column(measure_column, measure_rows):
        raise ValueError("所选字段必须是数值字段")

    connection = sqlite3.connect(":memory:")
    try:
        table_names = _populate_sqlite_sources(connection, (left, right))
        left_table, right_table = table_names
        key_pairs = result["key_pairs"]
        key_expressions_left = [
            _sqlite_key_expression("l", pair["left"]) for pair in key_pairs
        ]
        key_expressions_right = [
            _sqlite_key_expression("r", pair["right"]) for pair in key_pairs
        ]
        key_aliases = [f"key_{index}" for index in range(len(key_pairs))]
        quoted_aliases = [_quote_sqlite_identifier(alias) for alias in key_aliases]
        right_group = _fanout_group_query(
            right_table,
            "r",
            key_expressions_right,
            quoted_aliases,
            count_alias="right_count",
            measure=measure_column if measure_side == "right" else None,
            measure_alias="right_measure",
        )
        join_conditions = " AND ".join(
            f"{left_expression} = {right_expression}"
            for left_expression, right_expression in zip(
                key_expressions_left, key_expressions_right
            )
        )
        join_keyword = "LEFT JOIN" if result["join_type"] == "left" else "INNER JOIN"
        measure_alias = "l" if measure_side == "left" else "r"
        measure_expression = _sqlite_measure_expression(measure_alias, measure_column)
        verification_sql = (
            "SELECT COUNT(*) AS joined_row_count, "
            f"SUM({measure_expression}) AS joined_sum\n"
            f"FROM {_quote_sqlite_identifier(left_table)} AS l\n"
            f"{join_keyword} {_quote_sqlite_identifier(right_table)} AS r\n"
            f"  ON {join_conditions};"
        )

        connection.execute("PRAGMA query_only = ON")
        joined_row_count, joined_sum = connection.execute(verification_sql).fetchone()
        if joined_row_count != result["stats"]["output_row_count"]:
            raise ValueError("扇出分析行数与关联预览不一致，请检查 SQLite SQL 兼容性")

        left_row_count, left_sum = _source_measure_totals(
            connection, left_table, measure_column if measure_side == "left" else None
        )
        right_row_count, right_sum = _source_measure_totals(
            connection, right_table, measure_column if measure_side == "right" else None
        )
        distribution = _match_count_distribution(
            connection,
            left_table,
            right_group,
            key_expressions_left,
            quoted_aliases,
        )
        duplicate_keys = _duplicate_key_summary(
            connection,
            left_table,
            right_table,
            key_pairs,
            key_expressions_left,
            key_expressions_right,
            quoted_aliases,
        )
        return {
            "left": {"row_count": left_row_count, "sum": left_sum},
            "right": {"row_count": right_row_count, "sum": right_sum},
            "joined": {"row_count": joined_row_count, "sum": joined_sum},
            "match_count_distribution": distribution,
            "duplicate_keys": duplicate_keys,
            "verification_sql": verification_sql,
        }
    finally:
        connection.close()


def _sqlite_table_name(dataset_name: str) -> str:
    return dataset_name[:-4] if dataset_name.lower().endswith(".csv") else dataset_name


def _quote_sqlite_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _populate_sqlite_sources(connection: sqlite3.Connection, sources: tuple[dict, dict]) -> tuple[str, str]:
    table_names = []
    for index, source in enumerate(sources, start=1):
        dataset = source["dataset"]
        base_name = _sqlite_table_name(dataset["name"])
        table_name = base_name
        while table_name in table_names:
            table_name = f"{base_name}_{index}"
            index += 1
        columns = dataset["columns"]
        quoted_table = _quote_sqlite_identifier(table_name)
        column_definitions = ", ".join(
            f"{_quote_sqlite_identifier(column)} TEXT" for column in columns
        )
        connection.execute(f"CREATE TABLE {quoted_table} ({column_definitions})")
        _, rows = _read_csv(source["csv_text"], dataset["name"])
        placeholders = ", ".join("?" for _ in columns)
        column_names = ", ".join(_quote_sqlite_identifier(column) for column in columns)
        connection.executemany(
            f"INSERT INTO {quoted_table} ({column_names}) VALUES ({placeholders})",
            [tuple(row[column] for column in columns) for row in rows],
        )
        table_names.append(table_name)
    return tuple(table_names)


def _sqlite_key_expression(alias: str, column: str) -> str:
    value = f"{alias}.{_quote_sqlite_identifier(column)}"
    trimmed = f"TRIM(CAST({value} AS TEXT), {_SQLITE_WHITESPACE})"
    return f"NULLIF({trimmed}, '')"


def _sqlite_measure_expression(alias: str, column: str) -> str:
    value = f"{alias}.{_quote_sqlite_identifier(column)}"
    nonblank = f"NULLIF(TRIM(CAST({value} AS TEXT)), '')"
    return f"CAST({nonblank} AS NUMERIC)"


def _is_numeric_column(column: str, rows: list[dict[str, str]]) -> bool:
    has_value = False
    for row in rows:
        value = row[column].strip()
        if not value:
            continue
        try:
            Decimal(value)
        except InvalidOperation:
            return False
        has_value = True
    return has_value


def _fanout_group_query(
    table_name: str,
    table_alias: str,
    key_expressions: list[str],
    key_aliases: list[str],
    *,
    count_alias: str,
    measure: str | None,
    measure_alias: str,
) -> str:
    projections = [
        f"{expression} AS {alias}"
        for expression, alias in zip(key_expressions, key_aliases)
    ]
    projections.append(f"COUNT(*) AS {_quote_sqlite_identifier(count_alias)}")
    if measure is not None:
        projections.append(
            f"SUM({_sqlite_measure_expression(table_alias, measure)}) "
            f"AS {_quote_sqlite_identifier(measure_alias)}"
        )
    valid_key = " AND ".join(f"{expression} IS NOT NULL" for expression in key_expressions)
    group_by = ", ".join(key_expressions)
    return (
        f"SELECT {', '.join(projections)}\n"
        f"FROM {_quote_sqlite_identifier(table_name)} AS {table_alias}\n"
        f"WHERE {valid_key}\n"
        f"GROUP BY {group_by}"
    )


def _source_measure_totals(
    connection: sqlite3.Connection, table_name: str, measure: str | None
) -> tuple[int, int | float | None]:
    sum_expression = "NULL" if measure is None else f"SUM({_sqlite_measure_expression('source', measure)})"
    row_count, total = connection.execute(
        f"SELECT COUNT(*), {sum_expression} "
        f"FROM {_quote_sqlite_identifier(table_name)} AS source"
    ).fetchone()
    return row_count, total


def _match_count_distribution(
    connection: sqlite3.Connection,
    left_table: str,
    right_group: str,
    key_expressions_left: list[str],
    key_aliases: list[str],
) -> list[dict[str, int]]:
    conditions = " AND ".join(
        f"{left_expression} = rg.{alias}"
        for left_expression, alias in zip(key_expressions_left, key_aliases)
    )
    query = (
        "SELECT COALESCE(rg.\"right_count\", 0) AS matches, COUNT(*) AS left_rows\n"
        f"FROM {_quote_sqlite_identifier(left_table)} AS l\n"
        f"LEFT JOIN ({right_group}) AS rg ON {conditions}\n"
        "GROUP BY matches ORDER BY matches"
    )
    return [
        {"matches": matches, "left_rows": left_rows}
        for matches, left_rows in connection.execute(query)
    ]


def _expression_column(expression: str) -> str:
    match = re.fullmatch(r'l\."((?:[^"]|"")+)"', expression)
    if not match:
        raise ValueError("关联字段表达式无效")
    return match.group(1).replace('""', '"')


def _duplicate_key_summary(
    connection: sqlite3.Connection,
    left_table: str,
    right_table: str,
    key_pairs: list[dict[str, str]],
    key_expressions_left: list[str],
    key_expressions_right: list[str],
    key_aliases: list[str],
) -> list[dict]:
    left_group = _fanout_group_query(
        left_table,
        "l",
        key_expressions_left,
        key_aliases,
        count_alias="left_count",
        measure=None,
        measure_alias="left_measure",
    )
    right_group = _fanout_group_query(
        right_table,
        "r",
        key_expressions_right,
        key_aliases,
        count_alias="right_count",
        measure=None,
        measure_alias="right_measure",
    )
    conditions = " AND ".join(
        f"lg.{alias} = rg.{alias}" for alias in key_aliases
    )
    selected_keys = ", ".join(f"lg.{alias}" for alias in key_aliases)
    grouped = connection.execute(
        "WITH left_groups AS (" + left_group + "), right_groups AS (" + right_group + ")\n"
        f"SELECT {selected_keys}, lg.\"left_count\", rg.\"right_count\", "
        "lg.\"left_count\" * rg.\"right_count\" AS output_rows\n"
        "FROM left_groups AS lg INNER JOIN right_groups AS rg ON " + conditions + "\n"
        "WHERE lg.\"left_count\" > 1 OR rg.\"right_count\" > 1\n"
        "ORDER BY output_rows DESC LIMIT 100"
    )
    summaries = []
    for values in grouped:
        key_values = values[:len(key_pairs)]
        left_count, right_count, output_rows = values[len(key_pairs):]
        summaries.append({
            "key": {pair["left"]: value for pair, value in zip(key_pairs, key_values)},
            "left_count": left_count,
            "right_count": right_count,
            "output_rows": output_rows,
        })
    return summaries
