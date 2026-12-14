#!/usr/bin/env bash
set -euo pipefail

temporary_root="${TMPDIR:-/tmp}"
workspace="$(mktemp -d "${temporary_root%/}/warehouse-join-fanout.XXXXXX")"
script_directory="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cleanup() {
  rm -rf -- "$workspace"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

export SMOKE_WORKSPACE="$workspace"
export SMOKE_REPO_ROOT="$(dirname -- "$script_directory")"
export PYTHONDONTWRITEBYTECODE=1

python - <<'PY'
from __future__ import annotations

import csv
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
from contextlib import closing
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(os.environ["SMOKE_REPO_ROOT"])
sys.path.insert(0, str(ROOT))

workspace = Path(os.environ["SMOKE_WORKSPACE"])
data_directory = workspace / "app-data"
data_directory.mkdir()
os.environ["WAREHOUSE_STUDIO_DATA"] = str(data_directory)

orders_csv = "订单号,金额\nA,100\nB,50\n"
multi_details_csv = "订单号,明细项\nA,a-1\nA,a-2\nB,b-1\n"
unique_details_csv = "订单号,明细项\nA,a-1\nB,b-1\n"

from warehouse_demo import server

httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
worker = threading.Thread(target=httpd.serve_forever, daemon=True)
worker.start()
base_url = f"http://127.0.0.1:{httpd.server_port}"


def request_json(path: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base_url + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        body = response.read()
        assert response.status == 200, (path, response.status, body[:500])
        return json.loads(body)


def upload_dataset(name: str, csv_text: str, expected_rows: int, expected_columns: list[str]) -> dict:
    uploaded = request_json(
        "/api/demo/join/datasets",
        {"name": name, "csv_text": csv_text},
    )["dataset"]
    assert uploaded["row_count"] == expected_rows, uploaded
    assert uploaded["columns"] == expected_columns, uploaded
    saved = request_json(f"/api/demo/join/datasets/{uploaded['id']}")
    assert saved["csv_text"] == csv_text, (name, saved.get("csv_text"))
    assert saved["dataset"]["id"] == uploaded["id"]
    return uploaded


def decimal_sum(rows: list[dict], column: str) -> Decimal:
    return sum((Decimal(str(row[column])) for row in rows), Decimal(0))


def assert_fanout_summary(
    result: dict,
    left_rows: int,
    right_rows: int,
    joined_rows: int,
    left_total: int,
    joined_total: int,
) -> None:
    assert result["left"]["row_count"] == left_rows, result
    assert Decimal(str(result["left"]["sum"])) == Decimal(left_total), result
    assert result["right"]["row_count"] == right_rows, result
    assert result["right"]["sum"] is None, result
    assert result["joined"]["row_count"] == joined_rows, result
    assert Decimal(str(result["joined"]["sum"])) == Decimal(joined_total), result


def assert_distribution(result: dict, expected: dict[int, int]) -> None:
    actual = {entry["matches"]: entry["left_rows"] for entry in result["match_count_distribution"]}
    assert actual == expected, result["match_count_distribution"]


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def run_verification_sql(sql: str, sources: list[tuple[str, str]]) -> dict:
    assert isinstance(sql, str) and sql.strip(), sql
    assert sql.lstrip().lower().startswith(("select", "with")), sql
    database_path = workspace / "verification.sqlite"
    database_path.unlink(missing_ok=True)
    with closing(sqlite3.connect(database_path)) as database:
        for name, csv_text in sources:
            table_name = name[:-4] if name.lower().endswith(".csv") else name
            reader = csv.DictReader(io.StringIO(csv_text, newline=""))
            columns = reader.fieldnames or []
            rows = list(reader)
            assert columns, name
            quoted_table = quote_identifier(table_name)
            quoted_columns = ", ".join(f"{quote_identifier(column)} TEXT" for column in columns)
            database.execute(f"CREATE TABLE {quoted_table} ({quoted_columns})")
            placeholders = ", ".join("?" for _ in columns)
            database.executemany(
                f"INSERT INTO {quoted_table} VALUES ({placeholders})",
                [tuple(row[column] for column in columns) for row in rows],
            )

        database.execute("PRAGMA query_only = ON")
        cursor = database.execute(sql)
        output_columns = [description[0] for description in cursor.description or ()]
        output_rows = [dict(zip(output_columns, values)) for values in cursor.fetchall()]
    assert output_columns == ["joined_row_count", "joined_sum"], (sql, output_columns)
    assert len(output_rows) == 1, (sql, output_rows)
    return output_rows[0]


def assert_sql_aggregate(result: dict, rows: int, total: int) -> None:
    assert result["joined_row_count"] == rows, result
    assert Decimal(str(result["joined_sum"])) == Decimal(total), result


try:
    orders = upload_dataset("orders.csv", orders_csv, 2, ["订单号", "金额"])
    multi_details = upload_dataset("line_items.csv", multi_details_csv, 3, ["订单号", "明细项"])
    unique_details = upload_dataset("unique_items.csv", unique_details_csv, 2, ["订单号", "明细项"])
    key_pairs = [{"left": "订单号", "right": "订单号"}]

    multi_payload = {
        "left_dataset_id": orders["id"],
        "right_dataset_id": multi_details["id"],
        "key_pairs": key_pairs,
        "join_type": "inner",
        "measure_side": "left",
        "measure_column": "金额",
    }
    multi = request_json("/api/demo/join/fanout", multi_payload)
    assert_fanout_summary(
        multi,
        left_rows=2,
        right_rows=3,
        joined_rows=3,
        left_total=150,
        joined_total=250,
    )
    assert_distribution(multi, {1: 1, 2: 1})
    assert len(multi["duplicate_keys"]) == 1, multi["duplicate_keys"]
    duplicate = multi["duplicate_keys"][0]
    assert duplicate == {
        "key": {"订单号": "A"},
        "left_count": 1,
        "right_count": 2,
        "output_rows": 2,
    }, duplicate
    multi_sql_result = run_verification_sql(
        multi["verification_sql"],
        [("orders.csv", orders_csv), ("line_items.csv", multi_details_csv)],
    )
    assert_sql_aggregate(multi_sql_result, rows=3, total=250)

    multi_execution = request_json("/api/demo/join/execute", {
        "left_dataset_id": orders["id"],
        "right_dataset_id": multi_details["id"],
        "key_pairs": key_pairs,
        "join_type": "inner",
    })
    assert multi_execution["stats"]["output_row_count"] == 3, multi_execution
    assert len(multi_execution["rows"]) == 3 and not multi_execution["truncated"], multi_execution
    assert decimal_sum(multi_execution["rows"], "金额") == Decimal(250), multi_execution["rows"]
    assert multi_execution["sql"].lstrip().lower().startswith("select"), multi_execution["sql"]
    assert all("订单号_left" in row for row in multi_execution["rows"]), multi_execution["rows"]
    duplicated_order_total = decimal_sum(
        [row for row in multi_execution["rows"] if row["订单号_left"] == "A"],
        "金额",
    )
    assert duplicated_order_total == Decimal(200), multi_execution["rows"]

    unique_payload = {
        **multi_payload,
        "right_dataset_id": unique_details["id"],
    }
    unique = request_json("/api/demo/join/fanout", unique_payload)
    assert_fanout_summary(
        unique,
        left_rows=2,
        right_rows=2,
        joined_rows=2,
        left_total=150,
        joined_total=150,
    )
    assert_distribution(unique, {1: 2})
    assert unique["duplicate_keys"] == [], unique["duplicate_keys"]
    unique_sql_result = run_verification_sql(
        unique["verification_sql"],
        [("orders.csv", orders_csv), ("unique_items.csv", unique_details_csv)],
    )
    assert_sql_aggregate(unique_sql_result, rows=2, total=150)

    unique_execution = request_json("/api/demo/join/execute", {
        "left_dataset_id": orders["id"],
        "right_dataset_id": unique_details["id"],
        "key_pairs": key_pairs,
        "join_type": "inner",
    })
    assert unique_execution["stats"]["output_row_count"] == 2, unique_execution
    assert len(unique_execution["rows"]) == 2 and not unique_execution["truncated"], unique_execution
    assert decimal_sum(unique_execution["rows"], "金额") == Decimal(150), unique_execution["rows"]
    assert unique_execution["sql"].lstrip().lower().startswith("select"), unique_execution["sql"]
finally:
    httpd.shutdown()
    httpd.server_close()
    worker.join(timeout=5)

print("SMOKE 关联扇出诊断:")
print("  一对多场景: 订单表 2 行/金额 150 → 关联结果 3 行/金额 250")
print(f"  重复键定位: A (左侧 {duplicate['left_count']} 条，右侧 {duplicate['right_count']} 条，展开 {duplicate['output_rows']} 行；金额 100 → {duplicated_order_total})")
print("  只读 SQLite 核实 SQL:")
for line in multi["verification_sql"].strip().splitlines():
    print(f"    {line}")
print(f"  核实结果: joined_row_count={multi_sql_result['joined_row_count']}, joined_sum={multi_sql_result['joined_sum']}")
print("  唯一键场景断言: 匹配倍数 {1: 2}，重复键 []，金额 150 → 150")
print(f"  唯一键只读 SQL 结果: joined_row_count={unique_sql_result['joined_row_count']}, joined_sum={unique_sql_result['joined_sum']}")
print("PASS: HTTP CSV uploads, fanout analysis, read-only verification SQL, and SQLite join totals")
PY
