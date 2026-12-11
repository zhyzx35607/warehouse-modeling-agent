"""通过本地 HTTP 服务验证筛选方案保存、重载、应用和导出。"""
from __future__ import annotations

import csv
import io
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
sys.path.insert(0, str(ROOT))


def _start_app(data_directory: Path) -> tuple[subprocess.Popen, str]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    base = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["WAREHOUSE_STUDIO_DATA"] = str(data_directory)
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

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"看板服务进程提前退出，状态码为 {process.returncode}")
        try:
            with urlopen(base + "/health", timeout=1) as response:
                if json.loads(response.read()).get("status") == "ok":
                    return process, base
        except (OSError, URLError, json.JSONDecodeError):
            time.sleep(0.1)

    _stop_app(process)
    raise AssertionError("看板服务在 15 秒内未就绪")


def _stop_app(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _call(
    base: str,
    path: str,
    payload: dict | None = None,
    method: str | None = None,
    expected_status: int = 200,
) -> tuple[bytes, object]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base + path,
        data=body,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        assert response.code == expected_status, (path, response.code, response_body[:500])
        return response_body, response.headers


def _json(
    base: str,
    path: str,
    payload: dict | None = None,
    method: str | None = None,
) -> dict:
    return json.loads(_call(base, path, payload, method)[0])


def main() -> None:
    source_path = ROOT / "examples" / "ecommerce-csv" / "orders.csv"
    source_csv = source_path.read_text(encoding="utf-8")
    source_rows = list(csv.DictReader(io.StringIO(source_csv, newline="")))
    expected_rows = [row for row in source_rows if row["status"] == "paid"]
    assert expected_rows, "真实订单 CSV 中没有可用于验证的已付款订单"

    with tempfile.TemporaryDirectory(prefix=".query-presets-smoke-", dir=ROOT) as data_directory:
        persistent_data_directory = Path(data_directory)
        process, base = _start_app(persistent_data_directory)
        try:
            assert _json(base, "/health")["status"] == "ok"
            uploaded = _json(base, "/api/demo/join/datasets", {
                "name": source_path.name,
                "csv_text": source_csv,
            })["dataset"]
            dataset_id = uploaded["id"]
            dataset_path = f"/api/demo/join/datasets/{dataset_id}"
            presets_path = f"{dataset_path}/query-presets"
            other_uploaded = _json(base, "/api/demo/join/datasets", {
                "name": "other-orders.csv",
                "csv_text": source_csv,
            })["dataset"]
            other_presets_path = f"/api/demo/join/datasets/{other_uploaded['id']}/query-presets"
            assert other_uploaded["id"] != dataset_id
            created = _json(base, presets_path, {
                "name": "已付款订单",
                "conditions": [{
                    "field": "status",
                    "operator": "eq",
                    "value": "paid",
                }],
            })["preset"]
            assert created["name"] == "已付款订单"
            assert _json(base, presets_path)["presets"] == [created]
        finally:
            _stop_app(process)

        # 重新启动真实 CLI 服务并重读方案，模拟用户刷新页面后再次打开同一数据集。
        process, base = _start_app(persistent_data_directory)
        try:
            persisted_dataset = _json(base, dataset_path)
            assert persisted_dataset["csv_text"] == source_csv
            presets = _json(base, presets_path)["presets"]
            assert presets == [created]
            assert _json(base, other_presets_path)["presets"] == []

            other_preset_path = f"{other_presets_path}/{created['id']}"
            _call(base, f"{other_preset_path}/apply", {}, expected_status=404)
            _call(base, f"{other_preset_path}/export.csv", expected_status=404)
            _call(
                base,
                f"{other_preset_path}/rename",
                {"name": "越界重命名"},
                expected_status=404,
            )
            _call(base, other_preset_path, method="DELETE", expected_status=404)
            assert _json(base, presets_path)["presets"] == [created]

            applied = _json(base, f"{presets_path}/{created['id']}/apply", {"limit": 100})
            expected_columns = list(source_rows[0])
            assert applied["columns"] == expected_columns
            assert applied["rows"] == expected_rows
            assert applied["row_count"] == len(expected_rows)
            assert applied["truncated"] is False

            exported_csv, headers = _call(base, f"{presets_path}/{created['id']}/export.csv")
            assert headers.get_content_type() == "text/csv"
            exported = list(csv.DictReader(io.StringIO(exported_csv.decode("utf-8"), newline="")))
            assert exported == expected_rows
            assert list(csv.reader(io.StringIO(exported_csv.decode("utf-8"))))[0] == expected_columns

            renamed = _json(base, f"{presets_path}/{created['id']}/rename", {
                "name": "复查后的已付款订单",
            })["preset"]
            assert renamed["name"] == "复查后的已付款订单"
            assert _json(base, presets_path)["presets"] == [renamed]
            _json(base, f"{presets_path}/{created['id']}", method="DELETE")
            assert _json(base, presets_path)["presets"] == []
        finally:
            _stop_app(process)

    print(
        "通过：真实订单 CSV 共核对 "
        f"{len(source_rows)} 行，已付款预览与导出均为 {len(expected_rows)} 行；"
        "服务重启后方案仍可读取并应用，重命名、删除及第二数据集隔离均通过。"
    )


if __name__ == "__main__":
    main()
