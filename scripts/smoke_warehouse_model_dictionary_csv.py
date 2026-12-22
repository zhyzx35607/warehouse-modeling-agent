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


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def verify_csv(path: Path, expected_rows: list[list[str]]) -> None:
    with path.open(encoding="utf-8", newline="") as csv_file:
        rows = list(csv.reader(csv_file))
    assert len(rows) == len(expected_rows) + 1, (path, rows)
    assert rows[0] == CSV_HEADER, (path, rows[0])
    for index, (actual, expected) in enumerate(zip(rows[1:], expected_rows, strict=True), 1):
        assert actual == expected, (path, index, actual, expected)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保留 wheel、隔离环境、模型、CSV 和命令日志的目录；默认创建于 TMPDIR。",
    )
    args = parser.parse_args()

    if args.artifacts_dir is None:
        temporary_base = Path(tempfile.gettempdir()).resolve()
        if temporary_base.is_relative_to(ROOT):
            raise RuntimeError(f"临时目录必须位于仓库之外；当前 TMPDIR 为 {temporary_base}")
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
    print(f"证据目录：{artifacts_root}", flush=True)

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

    source_model_path = ROOT / "examples/model_dictionary/models.json"
    source_bytes = source_model_path.read_bytes()
    input_path = workspace / "models.json"
    input_path.write_bytes(source_bytes)
    input_digest = hashlib.sha256(source_bytes).hexdigest()

    single_reference_path = ROOT / "examples/model_dictionary/orders_daily-field-dictionary.csv"
    all_reference_path = ROOT / "examples/model_dictionary/all-models-field-dictionary.csv"
    with single_reference_path.open(encoding="utf-8", newline="") as csv_file:
        expected_single_rows = list(csv.reader(csv_file))
    with all_reference_path.open(encoding="utf-8", newline="") as csv_file:
        expected_all_rows = list(csv.reader(csv_file))
    assert expected_single_rows[0] == CSV_HEADER, expected_single_rows[0]
    assert expected_all_rows[0] == CSV_HEADER, expected_all_rows[0]
    assert len(expected_single_rows) == 5, expected_single_rows
    assert len(expected_all_rows) == 8, expected_all_rows
    assert expected_single_rows[4] == [
        "orders_daily",
        "customer_note",
        "TEXT",
        "是",
        "",
        '客户备注，可能包含 comma, "quote" 和换行\n仅用于演示脱敏字段。',
        "",
    ], expected_single_rows[4]
    assert expected_all_rows[6] == ["inventory_snapshot", "sku_count", "INTEGER", "否", "0", "", ""]

    single_path = output_directory / "orders_daily-field-dictionary.csv"
    all_path = output_directory / "全部模型.csv"
    for path, selection, expected_rows, log_name in (
        (single_path, ["--model", "orders_daily"], expected_single_rows[1:], "cli-csv-single-model"),
        (all_path, ["--all-models"], expected_all_rows[1:], "cli-csv-all-models"),
    ):
        result = run_checked(
            [str(cli), str(input_path), *selection, "--format", "csv", "--output", str(path)],
            cwd=workspace,
            environment=environment,
            logs_directory=logs_directory,
            log_name=log_name,
            display_output=True,
        )
        assert str(path.resolve()) in result.stdout, result.stdout
        verify_csv(path, expected_rows)
    assert hashlib.sha256(input_path.read_bytes()).hexdigest() == input_digest
    assert hashlib.sha256(source_model_path.read_bytes()).hexdigest() == input_digest

    evidence = {
        "wheel": str(wheels[0]),
        "virtual_environment": str(virtual_environment),
        "workspace": str(workspace),
        "installed_command": str(cli),
        "single_model_csv": str(single_path),
        "all_models_csv": str(all_path),
        "single_model_rows": len(expected_single_rows) - 1,
        "all_models_rows": len(expected_all_rows) - 1,
        "input_sha256": input_digest,
        "commands_log": str(logs_directory / "commands.jsonl"),
    }
    (artifacts_root / "verification.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        "通过：真实 wheel 已隔离安装；已安装命令验证单模型与全部模型 CSV 导出，"
        f"共检查 {len(expected_all_rows) - 1} 个字段行。"
    )
    print(f"查看 CSV：{output_directory}")
    print(f"查看命令日志：{logs_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
