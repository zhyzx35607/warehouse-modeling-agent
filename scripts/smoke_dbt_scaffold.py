"""通过本地看板 HTTP 入口验证 CSV 导入到 dbt 草稿 ZIP 下载。"""
from __future__ import annotations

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
    csv_text = (ROOT / "examples" / "join-workbench" / "orders.csv").read_text(
        encoding="utf-8"
    )
    with tempfile.TemporaryDirectory(prefix=".dbt-scaffold-smoke-", dir=ROOT) as data_directory:
        os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
        from warehouse_demo import server as module

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{httpd.server_port}"

        def call(path: str, payload: dict | None = None) -> tuple[bytes, object]:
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
                assert response.code == 200, (path, response.code, response_body[:500])
                return response_body, response.headers

        try:
            page, _ = call("/dbt-scaffold")
            assert b'<div id="app">' in page
            assets = ROOT / "dashboard" / "dist" / "assets"
            bundles = list(assets.glob("*.js"))
            assert bundles, "请先运行 npm --prefix dashboard run build"
            bundle = "\n".join(path.read_text(encoding="utf-8") for path in bundles)
            assert "/api/demo/dbt-scaffold/" in bundle and "schema.yml" in bundle

            uploaded = json.loads(call("/api/demo/join/datasets", {
                "name": "orders.csv",
                "csv_text": csv_text,
            })[0])["dataset"]
            dataset_id = uploaded["id"]

            preview_body, _ = call(f"/api/demo/join/datasets/{dataset_id}")
            preview = json.loads(preview_body)
            assert preview["dataset"]["row_count"] == 8
            assert preview["csv_text"].splitlines()[0] == (
                "tenant_id,customer_id,order_id,order_date,status,amount_cents"
            )

            dictionary = json.loads(call(f"/api/demo/data-dictionary/{dataset_id}")[0])
            inferred = {field["column"]: field for field in dictionary["fields"]}
            assert inferred["order_id"]["data_type"] == "text"
            assert inferred["order_date"]["data_type"] == "date"
            assert inferred["amount_cents"]["data_type"] == "integer"

            notes = [
                {"column": "order_id", "chinese_name": "订单编号", "description": "订单唯一编号。"},
                {"column": "order_date", "chinese_name": "下单日期", "description": "订单创建日期。"},
                {"column": "amount_cents", "chinese_name": "订单金额（分）", "description": "订单金额，单位为分。"},
            ]
            saved_dictionary = json.loads(call(
                f"/api/demo/data-dictionary/{dataset_id}", {"fields": notes}
            )[0])
            confirmed = {field["column"]: field for field in saved_dictionary["fields"]}
            assert confirmed["amount_cents"]["description"] == "订单金额，单位为分。"

            fields = [
                {
                    "column": name,
                    "data_type": confirmed[name]["data_type"],
                    "description": confirmed[name]["description"],
                }
                for name in ("order_id", "order_date", "amount_cents")
            ]
            generation = {
                "model_name": "stg_orders_draft",
                "fields": fields,
                "primary_keys": ["order_id"],
            }
            generated = json.loads(call(
                f"/api/demo/dbt-scaffold/{dataset_id}", generation
            )[0])
            assert generated["source_table"] == "orders"
            assert "from {{ source('imported_data', 'orders') }}" in generated["sql"]
            assert '"order_id"' in generated["sql"]
            assert '"order_date"' in generated["sql"]
            assert '"amount_cents"' in generated["sql"]
            assert 'data_type: "integer"' in generated["schema_yml"]
            assert 'description: "订单金额，单位为分。"' in generated["schema_yml"]
            assert "      - name: orders" in generated["schema_yml"]
            assert "primary_key_candidate: true" in generated["schema_yml"]
            assert "- not_null" in generated["schema_yml"]
            assert "- unique" in generated["schema_yml"]

            edited_sql = generated["sql"] + "-- 分析员已检查模型草稿。\n"
            edited_schema = generated["schema_yml"] + "# 分析员已检查字段说明。\n"
            edited_download = {
                **generation,
                "sql": edited_sql,
                "schema_yml": edited_schema,
            }
            archive_body, archive_headers = call(
                f"/api/demo/dbt-scaffold/{dataset_id}/download", edited_download
            )
            assert archive_headers.get_content_type() == "application/zip"
            with ZipFile(io.BytesIO(archive_body)) as archive:
                assert set(archive.namelist()) == {
                    "models/stg_orders_draft.sql",
                    "models/schema.yml",
                }
                assert archive.read("models/stg_orders_draft.sql").decode("utf-8") == edited_sql
                assert archive.read("models/schema.yml").decode("utf-8") == edited_schema

            exported_csv, export_headers = call(
                f"/api/demo/data-dictionary/{dataset_id}/export.csv"
            )
            assert export_headers.get_content_type() == "text/csv"
            assert "订单金额（分）".encode("utf-8") in exported_csv
            assert "订单金额，单位为分。".encode("utf-8") in exported_csv
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print(
        "通过：从仓库 orders.csv 导入 8 行，确认字段类型并保存业务说明，"
        "生成并编辑 SQL 与 schema.yml 草稿，核对主键建议、ZIP 内容及原有 CSV 导出。"
    )


if __name__ == "__main__":
    main()
