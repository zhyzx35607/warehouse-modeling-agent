#!/usr/bin/env python3
"""Exercise model schema diff field-contract filtering through the Studio browser UI."""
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
REQUEST_TIMEOUT_SECONDS = 10
SERVER_START_TIMEOUT_SECONDS = 15
BROWSER_SMOKE_TIMEOUT_SECONDS = 90


def request_json(
    url: str,
    payload: dict | None = None,
    *,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict:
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
        response = urlopen(request, timeout=timeout)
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
        Path(tempfile.mkdtemp(prefix="model-contract-export-browser-"))
    )
    screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="model-contract-export-smoke-") as data_directory:
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(Path(data_directory) / "studio-data")
        server_stdout_path = screenshots / "studio-server.stdout.log"
        server_stderr_path = screenshots / "studio-server.stderr.log"
        with server_stdout_path.open("w", encoding="utf-8") as server_stdout, server_stderr_path.open(
            "w", encoding="utf-8"
        ) as server_stderr:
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
                stdout=server_stdout,
                stderr=server_stderr,
            )
            base_url = f"http://127.0.0.1:{port}"
            try:
                startup_deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
                while True:
                    if server.poll() is not None:
                        raise RuntimeError("看板服务意外退出")
                    try:
                        request_json(f"{base_url}/health", timeout=1)
                        break
                    except (URLError, TimeoutError, json.JSONDecodeError):
                        if time.monotonic() >= startup_deadline:
                            raise RuntimeError(
                                f"看板服务未能在 {SERVER_START_TIMEOUT_SECONDS} 秒内启动"
                            )
                        time.sleep(0.1)

                input_directory = Path(data_directory) / "model-input"
                input_directory.mkdir(parents=True)
                input_file = input_directory / "records.csv"
                input_file.write_text(
                    "id,amount,category\n1,10,alpha\n2,20,beta\n",
                    encoding="utf-8",
                )
                tables = {input_file.stem: input_file.read_text(encoding="utf-8")}
                profiled = request_json(f"{base_url}/api/demo/v2/profile", {"tables": tables})
                blueprint = profiled["blueprint"]
                ods_table = next(
                    table for table in blueprint["tables"] if table["name"] == "ods_records"
                )
                original_blueprint = {
                    "tables": [deepcopy(ods_table)],
                    "relationships": [],
                }
                amount_column = next(
                    column for column in original_blueprint["tables"][0]["columns"]
                    if column["name"] == "amount"
                )
                amount_column["nullable"] = True

                first = request_json(
                    f"{base_url}/api/demo/v2/compile",
                    {"tables": tables, "blueprint": original_blueprint},
                )["model_version"]

                unchanged = request_json(
                    f"{base_url}/api/demo/v2/compile",
                    {"tables": tables, "blueprint": deepcopy(original_blueprint)},
                )["model_version"]

                changed_blueprint = deepcopy(original_blueprint)
                changed_table = changed_blueprint["tables"][0]
                changed_table["columns"] = [
                    {**column, "source_column": "id"} if column["name"] == "id" else column
                    for column in changed_table["columns"]
                    if column["name"] != "category"
                ]
                amount_column = next(
                    column for column in changed_table["columns"]
                    if column["name"] == "amount"
                )
                amount_column["type"] = "text"
                amount_column["nullable"] = False
                amount_column["description"] = "Normalized amount"
                changed_table["columns"].append({
                    "name": "segment",
                    "type": "text",
                    "source_column": "category",
                })
                second = request_json(
                    f"{base_url}/api/demo/v2/compile",
                    {"tables": tables, "blueprint": changed_blueprint},
                )["model_version"]

                assert len({first["id"], unchanged["id"], second["id"]}) == 3
                assert first["table_count"] == unchanged["table_count"] == second["table_count"] == 1
                assert first["field_count"] == unchanged["field_count"] == second["field_count"] == 3
                command = [
                    "node",
                    str(ROOT / "scripts" / "smoke_model_contract_export_browser.mjs"),
                    base_url,
                    str(screenshots),
                    first["id"],
                    second["id"],
                    unchanged["id"],
                ]
                browser = subprocess.run(
                    command,
                    cwd=ROOT,
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=BROWSER_SMOKE_TIMEOUT_SECONDS,
                )
                if browser.stdout:
                    print(browser.stdout, end="")
                if browser.stderr:
                    print(browser.stderr, end="", file=sys.stderr)
                if browser.returncode:
                    raise RuntimeError(
                        "字段契约导出浏览器实跑失败，"
                        f"退出码 {browser.returncode}；详情：\n{browser.stderr}"
                    )
                assert "字段契约浏览器校验通过" in browser.stdout, browser.stdout
                assert f"MODEL_CONTRACT_EXPORT_SCREENSHOT=" in browser.stdout, browser.stdout
                print(f"MODEL_CONTRACT_EXPORT_VERSIONS={first['id']},{second['id']}")
                print(f"MODEL_SCHEMA_DIFF_UNCHANGED_VERSION={unchanged['id']}")
                print(f"MODEL_CONTRACT_EXPORT_SCREENSHOT_DIR={screenshots}")
                print(f"MODEL_CONTRACT_EXPORT_SERVER_STDOUT={server_stdout_path}")
                print(f"MODEL_CONTRACT_EXPORT_SERVER_STDERR={server_stderr_path}")
                print(
                    "浏览器实跑通过：无变化、字段新增/删除、类型/描述/可空性/来源变更，"
                    "Markdown/CSV 全量下载及浏览器错误检查均符合预期。"
                )
                return 0
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
