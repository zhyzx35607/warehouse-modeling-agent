#!/usr/bin/env python3
"""用隔离模型和正式 CLI 验证版本比较报告及输入只读性。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parents[1]
COMMAND_TIMEOUT_SECONDS = 300


def write_model(path: Path, columns: list[dict[str, str]]) -> None:
    model = {
        "tables": [{"name": "订单", "columns": columns}],
        "relationships": [],
    }
    path.write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_cli(
    cli: str,
    before: Path,
    after: Path,
    output: Path,
    *,
    logs_directory: Path,
    log_name: str,
) -> dict:
    command = [cli, str(before), str(after), "--output", str(output)]
    result = subprocess.run(
        command,
        cwd=ROOT,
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
                    "cwd": str(ROOT),
                    "returncode": result.returncode,
                    "stdout_log": f"{log_name}.stdout.log",
                    "stderr_log": f"{log_name}.stderr.log",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    assert result.returncode == 0, (
        f"正式 warehouse-model-diff 退出码为 {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert output.is_file(), f"正式 CLI 未生成报告：{output}"
    assert str(output.resolve()) in result.stdout, result.stdout
    return json.loads(output.read_text(encoding="utf-8"))


def main() -> int:
    if Path.cwd().resolve() != ROOT:
        raise RuntimeError(f"请从仓库根目录运行：{ROOT}")
    cli = shutil.which("warehouse-model-diff")
    if cli is None:
        raise RuntimeError("未找到正式 CLI；请先按 README 安装项目并确保其 Scripts 目录在 PATH 中")
    scripts_directory = Path(sysconfig.get_path("scripts")).resolve()
    if Path(cli).resolve().parent != scripts_directory:
        raise RuntimeError(
            f"正式 CLI 不属于当前 Python 环境：{cli}；当前 Scripts 目录为 {scripts_directory}"
        )

    temporary_base = Path(tempfile.gettempdir()).resolve()
    if temporary_base.is_relative_to(ROOT):
        raise RuntimeError(f"TMPDIR 必须位于仓库之外；当前目录为 {temporary_base}")
    artifacts_root = Path(
        tempfile.mkdtemp(prefix="warehouse-version-ci-recovery-", dir=temporary_base)
    ).resolve()
    models_directory = artifacts_root / "models"
    output_directory = artifacts_root / "reports"
    logs_directory = artifacts_root / "logs"
    for directory in (models_directory, output_directory, logs_directory):
        directory.mkdir(parents=True, exist_ok=True)

    before = models_directory / "变更前.json"
    after = models_directory / "变更后.json"
    changed_report_path = output_directory / "模型变更报告.json"
    unchanged_report_path = output_directory / "无变化报告.json"
    write_model(before, [
        {"name": "order_id", "type": "BIGINT"},
        {"name": "amount", "type": "DECIMAL(10,2)"},
        {"name": "legacy_note", "type": "STRING"},
    ])
    write_model(after, [
        {"name": "order_id", "type": "BIGINT"},
        {"name": "amount", "type": "STRING"},
        {"name": "currency", "type": "STRING"},
    ])
    input_hashes = {path: sha256(path) for path in (before, after)}

    report = run_cli(
        cli,
        before,
        after,
        changed_report_path,
        logs_directory=logs_directory,
        log_name="model-changes",
    )
    expected_counts = {"added": 1, "removed": 1, "modified": 1, "total": 3}
    summary = report["summary"]
    assert {key: summary[key] for key in expected_counts} == expected_counts, summary
    assert summary["change_count"] == 3, summary
    assert {key: summary["fields"][key] for key in expected_counts} == expected_counts, summary
    assert report["tables"] == [], report["tables"]
    assert report["relationships"] == [], report["relationships"]

    fields = {(field["table"], field["name"]): field for field in report["fields"]}
    assert len(fields) == len(report["fields"]), report["fields"]
    expected_changes = {
        ("订单", "amount"): "modified",
        ("订单", "currency"): "added",
        ("订单", "legacy_note"): "removed",
    }
    assert {key: field["change"] for key, field in fields.items()} == expected_changes, fields
    assert fields[("订单", "amount")]["changes"]["type"] == {
        "before": "DECIMAL(10,2)",
        "after": "STRING",
    }, fields[("订单", "amount")]
    assert fields[("订单", "currency")]["before"] is None
    assert fields[("订单", "legacy_note")]["after"] is None
    assert ("订单", "order_id") not in fields, fields

    contracts = {
        (field["table"], field["field"]): field
        for field in report["field_contracts"]
    }
    assert len(contracts) == len(report["field_contracts"]), report["field_contracts"]
    assert {key: field["change"] for key, field in contracts.items()} == expected_changes, contracts
    assert ("订单", "order_id") not in contracts, contracts

    unchanged = run_cli(
        cli,
        before,
        before,
        unchanged_report_path,
        logs_directory=logs_directory,
        log_name="model-no-changes",
    )
    unchanged_summary = unchanged["summary"]
    zero_counts = dict.fromkeys(expected_counts, 0)
    assert {key: unchanged_summary[key] for key in zero_counts} == zero_counts, unchanged_summary
    assert unchanged_summary["change_count"] == 0, unchanged_summary
    assert {key: unchanged_summary["fields"][key] for key in zero_counts} == zero_counts, unchanged_summary
    assert unchanged_summary["before"] == unchanged_summary["after"], unchanged_summary
    assert all(
        not unchanged[kind]
        for kind in ("tables", "fields", "field_contracts", "relationships")
    ), unchanged

    current_hashes = {path: sha256(path) for path in (before, after)}
    assert current_hashes == input_hashes, "正式 CLI 修改了输入模型文件"
    assert {path.name for path in output_directory.iterdir()} == {
        changed_report_path.name,
        unchanged_report_path.name,
    }, "正式 CLI 在报告目录写入了预期之外的文件"

    print("通过：正式 warehouse-model-diff 报告字段新增、删除、类型修改和未变字段排除。")
    print("通过：相同模型报告所有变化计数为零，变更列表为空。")
    print("通过：输入模型 SHA256 未变化。")
    print(f"正式命令：{cli}")
    print(f"证据目录：{artifacts_root}")
    print(f"变更报告：{changed_report_path}")
    print(f"无变化报告：{unchanged_report_path}")
    print(f"命令日志：{logs_directory}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
