#!/usr/bin/env bash
set -Eeuo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
CSV_PATH="$ROOT/examples/pivot-explorer/sales.csv"
TMP_ROOT=${TMPDIR:-/tmp}
mkdir -p "$TMP_ROOT"
TEMP_DIR=$(mktemp -d "$TMP_ROOT/model-preview-sql-export.XXXXXX")
SERVER_LOG="$TEMP_DIR/server.log"
SERVER_PID=

cleanup() {
  local exit_code=$?
  trap - EXIT
  if [[ -n "$SERVER_PID" ]]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  if [[ "$exit_code" -eq 0 ]]; then
    rm -rf "$TEMP_DIR"
  else
    printf 'SQL 导出冒烟失败，服务日志保留于：%s\n' "$SERVER_LOG" >&2
  fi
  exit "$exit_code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if ! command -v python3 >/dev/null 2>&1; then
  printf '缺少必需命令：python3\n' >&2
  exit 1
fi
if [[ ! -f "$CSV_PATH" ]]; then
  printf '找不到示例 CSV：%s\n' "$CSV_PATH" >&2
  exit 1
fi

cd "$ROOT"
WAREHOUSE_STUDIO_DATA="$TEMP_DIR/studio-data" \
  python3 -m warehouse_demo --serve --host 127.0.0.1 --port 0 \
  >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!

PORT=
for _ in $(seq 1 150); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    cat "$SERVER_LOG" >&2
    printf '看板服务意外退出\n' >&2
    exit 1
  fi
  PORT=$(sed -nE 's#.*http://127\.0\.0\.1:([0-9]+)/demo.*#\1#p' "$SERVER_LOG" | head -n 1)
  if [[ -n "$PORT" ]] && python3 - "$PORT" <<'PY' >/dev/null 2>&1
import sys
from urllib.request import urlopen

with urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=1) as response:
    if response.status != 200:
        raise RuntimeError("健康检查失败")
PY
  then
    break
  fi
  PORT=
  sleep 0.1
done
if [[ -z "$PORT" ]]; then
  cat "$SERVER_LOG" >&2
  printf '看板服务未能在 15 秒内启动\n' >&2
  exit 1
fi

python3 - "http://127.0.0.1:$PORT" "$CSV_PATH" <<'PY'
import csv
import io
import json
from pathlib import Path
import sqlite3
import sys
from urllib.request import Request, urlopen

base_url, csv_path = sys.argv[1:]
csv_text = Path(csv_path).read_text(encoding="utf-8")


def post_json(path, payload):
    request = Request(
        base_url + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


uploaded = post_json(
    "/api/demo/join/datasets",
    {"name": "sales.csv", "csv_text": csv_text},
)
dataset = uploaded.get("dataset")
if not isinstance(dataset, dict) or not isinstance(dataset.get("id"), str):
    raise AssertionError(f"CSV 上传未返回数据集编号：{uploaded!r}")

preview = post_json(
    "/api/demo/pivot/query",
    {
        "dataset_id": dataset["id"],
        "row": "Region",
        "column": "Month",
        "measure": "Sales",
        "aggregation": "sum",
        "filters": [{"column": "Channel", "operator": "eq", "value": "Online"}],
    },
)
sql = preview.get("sql")
if not isinstance(sql, str) or not sql.strip():
    raise AssertionError("透视预览没有返回可执行 SQL")

saved = post_json(
    "/api/demo/pivot/views",
    {
        "dataset_id": dataset["id"],
        "name": "Online sales",
        "definition": {
            "row": "Region",
            "column": "Month",
            "measure": "Sales",
            "aggregation": "sum",
            "filters": [{"column": "Channel", "operator": "eq", "value": "Online"}],
        },
    },
).get("view")
if not isinstance(saved, dict) or not isinstance(saved.get("id"), str):
    raise AssertionError(f"保存透视视图未返回编号：{saved!r}")
with urlopen(
    f"{base_url}/api/demo/pivot/views/{saved['id']}/export.sql", timeout=10
) as response:
    exported_sql = response.read().decode("utf-8")
    content_type = response.headers.get("Content-Type")
    content_disposition = response.headers.get("Content-Disposition")
if exported_sql != sql:
    raise AssertionError("保存视图 SQL 导出与本次查询 SQL 不一致")
if content_type != "text/plain; charset=utf-8" or 'filename="pivot-query.sql"' not in (content_disposition or ""):
    raise AssertionError(
        f"SQL 下载响应头不正确：{content_type!r}, {content_disposition!r}"
    )

connection = sqlite3.connect(":memory:")
try:
    reader = csv.DictReader(io.StringIO(csv_text))
    source_columns = reader.fieldnames
    if not source_columns:
        raise AssertionError("示例 CSV 没有字段")
    source_rows = list(reader)
    quote = lambda value: '"' + value.replace('"', '""') + '"'
    table_name = Path(csv_path).stem
    connection.execute(
        f"CREATE TABLE {quote(table_name)} "
        f"({', '.join(f'{quote(column)} TEXT' for column in source_columns)})"
    )
    column_list = ", ".join(quote(column) for column in source_columns)
    placeholders = ", ".join("?" for _ in source_columns)
    connection.executemany(
        f"INSERT INTO {quote(table_name)} ({column_list}) VALUES ({placeholders})",
        [tuple(row[column] for column in source_columns) for row in source_rows],
    )
    cursor = connection.execute(sql)
    sql_columns = [description[0] for description in cursor.description or ()]
    sql_rows = cursor.fetchall()
finally:
    connection.close()

categories = preview.get("columns")
if categories != ["2025-01", "2025-02"]:
    raise AssertionError(f"透视列与示例不符：{categories!r}")
if sql_columns != ["row", "column", "value"]:
    raise AssertionError(f"SQL 结果字段与预览不符：{sql_columns!r}")

expected_preview_rows = [
    {"row": "North", "values": {"2025-01": 120, "2025-02": 150}, "total": 270},
    {"row": "South", "values": {"2025-01": 80, "2025-02": 90}, "total": 170},
]
if preview.get("rows") != expected_preview_rows:
    raise AssertionError(f"API 预览结果与示例不符：{preview.get('rows')!r}")
if preview.get("totals") != {
    "values": {"2025-01": 200, "2025-02": 240},
    "total": 440,
} or preview.get("grand_total") != 440:
    raise AssertionError(f"API 预览总计与示例不符：{preview.get('totals')!r}")

sql_cells = {(row, column): value for row, column, value in sql_rows}
if len(sql_cells) != len(sql_rows):
    raise AssertionError("SQL 结果包含重复的行列分组")
preview_cells = {
    (row["row"], column): value
    for row in preview["rows"]
    for column, value in row["values"].items()
}
if sql_cells != preview_cells:
    raise AssertionError(f"SQL 分组与 API 预览不一致：{sql_cells!r} != {preview_cells!r}")

print("SQL 导出冒烟通过：查询与保存视图 SQL 下载一致且可由 SQLite 执行，分组结果与 API 预览一致。")
PY
