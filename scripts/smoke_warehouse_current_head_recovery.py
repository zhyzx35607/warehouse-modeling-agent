#!/usr/bin/env python3
"""通过已安装的正式 CLI 验证模型蓝图可导出 SQLite 建表 SQL。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import tempfile


def main() -> int:
    cli = shutil.which("warehouse-model-export")
    if cli is None:
        raise SystemExit("未找到 warehouse-model-export；请先安装项目并启用对应虚拟环境。")

    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temporary_root.mkdir(parents=True, exist_ok=True)
    run_directory = Path(tempfile.mkdtemp(prefix="warehouse-current-head-recovery-", dir=temporary_root))
    model_path = run_directory / "orders-blueprint.json"
    sql_path = run_directory / "orders.sql"
    summary_path = run_directory / "verification.json"
    model = {
        "tables": [
            {
                "name": "orders",
                "layer": "ODS",
                "source": "orders_source",
                "columns": [
                    {"name": "order_id", "type": "integer", "nullable": False},
                    {"name": "customer_id", "type": "integer", "nullable": False},
                ],
            },
            {
                "name": "customers",
                "layer": "ODS",
                "source": "customers_source",
                "columns": [
                    {"name": "customer_id", "type": "integer", "nullable": False},
                    {"name": "customer_name", "type": "text"},
                ],
                "primary_key": ["customer_id"],
            },
        ],
        "relationships": [
            {
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["customer_id"],
                "enforce": True,
            }
        ],
    }
    model_bytes = (json.dumps(model, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    model_path.write_bytes(model_bytes)
    model_digest = hashlib.sha256(model_bytes).hexdigest()
    command = [
        cli,
        str(model_path),
        "--format",
        "sql",
        "--dialect",
        "sqlite",
        "--output",
        str(sql_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    print(f"正式 CLI 命令：{shlex.join(command)}")
    print(f"CLI 退出码：{result.returncode}")
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="")
    if result.returncode != 0:
        raise SystemExit(result.returncode)

    assert sql_path.is_file(), f"正式 CLI 未生成 SQL 文件：{sql_path}"
    sql = sql_path.read_text(encoding="utf-8")
    assert sql.strip(), "正式 CLI 生成了空 SQL 文件"
    with sqlite3.connect(":memory:") as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(sql)
        table_fields = {
            table_name: [row[1] for row in connection.execute(f'PRAGMA table_info("{table_name}")')]
            for table_name in ("customers", "orders")
        }
        foreign_key_rows = connection.execute('PRAGMA foreign_key_list("orders")').fetchall()
    assert table_fields == {
        "customers": ["customer_id", "customer_name"],
        "orders": ["order_id", "customer_id"],
    }, table_fields
    assert len(foreign_key_rows) == 1, foreign_key_rows
    foreign_key = foreign_key_rows[0]
    assert (foreign_key[2], foreign_key[3], foreign_key[4]) == (
        "customers",
        "customer_id",
        "customer_id",
    ), foreign_key
    assert hashlib.sha256(model_path.read_bytes()).hexdigest() == model_digest, "源模型文件被修改"

    summary = {
        "command": shlex.join(command),
        "exit_code": result.returncode,
        "sql_file": str(sql_path),
        "generated_sql": sql,
        "generated_sql_sha256": hashlib.sha256(sql.encode("utf-8")).hexdigest(),
        "sqlite_executescript_succeeded": True,
        "tables_and_fields": table_fields,
        "foreign_key_relationship": {
            "verified": True,
            "source_table": "orders",
            "source_columns": [foreign_key[3]],
            "target_table": foreign_key[2],
            "target_columns": [foreign_key[4]],
            "sqlite_foreign_key_rows": [list(row) for row in foreign_key_rows],
        },
        "source_model_unchanged": True,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"SQL 文件：{sql_path}")
    print("实际导出 SQL：")
    print(sql, end="" if sql.endswith("\n") else "\n")
    print(f"验证摘要：{summary_path}")
    print(json.dumps({key: value for key, value in summary.items() if key not in ("stdout", "stderr", "generated_sql")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
