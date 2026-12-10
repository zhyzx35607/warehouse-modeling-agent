"""通过真实看板服务验证 CSV 字段取值统一流程。"""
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
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _csv_rows(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
    return reader.fieldnames or [], list(reader)


def main() -> None:
    source_path = ROOT / "examples" / "value-mapping" / "regions.csv"
    source_csv = source_path.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix=".value-mapping-smoke-", dir=ROOT) as data_directory:
        port = _available_port()
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = data_directory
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

        def call(path: str, payload: dict | None = None) -> tuple[bytes, object]:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            request = Request(
                base_url + path,
                data=body,
                headers={"Content-Type": "application/json"},
            )
            try:
                response = urlopen(request, timeout=3)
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

            subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts" / "smoke_value_mapping_browser.mjs"),
                    base_url,
                    str(source_path),
                ],
                cwd=ROOT,
                check=True,
            )

            uploaded = json.loads(call("/api/demo/join/datasets", {
                "name": source_path.name,
                "csv_text": source_csv,
            })[0])["dataset"]
            dataset_id = uploaded["id"]
            dataset_path = f"/api/demo/join/datasets/{dataset_id}"
            mapping = {
                "column": "region",
                "source_values": ["北京市", "Beijing"],
                "target_value": "北京",
            }

            preview = json.loads(call(f"{dataset_path}/value-mapping/preview", mapping)[0])
            assert preview["affected_rows"] == 3, preview
            assert preview["row_count"] == 5, preview
            assert len(preview["preview"]) == 3, preview
            assert all(item["after"]["region"] == "北京" for item in preview["preview"])

            applied = json.loads(call(f"{dataset_path}/value-mapping/apply", mapping)[0])
            assert applied["affected_rows"] == 3, applied

            current = json.loads(call(dataset_path)[0])
            columns, current_rows = _csv_rows(current["csv_text"].encode("utf-8"))
            assert columns == ["order_id", "region", "amount"]
            assert [row["region"] for row in current_rows] == ["北京", "北京", "北京", "上海", "北京"]
            assert current["dataset"]["row_count"] == 5

            downloaded, headers = call(f"{dataset_path}/csv")
            assert headers.get("Content-Type", "").startswith("text/csv")
            assert headers.get("Content-Disposition", "").endswith(f'filename="{source_path.name}"')
            columns, downloaded_rows = _csv_rows(downloaded)
            assert columns == ["order_id", "region", "amount"]
            assert [row["region"] for row in downloaded_rows] == ["北京", "北京", "北京", "上海", "北京"]
            assert [row["amount"] for row in downloaded_rows] == ["120", "80", "50", "90", "30"]

            chart = json.loads(call(
                f"/api/demo/data-chart/{dataset_id}?category=region&value=amount"
            )[0])
            assert chart["categories"] == ["北京", "上海"]
            assert chart["values"] == [280.0, 90.0]

            preset = json.loads(call(f"{dataset_path}/query-presets", {
                "name": "北京订单",
                "conditions": [{"field": "region", "operator": "eq", "value": "北京"}],
            })[0])["preset"]
            filtered = json.loads(call(
                f"{dataset_path}/query-presets/{quote(preset['id'])}/apply", {"limit": 100}
            )[0])
            assert filtered["row_count"] == 4, filtered
            assert all(row["region"] == "北京" for row in filtered["rows"])
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    print("取值统一端到端冒烟通过：导入、预览、确认、下载、图表与筛选均正常。")


if __name__ == "__main__":
    main()
