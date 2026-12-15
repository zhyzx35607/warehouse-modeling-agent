#!/usr/bin/env python3
"""Exercise saved-model column-impact analysis through the real HTTP API."""
from __future__ import annotations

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


def main() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="column-impact-smoke-") as data_directory:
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

            tables = {
                "orders": (
                    "order_id,order_date,amount,unreferenced\n"
                    "1,2026-01-01,10,alpha\n"
                    "2,2026-01-02,20,beta\n"
                )
            }
            profiled = request_json(f"{base_url}/api/demo/v2/profile", {"tables": tables})
            blueprint = profiled["blueprint"]
            ods = next(table for table in blueprint["tables"] if table["name"] == "ods_orders")
            dwd = next(table for table in blueprint["tables"] if table["name"] == "dwd_orders")
            assert {column["name"] for column in ods["columns"]} >= {
                "amount", "unreferenced"
            }
            assert {column["name"] for column in dwd["columns"]} >= {"amount"}

            dwd["columns"] = [
                column for column in dwd["columns"] if column["name"] != "unreferenced"
            ]
            compiled = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": blueprint},
            )
            version_id = compiled["model_version"]["id"]
            version_path = (
                Path(environment["WAREHOUSE_STUDIO_DATA"])
                / "studio"
                / "versions"
                / f"{version_id}.json"
            )
            assert version_path.is_file(), version_path

            stored = request_json(
                f"{base_url}/api/demo/v2/model-versions/{version_id}"
            )
            assert stored["blueprint"] == blueprint

            impact = request_json(
                f"{base_url}/api/demo/v2/column-impact",
                {
                    "version_id": version_id,
                    "table": "ods_orders",
                    "field": "amount",
                    "change": "removed",
                },
            )
            assert impact["status"] == "impacts", impact
            locations = {item.get("location") for item in impact["impacted_assets"]}
            assert "dwd_orders.amount" in locations, impact["impacted_assets"]
            assert "dws_orders.sum_amount" in locations, impact["impacted_assets"]
            assert "ads_orders.sum_amount" in locations, impact["impacted_assets"]
            aggregate = next(
                item for item in impact["impacted_assets"]
                if item.get("location") == "dws_orders.sum_amount"
            )
            assert "SUM" in (aggregate.get("formula") or "").upper(), aggregate
            assert aggregate.get("path"), aggregate

            no_impact = request_json(
                f"{base_url}/api/demo/v2/column-impact",
                {
                    "version_id": version_id,
                    "table": "ods_orders",
                    "field": "unreferenced",
                    "change": "removed",
                },
            )
            assert no_impact["status"] == "no_impact", no_impact
            assert no_impact["impacted_assets"] == [], no_impact["impacted_assets"]

            missing_field = request_json(
                f"{base_url}/api/demo/v2/column-impact",
                {
                    "version_id": version_id,
                    "table": "ods_orders",
                    "field": "does_not_exist",
                    "change": "removed",
                },
            )
            assert missing_field["status"] == "missing_field", missing_field
            assert missing_field["impacted_assets"] == [], missing_field["impacted_assets"]

            print(f"COLUMN_IMPACT_VERSION={version_id}")
            print(
                "字段影响 API 实跑通过：命中跨层影响链、字段位置和聚合公式，"
                "未投影字段返回无影响，缺失字段也被正确识别。"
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
