"""通过真实 HTTP 入口冒烟验证 CSV 关联、导出和 SQLite SQL。"""
from __future__ import annotations

import csv
from contextlib import closing
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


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
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    examples = ROOT / "examples" / "join-workbench"
    customers = (examples / "customers.csv").read_text(encoding="utf-8")
    orders = (examples / "orders.csv").read_text(encoding="utf-8")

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

            left_body, _ = call("/api/demo/join/datasets", {"name": "customers.csv", "csv_text": customers})
            right_body, _ = call("/api/demo/join/datasets", {"name": "orders.csv", "csv_text": orders})
            left = json.loads(left_body)["dataset"]
            right = json.loads(right_body)["dataset"]
            settings = {
                "left_dataset_id": left["id"],
                "right_dataset_id": right["id"],
                "suffixes": {"left": "_customer", "right": "_order"},
            }
            composite_keys = [
                {"left": "tenant_id", "right": "tenant_id"},
                {"left": "customer_id", "right": "customer_id"},
            ]
            single_keys = [{"left": "customer_id", "right": "customer_id"}]
            expected_common = {
                "left_row_count": 6,
                "right_row_count": 7,
                "matched_left_rows": 4,
                "unmatched_left_rows": 2,
                "matched_right_rows": 6,
                "unmatched_right_rows": 1,
                "many_to_many_key_groups": 1,
            }
            scenarios = (
                ("composite left", composite_keys, "left", 10,
                 {"tenant_id": "north", "customer_id": "1002"}, 2, 2, 4),
                ("composite inner", composite_keys, "inner", 8,
                 {"tenant_id": "north", "customer_id": "1002"}, 2, 2, 4),
                ("single left", single_keys, "left", 18,
                 {"customer_id": "1002"}, 3, 5, 15),
                ("single inner", single_keys, "inner", 16,
                 {"customer_id": "1002"}, 3, 5, 15),
            )

            # 通过网页 API 预览和导出四种连接；完整 CSV 与查询引擎执行 SQL 应逐行一致。
            for label, key_pairs, join_type, output_count, expansion_key, left_count, right_count, expansion_rows in scenarios:
                payload = {**settings, "key_pairs": key_pairs, "join_type": join_type}
                preview = json.loads(call("/api/demo/join/preview", payload)[0])
                stats = preview["stats"]
                expected_stats = {**expected_common, "output_row_count": output_count}
                assert {key: stats[key] for key in expected_stats} == expected_stats, (label, stats)

                expansion = next(example for example in preview["expansion_examples"] if example["key"] == expansion_key)
                assert (
                    expansion["left_count"],
                    expansion["right_count"],
                    expansion["output_row_count"],
                ) == (left_count, right_count, expansion_rows), (label, expansion)

                csv_body, csv_headers = call("/api/demo/join/export/csv", payload)
                sql_body, sql_headers = call("/api/demo/join/export/sql", payload)
                assert csv_headers.get_content_type() == "text/csv"
                assert sql_headers.get_content_type() == "text/plain"
                csv_columns, csv_result = _csv_rows(csv_body.decode("utf-8"))
                sql = sql_body.decode("utf-8")
                assert len(csv_result) == output_count and sql.endswith(";"), label

                # 在仓库现有只读历史数据库执行导出的 SQL，核对完整列顺序和行顺序。
                with closing(history.readonly_database(Path(workspace), "join-preview-smoke")) as database:
                    cursor = database.execute(sql)
                    sql_columns = [item[0] for item in cursor.description]
                    sql_rows = [dict(zip(sql_columns, row)) for row in cursor.fetchall()]
                normalized_sql = [
                    {key: "" if value is None else str(value) for key, value in row.items()}
                    for row in sql_rows
                ]
                assert sql_columns == csv_columns, label
                assert normalized_sql == csv_result, label
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print("PASS: HTTP CSV 上传、单/复合键 left/inner 连接、未匹配数、重复键展开及完整 CSV/SQLite SQL 结果一致")


if __name__ == "__main__":
    main()
