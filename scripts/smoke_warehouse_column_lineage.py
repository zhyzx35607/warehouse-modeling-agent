#!/usr/bin/env python3
"""Exercise the installed column-lineage CLI against complete and partial models."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "column_lineage"
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
CLI_NAME = "warehouse-column-lineage"
TIMEOUT_SECONDS = 120


def run_command(
    command: list[str],
    workspace: Path,
    environment: dict[str, str],
    *,
    expected_status: int = 0,
) -> subprocess.CompletedProcess[str]:
    print(f"$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=workspace,
        env=environment,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )
    if result.returncode != expected_status:
        raise RuntimeError(
            f"命令退出码为 {result.returncode}，预期 {expected_status}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def clean_environment(pip_cache: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PIP_CACHE_DIR"] = str(pip_cache)
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


def install_command(workspace: Path, environment: dict[str, str]) -> Path:
    source = workspace / "source"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
    for package in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / package,
            source / package,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

    wheelhouse = workspace / "wheelhouse"
    wheelhouse.mkdir()
    run_command(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--no-index",
            "--wheel-dir",
            str(wheelhouse),
            str(source),
        ],
        workspace,
        environment,
    )
    wheels = list(wheelhouse.glob("*.whl"))
    assert len(wheels) == 1, wheels

    virtual_environment = workspace / "venv"
    venv.EnvBuilder(with_pip=True).create(virtual_environment)
    scripts = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    suffix = ".exe" if os.name == "nt" else ""
    python = scripts / f"python{suffix}"
    run_command(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-index",
            str(wheels[0]),
        ],
        workspace,
        environment,
    )
    command = scripts / f"{CLI_NAME}{suffix}"
    assert command.is_file(), f"已安装的 wheel 缺少正式命令：{command}"
    return command


def run_json(
    cli: Path,
    workspace: Path,
    environment: dict[str, str],
    models: Path,
    model: str,
    field: str,
    direction: str,
) -> dict:
    result = run_command(
        [
            str(cli),
            "--models",
            str(models),
            "--model",
            model,
            "--field",
            field,
            "--direction",
            direction,
            "--json",
        ],
        workspace,
        environment,
    )
    assert result.stderr == "", result.stderr
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError(f"正式 CLI 未输出 JSON：{result.stdout!r}") from error
    print(result.stdout, end="")
    return report


def main() -> int:
    if not (EXAMPLES / "blueprint.json").is_file():
        raise FileNotFoundError(f"缺少字段血缘示例：{EXAMPLES / 'blueprint.json'}")

    with tempfile.TemporaryDirectory(prefix="warehouse-column-lineage-smoke-") as temporary:
        workspace = Path(temporary)
        environment = clean_environment(workspace / "pip-cache")
        cli = install_command(workspace, environment)

        upstream = run_json(
            cli,
            workspace,
            environment,
            EXAMPLES,
            "ads_orders",
            "revenue",
            "upstream",
        )
        assert upstream["model"] == "ads_orders", upstream
        assert upstream["field"] == "revenue", upstream
        assert upstream["direction"] == "upstream", upstream
        references = {item["location"]: item for item in upstream["references"]}
        assert "dws_orders.revenue" in references, references
        assert references["dws_orders.revenue"]["path"] == [
            "ads_orders.revenue",
            "dws_orders.revenue",
        ], references
        assert references["orders.amount"]["path"] == [
            "ads_orders.revenue",
            "dws_orders.revenue",
            "dwd_orders.amount",
            "ods_orders.amount",
            "orders.amount",
        ], references
        assert references["dws_orders.revenue"]["formula"] == (
            "SUM(amount) GROUP BY order_date"
        ), references
        assert upstream["cycle"] is False, upstream
        assert upstream["cycle_edges"] == [], upstream

        downstream = run_json(
            cli,
            workspace,
            environment,
            EXAMPLES,
            "ods_orders",
            "amount",
            "downstream",
        )
        assert downstream["model"] == "ods_orders", downstream
        assert downstream["field"] == "amount", downstream
        assert downstream["direction"] == "downstream", downstream
        downstream_references = {
            item["location"]: item for item in downstream["references"]
        }
        assert downstream_references["ads_orders.revenue"]["path"] == [
            "ods_orders.amount",
            "dwd_orders.amount",
            "dws_orders.revenue",
            "ads_orders.revenue",
        ], downstream_references
        assert downstream["cycle"] is False, downstream
        assert downstream["cycle_edges"] == [], downstream

        no_match = run_json(
            cli,
            workspace,
            environment,
            EXAMPLES,
            "ads_orders",
            "missing_field",
            "upstream",
        )
        assert no_match["model"] == "ads_orders", no_match
        assert no_match["field"] == "missing_field", no_match
        assert no_match["references"] == [], no_match
        assert no_match["cycle"] is False, no_match
        assert no_match["cycle_edges"] == [], no_match

        incomplete_blueprint = json.loads(
            (EXAMPLES / "blueprint.json").read_text(encoding="utf-8")
        )
        incomplete_blueprint["tables"].append(
            {
                "name": "ads_orphan",
                "layer": "ADS",
                "source": "missing_model",
                "columns": [
                    {"name": "amount", "source_column": "amount"},
                ],
            }
        )
        incomplete_directory = workspace / "incomplete-models"
        incomplete_directory.mkdir()
        incomplete_path = incomplete_directory / "blueprint.json"
        incomplete_path.write_text(
            json.dumps(incomplete_blueprint, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        incomplete = run_json(
            cli,
            workspace,
            environment,
            incomplete_directory,
            "ads_orphan",
            "amount",
            "upstream",
        )
        assert incomplete["model"] == "ads_orphan", incomplete
        assert incomplete["field"] == "amount", incomplete
        assert incomplete["references"] == [], incomplete
        assert incomplete["cycle"] is False, incomplete
        assert incomplete["cycle_edges"] == [], incomplete
        assert incomplete["unresolved"] == [
            {
                "source": "missing_model",
                "source_column": "amount",
                "target": "ads_orphan.amount",
                "expression": None,
                "reason": "unknown_source_table",
            }
        ], incomplete

    print("通过：正式字段血缘 CLI 已核对多跳路径、无匹配字段及不完整来源关系。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
