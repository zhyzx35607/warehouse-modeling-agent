"""启动本地看板并通过 HTTP 验证 dbt 草稿生成、预览和 ZIP 下载。"""
from __future__ import annotations

import io
import csv
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]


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
    environment = os.environ.copy()
    environment["NODE_OPTIONS"] = "--max-old-space-size=2048"
    subprocess.run([npm, "run", "build"], cwd=dashboard, env=environment, check=True)
    return dist_index.read_text(encoding="utf-8")


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def main() -> None:
    page = _build_dashboard()
    assert '<div id="app">' in page, "看板构建产物缺少 Vue 应用入口"
    assets = ROOT / "dashboard" / "dist" / "assets"
    bundles = list(assets.glob("*.js"))
    assert bundles, "看板构建后没有 JavaScript 资源"

    sample_csv = (ROOT / "examples" / "join-workbench" / "orders.csv").read_text(encoding="utf-8")
    expected_row_count = len(list(csv.DictReader(io.StringIO(sample_csv))))
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")

    with tempfile.TemporaryDirectory(prefix=".dbt-scaffold-smoke-", dir=ROOT) as data_directory:
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = data_directory
        port = _available_port()
        base = f"http://127.0.0.1:{port}"
        with tempfile.TemporaryFile() as server_log:
            server = subprocess.Popen(
                [sys.executable, "-m", "warehouse_demo", "--serve", "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT,
                env=environment,
                stdout=server_log,
                stderr=subprocess.STDOUT,
            )

            def call(path: str, payload: dict | None = None) -> tuple[bytes, object]:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
                request = Request(
                    base + path,
                    data=body,
                    headers={"Content-Type": "application/json"},
                )
                try:
                    response = urlopen(request, timeout=10)
                except HTTPError as error:
                    response = error
                with response:
                    response_body = response.read()
                    assert response.code == 200, (path, response.code, response_body[:500])
                    return response_body, response.headers

            try:
                deadline = time.monotonic() + 15
                while True:
                    if server.poll() is not None:
                        server_log.seek(0)
                        raise RuntimeError(f"本地看板启动失败：{server_log.read().decode('utf-8', errors='replace')}")
                    try:
                        call("/health")
                        break
                    except (URLError, TimeoutError):
                        if time.monotonic() >= deadline:
                            raise RuntimeError("本地看板未能在 15 秒内启动")
                        time.sleep(0.1)

                app_page, _ = call("/dbt-scaffold")
                assert b'<div id="app">' in app_page, "本地应用未提供 dbt 草稿页面"
                published_bundles = []
                for bundle_path in bundles:
                    content, _ = call(f"/assets/{bundle_path.name}")
                    published_bundles.append(content.decode("utf-8"))
                bundle = "\n".join(published_bundles)
                assert "/api/demo/dbt-scaffold/generate" in bundle, "HTTP 发布的网页资源缺少 dbt 草稿生成入口"
                assert "下载 ZIP" in bundle, "HTTP 发布的网页资源缺少 ZIP 下载界面"
                assert "schema_yml" in bundle and "model_sql" in bundle, "HTTP 发布的网页资源缺少模型编辑预览"

                imported = json.loads(call("/api/demo/join/datasets", {
                    "name": "orders.csv",
                    "csv_text": sample_csv,
                })[0])["dataset"]
                dataset_id = imported["id"]
                datasets = json.loads(call("/api/demo/join/datasets")[0])["datasets"]
                assert any(dataset["id"] == dataset_id for dataset in datasets), "已导入表未出现在表列表中"

                notes = [
                    {"column": "order_id", "chinese_name": "订单编号", "description": "源系统订单唯一标识。"},
                    {"column": "order_date", "chinese_name": "下单日期", "description": "订单创建的业务日期。"},
                    {"column": "amount_cents", "chinese_name": "订单金额（分）", "description": "订单金额，单位为分。"},
                ]
                call(f"/api/demo/data-dictionary/{dataset_id}", {"fields": notes})
                dictionary = json.loads(call(f"/api/demo/data-dictionary/{dataset_id}")[0])
                fields = {field["column"]: field for field in dictionary["fields"]}
                assert dictionary["dataset"]["row_count"] == expected_row_count
                assert fields["order_id"]["data_type"] == "integer"
                assert fields["order_date"]["data_type"] == "date"
                assert fields["amount_cents"]["data_type"] == "integer"
                assert fields["amount_cents"]["description"] == "订单金额，单位为分。"

                request = {
                    "dataset_id": dataset_id,
                    "model_name": "stg_orders",
                    "selected_columns": ["order_id", "order_date", "status", "amount_cents"],
                    "primary_key": ["order_id"],
                    "field_types": {
                        "order_id": "text",
                        "order_date": "date",
                        "amount_cents": "integer",
                    },
                }
                generated = json.loads(call("/api/demo/dbt-scaffold/generate", request)[0])
                model_sql = generated["model_sql"]
                schema_yml = generated["schema_yml"]
                assert all(column in model_sql for column in request["selected_columns"])
                assert 'cast("order_id" as VARCHAR)' in model_sql
                assert 'cast("order_date" as DATE)' in model_sql
                assert 'cast("amount_cents" as BIGINT)' in model_sql
                assert "source('raw', 'orders')" in model_sql
                assert "order_id" in schema_yml and "unique" in schema_yml and "not_null" in schema_yml
                assert "订单金额（分）" in schema_yml and "订单金额，单位为分。" in schema_yml
                order_id_schema = schema_yml.split('      - name: "order_id"\n', 1)[1].split("\n      - name:", 1)[0]
                assert 'source_data_type: "text"' in order_id_schema
                assert 'source_data_type: "date"' in schema_yml
                assert 'source_data_type: "integer"' in schema_yml
                assert 'business_description: "订单金额，单位为分。"' in schema_yml

                edited_sql = "-- 分析人员编辑后的模型草稿\n" + model_sql
                edited_yml = "# 分析人员编辑后的字段说明\n" + schema_yml
                zip_body, zip_headers = call("/api/demo/dbt-scaffold/export.zip", {
                    "model_name": "stg_orders",
                    "model_sql": edited_sql,
                    "schema_yml": edited_yml,
                })
                assert zip_headers.get_content_type() == "application/zip"
                with zipfile.ZipFile(io.BytesIO(zip_body)) as archive:
                    members = archive.namelist()
                    sql_name = next(name for name in members if name.endswith("stg_orders.sql"))
                    schema_name = next(name for name in members if name.endswith("schema.yml"))
                    downloaded_sql = archive.read(sql_name).decode("utf-8")
                    downloaded_yml = archive.read(schema_name).decode("utf-8")
                assert downloaded_sql == edited_sql, "ZIP 未保留页面中编辑的 SQL"
                assert downloaded_yml == edited_yml, "ZIP 未保留页面中编辑的 schema.yml"
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

    if previous_data_directory is None:
        os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
    else:
        os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print(f"通过：启动本地看板并导入 {expected_row_count} 行订单 CSV，确认字段类型和业务说明，生成 SQL/schema.yml，检查主键测试建议、页面预览与保留编辑内容的 ZIP 下载。")


if __name__ == "__main__":
    main()
