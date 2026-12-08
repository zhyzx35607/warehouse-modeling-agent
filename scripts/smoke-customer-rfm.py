"""Build the dashboard and exercise the customer RFM upload/API flow."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build_dashboard() -> None:
    dashboard = ROOT / "dashboard"
    output = dashboard / "dist" / "index.html"
    sources = [dashboard / "index.html", dashboard / "vite.config.js", dashboard / "package.json", dashboard / "package-lock.json"]
    sources.extend(path for path in (dashboard / "src").rglob("*") if path.is_file())
    if output.exists() and all(path.stat().st_mtime_ns <= output.stat().st_mtime_ns for path in sources):
        return
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("构建看板需要 Node.js 和 npm")
    environment = os.environ.copy()
    environment["NODE_OPTIONS"] = f'{environment.get("NODE_OPTIONS", "")} --max-old-space-size=1024'.strip()
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True, env=environment)
    subprocess.run([npm, "run", "build"], cwd=dashboard, check=True, env=environment)


def main() -> None:
    build_dashboard()
    from warehouse_demo import server as module

    csv_text = (ROOT / "examples" / "customer_rfm" / "orders.csv").read_text(encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def call(path: str, payload: dict | None = None, expected: int = 200, binary: bool = False):
        request = Request(
            base + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            assert response.code == expected, (path, response.code, body[:500])
            if binary:
                return body, response.headers
            return json.loads(body)

    try:
        page, _ = call("/customer-rfm", binary=True)
        assert '<div id="app">' in page.decode("utf-8")
        assets = sorted((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
        assert assets, "看板构建产物缺少 JavaScript 入口"
        bundle = "\n".join(call(f"/assets/{asset.name}", binary=True)[0].decode("utf-8") for asset in assets)
        assert "/api/demo/customer-rfm/analyze" in bundle
        assert "CustomerRFM" in bundle or "最近购买天数" in bundle

        preview = call("/api/demo/customer-rfm/preview", {"csv_text": csv_text})
        assert preview["row_count"] == 13
        assert preview["columns"] == ["customer_id", "order_id", "order_date", "product_id", "line_amount"]

        payload = {
            "csv_text": csv_text,
            "customer_column": "customer_id",
            "order_column": "order_id",
            "date_column": "order_date",
            "value_column": "line_amount",
            "analysis_date": "2024-03-31",
            "recency_days": 60,
            "min_frequency": 3,
            "min_monetary_value": "300",
        }

        def analyze_and_export(options: dict, segment: str) -> tuple[dict, list[str], list[dict[str, str]]]:
            result = call("/api/demo/customer-rfm/analyze", options)
            distinct_customers = {row["customer_id"] for row in result["customers"]}
            assert result["customer_count"] == len(distinct_customers) == 5
            assert sum(item["customer_count"] for item in result["segments"]) == result["customer_count"]
            body, headers = call(
                "/api/demo/customer-rfm/export/csv",
                {**options, "segment": segment}, binary=True,
            )
            assert headers.get_content_type() == "text/csv"
            lines = body.decode("utf-8-sig").splitlines()
            assert lines[0] == "# 统计日期,2024-03-31"
            segment_label = {"High value": "高价值", "Frequent": "高频"}[segment]
            assert lines[1] == f"# 导出分组,{segment_label}"
            assert lines[2].startswith("# 分组规则,")
            rows = list(csv.DictReader(io.StringIO("\n".join(lines[3:]))))
            return result, [row["customer_id"] for row in rows], rows

        initial, initial_members, initial_rows = analyze_and_export(payload, "High value")
        assert initial["source_row_count"] == 13
        assert initial["eligible_row_count"] == 12
        assert initial["excluded_future_row_count"] == 1
        assert initial["eligible_order_count"] == 10
        assert {item["name"]: item["customer_count"] for item in initial["segments"]} == {
            "High value": 2, "Frequent": 0, "Recent": 2, "Lapsed": 1,
        }
        expected = {
            "C001": ("2024-03-28", 3, 3, "350"),
            "C002": ("2024-02-20", 40, 2, "150"),
            "C003": ("2024-01-01", 90, 1, "900"),
        }
        for customer_id, (last_order, recency, frequency, monetary) in expected.items():
            row = next(item for item in initial["customers"] if item["customer_id"] == customer_id)
            assert (row["last_order_date"], row["recency_days"], row["frequency"], row["monetary_value"]) == (
                last_order, recency, frequency, monetary,
            )
        duplicate_line_order = next(
            order for order in initial["order_preview"]
            if order["customer_id"] == "C001" and order["order_id"] == "O100"
        )
        assert duplicate_line_order["line_count"] == 2
        assert duplicate_line_order["monetary_value"] == "150"
        assert initial_members == ["C001", "C004"]
        assert {row["customer_id"]: row["frequency"] for row in initial_rows} == {"C001": "3", "C004": "3"}

        changed, changed_members, _ = analyze_and_export(
            {**payload, "min_monetary_value": "350"}, "High value",
        )
        assert {item["name"]: item["customer_count"] for item in changed["segments"]} == {
            "High value": 1, "Frequent": 1, "Recent": 2, "Lapsed": 1,
        }
        c004 = next(row for row in changed["customers"] if row["customer_id"] == "C004")
        assert c004["segment"] == "Frequent"
        assert changed_members == ["C001"]
        _, frequent_members, frequent_rows = analyze_and_export(
            {**payload, "min_monetary_value": "350"}, "Frequent",
        )
        assert frequent_members == ["C004"]
        assert frequent_rows[0]["segment"] == "高频"
        call("/api/demo/customer-rfm/analyze", expected=405)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)

    print("通过：客户 RFM 页面、字段预览、重复商品行汇总、客户 RFM 指标、阈值分组变化及带规则说明的 CSV 名单导出")


if __name__ == "__main__":
    main()
