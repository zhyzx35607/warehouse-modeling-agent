"""通过真实看板 HTTP 入口验证 CSV 质量预览、可选清理和下载。"""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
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


def _build_dashboard() -> None:
    dashboard = ROOT / "dashboard"
    dist_index = dashboard / "dist" / "index.html"
    sources = [dashboard / "index.html", dashboard / "vite.config.js"]
    sources.extend(path for path in (dashboard / "src").rglob("*") if path.is_file())
    if dist_index.exists() and all(
        path.stat().st_mtime_ns <= dist_index.stat().st_mtime_ns for path in sources
    ):
        return

    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("构建样例清理看板冒烟需要 Node.js 与 npm")
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True)
    build_environment = os.environ.copy()
    build_environment["NODE_OPTIONS"] = "--max-old-space-size=2048"
    subprocess.run([npm, "run", "build"], cwd=dashboard, env=build_environment, check=True)


def _csv_rows(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    rows = list(reader)
    return reader.fieldnames or [], rows


def main() -> None:
    _build_dashboard()
    page_html = (ROOT / "dashboard" / "dist" / "index.html").read_text(encoding="utf-8")
    assert '<div id="app">' in page_html
    bundles = list((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
    assert bundles, "看板构建后没有 JavaScript 资源"
    bundle = "\n".join(path.read_text(encoding="utf-8") for path in bundles)
    assert all(
        value in bundle
        for value in (
            "/api/demo/join/datasets",
            "/quality",
            "/clean-preview",
            "/clean.csv",
        )
    ), "看板构建产物缺少样例质量预览、清理预览或 CSV 下载入口"

    source_path = ROOT / "examples" / "sample-cleaning" / "quality_sample.csv"
    source_csv = source_path.read_text(encoding="utf-8")
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")

    with tempfile.TemporaryDirectory(prefix=".sample-cleaning-smoke-", dir=ROOT) as data_directory:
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
            page, _ = call("/join-datasets")
            assert b'<div id="app">' in page

            uploaded = json.loads(call("/api/demo/join/datasets", {
                "name": source_path.name,
                "csv_text": source_csv,
            })[0])["dataset"]
            dataset_id = uploaded["id"]
            dataset_path = f"/api/demo/join/datasets/{dataset_id}"

            quality = json.loads(call(f"{dataset_path}/quality")[0])
            assert quality["dataset"]["row_count"] == 8
            assert quality["quality"]["rows"] == 8
            assert quality["quality"]["missing_cells"] == 2
            assert quality["quality"]["duplicate_count"] == 1
            assert {issue["type"] for issue in quality["quality"]["format_issues"]} == {
                "surrounding_whitespace",
                "mixed_value_formats",
                "mixed_date_formats",
            }

            selected_preview = json.loads(call(f"{dataset_path}/clean-preview", {
                "rules": ["remove_duplicate_rows"],
            })[0])
            assert selected_preview["row_count"] == 7
            assert selected_preview["removed_incomplete_rows"] == 0
            assert selected_preview["removed_duplicate_rows"] == 1
            assert selected_preview["trimmed_cells"] == 0
            assert selected_preview["rows"][0]["amount"] == " 10.50 "
            assert next(row for row in selected_preview["rows"] if row["order_id"] == "A005")["amount"] == "NULL"

            rules = [
                "trim_whitespace",
                "normalize_missing_values",
                "remove_incomplete_rows",
                "remove_duplicate_rows",
            ]
            preview = json.loads(call(f"{dataset_path}/clean-preview", {"rules": rules})[0])
            assert preview["row_count"] == 4
            assert preview["removed_incomplete_rows"] == 2
            assert preview["removed_duplicate_rows"] == 2
            assert preview["trimmed_cells"] == 3
            assert preview["normalized_missing_cells"] == 1
            assert [row["order_id"] for row in preview["rows"]] == ["A001", "A003", "A004", "A006"]

            download, headers = call(f"{dataset_path}/clean.csv", {"rules": rules})
            assert headers.get_content_type() == "text/csv"
            assert "attachment" in headers.get("Content-Disposition", "").lower()
            downloaded_columns, downloaded_rows = _csv_rows(download.decode("utf-8-sig"))
            assert downloaded_columns == ["order_id", "amount", "ordered_at", "channel"]
            assert downloaded_rows == preview["rows"]
            assert [row["order_id"] for row in downloaded_rows] == ["A001", "A003", "A004", "A006"]
            assert downloaded_rows[0]["amount"] == "10.50"
            assert downloaded_rows[1]["ordered_at"] == "10/03/2026"
            assert downloaded_rows[2]["amount"] == "未知"
            assert downloaded_rows[3]["channel"] == "线上"

            original = json.loads(call(dataset_path)[0])
            assert original["csv_text"] == source_csv
            assert original["dataset"]["row_count"] == 8
            original_download, _ = call(f"{dataset_path}/csv")
            assert original_download.decode("utf-8") == source_csv

            one_column = json.loads(call("/api/demo/join/datasets", {
                "name": "single-column.csv",
                "csv_text": "value\nNULL\n",
            })[0])["dataset"]
            single_path = f"/api/demo/join/datasets/{one_column['id']}"
            empty_preview = json.loads(call(f"{single_path}/clean-preview", {
                "rules": ["normalize_missing_values"],
            })[0])
            assert empty_preview["rows"] == [{"value": ""}]
            assert empty_preview["quality"]["rows"] == empty_preview["row_count"] == 1
            assert empty_preview["quality"]["missing_cells"] == 1
            empty_download, _ = call(f"{single_path}/clean.csv", {
                "rules": ["normalize_missing_values"],
            })
            assert _csv_rows(empty_download.decode("utf-8-sig"))[1] == empty_preview["rows"]
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print(
        "PASS: 通过看板 HTTP 入口导入真实 CSV，核对 8 行中的 2 个空值、1 条重复行和格式异常；"
        "应用所选规则后预览与 CSV 下载均为 4 行，原始 8 行 CSV 可回看和下载。"
    )


if __name__ == "__main__":
    main()
