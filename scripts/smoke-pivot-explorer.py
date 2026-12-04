"""Run the saved-dataset pivot flow against the real offline HTTP server."""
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    with tempfile.TemporaryDirectory(prefix=".pivot-explorer-smoke-", dir=ROOT) as data_directory:
        os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
        from warehouse_demo import server as module

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{httpd.server_port}"

        def call(path: str, payload: dict | None = None, binary: bool = False):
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
                assert response.code == 200, (path, response.code, response.read()[:500])
                body = response.read()
                return (body, response.headers) if binary else json.loads(body)

        try:
            for route in ("/join-datasets", "/pivot-explorer"):
                page, _ = call(route, binary=True)
                assert b'<div id="app">' in page

            fixture = (ROOT / "examples" / "pivot-explorer" / "sales.csv").read_text(encoding="utf-8")
            uploaded = call("/api/demo/join/datasets", {"name": "sales", "csv_text": fixture})["dataset"]
            existing_datasets = call("/api/demo/join/datasets")["datasets"]
            pivot_datasets = call("/api/demo/pivot/datasets")["datasets"]
            assert uploaded in existing_datasets and uploaded in pivot_datasets
            field_list = call(f"/api/demo/pivot/datasets/{uploaded['id']}/columns")["columns"]
            assert next(column for column in field_list if column["name"] == "Sales")["numeric"] is True

            definition = {
                "row": "Region",
                "column": "Month",
                "measure": "Sales",
                "aggregation": "sum",
                "filters": [{"column": "Channel", "operator": "eq", "value": "Online"}],
                "presentation": "table",
            }
            result = call("/api/demo/pivot/query", {"dataset_id": uploaded["id"], **definition})
            assert result["columns"] == ["2025-01", "2025-02"]
            rows = {row["row"]: row for row in result["rows"]}
            assert rows["North"]["values"] == {"2025-01": 120, "2025-02": 150}
            assert rows["North"]["total"] == 270
            assert rows["South"]["total"] == 170
            assert result["grand_total"] == 440

            saved = call("/api/demo/pivot/views", {
                "dataset_id": uploaded["id"],
                "name": "Online sales by region and month",
                "definition": definition,
            })["view"]
            assert saved["dataset_id"] == uploaded["id"]
            assert any(view["id"] == saved["id"] for view in call(
                f"/api/demo/pivot/views?dataset_id={uploaded['id']}"
            )["views"])
            reloaded = call(f"/api/demo/pivot/views/{saved['id']}")["view"]
            assert reloaded["definition"] == definition
            reloaded_result = call("/api/demo/pivot/query", {
                "dataset_id": reloaded["dataset_id"], **reloaded["definition"]
            })
            assert reloaded_result == result

            exported, headers = call(f"/api/demo/pivot/views/{saved['id']}/export.csv", binary=True)
            assert headers.get_content_type() == "text/csv"
            exported_rows = list(csv.reader(io.StringIO(exported.decode("utf-8-sig"))))
            assert exported_rows == [
                ["Region", "2025-01", "2025-02", "Total"],
                ["North", "120", "150", "270"],
                ["South", "80", "90", "170"],
                ["Grand total", "200", "240", "440"],
            ]

            assets = ROOT / "dashboard" / "dist" / "assets"
            bundles = list(assets.glob("*.js"))
            assert bundles, "Build dashboard assets before running this smoke test"
            bundle = "\n".join(path.read_text(encoding="utf-8") for path in bundles)
            assert "/api/demo/pivot/query" in bundle and "/api/demo/join/datasets" in bundle
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print("PASS: saved sales dataset selection, filtered pivot, dataset-linked save/reload, and CSV export")


if __name__ == "__main__":
    main()
