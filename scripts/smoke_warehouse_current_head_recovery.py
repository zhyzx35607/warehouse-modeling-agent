#!/usr/bin/env python3
"""通过正式模型导出 CLI 冒烟验证 SQLite 蓝图 SQL。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CLI_MODULE = "warehouse_modeling_agent.model_export.cli"


def _cli_command() -> list[str]:
    environment_executable = Path(sys.prefix) / "bin" / "warehouse-model-export"
    if environment_executable.is_file() and os.access(environment_executable, os.X_OK):
        return [str(environment_executable)]
    executable = shutil.which("warehouse-model-export")
    if executable:
        return [executable]
    # The module runs the same main() wired to the installed console command.
    return [sys.executable, "-m", CLI_MODULE]


def _fail(message: str) -> int:
    print(f"失败：{message}", file=sys.stderr)
    return 1


def main() -> int:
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

    try:
        temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
        temporary_root.mkdir(parents=True, exist_ok=True)
        run_directory = Path(
            tempfile.mkdtemp(
                prefix="warehouse-current-head-recovery-",
                dir=temporary_root,
            )
        )
        model_path = run_directory / "orders-blueprint.json"
        sql_path = run_directory / "orders.sql"
        summary_path = run_directory / "verification.json"
        model_path.write_bytes(model_bytes)

        command = [
            *_cli_command(),
            str(model_path),
            "--format",
            "sql",
            "--dialect",
            "sqlite",
            "--output",
            str(sql_path),
        ]
        environment = os.environ.copy()
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        project_path = str(ROOT)
        previous_pythonpath = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = (
            project_path
            if not previous_pythonpath
            else project_path + os.pathsep + previous_pythonpath
        )

        print(f"正式 CLI 命令：{shlex.join(command)}")
        try:
            result = subprocess.run(
                command,
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            print("CLI 退出码：124（执行超时）")
            print("失败：正式 CLI 执行超时", file=sys.stderr)
            return 124
        except OSError as exc:
            print("CLI 退出码：127（无法启动）")
            _fail(f"无法启动正式 CLI：{exc}")
            return 127

        print(f"CLI 退出码：{result.returncode}")
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        if result.stderr:
            print(result.stderr, end="" if result.stderr.endswith("\n") else "\n", file=sys.stderr)

        source_model_unchanged = model_path.read_bytes() == model_bytes
        if not source_model_unchanged:
            return _fail("源模型文件字节发生变化")
        if result.returncode != 0:
            summary = {
                "command": shlex.join(command),
                "exit_code": result.returncode,
                "sql_file": str(sql_path) if sql_path.is_file() else None,
                "generated_sql": sql_path.read_text(encoding="utf-8") if sql_path.is_file() else None,
                "source_model_unchanged": source_model_unchanged,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
            summary_path.write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"验证摘要：{summary_path}")
            return result.returncode if result.returncode > 0 else 1
        if not sql_path.is_file():
            return _fail(f"正式 CLI 未生成 SQL 文件：{sql_path}")

        sql = sql_path.read_text(encoding="utf-8")
        if not sql.strip():
            return _fail("正式 CLI 生成了空 SQL 文件")

        required_sql = (
            'CREATE TABLE "customers"',
            'CREATE TABLE "orders"',
            '"customer_name" TEXT',
            'PRIMARY KEY ("customer_id")',
            'FOREIGN KEY ("customer_id") REFERENCES "customers" ("customer_id")',
        )
        missing_sql = [fragment for fragment in required_sql if fragment not in sql]
        if missing_sql:
            return _fail(f"SQL 内容缺少预期表、字段或关系定义：{missing_sql}")

        try:
            with sqlite3.connect(":memory:") as connection:
                connection.execute("PRAGMA foreign_keys = ON")
                connection.executescript(sql)
                table_fields = {
                    table_name: [
                        row[1]
                        for row in connection.execute(f'PRAGMA table_info("{table_name}")')
                    ]
                    for table_name in ("customers", "orders")
                }
                foreign_key_rows = connection.execute(
                    'PRAGMA foreign_key_list("orders")'
                ).fetchall()
        except sqlite3.Error as exc:
            return _fail(f"生成的 SQL 无法由 SQLite 执行：{exc}")

        expected_fields = {
            "customers": ["customer_id", "customer_name"],
            "orders": ["order_id", "customer_id"],
        }
        if table_fields != expected_fields:
            return _fail(f"导出表或字段不符合预期：{table_fields}")
        if len(foreign_key_rows) != 1:
            return _fail(f"orders 表的 SQLite 外键数量不符合预期：{foreign_key_rows}")
        foreign_key = foreign_key_rows[0]
        if (foreign_key[2], foreign_key[3], foreign_key[4]) != (
            "customers",
            "customer_id",
            "customer_id",
        ):
            return _fail(f"SQLite 外键关系不符合预期：{foreign_key}")

        summary = {
            "command": shlex.join(command),
            "exit_code": result.returncode,
            "model_file": str(model_path),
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
            "source_model_unchanged": source_model_unchanged,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        print(f"SQL 文件：{sql_path}")
        print("实际导出 SQL：")
        print(sql, end="" if sql.endswith("\n") else "\n")
        print(f"预期表与字段已核验：{table_fields}")
        print("SQLite 原生 FOREIGN KEY 已核验：orders.customer_id -> customers.customer_id")
        print("源模型文件字节未变。")
        print(f"验证摘要：{summary_path}")
        print("冒烟验证通过。")
        return 0
    except (OSError, UnicodeError, ValueError) as exc:
        return _fail(f"冒烟验证无法完成：{exc}")


if __name__ == "__main__":
    raise SystemExit(main())
