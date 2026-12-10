#!/usr/bin/env python3
"""通过真实看板与浏览器验证拆列、拼接、预览和 CSV 下载。"""
from __future__ import annotations

import csv
import io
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
from urllib.parse import quote
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SOURCE_CSV = '''规格,姓,名,城市,编号
"棉麻，M，蓝",林,小雨,上海,A1
"羊毛，L",林,,北京,A2
"灯芯绒，均码，藏青，修身",张,三,杭州,A3
,李,雷,,南京,A4
'''


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _csv_rows(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
    return reader.fieldnames or [], list(reader)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix=".column-split-merge-smoke-", dir=ROOT) as temp_directory:
        temp_path = Path(temp_directory)
        csv_path = temp_path / "中文规格.csv"
        csv_path.write_text(SOURCE_CSV, encoding="utf-8")

        port = _available_port()
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(temp_path / "studio-data")
        process = subprocess.Popen(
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

        def call(path: str) -> tuple[bytes, object]:
            try:
                response = urlopen(base_url + path, timeout=5)
            except HTTPError as error:
                response = error
            with response:
                content = response.read()
                assert response.code == 200, (path, response.code, content[:500])
                return content, response.headers

        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("看板服务未能启动")
                try:
                    call("/health")
                    break
                except (AssertionError, URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("等待看板服务启动超时")

            # 页面已完成操作并触发下载；再从当前数据 API 核对全量数据与下载一致。
            browser_result = subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_column_split_merge_browser.mjs"),
                    base_url,
                    str(csv_path),
                    str(temp_path),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            # Browser runner reports its dataset identifier for a final server-side check.
            if browser_result.stdout:
                print(browser_result.stdout, end="")
            if browser_result.stderr:
                print(browser_result.stderr, end="", file=sys.stderr)
            if browser_result.returncode:
                raise RuntimeError(f"字段拆分与拼接浏览器实跑失败，退出码 {browser_result.returncode}")
            match = re.search(r"^COLUMN_SPLIT_MERGE_DATASET_ID=(.+)$", browser_result.stdout, re.MULTILINE)
            if not match:
                raise RuntimeError("浏览器实跑没有返回导入的数据表编号")
            result, _ = call(f"/api/demo/join/datasets/{quote(match.group(1), safe='')}")
            columns, rows = _csv_rows(json.loads(result)["csv_text"].encode("utf-8"))
            expected_columns = ["规格", "材质", "尺码", "规格其他", "姓", "姓名", "名", "城市", "编号"]
            assert columns == expected_columns, columns
            assert rows[0]["姓名"] == "林 小雨"
            assert rows[1]["姓名"] == "林"
            assert rows[3]["姓名"] == "李 雷"
            assert rows[0]["规格"] == "棉麻，M，蓝" and rows[0]["材质"] == "棉麻"
            assert rows[1]["规格其他"] == "" and rows[2]["规格其他"] == "藏青，修身"
            assert rows[3]["规格"] == "" and rows[3]["材质"] == ""
            assert len(rows) == 4
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    print("字段拆分与拼接端到端冒烟通过：页面导入、样本预览、确认应用、字段选择和 CSV 下载结果一致。")


if __name__ == "__main__":
    main()
