#!/usr/bin/env python3
"""Smoke-test Markdown export from a directory of model JSON files."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import shlex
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


def write_fixtures(models_directory: Path) -> None:
    fixtures = {
        "01_orders.json": {
            "name": "orders_daily",
            "description": "Daily order totals for smoke testing.",
            "fields": [
                {
                    "name": "order_id",
                    "type": "BIGINT",
                    "comment": "Unique order identifier.",
                },
                {
                    "name": "order_date",
                    "type": "DATE",
                    "description": "Normalized to the business timezone.",
                },
            ],
        },
        "02_inventory.json": {
            "name": "inventory_snapshot",
            "description": "Inventory values captured for the smoke test.",
            "fields": [
                {
                    "name": "sku_count",
                    "type": "INTEGER",
                    "comment": "Number of distinct SKUs.",
                },
                {
                    "name": "warehouse_label",
                    "type": "VARCHAR(64)",
                    "description": "Human-readable warehouse label.",
                },
            ],
        },
    }
    for filename, model in fixtures.items():
        (models_directory / filename).write_text(
            json.dumps(model, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def run_export(
    *,
    cli_path: Path,
    artifacts_directory: Path,
    models_directory: Path,
    output_path: Path,
    log_name: str,
    environment: dict[str, str],
    model_name: str | None = None,
) -> str:
    command = [
        str(cli_path),
        str(models_directory),
        "--output",
        str(output_path),
    ]
    if model_name is not None:
        command.extend(("--model", model_name))

    print(f"命令：{shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=artifacts_directory,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    (artifacts_directory / f"{log_name}.stdout.log").write_text(
        result.stdout, encoding="utf-8"
    )
    (artifacts_directory / f"{log_name}.stderr.log").write_text(
        result.stderr, encoding="utf-8"
    )
    with (artifacts_directory / "commands.log").open("a", encoding="utf-8") as log:
        log.write(f"$ {shlex.join(command)}\n")
        log.write(f"exit code: {result.returncode}\n")
        log.write(f"stdout log: {log_name}.stdout.log\n")
        log.write(f"stderr log: {log_name}.stderr.log\n\n")

    print("CLI stdout:", flush=True)
    print(result.stdout, end="" if result.stdout.endswith("\n") else "\n", flush=True)
    if result.stderr:
        print("CLI stderr:", file=sys.stderr, flush=True)
        print(result.stderr, end="", file=sys.stderr, flush=True)
    if result.returncode != 0:
        raise RuntimeError(f"导出命令失败，退出码 {result.returncode}: {command!r}")
    if result.stderr:
        raise AssertionError(f"成功的导出命令写入 stderr：{result.stderr}")
    if not output_path.is_file():
        raise AssertionError(f"没有生成 Markdown 文件：{output_path}")
    if str(output_path.resolve()) not in result.stdout:
        raise AssertionError(f"CLI stdout 未报告导出路径：{result.stdout}")
    return output_path.read_text(encoding="utf-8")


def run_setup_command(
    command: list[str],
    *,
    artifacts_directory: Path,
    environment: dict[str, str],
    log_name: str,
) -> None:
    result = subprocess.run(
        command,
        cwd=artifacts_directory,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    (artifacts_directory / f"{log_name}.stdout.log").write_text(
        result.stdout, encoding="utf-8"
    )
    (artifacts_directory / f"{log_name}.stderr.log").write_text(
        result.stderr, encoding="utf-8"
    )
    with (artifacts_directory / "commands.log").open("a", encoding="utf-8") as log:
        log.write(f"$ {shlex.join(command)}\n")
        log.write(f"exit code: {result.returncode}\n")
        log.write(f"stdout log: {log_name}.stdout.log\n")
        log.write(f"stderr log: {log_name}.stderr.log\n\n")

    print(f"命令：{shlex.join(command)}", flush=True)
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, end="" if result.stderr.endswith("\n") else "\n", file=sys.stderr)
    if result.returncode != 0:
        raise RuntimeError(
            f"安装验证命令失败，退出码 {result.returncode}: {command!r}"
        )


def main() -> int:
    artifacts_directory = Path(
        tempfile.mkdtemp(prefix="warehouse-model-dictionary-smoke-")
    ).resolve()
    if artifacts_directory.is_relative_to(ROOT):
        raise RuntimeError(f"临时证据目录必须在仓库之外：{artifacts_directory}")

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    environment["PIP_CACHE_DIR"] = str(artifacts_directory / "pip-cache")

    source_directory = artifacts_directory / "wheel-source"
    wheel_directory = artifacts_directory / "wheelhouse"
    virtual_environment = artifacts_directory / "venv"
    workspace = artifacts_directory / "workspace"
    source_directory.mkdir()
    wheel_directory.mkdir()
    workspace.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source_directory / "pyproject.toml")
    for package_directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / package_directory,
            source_directory / package_directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

    run_setup_command(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--wheel-dir",
            str(wheel_directory),
            str(source_directory),
        ],
        artifacts_directory=artifacts_directory,
        environment=environment,
        log_name="build-wheel",
    )
    wheels = list(wheel_directory.glob("*.whl"))
    assert len(wheels) == 1, f"预期构建一个 wheel，实际为：{wheels}"
    venv.EnvBuilder(with_pip=True).create(virtual_environment)
    scripts_directory = virtual_environment / "bin"
    python_path = scripts_directory / "python"
    cli_path = scripts_directory / "warehouse-model-dictionary"
    run_setup_command(
        [str(python_path), "-m", "pip", "install", str(wheels[0])],
        artifacts_directory=artifacts_directory,
        environment=environment,
        log_name="install-wheel",
    )
    assert cli_path.is_file(), f"wheel 未注册正式 CLI 命令：{cli_path}"

    models_directory = artifacts_directory / "models"
    output_directory = artifacts_directory / "exports"
    models_directory.mkdir()
    output_directory.mkdir()
    write_fixtures(models_directory)

    model_files = sorted(models_directory.glob("*.json"))
    assert len(model_files) == 2, model_files
    full_output = output_directory / "all-models.md"
    full_markdown = run_export(
        cli_path=cli_path,
        artifacts_directory=artifacts_directory,
        models_directory=models_directory,
        output_path=full_output,
        log_name="all-models",
        environment=environment,
    )
    assert full_markdown.startswith("# orders_daily\n"), full_markdown
    assert "# inventory_snapshot" in full_markdown, full_markdown
    for expected_row in (
        "| order_id | BIGINT |",
        "| order_date | DATE |",
        "| sku_count | INTEGER |",
        "| warehouse_label | VARCHAR(64) |",
        "Unique order identifier.",
        "Normalized to the business timezone.",
        "Number of distinct SKUs.",
        "Human-readable warehouse label.",
    ):
        assert expected_row in full_markdown, expected_row

    selected_output = output_directory / "orders-only.md"
    selected_markdown = run_export(
        cli_path=cli_path,
        artifacts_directory=artifacts_directory,
        models_directory=models_directory,
        output_path=selected_output,
        log_name="selected-model",
        environment=environment,
        model_name="orders_daily",
    )
    assert selected_markdown.startswith("# orders_daily\n"), selected_markdown
    assert "# inventory_snapshot" not in selected_markdown, selected_markdown
    assert "| order_id | BIGINT |" in selected_markdown
    assert "| sku_count | INTEGER |" not in selected_markdown
    assert "Unique order identifier." in selected_markdown
    assert "Normalized to the business timezone." in selected_markdown
    assert "Number of distinct SKUs." not in selected_markdown
    assert "Human-readable warehouse label." not in selected_markdown

    evidence_path = artifacts_directory / "verification.txt"
    evidence_path.write_text(
        "Passed: directory Markdown export included both models and all four fields.\n"
        "Passed: --model orders_daily export contained only the selected model.\n"
        f"Input directory: {models_directory}\n"
        f"Full export: {full_output}\n"
        f"Filtered export: {selected_output}\n"
        f"Command log: {artifacts_directory / 'commands.log'}\n",
        encoding="utf-8",
    )
    print("通过：目录导出包含两个模型；--model 过滤只导出指定模型。")
    print(f"证据目录：{artifacts_directory}")
    print(f"验证记录：{evidence_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
