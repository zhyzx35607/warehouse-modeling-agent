#!/usr/bin/env python3
"""Exercise model-version comparison through the real Studio browser UI."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image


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


def assert_readable_screenshot(path: Path) -> None:
    with Image.open(path) as screenshot:
        assert screenshot.format == "PNG", (path, screenshot.format)
        screenshot.verify()

    with Image.open(path) as screenshot:
        screenshot.load()
        assert screenshot.width >= 100 and screenshot.height >= 100, (
            path,
            screenshot.size,
        )
        colors = screenshot.convert("RGB").getcolors(maxcolors=256)
        assert colors is None or len(colors) >= 8, (
            path,
            "截图像素过于单一",
        )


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
        Path(tempfile.mkdtemp(prefix="model-version-compare-browser-"))
    )
    screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="model-version-compare-smoke-") as data_directory:
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(Path(data_directory) / "studio-data")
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
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError("看板服务意外退出")
                try:
                    request_json(f"{base_url}/health")
                    break
                except (URLError, TimeoutError, json.JSONDecodeError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("看板服务未能启动")

            tables = {"records": "id,amount,category\n1,10,alpha\n2,20,beta\n"}
            profiled = request_json(f"{base_url}/api/demo/v2/profile", {"tables": tables})
            original_blueprint = profiled["blueprint"]
            assert [table["name"] for table in original_blueprint["tables"]] == [
                "ods_records",
                "dim_records",
            ]
            original_blueprint["relationships"] = [{
                "source_table": "ods_records",
                "source_columns": ["id"],
                "target_table": "dim_records",
                "target_columns": ["id"],
            }]

            first = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": original_blueprint},
            )["model_version"]

            changed_blueprint = deepcopy(original_blueprint)
            changed_blueprint["tables"] = [
                table for table in changed_blueprint["tables"]
                if table["name"] != "dim_records"
            ]
            changed_blueprint["relationships"] = []
            ods_table = next(
                table for table in changed_blueprint["tables"]
                if table["name"] == "ods_records"
            )
            amount_column = next(
                column for column in ods_table["columns"]
                if column["name"] == "amount"
            )
            amount_column["type"] = "text"
            ods_table["columns"] = [
                column for column in ods_table["columns"]
                if column["name"] != "category"
            ]
            audit_table = deepcopy(ods_table)
            audit_table["name"] = "dim_records_audit"
            audit_table["layer"] = "DIM"
            audit_table["source"] = "ods_records"
            audit_table["comment"] = "DIM 层：records 审计"
            changed_blueprint["tables"].append(audit_table)
            second = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": changed_blueprint},
            )["model_version"]

            sorted_blueprint = deepcopy(changed_blueprint)
            sorted_blueprint["tables"].sort(key=lambda table: table["name"])
            for table in sorted_blueprint["tables"]:
                table["columns"].sort(key=lambda column: column["name"])
            sorted_blueprint["relationships"].sort(
                key=lambda relationship: json.dumps(
                    relationship,
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            third = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": sorted_blueprint},
            )["model_version"]

            version_ids = [first["id"], second["id"], third["id"]]
            assert len(set(version_ids)) == 3, version_ids
            assert first["table_count"] == 2 and second["table_count"] == 2
            assert first["field_count"] == 6
            assert second["field_count"] == 4 and third["field_count"] == 4

            browser = subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_model_version_compare_browser.mjs"),
                    base_url,
                    str(screenshots),
                    *version_ids,
                ],
                cwd=ROOT,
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
                    f"模型版本比较浏览器实跑失败，退出码 {browser.returncode}"
                )

            screenshot_names = (
                "forward",
                "located-removed-relationship",
                "reverse",
                "sorted-only",
            )
            expected_screenshots = {
                (screenshots / f"model-version-compare-{name}.png").resolve()
                for name in screenshot_names
            }
            for screenshot in expected_screenshots:
                assert screenshot.is_file() and screenshot.stat().st_size > 0, screenshot
                assert_readable_screenshot(screenshot)

            screenshot_paths = re.findall(
                r"^MODEL_VERSION_COMPARE_SCREENSHOT_[A-Z_]+=(.+)$",
                browser.stdout,
                re.MULTILINE,
            )
            assert len(screenshot_paths) == len(expected_screenshots), browser.stdout
            assert {Path(path).resolve() for path in screenshot_paths} == expected_screenshots, (
                screenshot_paths,
                expected_screenshots,
            )
            print(f"MODEL_VERSION_COMPARE_VERSIONS={','.join(version_ids)}")
            print(f"MODEL_VERSION_COMPARE_SCREENSHOT_DIR={screenshots}")
            print(
                "浏览器实跑通过：差异项定位、删除项完整旧版定义、JSON 下载、"
                "正反向比较和仅调整排序的零差异比较均符合预期。"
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
