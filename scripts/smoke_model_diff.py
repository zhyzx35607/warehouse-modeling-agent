#!/usr/bin/env python3
"""通过真实 HTTP 接口验证模型版本列表、详情与差异下载。"""
from __future__ import annotations

from copy import deepcopy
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
RETAIL_EXAMPLES = ROOT / "examples" / "retail"
sys.path.insert(0, str(ROOT))


def main() -> int:
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    httpd = None
    worker = None
    try:
        with tempfile.TemporaryDirectory(prefix="model-diff-smoke-") as data_directory:
            os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
            from warehouse_demo import server

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{httpd.server_port}"

            def call(path: str, payload: dict | None = None):
                body = None
                headers = {}
                if payload is not None:
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    headers["Content-Type"] = "application/json"
                request = Request(
                    base + path,
                    data=body,
                    headers=headers,
                    method="POST" if payload is not None else "GET",
                )
                try:
                    response = urlopen(request, timeout=60)
                except HTTPError as error:
                    response = error
                with response:
                    result_body = response.read()
                    assert response.status == 200, (
                        path,
                        response.status,
                        result_body[:1000],
                    )
                    return result_body, response.headers

            def post_json(path: str, payload: dict) -> dict:
                body, _ = call(path, payload)
                return json.loads(body)

            tables = {
                path.stem: path.read_text(encoding="utf-8")
                for path in sorted(RETAIL_EXAMPLES.glob("*.csv"))
            }
            assert {"sales", "customers", "products"} <= tables.keys(), tables.keys()

            profiled = post_json("/api/demo/v2/profile", {"tables": tables})
            first_blueprint = profiled["blueprint"]
            first_compile = post_json("/api/demo/v2/compile", {
                "tables": tables,
                "blueprint": first_blueprint,
            })
            first_version = first_compile["model_version"]
            first_id = first_version["id"]

            revised_blueprint = deepcopy(first_blueprint)
            sales_model = next(
                table for table in revised_blueprint["tables"]
                if table["name"] == "dwd_sales"
            )
            sales_model["comment"] += "（版本差异冒烟验证）"
            quantity = next(
                column for column in sales_model["columns"]
                if column["name"] == "quantity"
            )
            quantity["comment"] = "售出数量"
            revised_blueprint["relationships"] = [{
                "name": "sales_product",
                "source_table": "dwd_sales",
                "source_columns": ["product_id"],
                "target_table": "dim_products",
                "target_columns": ["product_id"],
            }]
            second_compile = post_json("/api/demo/v2/compile", {
                "tables": tables,
                "blueprint": revised_blueprint,
            })
            second_version = second_compile["model_version"]
            second_id = second_version["id"]
            assert first_id != second_id

            versions_body, _ = call("/api/demo/v2/model-versions")
            versions = json.loads(versions_body)["versions"]
            versions_by_id = {version["id"]: version for version in versions}
            assert set(versions_by_id) == {first_id, second_id}, versions
            assert versions_by_id[first_id] == first_version
            assert versions_by_id[second_id] == second_version

            detail_body, _ = call(f"/api/demo/v2/model-versions/{second_id}")
            detail = json.loads(detail_body)
            assert detail == {
                "version": second_version,
                "blueprint": revised_blueprint,
            }

            diff_payload = {"left_id": first_id, "right_id": second_id}
            diff_body, _ = call("/api/demo/v2/model-diff", diff_payload)
            diff_response = json.loads(diff_body)
            assert diff_response["left"] == first_version
            assert diff_response["right"] == second_version

            diff = diff_response["diff"]
            table_changes = {
                (change["change"], change["name"]): change
                for change in diff["tables"]
            }
            assert table_changes[("modified", "dwd_sales")]["changed_properties"] == [
                "comment",
            ], table_changes

            field_changes = {
                (change["change"], change["table"], change["name"]): change
                for change in diff["fields"]
            }
            quantity_change = field_changes[("modified", "dwd_sales", "quantity")]
            assert quantity_change["changed_properties"] == ["comment"]
            assert quantity_change["changes"]["comment"] == {
                "before": None,
                "after": "售出数量",
            }

            relationship_changes = diff["relationships"]
            assert relationship_changes == [{
                "change": "added",
                "source_table": "dwd_sales",
                "source_columns": ["product_id"],
                "target_table": "dim_products",
                "target_columns": ["product_id"],
                "name": "sales_product",
                "before": None,
                "after": revised_blueprint["relationships"][0],
            }], relationship_changes
            assert diff["summary"]["tables"]["modified"] == 1
            assert diff["summary"]["fields"]["modified"] == 1
            assert diff["summary"]["relationships"]["added"] == 1

            download_body, download_headers = call(
                f"/api/demo/v2/model-diff/{first_id}/{second_id}.json"
            )
            assert download_headers.get_content_type() == "application/json"
            assert download_headers.get("Content-Disposition") == (
                'attachment; filename="model-diff.json"'
            )
            assert json.loads(download_body) == diff_response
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

    print(
        "PASS：零售示例 CSV 经真实 HTTP profile 和两次 compile；"
        "版本列表、详情、表/字段/关系差异和 JSON 下载均符合预期。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
