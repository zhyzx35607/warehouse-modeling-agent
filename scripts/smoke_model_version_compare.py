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


def run_browser_phase(
    base_url: str,
    screenshots: Path,
    phase: str,
    phase_arguments: list[str],
    expected_screenshot_names: tuple[str, ...],
) -> None:
    stdout_path = screenshots / f"browser-{phase}.stdout.log"
    stderr_path = screenshots / f"browser-{phase}.stderr.log"
    command = [
        "node",
        str(ROOT / "scripts" / "smoke_model_version_compare_browser.mjs"),
        base_url,
        str(screenshots),
        phase,
        *phase_arguments,
    ]
    with stdout_path.open("w", encoding="utf-8") as stdout_file, stderr_path.open(
        "w", encoding="utf-8"
    ) as stderr_file:
        browser = subprocess.run(
            command,
            cwd=ROOT,
            text=True,
            stdout=stdout_file,
            stderr=stderr_file,
            check=False,
        )

    stdout = stdout_path.read_text(encoding="utf-8")
    stderr = stderr_path.read_text(encoding="utf-8")
    if stdout:
        print(stdout, end="")
    if stderr:
        print(stderr, end="", file=sys.stderr)
    if browser.returncode:
        raise RuntimeError(
            f"模型版本比较浏览器 {phase} 阶段实跑失败，退出码 {browser.returncode}；"
            f"详见 {stdout_path} 和 {stderr_path}"
        )

    assert f"浏览器 {phase} 阶段通过" in stdout, (phase, stdout)
    assert f"MODEL_VERSION_COMPARE_API_REQUESTS_{phase.upper()}=" in stdout, (
        phase,
        stdout,
    )
    screenshot_paths = re.findall(
        r"^MODEL_VERSION_COMPARE_SCREENSHOT_[A-Z_]+=(.+)$",
        stdout,
        re.MULTILINE,
    )
    expected_screenshots = {
        (screenshots / f"model-version-compare-{name}.png").resolve()
        for name in expected_screenshot_names
    }
    assert len(screenshot_paths) == len(expected_screenshots), (phase, stdout)
    assert {Path(path).resolve() for path in screenshot_paths} == expected_screenshots, (
        phase,
        screenshot_paths,
        expected_screenshots,
    )
    for screenshot in expected_screenshots:
        assert screenshot.is_file() and screenshot.stat().st_size > 0, screenshot
        assert_readable_screenshot(screenshot)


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
        server_stdout_path = screenshots / "studio-server.stdout.log"
        server_stderr_path = screenshots / "studio-server.stderr.log"
        server_stdout_file = server_stdout_path.open("w", encoding="utf-8")
        server_stderr_file = server_stderr_path.open("w", encoding="utf-8")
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
            stdout=server_stdout_file,
            stderr=server_stderr_file,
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

            run_browser_phase(
                base_url,
                screenshots,
                "empty",
                [],
                ("empty",),
            )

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

            run_browser_phase(
                base_url,
                screenshots,
                "insufficient",
                [first["id"]],
                ("insufficient",),
            )
            run_browser_phase(
                base_url,
                screenshots,
                "single",
                [first["id"]],
                ("single-saved-model-sql",),
            )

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
                {**column, "name": "segment", "source_column": "category"}
                if column["name"] == "category" else column
                for column in ods_table["columns"]
            ]
            audit_table = deepcopy(ods_table)
            audit_table["name"] = "dim_records_audit"
            audit_table["layer"] = "DIM"
            audit_table["source"] = "ods_records"
            audit_table["comment"] = "DIM 层：records 审计"
            audit_table["columns"] = [
                {key: value for key, value in column.items() if key != "source_column"}
                for column in audit_table["columns"]
            ]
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
            assert second["field_count"] == 6 and third["field_count"] == 6
            snapshots = [
                request_json(f"{base_url}/api/demo/v2/model-versions/{version_id}")
                for version_id in version_ids
            ]
            for snapshot, metadata, blueprint in zip(
                snapshots,
                (first, second, third),
                (original_blueprint, changed_blueprint, sorted_blueprint),
                strict=True,
            ):
                assert snapshot["version"] == metadata, snapshot
                assert snapshot["blueprint"] == blueprint, snapshot
            (screenshots / "temporary-models.json").write_text(
                json.dumps({"tables": tables, "versions": snapshots}, ensure_ascii=False, indent=2)
                + "\n",
                encoding="utf-8",
            )

            run_browser_phase(
                base_url,
                screenshots,
                "compare",
                version_ids,
                (
                    "forward",
                    "forward-sql",
                    "renamed-field",
                    "located-removed-relationship",
                    "reverse",
                    "sorted-only",
                    "same-version",
                ),
            )
            assert [
                request_json(f"{base_url}/api/demo/v2/model-versions/{version_id}")
                for version_id in version_ids
            ] == snapshots, "比较、SQL 预览与下载不得修改已保存版本"
            assert request_json(f"{base_url}/api/demo/v2/model-versions")["versions"] == sorted(
                (first, second, third),
                key=lambda version: (version["created_at"], version["id"]),
                reverse=True,
            ), "浏览器不得新增或删除模型版本"
            print("通过：比较、SQL 预览、复制与下载前后，三份版本快照及版本列表完全不变。")
            print(f"MODEL_VERSION_COMPARE_VERSIONS={','.join(version_ids)}")
            print(f"MODEL_VERSION_COMPARE_SCREENSHOT_DIR={screenshots}")
            print(f"MODEL_VERSION_COMPARE_SERVER_STDOUT={server_stdout_path}")
            print(f"MODEL_VERSION_COMPARE_SERVER_STDERR={server_stderr_path}")
            print(
                "浏览器实跑通过：空版本、单版本提示、单版本 SQL 预览复制下载、"
                "字段新增/删除/类型变化、改名按删除新增、正反向 SQL 逐行比较、"
                "相同内容和定位截图均符合预期。"
            )
            return 0
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            server_stdout_file.close()
            server_stderr_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
