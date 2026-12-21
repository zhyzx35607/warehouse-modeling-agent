#!/usr/bin/env python3
"""安装正式 CLI，核对三组关联场景、中文报告及真实 SQLite 校验 SQL。"""
from __future__ import annotations

import argparse
from contextlib import closing
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "join_impact"
PACKAGE_DIRECTORIES = (
    "warehouse_demo",
    "warehouse_modeling",
    "warehouse_modeling_agent",
    "wren_agent",
)
COMMAND_TIMEOUT_SECONDS = 300
SCENARIOS = {
    "normal": {"source_sum": 330, "right_rows": 3, "joined_rows": 3, "joined_sum": 330},
    "fanout": {"source_sum": 230, "right_rows": 4, "joined_rows": 4, "joined_sum": 330},
    "unmatched": {"source_sum": 260, "right_rows": 3, "joined_rows": 3, "joined_sum": 260},
}


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_logged(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    logs: Path,
    name: str,
) -> subprocess.CompletedProcess[bytes]:
    """保留原始字节日志，并完整打印命令、stdout 和 stderr。"""

    print(f"\n$ {shlex.join(command)}", flush=True)
    print(f"工作目录 {cwd}", flush=True)
    timed_out = False
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            capture_output=True,
            check=False,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        timed_out = True
        result = subprocess.CompletedProcess(command, -1, error.stdout or b"", error.stderr or b"")

    stdout_path = logs / f"{name}.stdout.log"
    stderr_path = logs / f"{name}.stderr.log"
    stdout_path.write_bytes(result.stdout)
    stderr_path.write_bytes(result.stderr)
    record = {
        "command": command,
        "command_display": shlex.join(command),
        "cwd": str(cwd),
        "returncode": result.returncode,
        "timed_out": timed_out,
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
    }
    with (logs / "commands.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"stdout ({stdout_path})", flush=True)
    print(result.stdout.decode("utf-8", errors="backslashreplace"), end="", flush=True)
    print(f"\nstderr ({stderr_path})", flush=True)
    print(result.stderr.decode("utf-8", errors="backslashreplace"), end="", flush=True)
    print(f"\n退出码 {result.returncode}", flush=True)
    if timed_out:
        raise RuntimeError(f"命令超过 {COMMAND_TIMEOUT_SECONDS} 秒，完整日志已保留")
    if result.returncode:
        raise RuntimeError(f"命令执行失败，退出码为 {result.returncode}，完整日志已保留")
    return result


def install_cli(workspace: Path, environment: dict[str, str], logs: Path) -> tuple[Path, Path]:
    source = workspace / "wheel-source"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
    for directory in PACKAGE_DIRECTORIES:
        shutil.copytree(
            ROOT / directory,
            source / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    wheels = workspace / "wheelhouse"
    wheels.mkdir()
    run_logged(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(wheels), str(source)],
        cwd=workspace,
        environment=environment,
        logs=logs,
        name="build-wheel",
    )
    wheel_files = list(wheels.glob("*.whl"))
    assert len(wheel_files) == 1, f"预期一个项目 wheel，实际为 {wheel_files}"

    virtual_environment = workspace / "venv"
    run_logged(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        cwd=workspace,
        environment=environment,
        logs=logs,
        name="create-venv",
    )
    scripts = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    run_logged(
        [str(python), "-m", "pip", "install", "--no-deps", str(wheel_files[0])],
        cwd=workspace,
        environment=environment,
        logs=logs,
        name="install-wheel",
    )
    cli = scripts / ("warehouse-join-metric-impact.exe" if os.name == "nt" else "warehouse-join-metric-impact")
    assert cli.is_file(), f"已安装的 wheel 缺少正式命令 {cli}"
    import_check = run_logged(
        [
            str(python),
            "-c",
            "import warehouse_modeling_agent.join_metric_impact as module; print(module.__file__)",
        ],
        cwd=workspace,
        environment=environment,
        logs=logs,
        name="installed-import",
    )
    module_path = Path(import_check.stdout.decode("utf-8").strip()).resolve()
    assert module_path.is_relative_to(virtual_environment.resolve()), module_path
    run_logged([str(cli), "--help"], cwd=workspace, environment=environment, logs=logs, name="cli-help")
    return cli, module_path


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def execute_sql(sql_path: Path, left_csv: Path, right_csv: Path, database_path: Path) -> dict[str, Any]:
    """独立导入 CSV 后以只读连接执行导出的原始 SQL。"""

    with closing(sqlite3.connect(database_path)) as database:
        for table_name, csv_path in (("orders", left_csv), ("customers", right_csv)):
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                columns = reader.fieldnames or []
                rows = list(reader)
            assert columns, csv_path
            column_sql = ", ".join(f"{quote_identifier(column)} TEXT" for column in columns)
            database.execute(f"CREATE TABLE {quote_identifier(table_name)} ({column_sql})")
            placeholders = ", ".join("?" for _ in columns)
            database.executemany(
                f"INSERT INTO {quote_identifier(table_name)} VALUES ({placeholders})",
                [tuple(row[column] for column in columns) for row in rows],
            )
        database.commit()

    with closing(sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("PRAGMA query_only = ON")
        cursor = database.execute(sql_path.read_text(encoding="utf-8"))
        columns = [column[0] for column in cursor.description or ()]
        rows = cursor.fetchall()
    assert columns == ["joined_row_count", "joined_sum"], columns
    assert len(rows) == 1, rows
    return dict(zip(columns, rows[0]))


def check_report(
    report: dict[str, Any], scenario: str, join_type: str, left_csv: Path
) -> dict[str, Any]:
    expected = SCENARIOS[scenario]
    joined_rows = expected["joined_rows"]
    joined_sum = expected["joined_sum"]
    if scenario == "unmatched" and join_type == "inner":
        joined_rows, joined_sum = 2, 200
    assert report["measure"] == {"side": "left", "column": "amount"}, report
    assert report["join_type"] == join_type, report
    assert report["key_pairs"] == [{"left": "customer_id", "right": "customer_id"}], report
    assert report["left"] == {"row_count": 3, "sum": expected["source_sum"]}, report
    assert report["right"] == {"row_count": expected["right_rows"], "sum": None}, report
    assert report["joined"] == {"row_count": joined_rows, "sum": joined_sum}, report
    assert report["delta"] == joined_sum - expected["source_sum"], report
    assert math.isclose(report["ratio"], joined_sum / expected["source_sum"]), report

    distribution = report["match_count_distribution"]
    expected_distribution = [{"matches": 1, "left_rows": 3}]
    expected_duplicates = []
    if scenario == "fanout":
        expected_distribution = [
            {"matches": 1, "left_rows": 2},
            {"matches": 2, "left_rows": 1},
        ]
        expected_duplicates = [
            {"key": {"customer_id": "C201"}, "left_count": 1, "right_count": 2, "output_rows": 2}
        ]
    if scenario == "unmatched":
        expected_distribution = [
            {"matches": 0, "left_rows": 1},
            {"matches": 1, "left_rows": 2},
        ]
    assert distribution == expected_distribution, distribution
    assert report["duplicate_keys"] == expected_duplicates, report["duplicate_keys"]
    assert report["duplicate_key_count"] == len(expected_duplicates), report

    duplicate_rows = int(scenario == "fanout")
    unmatched_rows = int(scenario == "unmatched")
    removed_rows = int(scenario == "unmatched" and join_type == "inner")
    with left_csv.open(encoding="utf-8-sig", newline="") as stream:
        source_rows = list(csv.DictReader(stream))
    unmatched = report["unmatched_left_rows"]
    assert unmatched["row_count"] == unmatched_rows, unmatched
    assert unmatched["action"] == ("retained" if join_type == "left" else "dropped"), unmatched
    unmatched_examples = [{"row_number": 4, "values": source_rows[2]}] if unmatched_rows else []
    assert unmatched["examples"] == unmatched_examples, unmatched
    expanded = report["expanded_left_rows"]
    assert expanded["row_count"] == duplicate_rows, expanded
    assert expanded["additional_rows"] == duplicate_rows, expanded
    expanded_examples = [{"values": source_rows[0], "matches": 2}] if duplicate_rows else []
    assert expanded["examples"] == expanded_examples, expanded
    assert report["impact_breakdown"] == {
        "duplicate_matches": {
            "source_rows": duplicate_rows,
            "additional_rows": duplicate_rows,
            "sum_delta": 100 * duplicate_rows,
        },
        "unmatched_rows": {
            "source_rows": unmatched_rows,
            "removed_rows": removed_rows,
            "sum_delta": -60 * removed_rows,
        },
    }, report["impact_breakdown"]

    summary = report["summary"]
    scope = report["scope"]
    assert isinstance(scope, str) and re.search(r"[\u4e00-\u9fff]", scope), scope
    assert isinstance(summary, list) and summary, summary
    assert all(isinstance(item, str) and re.search(r"[\u4e00-\u9fff]", item) for item in summary), summary
    return {
        "scenario": scenario,
        "join_type": join_type,
        "source_sum": expected["source_sum"],
        "joined_rows": joined_rows,
        "joined_sum": joined_sum,
        "delta": report["delta"],
        "ratio": report["ratio"],
        "duplicate_key_count": report["duplicate_key_count"],
        "unmatched_left_rows": unmatched,
        "expanded_left_rows": expanded,
        "impact_breakdown": report["impact_breakdown"],
        "summary": summary,
        "scope": scope,
    }


def smoke(workspace: Path, artifacts: Path) -> dict[str, Any]:
    logs = artifacts / "command-logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "commands.jsonl").write_text("", encoding="utf-8")
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    for variable, directory_name in (
        ("TMPDIR", "tmp"),
        ("PIP_CACHE_DIR", "pip-cache"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        directory = workspace / directory_name
        directory.mkdir()
        environment[variable] = str(directory)

    inputs = workspace / "inputs"
    inputs.mkdir()
    source_paths = [EXAMPLES / "model.json"]
    for scenario in SCENARIOS:
        source_paths.extend((EXAMPLES / f"{scenario}_orders.csv", EXAMPLES / f"{scenario}_customers.csv"))
    original_bytes = {path: path.read_bytes() for path in source_paths}
    for path in source_paths:
        shutil.copy2(path, inputs / path.name)
    input_bytes = {path: path.read_bytes() for path in inputs.iterdir()}

    cli, installed_module = install_cli(workspace, environment, logs)
    checks = []
    for scenario in SCENARIOS:
        left_csv = inputs / f"{scenario}_orders.csv"
        right_csv = inputs / f"{scenario}_customers.csv"
        for join_type in ("left", "inner"):
            label = f"{scenario}-{join_type}"
            report_path = artifacts / f"{label}.json"
            sql_path = artifacts / f"{label}.sql"
            result = run_logged(
                [
                    str(cli), str(left_csv), str(right_csv),
                    "--model", str(inputs / "model.json"),
                    "--relation", "orders_customers",
                    "--measure", "left:amount",
                    "--join-type", join_type,
                    "--report-out", str(report_path),
                    "--sql-out", str(sql_path),
                ],
                cwd=workspace,
                environment=environment,
                logs=logs,
                name=f"cli-{label}",
            )
            report = json.loads(report_path.read_bytes())
            assert json.loads(result.stdout) == report, label
            check = check_report(report, scenario, join_type, left_csv)
            generated_sql = sql_path.read_text(encoding="utf-8")
            assert generated_sql.strip() == report["verification_sql"].strip(), label
            sql_result = execute_sql(sql_path, left_csv, right_csv, workspace / f"{label}.sqlite")
            assert sql_result == {
                "joined_row_count": check["joined_rows"], "joined_sum": check["joined_sum"]
            }, (label, sql_result)
            check["sqlite_result"] = sql_result
            check["report_path"] = str(report_path)
            check["report"] = report
            check["report_sha256"] = hashlib.sha256(report_path.read_bytes()).hexdigest()
            check["sql_path"] = str(sql_path)
            check["sql"] = generated_sql
            check["sql_sha256"] = hashlib.sha256(generated_sql.encode("utf-8")).hexdigest()
            write_json(artifacts / f"{label}-sqlite.json", sql_result)
            checks.append(check)

    hashes = []
    for source, before in original_bytes.items():
        copied = inputs / source.name
        before_hash = hashlib.sha256(before).hexdigest()
        after_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        copied_before_hash = hashlib.sha256(input_bytes[copied]).hexdigest()
        copied_after_hash = hashlib.sha256(copied.read_bytes()).hexdigest()
        assert source.read_bytes() == before and copied.read_bytes() == input_bytes[copied], source
        assert before_hash == after_hash == copied_before_hash == copied_after_hash, source
        hashes.append({
            "source": str(source.relative_to(ROOT)),
            "sha256_before": before_hash,
            "sha256_after": after_hash,
            "installed_cli_input_sha256_before": copied_before_hash,
            "installed_cli_input_sha256_after": copied_after_hash,
            "unchanged": True,
        })
    preserved_inputs = artifacts / "inputs"
    preserved_inputs.mkdir(exist_ok=True)
    for path in inputs.iterdir():
        shutil.copy2(path, preserved_inputs / path.name)
    write_json(artifacts / "input-hashes.json", hashes)
    with (logs / "commands.jsonl").open(encoding="utf-8") as stream:
        command_records = [json.loads(line) for line in stream if line.strip()]
    return {
        "status": "passed",
        "artifacts_directory": str(artifacts),
        "installed_module": str(installed_module),
        "command_log": str(logs / "commands.jsonl"),
        "command_records": command_records,
        "checks": checks,
        "input_hashes": hashes,
        "sqlite_execution_count": len(checks),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-dir", type=Path, help="持久化原始命令日志、报告 JSON、SQL 和输入校验值的目录")
    args = parser.parse_args()
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    artifacts = args.artifacts_dir
    if artifacts is None:
        artifacts = Path(tempfile.mkdtemp(prefix="warehouse-join-impact-artifacts-", dir=temporary_root))
    artifacts = artifacts.expanduser().resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    print(f"关联指标影响冒烟证据目录 {artifacts}", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="warehouse-join-impact-smoke-", dir=temporary_root) as temporary:
            evidence = smoke(Path(temporary), artifacts)
    except Exception as error:
        command_log = artifacts / "command-logs" / "commands.jsonl"
        if command_log.is_file():
            with command_log.open(encoding="utf-8") as stream:
                command_records = [json.loads(line) for line in stream if line.strip()]
        else:
            command_records = []
        write_json(
            artifacts / "verification.json",
            {
                "status": "failed",
                "error": str(error),
                "command_log": str(command_log),
                "command_records": command_records,
            },
        )
        print(f"验证失败，原始日志与已有报告保存在 {artifacts}", file=sys.stderr)
        raise
    write_json(artifacts / "verification.json", evidence)
    print(json.dumps(evidence, ensure_ascii=False, indent=2), flush=True)
    print("关联指标影响冒烟通过，6 份导出 SQL 已由独立 SQLite 真实执行，7 份输入的 SHA-256 保持不变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
