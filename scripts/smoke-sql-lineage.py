"""通过真实 HTTP 接口验证零售示例模型 SQL 的字段来源追溯。"""
from __future__ import annotations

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


def main() -> None:
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    httpd = None
    worker = None
    try:
        with tempfile.TemporaryDirectory(prefix=".sql-lineage-smoke-", dir=ROOT) as data_directory:
            os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
            from warehouse_demo import server

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{httpd.server_port}"

            def call(path: str, payload: dict) -> dict:
                request = Request(
                    base + path,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                try:
                    response = urlopen(request, timeout=60)
                except HTTPError as error:
                    response = error
                with response:
                    body = response.read()
                    assert response.code == 200, (path, response.code, body[:500])
                    return json.loads(body)

            tables = {
                path.stem: path.read_text(encoding="utf-8")
                for path in sorted((ROOT / "examples" / "retail").glob("*.csv"))
            }
            assert {"sales", "customers", "products"} <= tables.keys()
            profiled = call("/api/demo/v2/profile", {"tables": tables})
            blueprint = profiled["blueprint"]
            models = {table["name"]: table for table in blueprint["tables"]}
            assert {"dwd_sales", "dws_sales"} <= models.keys()

            compiled = call("/api/demo/v2/compile", {
                "tables": tables,
                "blueprint": blueprint,
            })
            compiled_sql = compiled["sql"]["sqlite"]
            model_start = compiled_sql.index('INSERT INTO "dws_sales"')
            model_end = compiled_sql.index(";", model_start) + 1
            model_sql = compiled_sql[model_start:model_end]
            schemas = {
                table["name"]: [column["name"] for column in table["columns"]]
                for table in blueprint["tables"]
            }
            lineage = call("/api/demo/v2/sql-lineage", {
                "sql": model_sql,
                "schemas": schemas,
            })

            tables_by_name = {table["name"]: table for table in lineage["tables"]}
            fields_by_name = {field["name"]: field for field in lineage["fields"]}
            assert "dwd_sales" in tables_by_name, tables_by_name
            assert fields_by_name["sum_sales_amount"]["sources"] == [
                {"table": "dwd_sales", "column": "sales_amount"},
            ], fields_by_name["sum_sales_amount"]
            assert {"quantity", "unit_price", "sales_amount"} <= {
                source["column"]
                for field in lineage["fields"]
                for source in field["sources"]
                if source["table"] == "dwd_sales"
            }
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if worker is not None:
            worker.join(timeout=5)
        if previous_data_directory is None:
            os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
        else:
            os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print("PASS: 零售 CSV 经真实 HTTP 导入和编译；dws_sales.sum_sales_amount 来源于 dwd_sales.sales_amount。")


if __name__ == "__main__":
    main()
