#!/usr/bin/env python3
"""Smoke-test selected-model SQL preview over the local Studio HTTP API."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import subprocess
import tempfile
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RETAIL_DATA = ROOT / "examples" / "retail"
MODEL_BLUEPRINT = ROOT / "docs" / "ci-recovery" / "retail" / "model-blueprint.json"
SELECTED_MODEL = "ads_sales"
EXPECTED_SQL = (
    'CREATE TABLE "ads_sales" (\n'
    '  "sold_at" TEXT,\n'
    '  "sum_quantity" INTEGER,\n'
    '  "sum_unit_price" DECIMAL(5,2),\n'
    '  "sum_sales_amount" DECIMAL(5,2),\n'
    '  "row_count" INTEGER\n'
    ");\n\n"
    'INSERT INTO "ads_sales" ("sold_at", "sum_quantity", "sum_unit_price", "sum_sales_amount", "row_count")\n'
    'SELECT "sold_at" AS "sold_at", "sum_quantity" AS "sum_quantity", "sum_unit_price" AS "sum_unit_price", "sum_sales_amount" AS "sum_sales_amount", "row_count" AS "row_count"\n'
    'FROM "dws_sales";\n'
)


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
    retail_tables = {
        path.stem: path.read_text(encoding="utf-8")
        for path in sorted(RETAIL_DATA.glob("*.csv"))
    }
    assert set(retail_tables) == {"customers", "products", "sales"}, retail_tables.keys()
    blueprint = json.loads(MODEL_BLUEPRINT.read_text(encoding="utf-8"))

    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    httpd = None
    worker = None
    try:
        with tempfile.TemporaryDirectory(
            prefix="model-sql-preview-smoke-",
            dir=os.environ.get("TMPDIR"),
        ) as data_directory:
            os.environ["WAREHOUSE_STUDIO_DATA"] = data_directory
            from warehouse_demo import server

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            base_url = f"http://127.0.0.1:{httpd.server_port}"

            versions_before = request_json(base_url, "/api/demo/v2/model-versions")
            assert versions_before == {"versions": []}
            data_path = Path(data_directory)
            before_preview = directory_state(data_path)

            profile = request_json(base_url, "/api/demo/v2/profile", {"tables": retail_tables})
            profile_tables = {table["name"]: table for table in profile["profile"]["tables"]}
            assert {"customers", "products", "sales"} <= profile_tables.keys(), profile_tables.keys()
            assert profile_tables["customers"]["row_count"] == 3
            assert profile_tables["products"]["row_count"] == 3
            assert profile_tables["sales"]["row_count"] == 6
            print(
                "本地示例：examples/retail/{customers,products,sales}.csv（3/3/6 行）；"
                "模型：docs/ci-recovery/retail/model-blueprint.json",
                flush=True,
            )

            preview = request_json(base_url, "/api/demo/v2/preview", {
                "blueprint": blueprint,
                "dialect": "sqlite",
                "model_name": SELECTED_MODEL,
            })

            assert preview == {
                "dialect": "sqlite",
                "model_name": SELECTED_MODEL,
                "sql": EXPECTED_SQL,
            }, preview
            assert preview["sql"].count("CREATE TABLE") == 1
            assert 'INSERT INTO "ads_sales"' in preview["sql"]
            assert 'FROM "dws_sales";' in preview["sql"]
            assert 'CREATE TABLE "dws_sales"' not in preview["sql"]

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
            print("副作用核对：预览前后模型版本均为空，数据目录逐项逐字节一致，SQLite 产物为 0。")

            compiled = request_json(base_url, "/api/demo/v2/compile", {
                "tables": retail_tables,
                "blueprint": blueprint,
            })
            model_version = compiled.get("model_version")
            assert isinstance(model_version, dict), compiled
            version_id = model_version.get("id")
            assert isinstance(version_id, str) and re.fullmatch(r"[0-9a-f]{32}", version_id), model_version

            saved_version_detail = request_json(
                base_url,
                f"/api/demo/v2/model-versions/{version_id}",
            )
            assert saved_version_detail["version"] == model_version, saved_version_detail
            assert saved_version_detail["blueprint"] == blueprint, saved_version_detail
            versions_after_compile = request_json(base_url, "/api/demo/v2/model-versions")
            assert versions_after_compile == {"versions": [model_version]}, versions_after_compile

            data_after_compile = directory_state(data_path)
            saved_databases = [
                path for path in data_path.rglob("*")
                if path.is_file() and path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}
            ]
            assert len(saved_databases) == 1, saved_databases
            subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_model_sql_preview_browser.mjs"),
                    base_url,
                    version_id,
                    SELECTED_MODEL,
                ],
                cwd=ROOT,
                check=True,
            )
            assert request_json(base_url, "/api/demo/v2/model-versions") == versions_after_compile
            assert directory_state(data_path) == data_after_compile
            print(
                "已保存详情副作用核对：浏览器预览前后模型版本、SQLite 产物和数据目录均保持不变。"
            )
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
        "PASS: local Studio HTTP preview uses the repository retail CSVs and model, "
        "returns only ads_sales SQL, leaves the draft preview side-effect free, "
        "and keeps saved model details unchanged after browser preview."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
