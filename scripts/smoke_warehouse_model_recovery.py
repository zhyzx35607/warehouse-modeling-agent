#!/usr/bin/env python3
"""用脱敏的一对一模型验证正式 CLI、指标报告和独立 SQLite 校验。"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any


sys.dont_write_bytecode = True

from smoke_warehouse_join_impact import (
    EXAMPLES,
    check_report,
    execute_sql,
    install_cli,
    run_logged,
    write_json,
)


def smoke(workspace: Path, artifacts: Path) -> dict[str, Any]:
    logs = artifacts / "command-logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "commands.jsonl").write_text("", encoding="utf-8")
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_INPUT": "1",
    })
    for variable in ("TMPDIR", "PIP_CACHE_DIR", "UV_CACHE_DIR", "XDG_CACHE_HOME"):
        directory = workspace / variable.lower()
        directory.mkdir()
        environment[variable] = str(directory)

    inputs = workspace / "inputs"
    inputs.mkdir()
    originals = {
        EXAMPLES / name: (EXAMPLES / name).read_bytes()
        for name in ("model.json", "normal_orders.csv", "normal_customers.csv")
    }
    for source in originals:
        shutil.copy2(source, inputs / source.name)
    preserved_inputs = artifacts / "inputs"
    preserved_inputs.mkdir(parents=True, exist_ok=True)
    for source in originals:
        shutil.copy2(inputs / source.name, preserved_inputs / source.name)
    left_csv = inputs / "normal_orders.csv"
    right_csv = inputs / "normal_customers.csv"
    with left_csv.open(encoding="utf-8-sig", newline="") as stream:
        amounts = [int(row["amount"]) for row in csv.DictReader(stream)]
    assert amounts == [100, 150, 80], amounts
    assert sum(amounts) == 330, amounts

    cli, installed_module = install_cli(workspace, environment, logs)
    report_path = artifacts / "report.json"
    sql_path = artifacts / "verify.sql"
    result = run_logged(
        [
            str(cli), str(left_csv), str(right_csv),
            "--model", str(inputs / "model.json"),
            "--relation", "orders_customers",
            "--measure", "left:amount",
            "--join-type", "left",
            "--report-out", str(report_path),
            "--sql-out", str(sql_path),
        ],
        cwd=workspace,
        environment=environment,
        logs=logs,
        name="cli-model-recovery",
    )
    assert not result.stderr, result.stderr.decode("utf-8", errors="replace")
    report = json.loads(report_path.read_bytes())
    assert json.loads(result.stdout) == report, report
    check = check_report(report, "normal", "left", left_csv)
    assert "orders.amount" in report["scope"] and "customers" in report["scope"], report
    assert sql_path.read_text(encoding="utf-8") == report["verification_sql"].rstrip() + "\n", report
    sql_result = execute_sql(sql_path, left_csv, right_csv, workspace / "verification.sqlite")
    assert sql_result == {"joined_row_count": 3, "joined_sum": 330}, sql_result
    write_json(artifacts / "sqlite-result.json", sql_result)

    for source, original in originals.items():
        copied = inputs / source.name
        assert source.read_bytes() == original == copied.read_bytes(), source
    return {
        "status": "passed",
        "artifacts_directory": str(artifacts),
        "installed_module": str(installed_module),
        "command_log": str(logs / "commands.jsonl"),
        "source_amounts": amounts,
        "source_rows": len(amounts),
        "check": check,
        "sqlite_result": sql_result,
        "report_path": str(report_path),
        "sql_path": str(sql_path),
        "inputs_unchanged": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-dir", type=Path, help="保留模型、CSV、报告、SQL 和原始执行日志的目录")
    args = parser.parse_args()
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    artifacts = args.artifacts_dir
    if artifacts is None:
        artifacts = Path(tempfile.mkdtemp(prefix="warehouse-model-recovery-artifacts-", dir=temporary_root))
    artifacts = artifacts.expanduser().resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    print(f"模型恢复冒烟证据目录 {artifacts}", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="warehouse-model-recovery-", dir=temporary_root) as temporary:
            evidence = smoke(Path(temporary), artifacts)
    except Exception as error:
        write_json(artifacts / "verification.json", {"status": "failed", "error": repr(error)})
        print(f"验证失败，原始日志与已有报告保存在 {artifacts}", file=sys.stderr)
        raise
    write_json(artifacts / "verification.json", evidence)
    print(json.dumps(evidence, ensure_ascii=False, indent=2), flush=True)
    print("模型恢复冒烟通过：来源 3 行 / 330；关联后 3 行 / 330；delta=0；独立 SQLite 校验一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
