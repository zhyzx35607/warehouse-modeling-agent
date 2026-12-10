#!/usr/bin/env python3
"""使用真实 CSV 验证图表页面、字段聚合与 PNG 下载。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "examples" / "pivot-explorer" / "sales.csv"
SERVER_START_TIMEOUT_SECONDS = 15
BROWSER_SMOKE_TIMEOUT_SECONDS = 90


def request_json(url: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_server(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("看板服务意外退出")
        try:
            remaining = deadline - time.monotonic()
            with urlopen(f"{base}/health", timeout=min(1.0, remaining)):
                return
        except (URLError, TimeoutError):
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    raise RuntimeError(f"看板服务未能在 {SERVER_START_TIMEOUT_SECONDS} 秒内启动")


def run_browser_smoke(command: list[str]) -> None:
    process = subprocess.Popen(command, cwd=ROOT, start_new_session=True)
    try:
        process.communicate(timeout=BROWSER_SMOKE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise TimeoutError(
            f"图表浏览器冒烟超过 {BROWSER_SMOKE_TIMEOUT_SECONDS} 秒"
        ) from error
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)


def main() -> int:
    csv_text = CSV_PATH.read_text(encoding="utf-8")
    temp_parent = ROOT / ".tmp"
    temp_parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chart-smoke-", dir=temp_parent) as data_dir:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = os.environ.copy()
        env["WAREHOUSE_STUDIO_DATA"] = str(Path(data_dir) / "studio-data")
        server = subprocess.Popen(
            [sys.executable, "-m", "warehouse_demo", "--serve", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            wait_for_server(server, base)

            imported = request_json(
                f"{base}/api/demo/join/datasets",
                {"name": CSV_PATH.name, "csv_text": csv_text},
            )
            dataset_id = imported["dataset"]["id"]
            categories = ("Region", "Month")
            download_dir = Path(data_dir) / "downloads"
            run_browser_smoke(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_data_chart_browser.mjs"),
                    base,
                    dataset_id,
                    str(download_dir),
                ],
            )
            for category in categories:
                image_path = download_dir / f"sales_csv_{category}_Sales.png"
                with Image.open(image_path) as image:
                    image.verify()
                with Image.open(image_path) as image:
                    if image.format != "PNG" or image.size != (900, 520):
                        raise AssertionError(f"{image_path.name} 尺寸或格式不符合预期：{image.format} {image.size}")
                    teal_pixels = sum(pixel == (8, 127, 140) for pixel in image.convert("RGB").getdata())
                    minimum_pixels = 1000 if category == "Region" else 100
                    if teal_pixels < minimum_pixels:
                        raise AssertionError(f"{image_path.name} 缺少所选字段对应的图表内容：{teal_pixels} 个标记像素")
            print("图表冒烟通过：真实 sales.csv 已导入；页面生成并下载两类 PNG，文件可打开且包含图表像素。")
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
