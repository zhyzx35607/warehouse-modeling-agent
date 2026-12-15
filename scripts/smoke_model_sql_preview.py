#!/usr/bin/env python3
"""Smoke-test selected-model SQL preview over the local Studio HTTP API."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def request_json(base_url: str, path: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base_url + path,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method="POST" if payload is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        assert response.status == 200, (
            path,
            response.status,
            response_body[:1000].decode("utf-8", errors="replace"),
        )
        result = json.loads(response_body)
        assert isinstance(result, dict), (path, result)
        return result


def directory_state(directory: Path) -> tuple[tuple[str, str, bytes | None], ...]:
    state = []
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if path.is_dir():
            state.append((relative, "directory", None))
        elif path.is_file():
            state.append((relative, "file", path.read_bytes()))
        else:
            state.append((relative, "other", None))
    return tuple(state)


def main() -> int:
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    httpd = None
    worker = None
    try:
        with tempfile.TemporaryDirectory(prefix="model-sql-preview-smoke-") as data_directory:
            os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
            from warehouse_demo import server

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            base_url = f"http://127.0.0.1:{httpd.server_port}"

            blueprint = {
                "tables": [
                    {
                        "name": "ods_orders",
                        "layer": "ODS",
                        "source": "orders.csv",
                        "columns": [{"name": "order_id", "type": "integer"}],
                    },
                    {
                        "name": "ods_customers",
                        "layer": "ODS",
                        "source": "customers.csv",
                        "columns": [{"name": "customer_id", "type": "integer"}],
                    },
                ],
                "relationships": [],
            }
            selected_model = "ods_orders"
            versions_before = request_json(base_url, "/api/demo/v2/model-versions")
            assert versions_before == {"versions": []}
            data_path = Path(data_directory)
            before_preview = directory_state(data_path)

            preview = request_json(base_url, "/api/demo/v2/preview", {
                "blueprint": blueprint,
                "dialect": "sqlite",
                "model_name": selected_model,
            })

            expected_sql = (
                "-- Load the source data into this ODS table before running the INSERT statements.\n"
                'CREATE TABLE "ods_orders" (\n  "order_id" INTEGER\n);\n'
            )
            assert preview == {
                "dialect": "sqlite",
                "model_name": selected_model,
                "sql": expected_sql,
            }, preview
            assert "ods_customers" not in preview["sql"]

            versions_after = request_json(base_url, "/api/demo/v2/model-versions")
            assert versions_after == versions_before, versions_after
            assert directory_state(data_path) == before_preview
            persistent_databases = [
                path for path in data_path.rglob("*")
                if path.is_file() and path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}
            ]
            assert not persistent_databases, persistent_databases

            subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_model_sql_preview_browser.mjs"),
                    base_url,
                ],
                cwd=ROOT,
                check=True,
            )
            assert request_json(base_url, "/api/demo/v2/model-versions") == versions_before
            assert directory_state(data_path) == before_preview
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
        "PASS: local Studio HTTP preview returns only the selected model SQL and "
        "leaves data files, SQLite artifacts, and model versions unchanged."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
