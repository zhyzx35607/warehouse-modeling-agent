#!/usr/bin/env python3
"""启动真实看板，实跑 CSV 导入、透视汇总和下载。"""
from __future__ import annotations

import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "examples" / "pivot-explorer" / "sales.csv"
SERVER_START_TIMEOUT_SECONDS = 15
BROWSER_SMOKE_TIMEOUT_SECONDS = 90


def wait_for_server(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("看板服务意外退出")
        try:
            with urlopen(f"{base}/health", timeout=1):
                return
        except (URLError, TimeoutError):
            time.sleep(0.1)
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
        raise TimeoutError(f"透视表浏览器冒烟超过 {BROWSER_SMOKE_TIMEOUT_SECONDS} 秒") from error
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)


def main() -> int:
    if not CSV_PATH.is_file():
        raise FileNotFoundError(CSV_PATH)
    temp_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pivot-smoke-", dir=temp_parent) as data_dir:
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
            download_dir = Path(data_dir) / "downloads"
            run_browser_smoke([
                "node",
                str(ROOT / "scripts" / "smoke_pivot_explorer_browser.mjs"),
                base,
                str(CSV_PATH),
                str(download_dir),
            ])
            print("透视表冒烟通过：真实入口已导入 sales.csv，完成字段选择、交叉汇总、总计核对和 CSV 下载。")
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
