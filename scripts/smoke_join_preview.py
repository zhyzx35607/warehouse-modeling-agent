"""通过真实 HTTP 入口冒烟验证 CSV 关联、导出和 SQLite SQL。"""
from __future__ import annotations

import csv
from collections import Counter
from contextlib import closing
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _build_dashboard() -> str:
    dashboard = ROOT / "dashboard"
    dist_index = dashboard / "dist" / "index.html"
    sources = [dashboard / "index.html", dashboard / "vite.config.js"]
    sources.extend(path for path in (dashboard / "src").rglob("*") if path.is_file())
    if dist_index.exists() and all(path.stat().st_mtime_ns <= dist_index.stat().st_mtime_ns for path in sources):
        return dist_index.read_text(encoding="utf-8")

    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("构建网页冒烟需要 Node.js 与 npm")
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True)
    build_environment = os.environ.copy()
    build_environment["NODE_OPTIONS"] = "--max-old-space-size=2048"
    subprocess.run([npm, "run", "build"], cwd=dashboard, env=build_environment, check=True)
    return dist_index.read_text(encoding="utf-8")


def _csv_rows(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    rows = list(reader)
    return reader.fieldnames or [], rows


def _materialize_source_database(customers: str, orders: str, root: Path) -> tuple[Path, str]:
    """将两份源 CSV 通过仓库 profiler/materializer 落为可审计只读 run。"""
    from warehouse_demo.schema_profiler import materialize_sqlite, profile_csv

    dataset = profile_csv({"customers": customers, "orders": orders})
    tables = []
    for name in ("customers", "orders"):
        profile = next(table for table in dataset.profile["tables"] if table["name"] == name)
        columns = [
            {key: column[key] for key in ("name", "type", "precision", "scale", "max_length", "unit") if key in column}
            for column in profile["columns"]
        ]
        tables.append({"name": name, "layer": "ODS", "source": name, "columns": columns, "primary_key": []})
    run_id = "join-preview-smoke"
    run_directory = root / ".demo-data" / run_id
    run_directory.mkdir(parents=True)
    materialize_sqlite(dataset, {"tables": tables, "relationships": []}, run_directory / "warehouse.sqlite")
    return run_directory, run_id


def main() -> None:
    page_html = _build_dashboard()
    bundles = list((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
    assert bundles, "看板构建后没有 JavaScript 资源"
    bundle = "\n".join(path.read_text(encoding="utf-8") for path in bundles)
    assert all(
        route in bundle
        for route in (
            "/api/demo/join/datasets",
            "/api/demo/join/preview",
            "/api/demo/join/execute",
            "/api/demo/join/export/csv",
            "/api/demo/join/export/sql",
        )
    ), "看板构建产物缺少关联预览或导出入口"

    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    examples = ROOT / "examples" / "join-workbench"
    customers = (examples / "customers.csv").read_text(encoding="utf-8")
    orders = (examples / "orders.csv").read_text(encoding="utf-8")
    artifacts = ROOT / ".demo-data" / "join-preview-smoke-artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "customers.csv").write_text(customers, encoding="utf-8")
    (artifacts / "orders.csv").write_text(orders, encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix=".join-preview-smoke-", dir=ROOT) as workspace:
        os.environ["WAREHOUSE_STUDIO_DATA"] = workspace
        from warehouse_demo import history, server as module

        _materialize_source_database(customers, orders, Path(workspace))
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{httpd.server_port}"

        def call(path: str, payload: dict | None = None) -> tuple[bytes, object]:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            request = Request(base + path, data=data, headers={"Content-Type": "application/json"})
            try:
                response = urlopen(request, timeout=15)
            except HTTPError as error:
                response = error
            with response:
                body = response.read()
                assert response.code == 200, (path, response.code, body[:500])
                return body, response.headers

        try:
            page, _ = call("/join-datasets")
            assert b"app" in page.lower(), "关联页面未返回应用 HTML"
            assert b'<div id="app">' in page and '<div id="app">' in page_html
            script_match = re.search(rb'<script[^>]+src="([^"]+\.js)"', page)
            assert script_match, "关联页面未引用构建后的应用脚本"
            served_bundle = call(script_match.group(1).decode("ascii"))[0]
            join_chunk = re.search(rb"JoinDatasets-[A-Za-z0-9_-]+\.js", served_bundle)
            assert join_chunk, "应用入口脚本未加载关联页面组件"
            served_join_chunk = call("/assets/" + join_chunk.group().decode("ascii"))[0]
            assert all(
                route.encode("ascii") in served_join_chunk
                for route in (
                    "/api/demo/join/datasets",
                    "/api/demo/join/preview",
                    "/api/demo/join/execute",
                    "/api/demo/join/export/csv",
                    "/api/demo/join/export/sql",
                )
            ), "关联页面实际加载的脚本缺少上传、预览或导出入口"

            left_body, _ = call("/api/demo/join/datasets", {"name": "customers.csv", "csv_text": customers})
            right_body, _ = call("/api/demo/join/datasets", {"name": "orders.csv", "csv_text": orders})
            left = json.loads(left_body)["dataset"]
            right = json.loads(right_body)["dataset"]
            settings = {
                "left_dataset_id": left["id"],
                "right_dataset_id": right["id"],
                "suffixes": {"left": "_customer", "right": "_order"},
                "output_columns": [
                    {"side": "left", "column": "customer_id"},
                    {"side": "right", "column": "order_id"},
                    {"side": "right", "column": "amount_cents"},
                ],
            }
            composite_keys = [
                {"left": "tenant_id", "right": "tenant_id"},
                {"left": "customer_id", "right": "customer_id"},
            ]
            single_keys = [{"left": "customer_id", "right": "customer_id"}]
            expected_common = {
                "left_row_count": 7,
                "right_row_count": 8,
                "matched_left_rows": 4,
                "unmatched_left_rows": 3,
                "matched_right_rows": 6,
                "unmatched_right_rows": 2,
                "many_to_many_key_groups": 1,
                "missing_left_key_rows": 1,
                "missing_right_key_rows": 1,
            }
            scenarios = (
                ("composite left", composite_keys, "left", 11,
                 {"tenant_id": "north", "customer_id": "1002"}, 2, 2, 4),
                ("composite inner", composite_keys, "inner", 8,
                 {"tenant_id": "north", "customer_id": "1002"}, 2, 2, 4),
                ("single left", single_keys, "left", 19,
                 {"customer_id": "1002"}, 3, 5, 15),
                ("single inner", single_keys, "inner", 16,
                 {"customer_id": "1002"}, 3, 5, 15),
            )

            # 通过网页 API 预览和导出四种连接；SQL 结果顺序不固定，按行多重集合核对。
            for label, key_pairs, join_type, output_count, expansion_key, left_count, right_count, expansion_rows in scenarios:
                payload = {**settings, "key_pairs": key_pairs, "join_type": join_type}
                preview = json.loads(call("/api/demo/join/preview", payload)[0])
                stats = preview["stats"]
                expected_stats = {**expected_common, "output_row_count": output_count}
                assert {key: stats[key] for key in expected_stats} == expected_stats, (label, stats)
                assert any(
                    item["values"]["customer_id"] == "" for item in preview["unmatched_left_examples"]
                ), (label, preview["unmatched_left_examples"])
                assert any(
                    item["values"]["customer_id"] == "" for item in preview["unmatched_right_examples"]
                ), (label, preview["unmatched_right_examples"])

                expansion = next(example for example in preview["expansion_examples"] if example["key"] == expansion_key)
                assert (
                    expansion["left_count"],
                    expansion["right_count"],
                    expansion["output_row_count"],
                ) == (left_count, right_count, expansion_rows), (label, expansion)

                csv_body, csv_headers = call("/api/demo/join/export/csv", payload)
                sql_body, sql_headers = call("/api/demo/join/export/sql", payload)
                execution = json.loads(call("/api/demo/join/execute", payload)[0])
                assert csv_headers.get_content_type() == "text/csv"
                assert sql_headers.get_content_type() == "text/plain"
                csv_columns, csv_result = _csv_rows(csv_body.decode("utf-8"))
                sql = sql_body.decode("utf-8")
                assert len(csv_result) == output_count and sql.endswith(";"), label
                artifact_prefix = label.replace(" ", "-")
                (artifacts / f"{artifact_prefix}.csv").write_bytes(csv_body)
                (artifacts / f"{artifact_prefix}.sql").write_text(sql, encoding="utf-8")
                (artifacts / f"{artifact_prefix}-preview.json").write_text(
                    json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                assert csv_columns == ["customer_id_customer", "order_id", "amount_cents"], (label, csv_columns)
                assert execution["sql"] == sql, label
                assert execution["columns"] == csv_columns, label
                assert execution["stats"]["output_row_count"] == output_count, label
                assert not execution["truncated"] and len(execution["rows"]) == output_count, label
                executed_rows = Counter(
                    tuple("" if row[column] is None else str(row[column]) for column in csv_columns)
                    for row in execution["rows"]
                )
                downloaded_rows = Counter(
                    tuple(row[column] for column in csv_columns)
                    for row in csv_result
                )
                assert executed_rows == downloaded_rows, (label, execution)

                # 通过仓库现有只读 SQLite 查询入口执行 SQL，核对完整列顺序和结果行。
                with closing(history.readonly_database(Path(workspace), "join-preview-smoke")) as database:
                    cursor = database.execute(sql)
                    sql_columns = [item[0] for item in cursor.description]
                    sql_rows = [dict(zip(sql_columns, row)) for row in cursor.fetchall()]
                normalized_sql = Counter(
                    tuple("" if row[column] is None else str(row[column]) for column in sql_columns)
                    for row in sql_rows
                )
                normalized_csv = Counter(
                    tuple(row[column] for column in csv_columns)
                    for row in csv_result
                )
                assert sql_columns == csv_columns, label
                assert normalized_sql == normalized_csv, label
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print(f"PASS: HTTP 上传、复合/单键 left/inner、空值与未匹配明细、重复键 SQL/CSV 对账。产物保存在 {artifacts.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
