"""Exercise the local app's saved-dataset join and modeling handoff over HTTP."""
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
    with tempfile.TemporaryDirectory(prefix=".join-workbench-smoke-", dir=ROOT) as data_directory:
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
                body = response.read()
                assert response.code == 200, (path, response.code, body[:500])
                return (body, response.headers) if binary else json.loads(body)

        try:
            page, _ = call("/join-datasets", binary=True)
            assert b'<div id="app">' in page
            examples = ROOT / "examples" / "join-workbench"
            customers = (examples / "customers.csv").read_text(encoding="utf-8")
            orders = (examples / "orders.csv").read_text(encoding="utf-8")
            left = call("/api/demo/join/datasets", {"name": "customers", "csv_text": customers})["dataset"]
            right = call("/api/demo/join/datasets", {"name": "orders", "csv_text": orders})["dataset"]

            settings = {
                "left_dataset_id": left["id"],
                "right_dataset_id": right["id"],
                "key_pairs": [{"left": "customer_id", "right": "customer_id"}],
                "suffixes": {"left": "_customer", "right": "_order"},
            }
            left_join = call("/api/demo/join/preview", {**settings, "join_type": "left"})
            inner_join = call("/api/demo/join/preview", {**settings, "join_type": "inner"})
            assert left_join["stats"]["output_row_count"] == 18
            assert left_join["stats"]["unmatched_left_rows"] == 2
            assert left_join["stats"]["unmatched_right_rows"] == 1
            assert inner_join["stats"]["output_row_count"] == 16
            assert left_join["stats"]["many_to_many_key_groups"] == 1
            expansion = left_join["expansion_examples"][0]
            assert (expansion["left_count"], expansion["right_count"], expansion["output_row_count"]) == (3, 5, 15)
            assert len(expansion["joined_rows"]) == 8
            assert left_join["unmatched_left_examples"][0]["values"]["customer_id"] == "1003"
            assert left_join["unmatched_right_examples"][0]["values"]["customer_id"] == "9999"

            saved = call("/api/demo/join/save", {**settings, "join_type": "left", "name": "joined_customers_orders"})["dataset"]
            csv_body, headers = call(f"/api/demo/join/datasets/{saved['id']}/csv", binary=True)
            assert headers.get_content_type() == "text/csv"
            exported_rows = list(csv.DictReader(io.StringIO(csv_body.decode("utf-8"))))
            assert len(exported_rows) == 18
            saved_data = call(f"/api/demo/join/datasets/{saved['id']}")
            assert saved_data["csv_text"] == csv_body.decode("utf-8")
            assert any(item["id"] == saved["id"] for item in call("/api/demo/join/datasets")["datasets"])

            profile = call("/api/demo/v2/profile", {"tables": {"joined_customers_orders": saved_data["csv_text"]}})
            assert any(table["name"] == "joined_customers_orders" for table in profile["profile"]["tables"])
            studio_page = call(f"/studio?dataset_id={saved['id']}", binary=True)[0]
            assert studio_page[:100].lower().startswith(b"<!doctype html")

            assets = ROOT / "dashboard" / "dist" / "assets"
            scripts = list(assets.glob("*.js"))
            assert scripts, "Dashboard build did not emit JavaScript assets"
            bundle = "\n".join(path.read_text(encoding="utf-8") for path in scripts)
            assert "/api/demo/join/preview" in bundle and "dataset_id" in bundle
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    print("PASS: uploaded customer/order examples, inner and left previews, unmatched and expanded rows, saved CSV, and Studio profile handoff")


if __name__ == "__main__":
    main()
