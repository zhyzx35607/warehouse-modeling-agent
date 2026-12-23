#!/usr/bin/env python3
"""Exercise the warehouse schema-diff CLI with synthetic snapshots.

The smoke test deliberately creates its inputs at runtime.  It does not read
repository examples or generated reports, so a passing run covers the normal
CLI entry point and the input files' immutability at the same time.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def _snapshot_files(directory: Path) -> tuple[Path, Path]:
    """Write small, non-sensitive before/after model snapshots."""

    before = {
        "models": [
            {
                "name": "orders",
                "fields": [
                    {"name": "order_id", "type": "BIGINT"},
                    {"name": "legacy_status", "type": "VARCHAR(16)"},
                    {"name": "amount", "type": "DECIMAL(10,2)"},
                    {"name": "same_field", "type": "INTEGER"},
                ],
            }
        ]
    }
    after = {
        "models": [
            {
                "name": "orders",
                "fields": [
                    {"name": "order_id", "type": "BIGINT"},
                    {"name": "amount", "type": "DECIMAL(18,2)"},
                    {"name": "same_field", "type": "INTEGER"},
                    {"name": "currency", "type": "VARCHAR(3)"},
                ],
            }
        ]
    }
    before_path = directory / "before.json"
    after_path = directory / "after.json"
    for path, payload in ((before_path, before), (after_path, after)):
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="",
        )
    return before_path, after_path


def _digest(path: Path) -> tuple[bytes, str]:
    content = path.read_bytes()
    return content, hashlib.sha256(content).hexdigest()


def _assert_inputs_unchanged(
    paths: tuple[Path, Path], original: dict[Path, tuple[bytes, str]]
) -> None:
    for path in paths:
        content, digest = _digest(path)
        expected_content, expected_digest = original[path]
        assert content == expected_content, f"CLI 修改了输入文件：{path}"
        assert digest == expected_digest, f"CLI 修改了输入文件 SHA256：{path}"


def _run_cli(
    before: Path,
    after: Path,
    *,
    environment: dict[str, str],
    json_output: bool,
    output: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        "-m",
        "warehouse_demo.schema_diff_cli",
        str(before),
        str(after),
    ]
    if json_output:
        command.append("--json")
    if output is not None:
        command.extend(("--output", str(output)))
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, (
        "schema diff CLI 失败",
        completed.returncode,
        completed.stdout,
        completed.stderr,
    )
    return completed


def _change_type(change: dict[str, Any], side: str) -> Any:
    direct_key = f"{side}_type"
    if direct_key in change:
        return change[direct_key]
    nested = change.get(side)
    if isinstance(nested, dict):
        return nested.get("type", nested.get("data_type"))
    return None


def _normalised_changes(report: dict[str, Any]) -> set[tuple[str, str, str, Any, Any]]:
    raw_changes = report.get("changes", report.get("fields", []))
    assert isinstance(raw_changes, list), report
    normalised = set()
    for change in raw_changes:
        assert isinstance(change, dict), change
        model = change.get("model", change.get("table"))
        field = change.get("field", change.get("name"))
        kind = change.get("change")
        assert isinstance(model, str) and isinstance(field, str), change
        assert isinstance(kind, str), change
        normalised.add(
            (model, field, kind, _change_type(change, "before"), _change_type(change, "after"))
        )
    return normalised


def _assert_changed_report(report: dict[str, Any]) -> None:
    summary = report.get("summary")
    assert isinstance(summary, dict), report
    assert summary.get("added") == 1, summary
    assert summary.get("removed") == 1, summary
    assert summary.get("modified") == 1, summary
    assert summary.get("total", summary.get("change_count")) == 3, summary

    expected = {
        ("orders", "currency", "added", None, "VARCHAR(3)"),
        ("orders", "legacy_status", "removed", "VARCHAR(16)", None),
        ("orders", "amount", "modified", "DECIMAL(10,2)", "DECIMAL(18,2)"),
    }
    assert _normalised_changes(report) == expected, _normalised_changes(report)


def _assert_no_change_report(report: dict[str, Any]) -> None:
    summary = report.get("summary")
    assert isinstance(summary, dict), report
    for key in ("added", "removed", "modified", "total", "change_count"):
        if key in summary:
            assert summary[key] == 0, summary
    assert not _normalised_changes(report), report


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="warehouse-schema-diff-smoke-") as temporary:
        root = Path(temporary)
        inputs = root / "inputs"
        inputs.mkdir()
        before, after = _snapshot_files(inputs)
        input_paths = (before, after)
        original = {path: _digest(path) for path in input_paths}

        environment = os.environ.copy()
        # Any temporary files created by dependencies stay in this smoke run's
        # isolated directory as well.
        environment["TMPDIR"] = temporary
        environment["TMP"] = temporary
        environment["TEMP"] = temporary

        report_path = root / "json-report.json"
        _run_cli(
            before,
            after,
            environment=environment,
            json_output=True,
            output=report_path,
        )
        report = json.loads(report_path.read_text(encoding="utf-8"))
        assert isinstance(report, dict), report
        _assert_changed_report(report)
        _assert_inputs_unchanged(input_paths, original)

        terminal = _run_cli(
            before,
            after,
            environment=environment,
            json_output=False,
        )
        assert "数仓 Schema 差异报告" in terminal.stdout, terminal.stdout
        assert "摘要：新增 1，删除 1，修改 1，共 3 项" in terminal.stdout, terminal.stdout
        for label in ("新增", "删除", "修改"):
            assert label in terminal.stdout, terminal.stdout
        for field in ("currency", "legacy_status", "amount"):
            assert field in terminal.stdout, terminal.stdout
        _assert_inputs_unchanged(input_paths, original)

        no_change = _run_cli(
            before,
            before,
            environment=environment,
            json_output=True,
        )
        no_change_report = json.loads(no_change.stdout)
        assert isinstance(no_change_report, dict), no_change_report
        _assert_no_change_report(no_change_report)
        _assert_inputs_unchanged(input_paths, original)

    print(
        "PASS: warehouse schema diff CLI verified JSON and Chinese terminal output, "
        "added/removed/type-change/no-change cases, and unchanged input bytes/SHA256."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"SCHEMA_DIFF_SMOKE_FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
