#!/usr/bin/env python3
"""在隔离安装的 CLI 中验证有序多表 SQLite DDL 导出。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
COMMAND_TIMEOUT_SECONDS = 300


def clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


def run_logged(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    logs_directory: Path,
    log_name: str,
    expected_returncode: int = 0,
    display_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    stdout_name = f"{log_name}.stdout.log"
    stderr_name = f"{log_name}.stderr.log"
    (logs_directory / stdout_name).write_text(result.stdout, encoding="utf-8")
    (logs_directory / stderr_name).write_text(result.stderr, encoding="utf-8")
    with (logs_directory / "commands.jsonl").open("a", encoding="utf-8") as command_log:
        command_log.write(
            json.dumps(
                {
                    "command": command,
                    "command_display": shlex.join(command),
                    "cwd": str(cwd),
                    "returncode": result.returncode,
                    "stdout_log": stdout_name,
                    "stderr_log": stderr_name,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    if display_output:
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
    if result.returncode != expected_returncode:
        raise RuntimeError(
            f"命令退出码为 {result.returncode}，预期为 {expected_returncode}：{command!r}"
            f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def table(name: str, source: str, columns: list[dict[str, object]], primary_key: list[str]) -> dict:
    return {
        "name": name,
        "layer": "ODS",
        "source": source,
        "columns": columns,
        "primary_key": primary_key,
    }


def healthy_blueprint() -> dict:
    return {
        "tables": [
            table(
                "child_orders",
                "orders_source",
                [
                    {"name": "order_id", "type": "integer", "nullable": False},
                    {"name": "customer_id", "type": "integer", "nullable": False},
                ],
                ["order_id"],
            ),
            table(
                "independent_z",
                "independent_z_source",
                [{"name": "item_id", "type": "integer"}],
                ["item_id"],
            ),
            table(
                "parent_customers",
                "customers_source",
                [
                    {"name": "customer_id", "type": "integer", "nullable": False},
                    {"name": "customer_name", "type": "text"},
                ],
                ["customer_id"],
            ),
            table(
                "independent_a",
                "independent_a_source",
                [{"name": "item_id", "type": "integer"}],
                ["item_id"],
            ),
        ],
        "relationships": [
            {
                "source_table": "child_orders",
                "source_columns": ["customer_id"],
                "target_table": "parent_customers",
                "target_columns": ["customer_id"],
                "enforce": True,
            }
        ],
    }


def cycle_blueprint() -> dict:
    return {
        "tables": [
            table("cycle_a", "cycle_a_source", [{"name": "id", "type": "integer"}], ["id"]),
            table("cycle_b", "cycle_b_source", [{"name": "id", "type": "integer"}], ["id"]),
        ],
        "relationships": [
            {
                "source_table": "cycle_a",
                "source_columns": ["id"],
                "target_table": "cycle_b",
                "target_columns": ["id"],
                "enforce": True,
            },
            {
                "source_table": "cycle_b",
                "source_columns": ["id"],
                "target_table": "cycle_a",
                "target_columns": ["id"],
                "enforce": True,
            },
        ],
    }


def external_endpoint_blueprint() -> dict:
    return {
        "tables": [
            table(
                "known_table",
                "known_source",
                [{"name": "id", "type": "integer"}],
                ["id"],
            )
        ],
        "relationships": [
            {
                "source_table": "known_table",
                "source_columns": ["id"],
                "target_table": "outside_blueprint",
                "target_columns": ["id"],
                "enforce": True,
            }
        ],
    }


def write_blueprint(path: Path, blueprint: dict) -> None:
    path.write_text(json.dumps(blueprint, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def export_sql(
    cli: Path,
    input_path: Path,
    output_path: Path,
    *,
    workspace: Path,
    environment: dict[str, str],
    logs_directory: Path,
    log_name: str,
    expected_returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    return run_logged(
        [
            str(cli),
            str(input_path),
            "--format",
            "sql",
            "--dialect",
            "sqlite",
            "--output",
            str(output_path),
        ],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name=log_name,
        expected_returncode=expected_returncode,
        display_output=True,
    )


def verify_sql(cli: Path, input_path: Path, output_path: Path, **run_options) -> dict:
    result = export_sql(cli, input_path, output_path, **run_options)
    assert result.returncode == 0
    assert output_path.is_file(), f"没有生成 SQL 文件：{output_path}"
    sql = output_path.read_text(encoding="utf-8")
    assert sql.strip(), "导出的 SQL 为空"

    table_names = [
        "child_orders",
        "independent_z",
        "parent_customers",
        "independent_a",
    ]
    positions = {
        name: sql.index(f'CREATE TABLE "{name}"')
        for name in table_names
    }
    assert positions["parent_customers"] < positions["child_orders"], positions
    assert positions["independent_z"] < positions["independent_a"], positions
    assert not re.search(r"(?im)^\s*(?:INSERT|UPDATE|DELETE)\b", sql), sql

    database_path = output_path.with_suffix(".sqlite")
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(sql)
        foreign_keys_enabled = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        foreign_keys = connection.execute(
            'PRAGMA foreign_key_list("child_orders")'
        ).fetchall()
        assert foreign_keys_enabled == 1, foreign_keys_enabled
        assert len(foreign_keys) == 1, foreign_keys
        foreign_key = foreign_keys[0]
        assert (foreign_key[2], foreign_key[3], foreign_key[4]) == (
            "parent_customers",
            "customer_id",
            "customer_id",
        ), foreign_key

        connection.execute(
            'INSERT INTO "parent_customers" ("customer_id", "customer_name") VALUES (?, ?)',
            (101, "Ada Lovelace"),
        )
        connection.execute(
            'INSERT INTO "child_orders" ("order_id", "customer_id") VALUES (?, ?)',
            (1001, 101),
        )
        try:
            connection.execute(
                'INSERT INTO "child_orders" ("order_id", "customer_id") VALUES (?, ?)',
                (1002, 999),
            )
        except sqlite3.IntegrityError:
            invalid_reference_rejected = True
        else:
            invalid_reference_rejected = False
        assert invalid_reference_rejected, "SQLite 接受了不存在父记录的外键值"
        inserted_rows = {
            "parent_customers": connection.execute(
                'SELECT COUNT(*) FROM "parent_customers"'
            ).fetchone()[0],
            "child_orders": connection.execute(
                'SELECT COUNT(*) FROM "child_orders"'
            ).fetchone()[0],
        }
        assert inserted_rows == {"parent_customers": 1, "child_orders": 1}, inserted_rows
    finally:
        connection.close()

    check = {
        "table_sql_positions": positions,
        "foreign_keys_enabled": bool(foreign_keys_enabled),
        "foreign_key_list_row": list(foreign_key),
        "invalid_reference_rejected": invalid_reference_rejected,
        "inserted_rows": inserted_rows,
        "database": str(database_path),
    }
    print("\n--- 导出的 SQLite DDL ---")
    print(sql, end="" if sql.endswith("\n") else "\n")
    print("SQLite 检查结果：" + json.dumps(check, ensure_ascii=False, indent=2))
    return check


def verify_expected_cli_error(
    cli: Path,
    input_path: Path,
    output_path: Path,
    *,
    message: str,
    **run_options,
) -> str:
    result = export_sql(
        cli,
        input_path,
        output_path,
        expected_returncode=2,
        **run_options,
    )
    assert message in result.stderr, result.stderr
    assert not output_path.exists(), f"失败的导出不应创建输出文件：{output_path}"
    return result.stderr.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="隔离验证已安装 CLI 的有序 SQLite DDL 导出。")
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保留 wheel、虚拟环境、输入、输出和命令日志的目录；默认创建于 TMPDIR。",
    )
    args = parser.parse_args()

    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(f"临时目录必须位于仓库之外；当前 TMPDIR 为 {temporary_base}")
    if args.artifacts_dir is None:
        artifacts_root = Path(
            tempfile.mkdtemp(prefix="warehouse-ordered-ddl-export-", dir=temporary_base)
        ).resolve()
    else:
        artifacts_root = args.artifacts_dir.resolve()
        if artifacts_root.is_relative_to(ROOT):
            raise RuntimeError(f"证据目录必须位于仓库之外：{artifacts_root}")
        if artifacts_root.exists() and any(artifacts_root.iterdir()):
            raise RuntimeError(f"证据目录必须为空：{artifacts_root}")
        artifacts_root.mkdir(parents=True, exist_ok=True)

    environment = clean_environment()
    environment["PIP_CACHE_DIR"] = str(artifacts_root / "pip-cache")
    build_source = artifacts_root / "wheel-source"
    wheelhouse = artifacts_root / "wheelhouse"
    virtual_environment = artifacts_root / "venv"
    workspace = artifacts_root / "workspace"
    logs_directory = artifacts_root / "command-logs"
    input_directory = workspace / "blueprints"
    output_directory = workspace / "exported"
    for directory in (build_source, wheelhouse, workspace, logs_directory, input_directory, output_directory):
        directory.mkdir(parents=True)
    copy_build_sources(build_source)

    run_logged(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--wheel-dir",
            str(wheelhouse),
            str(build_source),
        ],
        cwd=artifacts_root,
        environment=environment,
        logs_directory=logs_directory,
        log_name="build-wheel",
    )
    wheels = list(wheelhouse.glob("*.whl"))
    assert len(wheels) == 1, f"预期构建一个 wheel，实际为：{wheels}"

    venv.EnvBuilder(with_pip=True).create(virtual_environment)
    scripts_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = scripts_directory / ("python.exe" if os.name == "nt" else "python")
    cli = scripts_directory / (
        "warehouse-model-export.exe" if os.name == "nt" else "warehouse-model-export"
    )
    run_logged(
        [str(python), "-m", "pip", "install", str(wheels[0])],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="install-wheel",
    )
    assert cli.is_file(), f"wheel 没有注册控制台命令：{cli}"

    healthy_path = input_directory / "ordered-blueprint.json"
    cycle_path = input_directory / "cyclic-blueprint.json"
    endpoint_path = input_directory / "external-endpoint-blueprint.json"
    write_blueprint(healthy_path, healthy_blueprint())
    write_blueprint(cycle_path, cycle_blueprint())
    write_blueprint(endpoint_path, external_endpoint_blueprint())
    input_bytes = {path: path.read_bytes() for path in (healthy_path, cycle_path, endpoint_path)}
    input_hashes = {
        path: hashlib.sha256(content).hexdigest()
        for path, content in input_bytes.items()
    }

    run_options = {
        "workspace": workspace,
        "environment": environment,
        "logs_directory": logs_directory,
    }
    sql_path = output_directory / "ordered-schema.sql"
    sqlite_check = verify_sql(
        cli,
        healthy_path,
        sql_path,
        log_name="cli-ordered-export",
        **run_options,
    )
    repeated_sql_path = output_directory / "ordered-schema-repeat.sql"
    verify_sql(
        cli,
        healthy_path,
        repeated_sql_path,
        log_name="cli-ordered-export-repeat",
        **run_options,
    )
    assert repeated_sql_path.read_bytes() == sql_path.read_bytes(), (
        "同一输入重复导出时，无依赖表的稳定顺序发生变化"
    )
    cycle_error = verify_expected_cli_error(
        cli,
        cycle_path,
        output_directory / "cycle.sql",
        log_name="cli-cycle-error",
        message="错误：蓝图表依赖形成循环，无法生成有序建表 SQL",
        **run_options,
    )
    endpoint_error = verify_expected_cli_error(
        cli,
        endpoint_path,
        output_directory / "external-endpoint.sql",
        log_name="cli-external-endpoint-error",
        message="错误：关系引用了当前蓝图之外的表，无法生成有序建表 SQL",
        **run_options,
    )

    for path, original_bytes in input_bytes.items():
        final_bytes = path.read_bytes()
        final_hash = hashlib.sha256(final_bytes).hexdigest()
        assert final_bytes == original_bytes, f"CLI 修改了输入文件字节：{path}"
        assert final_hash == input_hashes[path], f"CLI 修改了输入文件 SHA-256：{path}"

    evidence = {
        "wheel": str(wheels[0]),
        "virtual_environment": str(virtual_environment),
        "workspace": str(workspace),
        "installed_command": str(cli),
        "sql_output": str(sql_path),
        "repeat_sql_output": str(repeated_sql_path),
        "repeat_export_identical": True,
        "sqlite_check": sqlite_check,
        "expected_errors": {
            "cycle": cycle_error,
            "external_relationship_endpoint": endpoint_error,
        },
        "inputs": {
            str(path): {
                "sha256": input_hashes[path],
                "bytes": len(input_bytes[path]),
                "unchanged": True,
            }
            for path in input_bytes
        },
        "commands_log": str(logs_directory / "commands.jsonl"),
    }
    evidence_path = artifacts_root / "verification.json"
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("\n通过：隔离安装的 warehouse-model-export 导出依赖有序 SQLite DDL；")
    print("外键执行、依赖循环与蓝图外关系端点均已检查，所有输入字节及 SHA-256 保持不变。")
    print(f"证据目录：{artifacts_root}")
    print(f"命令及 stdout/stderr 日志：{logs_directory}")
    print(f"检查摘要：{evidence_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
