#!/usr/bin/env python3
"""使用真实 CSV 通过运行中的看板验证图表数据接口。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "examples" / "pivot-explorer" / "sales.csv"
PLAYWRIGHT_SMOKE = ROOT / "dashboard" / "scripts" / "smoke-data-chart-export.mjs"


def request_json(url: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def verify_downloaded_png(path: Path) -> tuple[int, int]:
    image = path.read_bytes()
    if len(image) < 24 or image[:8] != b"\x89PNG\r\n\x1a\n" or image[12:16] != b"IHDR":
        raise AssertionError("图表下载结果不是有效的 PNG 文件")
    width, height = struct.unpack(">II", image[16:24])
    if width < 1 or height < 1:
        raise AssertionError(f"PNG 图片尺寸无效：{width}x{height}")
    return width, height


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
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError("看板服务意外退出")
                try:
                    request_json(f"{base}/health")
                    break
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("看板服务未能启动")

            imported = request_json(
                f"{base}/api/demo/join/datasets",
                {"name": CSV_PATH.name, "csv_text": csv_text},
            )
            dataset_id = imported["dataset"]["id"]
            expected = {
                "Region": {"categories": ["North", "South"], "values": [440.0, 380.0]},
                "Month": {"categories": ["2025-01", "2025-02"], "values": [380.0, 440.0]},
            }
            for category, result in expected.items():
                query = urlencode({"category": category, "value": "Sales"})
                chart = request_json(f"{base}/api/demo/data-chart/{dataset_id}?{query}")
                actual = {key: chart[key] for key in ("categories", "values")}
                if actual != result or chart.get("category_field") != category or chart.get("value_field") != "Sales":
                    raise AssertionError(f"{category}/Sales 图表数据不符合 CSV：{chart}")

            png_path = Path(data_dir) / "sales-region-sales.png"
            subprocess.run(
                [
                    "node",
                    str(PLAYWRIGHT_SMOKE),
                    base,
                    str(dataset_id),
                    str(png_path),
                ],
                cwd=ROOT / "dashboard",
                check=True,
                timeout=60,
            )
            width, height = verify_downloaded_png(png_path)
            if (width, height) != (900, 520):
                raise AssertionError(f"PNG 图片尺寸与画布不符：{width}x{height}")
            print(
                "图表冒烟通过：真实 sales.csv 已导入；Region/Sales 与 Month/Sales 汇总正确；"
                f"浏览器生成并下载 PNG（{width}x{height}）。"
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
