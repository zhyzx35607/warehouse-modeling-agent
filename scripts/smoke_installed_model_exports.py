#!/usr/bin/env python3
"""在隔离虚拟环境中验证已安装 wheel 的模型导出。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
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
FORMATS = ("json", "markdown", "csv", "sql")
COMMAND_TIMEOUT_SECONDS = 300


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
            relative_path = path.relative_to(ROOT).as_posix().encode("utf-8")
            digest.update(relative_path)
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


def markdown_field_names(markdown: str) -> list[str]:
    divider = "| --- | --- | --- | --- | --- | --- |"
    assert divider in markdown, "Markdown 字段表缺少表头分隔线"
    rows = markdown.split(divider, maxsplit=1)[1].split("\n\n", maxsplit=1)[0]
    return [
        line.split("|", maxsplit=2)[1].strip()
        for line in rows.splitlines()
        if line.startswith("|")
    ]


def verify_dictionary_exports(
    cli: Path,
    input_path: Path,
    output_directory: Path,
    workspace: Path,
    environment: dict[str, str],
    logs_directory: Path,
) -> list[str]:
    output_directory.mkdir(parents=True, exist_ok=True)
    expected_names = ["订单编号", "客户名称", "下单金额"]
    outputs = {format_name: output_directory / f"每日订单 字段字典.{suffix}" for format_name, suffix in (
        ("json", "json"),
        ("markdown", "md"),
        ("csv", "csv"),
        ("sql", "sql"),
    )}
    input_arguments = {
        "json": str(input_path.relative_to(workspace)),
        "markdown": str(input_path),
        "csv": str(input_path.relative_to(workspace)),
        "sql": str(input_path),
    }
    for format_name in FORMATS:
        result = run_checked(
            [
                str(cli),
                input_arguments[format_name],
                "--model", "订单表",
                "--format", format_name,
                "--output", str(outputs[format_name]),
            ],
            cwd=workspace,
            environment=environment,
            logs_directory=logs_directory,
            log_name=f"cli-{format_name}",
            display_output=True,
        )
        assert str(outputs[format_name].resolve()) in result.stdout, result.stdout
        assert "文本编辑器" in result.stdout, result.stdout
        assert outputs[format_name].is_file(), f"没有生成 {format_name} 导出文件"
        assert outputs[format_name].stat().st_size > 0, f"{format_name} 导出文件为空"

    dictionary = json.loads(outputs["json"].read_text(encoding="utf-8"))
    json_names = [field["name"] for field in dictionary["fields"]]
    assert dictionary["name"] == "订单表"
    assert json_names == expected_names, json_names

    markdown_names = markdown_field_names(outputs["markdown"].read_text(encoding="utf-8"))
    assert markdown_names == expected_names, markdown_names

    with outputs["csv"].open(encoding="utf-8", newline="") as csv_file:
        csv_names = [row["字段名"] for row in csv.DictReader(csv_file)]
    assert csv_names == expected_names, csv_names

    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(outputs["sql"].read_text(encoding="utf-8"))
        sql_names = [row[1] for row in connection.execute('PRAGMA table_info("订单表")')]
    finally:
        connection.close()
    assert sql_names == expected_names, sql_names
    return expected_names


def verify_installed_diff(
    python: Path,
    workspace: Path,
    before_path: Path,
    after_path: Path,
    report_path: Path,
    environment: dict[str, str],
    logs_directory: Path,
) -> None:
    probe_code = (
        "import json; from pathlib import Path; "
        "import warehouse_demo.model_diff as diff; "
        "import warehouse_modeling_agent.model_export.cli as export_cli; "
        "print(json.dumps([str(Path(diff.__file__).resolve()), "
        "str(Path(export_cli.__file__).resolve())]))"
    )
    probe = run_checked(
        [str(python), "-c", probe_code],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="installed-module-probe",
    )
    for module_path in json.loads(probe.stdout):
        assert Path(module_path).is_relative_to(python.parent.parent), module_path

    diff_code = """
import json
from pathlib import Path
import sys
from warehouse_demo.model_diff import compare_models

before = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
after = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
report = compare_models(before, after)
Path(sys.argv[3]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
"""
    run_checked(
        [
            str(python), "-c", diff_code,
            str(before_path),
            str(after_path.relative_to(workspace)),
            str(report_path),
        ],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="installed-model-diff",
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    contracts = {contract["field"]: contract for contract in report["field_contracts"]}
    assert contracts["下单金额"]["change"] == "modified", contracts["下单金额"]
    assert "type" in contracts["下单金额"]["change_types"], contracts["下单金额"]
    assert contracts["订单渠道"]["change"] == "added", contracts["订单渠道"]
    assert report["summary"]["fields"]["added"] == 1, report["summary"]
    assert report["summary"]["fields"]["modified"] == 1, report["summary"]


def main() -> int:
    parser = argparse.ArgumentParser(description="在隔离环境中验证已安装分发包的模型导出。")
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保留 wheel、隔离环境、临时模型、导出文件和命令日志的目录；默认创建于 TMPDIR。",
    )
    args = parser.parse_args()

    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(
            f"临时目录必须位于仓库之外；当前 TMPDIR 为 {temporary_base}"
        )

    if args.artifacts_dir is None:
        artifacts_root = Path(
            tempfile.mkdtemp(prefix="warehouse-installed-model-exports-", dir=temporary_base)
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
    output_directory = workspace / "导出结果 空间" / "嵌套目录"
    build_source.mkdir()
    wheelhouse.mkdir()
    workspace.mkdir()
    logs_directory.mkdir()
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
        [str(python), "-m", "pip", "install", str(wheels[0])],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="install-wheel",
    )
    assert cli.is_file(), f"wheel 没有注册控制台命令：{cli}"

    input_directory = workspace / "模型 输入"
    input_directory.mkdir()
    input_path = input_directory / "每日订单 模型.json"
    model = {
        "models": [
            {
                "name": "订单表",
                "description": "首次安装后的中文模型导出验证。",
                "fields": [
                    {"name": "订单编号", "type": "BIGINT", "primary_key": True},
                    {"name": "客户名称", "type": "TEXT", "nullable": False},
                    {"name": "下单金额", "type": "DECIMAL(12, 2)"},
                ],
                "relationships": [],
            },
            {
                "name": "未选择模型",
                "fields": [{"name": "忽略字段", "type": "TEXT"}],
            },
        ]
    }
    input_path.write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    input_digest = hashlib.sha256(input_path.read_bytes()).hexdigest()
    field_names = verify_dictionary_exports(
        cli,
        input_path,
        output_directory,
        workspace,
        environment,
        logs_directory,
    )

    before_path = input_directory / "订单模型 变更前.json"
    after_path = input_directory / "订单模型 变更后.json"
    before_model = {
        "tables": [
            {
                "name": "订单",
                "columns": [
                    {"name": "订单编号", "type": "INTEGER"},
                    {"name": "下单金额", "type": "INTEGER"},
                ],
            }
        ],
        "relationships": [],
    }
    after_model = {
        "tables": [
            {
                "name": "订单",
                "columns": [
                    {"name": "订单编号", "type": "INTEGER"},
                    {"name": "下单金额", "type": "DECIMAL(12, 2)"},
                    {"name": "订单渠道", "type": "TEXT"},
                ],
            }
        ],
        "relationships": [],
    }
    before_path.write_text(json.dumps(before_model, ensure_ascii=False), encoding="utf-8")
    after_path.write_text(json.dumps(after_model, ensure_ascii=False), encoding="utf-8")
    source_input_digests = {
        path: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (input_path, before_path, after_path)
    }
    report_path = output_directory / "模型差异 报告.json"
    verify_installed_diff(
        python,
        workspace,
        before_path,
        after_path,
        report_path,
        environment,
        logs_directory,
    )
    assert {
        path: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_input_digests
    } == source_input_digests, "导出或差异比较修改了输入文件"
    assert source_input_digests[input_path] == input_digest
    assert not workspace.is_relative_to(ROOT), workspace
    assert source_digest() == original_source_digest, "安装验证修改了仓库包源码"

    evidence = {
        "wheel": str(wheels[0]),
        "virtual_environment": str(virtual_environment),
        "workspace": str(workspace),
        "installed_command": str(cli),
        "model_diff_entry": "warehouse_demo.model_diff.compare_models（已安装模块）",
        "exports": {name: str(output_directory / f"每日订单 字段字典.{suffix}") for name, suffix in (
            ("json", "json"),
            ("markdown", "md"),
            ("csv", "csv"),
            ("sql", "sql"),
        )},
        "model_diff_report": str(report_path),
        "input_sha256": {str(path): digest for path, digest in source_input_digests.items()},
        "source_sha256": original_source_digest,
        "commands_log": str(logs_directory / "commands.jsonl"),
    }
    (artifacts_root / "verification.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        "通过：真实 wheel 已隔离安装；在仓库外使用已安装命令导出 JSON、Markdown、CSV 和 SQL，"
        f"并由已安装模块验证字段差异（{len(field_names)} 个字段，新增字段与类型变更）。"
    )
    print(f"证据目录：{artifacts_root}")
    print(f"查看导出结果：{output_directory}")
    print(f"查看安装与命令日志：{logs_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
