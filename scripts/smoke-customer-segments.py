"""Build the dashboard and exercise its customer-segment upload/API flow."""
from __future__ import annotations

import csv
import io
import json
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
        raise RuntimeError("Node.js and npm are required to build the dashboard")
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True)
    subprocess.run([npm, "run", "build"], cwd=dashboard, check=True)


def main() -> None:
    build_dashboard()
    from warehouse_demo import server as module

    example = ROOT / "examples" / "customer_segments" / "orders.csv"
    csv_text = example.read_text(encoding="utf-8")
    original_root = module.ROOT
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def call(path: str, payload: dict | None = None, expected: int = 200, binary: bool = False):
        request = Request(
            base + path,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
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
        page, _ = call("/customer-segments", binary=True)
        page_text = page.decode("utf-8")
        assert '<div id="app">' in page_text
        assets = sorted((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
        assert assets, "Built dashboard has no JavaScript entry asset"
        bundle = "\n".join(call(f"/assets/{asset.name}", binary=True)[0].decode("utf-8") for asset in assets)
        assert "/api/demo/customer-segments/analyze" in bundle
        assert "CustomerSegments" in bundle or "High value" in bundle

        preview = call("/api/demo/customer-segments/preview", {"csv_text": csv_text})
        assert preview["row_count"] == 18
        assert preview["columns"] == ["customer_id", "order_id", "order_date", "gross_order_value", "refund_amount", "order_value"]

        payload = {
            "csv_text": csv_text,
            "customer_column": "customer_id",
            "order_column": "order_id",
            "date_column": "order_date",
            "value_column": "order_value",
            "analysis_date": "2025-03-31",
            "recency_days": 90,
            "min_frequency": 3,
            "min_monetary_value": "500",
        }

        def analyze_and_export(options: dict) -> tuple[dict, set[str]]:
            result = call("/api/demo/customer-segments/analyze", options)
            distinct_customers = {row["customer_id"] for row in result["customers"]}
            assert result["customer_count"] == len(distinct_customers)
            assert sum(segment["customer_count"] for segment in result["segments"]) == result["customer_count"]
            body, headers = call(
                "/api/demo/customer-segments/export/csv",
                {**options, "segment": "High value"}, binary=True,
            )
            assert headers.get_content_type() == "text/csv"
            rows = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
            return result, {row["customer_id"] for row in rows}

        initial, initial_members = analyze_and_export(payload)
        assert initial_members == {"cust-1004"}
        assert {segment["name"]: segment["customer_count"] for segment in initial["segments"]} == {
            "High value": 1, "Frequent": 2, "Recent": 2, "Lapsed": 1,
        }
        assert next(row for row in initial["customers"] if row["customer_id"] == "cust-1001")["monetary_value"] == "370"

        threshold_changed, threshold_members = analyze_and_export({**payload, "min_monetary_value": "300"})
        assert threshold_members == {"cust-1001", "cust-1002", "cust-1004"}
        assert threshold_members != initial_members

        date_changed, date_members = analyze_and_export({
            **payload, "analysis_date": "2026-03-01", "min_monetary_value": "300",
        })
        assert date_changed["analysis_date"] == "2026-03-01"
        assert date_members == set()
        assert date_members != threshold_members
        call("/api/demo/customer-segments/analyze", expected=405)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        module.ROOT = original_root

    print("PASS: real dashboard route, CSV mapping, as-of date, RFM thresholds, exclusive counts, refund-adjusted value, and segment CSV membership")


if __name__ == "__main__":
    main()
