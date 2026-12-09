"""通过真实 HTTP 流程验证已导入 CSV 的 dbt SQL 模型预览。"""
from __future__ import annotations

import csv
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
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    csv_text = (
        "order_id,product_id,quantity,unit_price\n"
        "1001,1,2,125.50\n"
        "1002,2,1,80.00\n"
        "1003,1,3,125.50\n"
    )

    with tempfile.TemporaryDirectory(prefix=".sql-preview-smoke-", dir=ROOT) as data_directory:
        os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
        from warehouse_demo import server as module

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{httpd.server_port}"

        def call(
            path: str,
            payload: dict | None = None,
            *,
            expected_status: int = 200,
        ) -> tuple[bytes, object]:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            request = Request(
                base + path,
                data=body,
                headers={"Content-Type": "application/json"},
            )
            try:
                response = urlopen(request, timeout=15)
            except HTTPError as error:
                response = error
            with response:
                response_body = response.read()
                assert response.code == expected_status, (path, response.code, response_body[:500])
                return response_body, response.headers

        try:
            page, _ = call("/dbt-scaffold")
            assert b'<div id="app">' in page

            assets = ROOT / "dashboard" / "dist" / "assets"
            bundles = list(assets.glob("*.js"))
            assert bundles, "请先运行 npm --prefix dashboard run build"
            bundle = "\n".join(path.read_text(encoding="utf-8") for path in bundles)
            assert all(label in bundle for label in ("运行 SQL 预览", "重新运行预览", "下载结果 CSV"))

            dataset = json.loads(call("/api/demo/join/datasets", {
                "name": "orders.csv",
                "csv_text": csv_text,
            })[0])["dataset"]
            dataset_id = dataset["id"]
            assert dataset["row_count"] == 3

            dictionary = json.loads(call(f"/api/demo/data-dictionary/{dataset_id}")[0])
            fields = {field["column"]: field for field in dictionary["fields"]}
            model = {
                "model_name": "stg_orders_preview",
                "fields": [
                    {"column": "order_id", "data_type": "integer", "description": "订单编号"},
                    {"column": "product_id", "data_type": "integer", "description": "商品编号"},
                    {"column": "quantity", "data_type": "integer", "description": "购买数量"},
                    {"column": "unit_price", "data_type": "number", "description": "单价"},
                ],
                "primary_keys": ["order_id"],
            }
            assert set(field["column"] for field in model["fields"]) <= set(fields)
            generated = json.loads(call(f"/api/demo/dbt-scaffold/{dataset_id}", model)[0])
            assert generated["source_table"] == "orders"
            assert "from {{ source('imported_data', 'orders') }}" in generated["sql"]

            edited_sql = (
                "SELECT order_id, product_id, quantity * unit_price AS revenue "
                "FROM {{ source('imported_data', 'orders') }} ORDER BY order_id"
            )
            preview = json.loads(call(
                f"/api/demo/dbt-scaffold/{dataset_id}/preview",
                {"sql": edited_sql, "limit": 100},
            )[0])
            assert [column["name"] for column in preview["columns"]] == [
                "order_id", "product_id", "revenue"
            ]
            assert [column["type"] for column in preview["columns"]] == [
                "INTEGER", "INTEGER", "REAL"
            ]
            assert preview["rows"] == [
                [1001, 1, 251.0],
                [1002, 2, 80.0],
                [1003, 1, 376.5],
            ]
            assert preview["row_count"] == 3 and preview["truncated"] is False

            rerun = json.loads(call(
                f"/api/demo/dbt-scaffold/{dataset_id}/preview",
                {"sql": edited_sql, "limit": 1},
            )[0])
            assert rerun["rows"] == [[1001, 1, 251.0]]
            assert rerun["row_count"] == 1 and rerun["truncated"] is True

            oversized = json.loads(call(
                f"/api/demo/dbt-scaffold/{dataset_id}/preview",
                {"sql": "SELECT randomblob(5000000)"},
                expected_status=400,
            )[0])
            assert "SQL 预览失败" in oversized["detail"]

            result_csv = io.StringIO(newline="")
            writer = csv.writer(result_csv)
            writer.writerow([column["name"] for column in preview["columns"]])
            writer.writerows(preview["rows"])
            assert list(csv.reader(io.StringIO(result_csv.getvalue()))) == [
                ["order_id", "product_id", "revenue"],
                ["1001", "1", "251.0"],
                ["1002", "2", "80.0"],
                ["1003", "1", "376.5"],
            ]

            edited_model = {**model, "sql": edited_sql, "schema_yml": generated["schema_yml"]}
            archive_body, archive_headers = call(
                f"/api/demo/dbt-scaffold/{dataset_id}/download", edited_model
            )
            assert archive_headers.get_content_type() == "application/zip"
            with ZipFile(io.BytesIO(archive_body)) as archive:
                assert set(archive.namelist()) == {
                    "models/stg_orders_preview.sql",
                    "models/schema.yml",
                }
                assert archive.read("models/stg_orders_preview.sql").decode("utf-8") == edited_sql

        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print("通过：导入原创订单表、生成并编辑模型 SQL、核对真实预览列类型与结果、重跑截断预览及保留 ZIP 下载流程。")


if __name__ == "__main__":
    main()
