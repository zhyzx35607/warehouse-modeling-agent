"""通过真实 CLI 服务验证 SQL 预览 CSV 下载与 JSON 结果一致。"""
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


def _assert_outside_workspace(path: Path) -> None:
    resolved_path = path.resolve()
    try:
        resolved_path.relative_to(ROOT)
    except ValueError:
        return
    raise AssertionError(f"临时数据目录必须位于仓库之外：{resolved_path}")


def _start_app(data_directory: Path) -> tuple[subprocess.Popen, str]:
    _assert_outside_workspace(data_directory)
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
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(f"看板服务进程提前退出，状态码为 {process.returncode}")
            try:
                with urlopen(base + "/health", timeout=1) as response:
                    if json.loads(response.read()).get("status") == "ok":
                        return process, base
            except (OSError, URLError, json.JSONDecodeError):
                time.sleep(0.1)
        raise AssertionError("看板服务在 15 秒内未就绪")
    except BaseException:
        _stop_app(process)
        raise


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
    payload: dict,
    *,
    expected_status: int = 200,
) -> tuple[bytes, object]:
    request = Request(
        base + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        assert response.code == expected_status, (path, response.code, response_body[:500])
        return response_body, response.headers


def _expected_rows(source_rows: list[dict[str, str]], note: str) -> list[list[str]]:
    paid_rows = sorted(
        (row for row in source_rows if row["status"] == "paid"),
        key=lambda row: row["order_id"],
    )
    return [
        [left["order_id"], middle["order_id"], right["order_id"], note]
        for left in paid_rows
        for middle in paid_rows
        for right in paid_rows
    ][:100]


def main() -> None:
    source_path = ROOT / "examples" / "join-workbench" / "orders.csv"
    source_csv = source_path.read_text(encoding="utf-8")
    source_rows = list(csv.DictReader(io.StringIO(source_csv, newline="")))
    note = 'CSV, "quoted"\nsecond line'

    # 三张自连接的订单表会产生超过 100 行，查询仍只返回付费订单。
    sql = '''SELECT
        left_order.order_id AS "order, ""left""",
        middle_order.order_id AS "order, ""middle""",
        right_order.order_id AS "order, ""right""",
        'CSV, "quoted"
second line' AS "note, ""quoted"""
    FROM {{ source('imported_data', 'orders') }} AS left_order
    CROSS JOIN {{ source('imported_data', 'orders') }} AS middle_order
    CROSS JOIN {{ source('imported_data', 'orders') }} AS right_order
    WHERE left_order.status = 'paid'
      AND middle_order.status = 'paid'
      AND right_order.status = 'paid'
    ORDER BY left_order.order_id, middle_order.order_id, right_order.order_id'''
    expected_rows = _expected_rows(source_rows, note)
    assert len(expected_rows) == 100
    paid_count = sum(row["status"] == "paid" for row in source_rows)
    assert paid_count ** 3 > 100, "真实订单 CSV 不足以验证 100 行预览上限"

    temporary_parent = Path(tempfile.gettempdir()).resolve()
    _assert_outside_workspace(temporary_parent)
    temporary_directory = tempfile.TemporaryDirectory(
        prefix="warehouse-preview-csv-smoke-",
        dir=temporary_parent,
    )
    data_directory = Path(temporary_directory.name)
    process = None
    try:
        process, base = _start_app(data_directory)
        uploaded_body, _ = _call(base, "/api/demo/join/datasets", {
            "name": source_path.name,
            "csv_text": source_csv,
        })
        dataset = json.loads(uploaded_body)["dataset"]
        dataset_id = dataset["id"]
        assert dataset["row_count"] == len(source_rows)

        preview_body, _ = _call(
            base,
            f"/api/demo/dbt-scaffold/{dataset_id}/preview",
            {"sql": sql, "limit": 100},
        )
        preview = json.loads(preview_body)
        expected_columns = [
            'order, "left"',
            'order, "middle"',
            'order, "right"',
            'note, "quoted"',
        ]
        assert [column["name"] for column in preview["columns"]] == expected_columns
        assert preview["rows"] == expected_rows
        assert preview["row_count"] == 100
        assert preview["truncated"] is True

        csv_body, headers = _call(
            base,
            f"/api/demo/dbt-scaffold/{dataset_id}/preview.csv",
            {"sql": sql, "limit": 100},
        )
        assert csv_body.startswith(b"\xef\xbb\xbf")
        assert headers.get_content_type() == "text/csv"
        assert headers.get_content_charset() == "utf-8"
        assert headers.get("Content-Disposition") == 'attachment; filename="sql-preview.csv"'
        csv_rows = list(csv.reader(io.StringIO(csv_body.decode("utf-8-sig"), newline="")))
        assert csv_rows == [expected_columns, *expected_rows]
        assert len(csv_rows) == 101

        _call(
            base,
            f"/api/demo/dbt-scaffold/{dataset_id}/preview.csv",
            {"sql": sql, "limit": 101},
            expected_status=400,
        )
    finally:
        if process is not None:
            _stop_app(process)
        temporary_directory.cleanup()

    assert not data_directory.exists(), f"临时数据目录未清理：{data_directory}"
    print(
        "通过：真实 orders.csv 的 SQL JSON 预览与 CSV 下载列及 100 行结果一致；"
        "筛选、CSV 转义、UTF-8 BOM、响应头、100 行上限和临时目录清理均通过。"
    )


if __name__ == "__main__":
    main()
