#!/usr/bin/env python3
"""在隔离安装的 wheel 上验证已提交的模型字段变更样例。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
COMMAND_TIMEOUT_SECONDS = 300
BEFORE_RELATIVE = Path("examples/model_field_changes/before.json")
AFTER_RELATIVE = Path("examples/model_field_changes/after.json")
EXPECTED_REPORT_RELATIVE = Path("examples/model_field_changes/report.json")


def clean_environment(temporary_directory: Path, cache_directory: Path) -> dict[str, str]:
    build_wheelhouse = os.environ.get("WAREHOUSE_BUILD_WHEELHOUSE")
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PYTHON", "PIP_"))
        and name not in {"VIRTUAL_ENV", "__PYVENV_LAUNCHER__"}
    }
    environment.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "PIP_CACHE_DIR": str(cache_directory),
            "PIP_CONFIG_FILE": os.devnull,
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
            "TMPDIR": str(temporary_directory),
            "TEMP": str(temporary_directory),
            "TMP": str(temporary_directory),
        }
    )
    if build_wheelhouse:
        environment["PIP_FIND_LINKS"] = build_wheelhouse
        environment["PIP_NO_INDEX"] = "1"
    return environment


def run_checked(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    logs_directory: Path,
    log_name: str,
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
    return result


def copy_build_sources(destination: Path) -> None:
    shutil.copy2(ROOT / "pyproject.toml", destination / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_field(model: dict, table_name: str, field_name: str) -> dict:
    table = next(
        table for table in model["tables"] if table.get("name") == table_name
    )
    fields = table.get("columns", table.get("fields", []))
    return next(field for field in fields if field.get("name") == field_name)


def field_type(field: dict) -> str:
    value = field.get("type", field.get("data_type"))
    assert isinstance(value, str) and value.strip(), f"字段缺少类型：{field}"
    return value.strip().upper()


def contains_value(value: object, expected: str) -> bool:
    if isinstance(value, dict):
        return expected in value or any(contains_value(item, expected) for item in value.values())
    if isinstance(value, list):
        return any(contains_value(item, expected) for item in value)
    return value == expected


def main() -> int:
    parser = argparse.ArgumentParser(
        description="构建并隔离安装 wheel，验证模型字段变更示例报告。"
    )
    parser.parse_args()
    if Path.cwd().resolve() != ROOT:
        raise RuntimeError(f"请从仓库根目录运行：{ROOT}")

    before_path = ROOT / BEFORE_RELATIVE
    after_path = ROOT / AFTER_RELATIVE
    expected_report_path = ROOT / EXPECTED_REPORT_RELATIVE
    for input_path in (before_path, after_path, expected_report_path):
        if not input_path.is_file():
            raise FileNotFoundError(f"缺少样例文件：{input_path}")

    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(f"TMPDIR 必须位于仓库之外；当前目录为 {temporary_base}")
    artifacts_root = Path(
        tempfile.mkdtemp(prefix="warehouse-model-field-changes-", dir=temporary_base)
    ).resolve()
    if not artifacts_root.is_relative_to(temporary_base):
        raise RuntimeError(f"临时证据目录不在 TMPDIR 中：{artifacts_root}")

    build_source = artifacts_root / "wheel-source"
    wheelhouse = artifacts_root / "wheelhouse"
    virtual_environment = artifacts_root / "venv"
    workspace = artifacts_root / "workspace"
    fixture_directory = workspace / "模型样例"
    logs_directory = artifacts_root / "logs"
    temporary_directory = artifacts_root / "tmp"
    report_path = artifacts_root / "report" / "model_field_changes.json"
    unchanged_report_path = artifacts_root / "report" / "model_no_changes.json"
    for directory in (
        build_source,
        wheelhouse,
        fixture_directory,
        logs_directory,
        temporary_directory,
    ):
        directory.mkdir(parents=True, exist_ok=True)
    environment = clean_environment(temporary_directory, artifacts_root / "pip-cache")
    copy_build_sources(build_source)

    build_command = [
        sys.executable,
        "-m",
        "pip",
        "wheel",
        "--no-deps",
        "--no-build-isolation",
    ]
    build_command.extend(("--wheel-dir", str(wheelhouse), str(build_source)))
    run_checked(
        build_command,
        cwd=artifacts_root,
        environment=environment,
        logs_directory=logs_directory,
        log_name="build-wheel",
    )
    wheels = list(wheelhouse.glob("*.whl"))
    assert len(wheels) == 1, f"预期构建一个真实 wheel，实际为：{wheels}"

    run_checked(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="create-venv",
    )
    scripts_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = scripts_directory / ("python.exe" if os.name == "nt" else "python")
    diff_cli = scripts_directory / (
        "warehouse-model-diff.exe" if os.name == "nt" else "warehouse-model-diff"
    )
    run_checked(
        [str(python), "-m", "pip", "install", "--no-deps", str(wheels[0])],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="install-wheel",
    )
    assert diff_cli.is_file(), f"wheel 没有注册 warehouse-model-diff：{diff_cli}"

    probe_code = (
        "import json; from pathlib import Path; "
        "import warehouse_demo.model_diff as diff; "
        "import warehouse_demo.model_diff_cli as cli; "
        "print(json.dumps([str(Path(diff.__file__).resolve()), "
        "str(Path(cli.__file__).resolve())]))"
    )
    probe = run_checked(
        [str(python), "-I", "-c", probe_code],
        cwd=ROOT,
        environment=environment,
        logs_directory=logs_directory,
        log_name="installed-module-probe",
    )
    module_paths = json.loads(probe.stdout)
    assert len(module_paths) == 2 and all(
        Path(module_path).is_relative_to(virtual_environment) for module_path in module_paths
    ), f"模块并非来自隔离 venv：{module_paths}"

    smoke_before_path = fixture_directory / before_path.name
    smoke_after_path = fixture_directory / after_path.name
    shutil.copy2(before_path, smoke_before_path)
    shutil.copy2(after_path, smoke_after_path)
    source_hashes = (sha256(before_path), sha256(after_path))
    before_hash, after_hash = sha256(smoke_before_path), sha256(smoke_after_path)
    before_model = json.loads(smoke_before_path.read_text(encoding="utf-8"))
    after_model = json.loads(smoke_after_path.read_text(encoding="utf-8"))
    cli_result = run_checked(
        [
            str(diff_cli),
            str(smoke_before_path),
            str(smoke_after_path),
            "--output",
            str(report_path),
        ],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="cli-model-field-changes",
    )
    assert str(report_path.resolve()) in cli_result.stdout, cli_result.stdout
    assert "文本编辑器" in cli_result.stdout, cli_result.stdout
    assert report_path.is_file(), f"CLI 没有生成报告：{report_path}"
    report = json.loads(report_path.read_text(encoding="utf-8"))

    expected_summary = {"added": 1, "removed": 1, "modified": 1, "total": 3, "change_count": 3}
    summary = report["summary"]
    assert {key: summary[key] for key in expected_summary} == expected_summary, summary
    field_counts = summary["fields"]
    assert {key: field_counts[key] for key in expected_summary} == expected_summary, field_counts
    for kind in ("tables", "relationships"):
        assert summary[kind]["change_count"] == 0, summary[kind]
        assert report[kind] == [], report[kind]

    expected_changes = {
        ("订单", "amount"): "modified",
        ("订单", "currency"): "added",
        ("订单", "legacy_note"): "removed",
    }
    field_contracts = {
        (item["table"], item["field"]): item for item in report["field_contracts"]
    }
    assert {key: item["change"] for key, item in field_contracts.items()} == expected_changes
    assert all(table == "订单" for table, _ in field_contracts), field_contracts

    before_amount = read_field(before_model, "订单", "amount")
    after_amount = read_field(after_model, "订单", "amount")
    assert field_type(before_amount).startswith("DECIMAL"), before_amount
    assert field_type(after_amount) == "STRING", after_amount
    amount = field_contracts[("订单", "amount")]
    assert amount["change_types"] == ["type"], amount
    assert amount["before"]["type"] == field_type(before_amount), amount
    assert amount["after"]["type"] == field_type(after_amount), amount

    before_legacy = read_field(before_model, "订单", "legacy_note")
    legacy = field_contracts[("订单", "legacy_note")]
    assert legacy["before"]["type"] == field_type(before_legacy), legacy
    assert legacy["after"] is None, legacy
    after_currency = read_field(after_model, "订单", "currency")
    currency = field_contracts[("订单", "currency")]
    assert currency["before"] is None, currency
    assert currency["after"]["type"] == field_type(after_currency), currency

    field_changes = {(item["table"], item["name"]): item for item in report["fields"]}
    assert {key: item["change"] for key, item in field_changes.items()} == expected_changes
    amount_change = field_changes[("订单", "amount")]
    assert amount_change["changes"]["type"] == {
        "before": before_amount.get("type", before_amount.get("data_type")),
        "after": after_amount.get("type", after_amount.get("data_type")),
    }, amount_change
    assert field_changes[("订单", "currency")]["before"] is None
    assert field_changes[("订单", "legacy_note")]["after"] is None

    all_changes = [
        *report["tables"],
        *report["fields"],
        *report["field_contracts"],
        *report["relationships"],
    ]
    assert not contains_value(all_changes, "order_id"), "未变字段 order_id 出现在变更项中"

    unchanged_result = run_checked(
        [
            str(diff_cli),
            str(smoke_before_path),
            str(smoke_before_path),
            "--output",
            str(unchanged_report_path),
        ],
        cwd=workspace,
        environment=environment,
        logs_directory=logs_directory,
        log_name="cli-model-no-changes",
    )
    assert str(unchanged_report_path.resolve()) in unchanged_result.stdout, unchanged_result.stdout
    assert "文本编辑器" in unchanged_result.stdout, unchanged_result.stdout
    assert unchanged_report_path.is_file(), f"CLI 没有生成无变化报告：{unchanged_report_path}"
    unchanged_report = json.loads(unchanged_report_path.read_text(encoding="utf-8"))
    unchanged_summary = unchanged_report["summary"]
    zero_counts = dict.fromkeys(expected_summary, 0)
    assert {key: unchanged_summary[key] for key in zero_counts} == zero_counts, unchanged_summary
    assert unchanged_summary["before"] == unchanged_summary["after"], unchanged_summary
    assert unchanged_summary["before"]["tables"] == 1, unchanged_summary
    assert unchanged_summary["before"]["fields"] == 3, unchanged_summary
    for kind in ("tables", "fields", "relationships"):
        counts = unchanged_summary[kind]
        assert {key: counts[key] for key in zero_counts} == zero_counts, counts
        assert counts["before"] == counts["after"], counts
        assert unchanged_report[kind] == [], unchanged_report[kind]
    assert unchanged_report["field_contracts"] == [], unchanged_report["field_contracts"]

    assert (sha256(smoke_before_path), sha256(smoke_after_path)) == (before_hash, after_hash), (
        "输入文件 SHA256 在执行期间发生变化"
    )
    assert (sha256(before_path), sha256(after_path)) == source_hashes, (
        "仓库中的输入样例 SHA256 在执行期间发生变化"
    )
    expected_report = json.loads(expected_report_path.read_text(encoding="utf-8"))
    assert report == expected_report, "真实 CLI 报告与提交的 examples/.../report.json 不一致"

    print("正式 warehouse-model-diff 子进程输出：")
    print(cli_result.stdout, end="")
    if cli_result.stderr:
        print(cli_result.stderr, end="", file=sys.stderr)
    print("无变化场景 warehouse-model-diff 子进程输出：")
    print(unchanged_result.stdout, end="")
    if unchanged_result.stderr:
        print(unchanged_result.stderr, end="", file=sys.stderr)
    print(f"通过：wheel 已安装到隔离 venv，模块来源为 {virtual_environment}")
    print("通过：CLI 正式输出报告路径并成功生成隔离 JSON 报告")
    print("通过：摘要变化数量为新增 1、删除 1、修改 1、总计 3")
    print("通过：订单.amount 类型变更："
          f"{amount['before']['type']} -> {amount['after']['type']}")
    print(f"通过：订单.legacy_note 删除，原类型 {legacy['before']['type']}")
    print(f"通过：订单.currency 新增，类型 {currency['after']['type']}")
    print("通过：未变的 order_id 不在任何变更项中")
    print("通过：相同模型生成独立无变化报告，各类变化计数为 0，字段及契约变更均为空")
    print(f"通过：临时输入 SHA256 未变（before={before_hash}, after={after_hash}）")
    print("通过：仓库中的模型样例未被修改")
    print("通过：真实报告与提交的 examples/model_field_changes/report.json 一致")
    print(f"临时证据目录：{artifacts_root}")
    print(f"真实 JSON 报告：{report_path}")
    print(f"无变化 JSON 报告：{unchanged_report_path}")
    print(f"命令日志：{logs_directory}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
