#!/usr/bin/env python3
"""在隔离虚拟环境中验证已安装 wheel 的模型字段字典 CSV 导出。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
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
CSV_HEADER = ["模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"]


def clean_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


def run_checked(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    logs_directory: Path,
    log_name: str,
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
    (logs_directory / f"{log_name}.stdout.log").write_text(result.stdout, encoding="utf-8")
    (logs_directory / f"{log_name}.stderr.log").write_text(result.stderr, encoding="utf-8")
    with (logs_directory / "commands.jsonl").open("a", encoding="utf-8") as command_log:
        command_log.write(
            json.dumps(
                {
                    "command": command,
                    "cwd": str(cwd),
                    "returncode": result.returncode,
                    "stdout_log": f"{log_name}.stdout.log",
                    "stderr_log": f"{log_name}.stderr.log",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    if result.returncode:
        raise RuntimeError(
            f"命令失败（退出码 {result.returncode}）：{command!r}"
            f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if display_output:
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
    return result


def source_digest() -> str:
    digest = hashlib.sha256()
    source_paths = [ROOT / "pyproject.toml"]
    source_paths.extend(ROOT / name for name in PACKAGE_DIRECTORIES)
    for source_path in source_paths:
        paths = [source_path] if source_path.is_file() else sorted(source_path.rglob("*"))
        for path in paths:
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            digest.update(path.relative_to(ROOT).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def read_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as csv_file:
        return list(csv.reader(csv_file))


def verify_single_model_csv(path: Path, expected_rows: list[list[str]]) -> None:
    rows = read_csv(path)
    assert rows, "单模型 CSV 为空"
    assert rows[0] == CSV_HEADER, rows[0]
    assert rows[1:] == expected_rows, rows[1:]
    assert len(rows) - 1 == len(expected_rows), rows
    assert all(row[0] == "订单汇总" for row in rows[1:]), rows
    assert all("库存明细" not in row and "库存数量" not in row for row in rows), rows


def verify_all_models_csv(path: Path, expected_rows: list[list[str]]) -> None:
    rows = read_csv(path)
    assert rows, "全部模型 CSV 为空"
    assert rows[0] == CSV_HEADER, rows[0]
    assert rows[1:] == expected_rows, rows[1:]
    assert len(rows) - 1 == len(expected_rows), rows
    assert [row[0] for row in rows[1:]] == [
        "订单汇总",
        "订单汇总",
        "订单汇总",
        "库存明细",
    ], rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保留 wheel、隔离环境、模型、CSV 和命令日志的目录；默认创建于 TMPDIR。",
    )
    args = parser.parse_args()

    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(f"临时目录必须位于仓库之外；当前 TMPDIR 为 {temporary_base}")
    if args.artifacts_dir is None:
        artifacts_root = Path(
            tempfile.mkdtemp(prefix="warehouse-model-dictionary-csv-", dir=temporary_base)
        ).resolve()
    else:
        artifacts_root = args.artifacts_dir.resolve()
        if artifacts_root.is_relative_to(ROOT):
            raise RuntimeError(f"证据目录必须位于仓库之外：{artifacts_root}")
        if artifacts_root.exists() and any(artifacts_root.iterdir()):
            raise RuntimeError(f"证据目录必须为空：{artifacts_root}")
        artifacts_root.mkdir(parents=True, exist_ok=True)

    original_source_digest = source_digest()
    environment = clean_environment()
    environment["PIP_CACHE_DIR"] = str(artifacts_root / "pip-cache")
    build_source = artifacts_root / "wheel 源码"
    wheelhouse = artifacts_root / "wheelhouse"
    virtual_environment = artifacts_root / "venv"
    workspace = artifacts_root / "仓库外 工作目录"
    logs_directory = artifacts_root / "命令日志"
    output_directory = workspace / "CSV 导出结果"
    build_source.mkdir()
    wheelhouse.mkdir()
    workspace.mkdir()
    logs_directory.mkdir()
    output_directory.mkdir()
    copy_build_sources(build_source)

    run_checked(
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
    run_checked(
        [str(python), "-m", "pip", "install", "--no-deps", str(wheels[0])],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="install-wheel",
    )
    assert cli.is_file(), f"wheel 没有注册控制台命令：{cli}"

    input_path = workspace / "模型 输入.json"
    comment = '说明含逗号, 双引号 "以及\n实际换行'
    source_expr = "SUM(交易明细.金额,\n交易明细.折扣金额)"
    model = {
        "models": [
            {
                "name": "订单汇总",
                "fields": [
                    {
                        "name": "客户编号",
                        "type": "BIGINT",
                        "nullable": False,
                        "source_table": "客户主数据",
                        "source_column": "客户编号",
                    },
                    {
                        "name": "交易总额",
                        "type": "DECIMAL(12, 2)",
                        "comment": comment,
                        "source_table": "交易明细",
                        "source_column": "金额",
                        "source_expr": source_expr,
                    },
                    {
                        "name": "备注",
                        "type": "TEXT",
                        "default_value": None,
                    },
                ],
                "relationships": [],
            },
            {
                "name": "库存明细",
                "fields": [{"name": "库存数量", "type": "INTEGER"}],
                "relationships": [],
            },
        ]
    }
    input_path.write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    input_digest = hashlib.sha256(input_path.read_bytes()).hexdigest()

    single_path = output_directory / "订单汇总.csv"
    all_path = output_directory / "全部模型.csv"
    single_result = run_checked(
        [
            str(cli),
            str(input_path),
            "--model",
            "订单汇总",
            "--format",
            "csv",
            "--output",
            str(single_path),
        ],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="cli-csv-single-model",
        display_output=True,
    )
    assert str(single_path.resolve()) in single_result.stdout, single_result.stdout
    assert single_path.is_file() and single_path.stat().st_size > 0

    all_result = run_checked(
        [
            str(cli),
            str(input_path),
            "--all-models",
            "--format",
            "csv",
            "--output",
            str(all_path),
        ],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="cli-csv-all-models",
        display_output=True,
    )
    assert str(all_path.resolve()) in all_result.stdout, all_result.stdout
    assert all_path.is_file() and all_path.stat().st_size > 0

    expected_comment = comment
    expected_source = f"交易明细.金额（{source_expr}）"
    expected_single_rows = [
        ["订单汇总", "客户编号", "BIGINT", "否", "", "", "客户主数据.客户编号"],
        [
            "订单汇总",
            "交易总额",
            "DECIMAL(12, 2)",
            "是",
            "",
            expected_comment,
            expected_source,
        ],
        ["订单汇总", "备注", "TEXT", "是", "null", "", ""],
    ]
    expected_all_rows = expected_single_rows + [
        ["库存明细", "库存数量", "INTEGER", "是", "", "", ""]
    ]
    verify_single_model_csv(single_path, expected_single_rows)
    verify_all_models_csv(all_path, expected_all_rows)

    assert hashlib.sha256(input_path.read_bytes()).hexdigest() == input_digest
    assert source_digest() == original_source_digest, "安装验证修改了仓库包源码"
    assert not workspace.is_relative_to(ROOT), workspace

    evidence = {
        "wheel": str(wheels[0]),
        "virtual_environment": str(virtual_environment),
        "workspace": str(workspace),
        "installed_command": str(cli),
        "single_model_csv": str(single_path),
        "all_models_csv": str(all_path),
        "input_sha256": str(input_digest),
        "source_sha256": original_source_digest,
        "commands_log": str(logs_directory / "commands.jsonl"),
    }
    (artifacts_root / "verification.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        "通过：真实 wheel 已隔离安装；已安装命令验证单模型与全部模型 CSV 导出，"
        f"共检查 {len(expected_all_rows)} 个字段行。"
    )
    print(f"证据目录：{artifacts_root}")
    print(f"查看 CSV：{output_directory}")
    print(f"查看命令日志：{logs_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
