#!/usr/bin/env python3
"""Exercise schema-change previews through the real Studio browser UI."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def request_json(url: str, payload: dict | None = None) -> dict:
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(
        url,
        data=body,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=60)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        assert response.status == 200, (
            url,
            response.status,
            response_body[:1000],
        )
    result = json.loads(response_body.decode("utf-8"))
    assert isinstance(result, dict), (url, result)
    return result


def wait_for_server(server: subprocess.Popen, base_url: str) -> None:
    for _ in range(100):
        if server.poll() is not None:
            raise RuntimeError(f"看板服务意外退出，退出码 {server.returncode}")
        try:
            request_json(f"{base_url}/health")
            return
        except (URLError, TimeoutError, json.JSONDecodeError):
            time.sleep(0.1)
    raise RuntimeError("看板服务未能启动")


def remove_field(blueprint: dict, name: str) -> None:
    removed_names = {name}
    while True:
        newly_removed = set()
        for table in blueprint["tables"]:
            kept_columns = []
            for column in table["columns"]:
                if column["name"] in removed_names or column.get("source_column") in removed_names:
                    newly_removed.add(column["name"])
                else:
                    kept_columns.append(column)
            table["columns"] = kept_columns
        newly_removed -= removed_names
        if not newly_removed:
            return
        removed_names.update(newly_removed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots-dir", type=Path, help="保留浏览器验收截图的目录")
    arguments = parser.parse_args()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    screenshots = (
        arguments.screenshots_dir.resolve()
        if arguments.screenshots_dir else
        Path(tempfile.mkdtemp(prefix="schema-change-preview-browser-"))
    )
    screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="schema-change-preview-smoke-") as data_directory:
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(Path(data_directory) / "studio-data")
        environment.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/root/.cache/ms-playwright")
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "warehouse_demo",
                "--serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            wait_for_server(server, base_url)

            tables = {
                "orders": (
                    "order_id,order_date,amount,added_metric,retired_amount\n"
                    "1,2026-01-01,10,3,7\n"
                    "2,2026-01-02,20,5,9\n"
                )
            }
            profiled = request_json(f"{base_url}/api/demo/v2/profile", {"tables": tables})
            before_blueprint = deepcopy(profiled["blueprint"])
            after_blueprint = deepcopy(profiled["blueprint"])
            ods_before = next(
                table for table in before_blueprint["tables"]
                if table["name"] == "ods_orders"
            )
            ods_after = next(
                table for table in after_blueprint["tables"]
                if table["name"] == "ods_orders"
            )
            assert {column["name"] for column in ods_before["columns"]} >= {
                "amount", "retired_amount", "added_metric"
            }

            remove_field(before_blueprint, "added_metric")
            remove_field(after_blueprint, "retired_amount")
            amount_after = next(
                column for column in ods_after["columns"] if column["name"] == "amount"
            )
            amount_after["type"] = "text"

            before = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": before_blueprint},
            )["model_version"]
            after = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": after_blueprint},
            )["model_version"]
            assert before["id"] != after["id"]

            browser = subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_schema_change_preview_browser.mjs"),
                    base_url,
                    str(screenshots),
                    before["id"],
                    after["id"],
                ],
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            if browser.stdout:
                print(browser.stdout, end="")
            if browser.stderr:
                print(browser.stderr, end="", file=sys.stderr)
            if browser.returncode:
                raise RuntimeError(
                    f"Schema-change preview browser run failed with exit code {browser.returncode}"
                )

            screenshot = screenshots / "schema-change-preview.png"
            assert screenshot.is_file() and screenshot.stat().st_size > 0, screenshot
            print(f"SCHEMA_CHANGE_PREVIEW_VERSIONS={before['id']},{after['id']}")
            print(f"SCHEMA_CHANGE_PREVIEW_SCREENSHOT={screenshot}")
            print("浏览器实跑通过：新增、删除和类型变更预览、下游影响及 JSON 导出均符合预期。")
            return 0
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            print(f"SCHEMA_CHANGE_PREVIEW_SERVER_EXIT={server.returncode}")


if __name__ == "__main__":
    raise SystemExit(main())
