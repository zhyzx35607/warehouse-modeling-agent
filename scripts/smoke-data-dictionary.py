"""通过本地看板 HTTP 入口验证 CSV 导入、字段说明保存和字典导出。"""
from __future__ import annotations

import csv
import io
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
        raise RuntimeError("构建数据字典网页冒烟需要 Node.js 与 npm")
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True)
    build_environment = os.environ.copy()
    build_environment["NODE_OPTIONS"] = "--max-old-space-size=2048"
    subprocess.run([npm, "run", "build"], cwd=dashboard, env=build_environment, check=True)
    return dist_index.read_text(encoding="utf-8")


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _wait_for_server(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("本地看板服务启动后提前退出")
        try:
            with urlopen(base + "/health", timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, URLError):
            time.sleep(0.1)
    raise RuntimeError("等待本地看板服务启动超时")


def main() -> None:
    page_html = _build_dashboard()
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    csv_text = (
        "order_id,paid_at,amount_cents,channel\n"
        "A-100,2025-03-01T09:00:00Z,1250,online\n"
        "A-101,,2450,store\n"
        "A-102,2025-03-03T12:30:00Z,,online\n"
        "A-103,2025-03-04T16:45:00Z,800,\n"
    )
    with tempfile.TemporaryDirectory(prefix=".data-dictionary-smoke-", dir=ROOT) as data_directory:
        os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
        server_process = None
        port = _available_port()
        base = f"http://127.0.0.1:{port}"
        server_command = [
            sys.executable,
            "-m",
            "warehouse_demo",
            "--serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]

        def start_server() -> None:
            nonlocal server_process
            server_process = subprocess.Popen(
                server_command,
                cwd=ROOT,
                env=os.environ.copy(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
            )
            _wait_for_server(server_process, base)

        def stop_server() -> None:
            nonlocal server_process
            if server_process is None:
                return
            server_process.terminate()
            try:
                server_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_process.kill()
                server_process.wait(timeout=5)
            server_process = None

        try:
            start_server()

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

            page, _ = call("/data-dictionary")
            assert b'<div id="app">' in page and '<div id="app">' in page_html
            assets = ROOT / "dashboard" / "dist" / "assets"
            bundles = list(assets.glob("*.js"))
            assert bundles, "请先运行 npm --prefix dashboard run build"
            bundle = "\n".join(path.read_text(encoding="utf-8") for path in bundles)
            assert "/api/demo/data-dictionary/" in bundle and "字段说明书" in bundle
            assert "编辑字段说明" in bundle, "数据表预览缺少字段说明入口"
            assert "编辑字段说明" in bundle and "/data-dictionary" in bundle

            uploaded = json.loads(call("/api/demo/join/datasets", {
                "name": "原创订单.csv",
                "csv_text": csv_text,
            })[0])["dataset"]
            dataset_id = uploaded["id"]
            dictionary = json.loads(call(f"/api/demo/data-dictionary/{dataset_id}")[0])
            fields = {field["column"]: field for field in dictionary["fields"]}
            assert dictionary["dataset"]["row_count"] == 4
            assert fields["paid_at"]["data_type"] == "datetime"
            assert fields["paid_at"]["null_count"] == 1
            assert fields["paid_at"]["null_ratio"] == 0.25
            assert fields["paid_at"]["examples"] == [
                "2025-03-01T09:00:00Z",
                "2025-03-03T12:30:00Z",
                "2025-03-04T16:45:00Z",
            ]
            assert fields["amount_cents"]["data_type"] == "integer"
            assert fields["amount_cents"]["null_count"] == 1
            assert fields["amount_cents"]["null_ratio"] == 0.25
            assert fields["amount_cents"]["examples"] == ["1250", "2450", "800"]

            notes = [
                {"column": "amount_cents", "chinese_name": "实付金额（分）", "description": "订单实际支付金额，单位为分。"},
                {"column": "channel", "chinese_name": "销售渠道", "description": "订单来源渠道。"},
            ]
            saved = json.loads(call(f"/api/demo/data-dictionary/{dataset_id}", {"fields": notes})[0])
            assert next(field for field in saved["fields"] if field["column"] == "amount_cents")["description"] == "订单实际支付金额，单位为分。"
            stop_server()
            start_server()
            reloaded = json.loads(call(f"/api/demo/data-dictionary/{dataset_id}")[0])
            assert next(field for field in reloaded["fields"] if field["column"] == "amount_cents")["chinese_name"] == "实付金额（分）"
            assert next(field for field in reloaded["fields"] if field["column"] == "channel")["description"] == "订单来源渠道。"

            csv_body, csv_headers = call(f"/api/demo/data-dictionary/{dataset_id}/export.csv")
            assert csv_headers.get_content_type() == "text/csv"
            rows = list(csv.DictReader(io.StringIO(csv_body.decode("utf-8-sig"))))
            amount_row = next(row for row in rows if row["字段名"] == "amount_cents")
            assert amount_row["中文名"] == "实付金额（分）"
            assert amount_row["空值比例"] == "25.0%"
            assert amount_row["业务说明"] == "订单实际支付金额，单位为分。"

            markdown_body, markdown_headers = call(f"/api/demo/data-dictionary/{dataset_id}/export.md")
            markdown = markdown_body.decode("utf-8")
            assert markdown_headers.get_content_type() == "text/markdown"
            assert "| 实付金额（分） | amount_cents | 整数 | 1 | 25.0% | 1250、2450、800 | 订单实际支付金额，单位为分。 |" in markdown
        finally:
            stop_server()
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print(
        "PASS: 导入 4 行原创 CSV；paid_at=datetime、空值 1/4（25%）、示例 3 个；"
        "amount_cents=integer、空值 1/4（25%）、示例 1250/2450/800；"
        "字段说明已保存，并核对 CSV 与 Markdown 导出。"
    )


if __name__ == "__main__":
    main()
