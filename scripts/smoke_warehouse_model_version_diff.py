#!/usr/bin/env python3
"""通过已安装的正式 CLI 验证模型版本差异报告。"""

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
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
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
    run_command(
        [
            str(scripts / f"python{suffix}"),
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
    command = scripts / f"warehouse-model-version-diff{suffix}"
    assert command.is_file(), command
    return command


def copy_example_inputs(workspace: Path) -> tuple[Path, Path, dict[Path, bytes]]:
    examples = workspace / "examples" / "model_version_diff"
    shutil.copytree(ROOT / "examples" / "model_version_diff", examples)
    before_directory = examples / "before"
    after_directory = examples / "after"

    snapshots = {
        path: path.read_bytes()
        for path in examples.rglob("*")
        if path.is_file()
    }
    return before_directory, after_directory, snapshots


def assert_report(report: dict) -> None:
    fields = {(item["table"], item["name"]): item for item in report["fields"]}
    new_field = fields[("ods_orders", "new_field")]
    obsolete = fields[("ods_orders", "obsolete")]
    amount = fields[("ods_orders", "amount")]
    assert new_field["change"] == "added", new_field
    assert obsolete["change"] == "removed", obsolete
    assert amount["change"] == "modified", amount
    assert amount["changes"]["type"] == {
        "before": "INTEGER",
        "after": "BIGINT",
    }, amount
    assert amount["changes"]["nullable"] == {"before": True, "after": False}, amount

    contracts = {
        (item["table"], item["field"]): item for item in report["field_contracts"]
    }
    assert contracts[("ods_orders", "new_field")]["change_types"] == [
        "added"
    ], contracts
    assert contracts[("ods_orders", "obsolete")]["change_types"] == [
        "removed"
    ], contracts
    assert contracts[("ods_orders", "amount")]["change_types"] == [
        "type",
        "nullable",
    ], contracts
    assert contracts[("dwd_orders", "amount")]["change_types"] == [
        "source"
    ], contracts

    dependencies = {item["table"]: item for item in report["dependencies"]}
    assert dependencies["dwd_orders"] == {
        "table": "dwd_orders",
        "before": "ods_orders",
        "after": "ods_orders_archive",
    }, dependencies

    impacts = {item["table"]: item for item in report["downstream_impacts"]}
    assert set(impacts) == {"dwd_orders", "ods_orders", "ods_orders_archive"}, impacts
    ods_impact = impacts["ods_orders"]
    assert [item["name"] for item in ods_impact["before"]] == [
        "dwd_orders",
        "dws_orders",
        "ads_orders",
    ], ods_impact
    assert [item["distance"] for item in ods_impact["before"]] == [1, 2, 3], ods_impact
    assert ods_impact["after"] == [], ods_impact
    archive_impact = impacts["ods_orders_archive"]
    assert archive_impact["before"] == [], archive_impact
    assert [item["name"] for item in archive_impact["after"]] == [
        "dwd_orders",
        "dws_orders",
        "ads_orders",
    ], archive_impact
    assert [item["distance"] for item in archive_impact["after"]] == [
        1,
        2,
        3,
    ], archive_impact
    assert all(
        impact["unresolved"] == {"before": [], "after": []}
        for impact in impacts.values()
    ), impacts


def assert_read_error(
    command: Path,
    model_path: Path,
    workspace: Path,
    environment: dict[str, str],
) -> None:
    result = run_command(
        [str(command), str(model_path), str(model_path), "--json"],
        workspace,
        environment,
        expected_status=2,
    )
    assert result.stderr.strip(), result


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="warehouse-model-version-diff-smoke-") as temporary:
        workspace = Path(temporary).resolve()
        environment = os.environ.copy()
        for variable in ("PYTHONPATH", "PYTHONHOME", "PIP_TARGET", "PIP_PREFIX"):
            environment.pop(variable, None)
        environment["PYTHONNOUSERSITE"] = "1"
        environment["PIP_CACHE_DIR"] = str(workspace / "pip-cache")
        environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        environment["PIP_NO_INPUT"] = "1"
        command = install_command(workspace, environment)
        before_directory, after_directory, snapshots = copy_example_inputs(workspace)

        json_result = run_command(
            [str(command), str(before_directory), str(after_directory), "--json"],
            workspace,
            environment,
        )
        assert json_result.stderr == "", json_result.stderr
        report = json.loads(json_result.stdout)
        assert_report(report)

        report_path = workspace / "导出 目录" / "模型差异.json"
        output_result = run_command(
            [
                str(command),
                str(before_directory),
                str(after_directory),
                "--json",
                "--output",
                str(report_path),
            ],
            workspace,
            environment,
        )
        assert output_result.stderr == "", output_result.stderr
        assert report_path.is_file(), report_path
        output_report = json.loads(report_path.read_text(encoding="utf-8"))
        assert output_report == report, output_report

        default_result = run_command(
            [str(command), str(before_directory), str(after_directory)],
            workspace,
            environment,
        )
        assert default_result.stderr == "", default_result.stderr
        assert "下游" in default_result.stdout, default_result.stdout
        for table_name in ("ods_orders", "ods_orders_archive", "dwd_orders", "ads_orders"):
            assert table_name in default_result.stdout, default_result.stdout
        assert "变更前版本下游模型（3 项）" in default_result.stdout, default_result.stdout
        assert "变更后版本下游模型（3 项）" in default_result.stdout, default_result.stdout

        unchanged = run_command(
            [str(command), str(before_directory), str(before_directory), "--json"],
            workspace,
            environment,
        )
        unchanged_report = json.loads(unchanged.stdout)
        assert unchanged_report["summary"]["total"] == 0, unchanged_report
        assert unchanged_report["tables"] == [], unchanged_report
        assert unchanged_report["fields"] == [], unchanged_report
        assert unchanged_report["field_contracts"] == [], unchanged_report
        assert unchanged_report["relationships"] == [], unchanged_report
        assert unchanged_report["dependencies"] == [], unchanged_report
        assert unchanged_report["downstream_impacts"] == [], unchanged_report
        assert unchanged.stderr == "", unchanged.stderr

        missing_path = workspace / "不存在的模型目录"
        assert_read_error(command, missing_path, workspace, environment)
        invalid_directory = workspace / "invalid_model"
        invalid_directory.mkdir()
        (invalid_directory / "blueprint.json").write_text("{bad json", encoding="utf-8")
        assert_read_error(command, invalid_directory, workspace, environment)

        for path, content in snapshots.items():
            assert path.read_bytes() == content, path

    print("通过：统一正式 CLI 已验证字段契约、依赖和三级下游变化、默认中文输出，")
    print("并确认同版本零差异、读错诊断以及临时输入只读。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
