#!/usr/bin/env python3
"""通过真实 CLI 验证筛选模型并导出 Markdown 与 CSV 字段字典。"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MODEL_NAME = "orders_daily"
MISSING_DESCRIPTION = "（未提供）"
EXPECTED_ROWS = [
    ["orders_daily", "order_id", "BIGINT", "否", "0", "订单唯一标识。", "ods_orders.order_id"],
    ["orders_daily", "customer_id", "VARCHAR(32)", "是", "unknown", "下单客户编号。", "ods_orders.customer_id"],
    [
        "orders_daily",
        "discount_amount",
        "DECIMAL(12, 2)",
        "是",
        "0.00",
        "",
        "COALESCE(SUM(discount), 0)",
    ],
]


def create_models() -> dict[str, object]:
    return {
        "models": [
            {
                "name": MODEL_NAME,
                "description": "每日订单汇总。",
                "fields": [
                    {
                        "name": "order_id",
                        "type": "BIGINT",
                        "nullable": False,
                        "default": 0,
                        "comment": "订单唯一标识。",
                        "source_table": "ods_orders",
                        "source_column": "order_id",
                    },
                    {
                        "name": "customer_id",
                        "type": "VARCHAR(32)",
                        "nullable": True,
                        "default": "unknown",
                        "description": "下单客户编号。",
                        "source_table": "ods_orders",
                        "source_column": "customer_id",
                    },
                    {
                        "name": "discount_amount",
                        "type": "DECIMAL(12, 2)",
                        "nullable": True,
                        "default": "0.00",
                        "source_expr": "COALESCE(SUM(discount), 0)",
                    },
                ],
            },
            {
                "name": "inventory_snapshot",
                "description": "不应出现在导出中的其他模型。",
                "fields": [{"name": "inventory_only_sentinel", "type": "INTEGER"}],
            },
        ]
    }


def run_cli(input_path: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        "-m",
        "warehouse_modeling_agent.model_export",
        str(input_path),
        "--model",
        MODEL_NAME,
        *arguments,
    ]
    print(f"COMMAND: {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        text=True,
    )
    print(f"EXIT CODE: {result.returncode}", flush=True)
    if result.stderr:
        print(f"STDERR: {result.stderr.rstrip()}", flush=True)
    if result.returncode != 0:
        raise AssertionError(f"命令执行失败：{shlex.join(command)}")
    if result.stderr:
        raise AssertionError(f"CLI 不应输出错误信息：{result.stderr}")
    return result


def verify_csv_rows(rows: list[list[str]]) -> None:
    expected_header = ["模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"]
    assert rows[0] == expected_header, f"CSV 表头错误：{rows[0]!r}"
    assert rows[1:] == EXPECTED_ROWS, f"CSV 字段内容或顺序错误：{rows[1:]!r}"


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="data-dictionary-smoke-",
        dir=os.environ.get("TMPDIR"),
    ) as directory:
        temporary_directory = Path(directory)
        input_path = temporary_directory / "models.json"
        markdown_path = temporary_directory / "orders-daily.md"
        csv_path = temporary_directory / "orders-daily.csv"
        input_path.write_text(
            json.dumps(create_models(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        terminal_result = run_cli(input_path, "--format", "csv")
        print(f"STDOUT:\n{terminal_result.stdout.rstrip()}", flush=True)
        verify_csv_rows(list(csv.reader(terminal_result.stdout.splitlines())))

        markdown_result = run_cli(
            input_path, "--format", "markdown", "--output", str(markdown_path)
        )
        csv_result = run_cli(input_path, "--format", "csv", "--output", str(csv_path))
        assert str(markdown_path.resolve()) in markdown_result.stdout
        assert str(csv_path.resolve()) in csv_result.stdout
        assert "文本编辑器" in markdown_result.stdout and "文本编辑器" in csv_result.stdout
        assert markdown_path.is_file() and csv_path.is_file()

        csv_rows = list(csv.reader(csv_path.read_text(encoding="utf-8").splitlines()))
        verify_csv_rows(csv_rows)
        assert csv_path.read_text(encoding="utf-8") == terminal_result.stdout

        markdown = markdown_path.read_text(encoding="utf-8")
        assert markdown.startswith(f"# {MODEL_NAME}\n")
        assert "inventory_snapshot" not in markdown
        assert "inventory_only_sentinel" not in markdown
        markdown_rows = [
            line for line in markdown.splitlines()
            if any(line.startswith(f"| {row[1]} |") for row in EXPECTED_ROWS)
        ]
        assert len(markdown_rows) == len(EXPECTED_ROWS)
        for line, row in zip(markdown_rows, EXPECTED_ROWS, strict=True):
            markdown_cells = [cell.strip() for cell in line.strip("|").split("|")]
            expected_cells = row[1:5] + [row[5] or MISSING_DESCRIPTION, row[6]]
            assert markdown_cells == expected_cells, (row[1], markdown_cells)

    print(
        "通过：真实 CLI 筛选 orders_daily；核对终端 CSV、Markdown 和 CSV 文件，"
        "包含字段顺序、类型、可空、默认值、描述及来源位置。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
