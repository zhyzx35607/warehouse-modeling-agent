#!/usr/bin/env python3
"""通过真实看板、CSV 导入和浏览器操作验证字段画像。"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "examples" / "column-profile" / "profile_sample.csv"


def request_json(url: str) -> dict:
    with urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="column-profile-smoke-") as data_dir:
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(Path(data_dir) / "studio-data")
        server = subprocess.Popen(
            [sys.executable, "-m", "warehouse_demo", "--serve", "--host", "127.0.0.1", "--port", str(port)],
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
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("看板服务未能启动")

            browser = subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_column_profile_browser.mjs"),
                    base_url,
                    str(CSV_PATH),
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
                raise RuntimeError(f"字段画像浏览器实跑失败，退出码 {browser.returncode}")

            match = re.search(r"^COLUMN_PROFILE_DATASET_ID=(.+)$", browser.stdout, re.MULTILINE)
            if not match:
                raise RuntimeError("浏览器实跑没有返回导入的数据表编号")
            dataset_id = match.group(1)
            dataset_list = request_json(f"{base_url}/api/demo/join/datasets")
            dataset = next(item for item in dataset_list["datasets"] if item["id"] == dataset_id)
            assert dataset["row_count"] == 6, dataset

            quality = request_json(f"{base_url}/api/demo/join/datasets/{dataset_id}/quality")
            assert quality["quality"]["rows"] == 6
            assert quality["quality"]["missing_cells"] == 2
            assert quality["columns"] == ["amount", "channel", "event_date", "comment"]
            assert [profile["column"] for profile in quality["profiles"]] == quality["columns"]

            profiles = {}
            for column in quality["columns"]:
                profiles[column] = request_json(
                    f"{base_url}/api/demo/join/datasets/{dataset_id}/columns/{column}/profile"
                )
                overview_profile = next(
                    profile for profile in quality["profiles"] if profile["column"] == column
                )
                assert overview_profile == profiles[column]

            amount = profiles["amount"]
            assert amount["kind"] == "numeric"
            assert amount["non_null_count"] == 5 and amount["null_count"] == 1
            assert math.isclose(amount["null_ratio"], 1 / 6)
            assert math.isclose(amount["non_null_rate"], 5 / 6)
            assert amount["unique_count"] == 5
            assert amount["distribution"]["min"] == 8.5
            assert amount["distribution"]["max"] == 32
            assert math.isclose(amount["distribution"]["average"], 18.4)

            channel = profiles["channel"]
            assert channel["kind"] == "text"
            assert channel["common_values"][0]["value"] == "organic"
            assert channel["common_values"][0]["count"] == 3

            event_date = profiles["event_date"]
            assert event_date["kind"] == "date"
            assert event_date["distribution"]["type"] == "date_range"
            assert event_date["distribution"]["min"] == "2026-01-01"
            assert event_date["distribution"]["max"] == "2026-01-06"

            comment = profiles["comment"]
            assert comment["kind"] == "text"
            assert comment["non_null_count"] == 5 and comment["null_count"] == 1
            assert comment["distribution"]["type"] == "text_length"
            assert comment["distribution"]["min"] == 5
            assert comment["distribution"]["max"] == 11
            assert math.isclose(comment["distribution"]["average"], 8.8)

            print("HTTP 实跑通过：总览画像与单字段接口一致，四个字段统计均与真实 CSV 内容一致。")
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
