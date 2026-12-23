"""Focused coverage for the warehouse model-schema diff command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from warehouse_demo.schema_diff import _load_path, compare_schema_paths, compare_schemas
from warehouse_demo.schema_diff_cli import main


def _write_json(path: Path, value: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _before_snapshot() -> dict[str, Any]:
    return {
        "models": [
            {
                "name": "orders",
                "fields": [
                    {"name": "order_id", "type": "BIGINT"},
                    {"name": "legacy_status", "type": "VARCHAR(16)"},
                    {"name": "amount", "type": "DECIMAL(10,2)"},
                    {"name": "unchanged", "type": "INTEGER"},
                ],
            }
        ]
    }


def _after_snapshot() -> dict[str, Any]:
    return {
        "models": [
            {
                "name": "orders",
                "fields": [
                    {"name": "order_id", "type": "BIGINT"},
                    {"name": "amount", "type": "DECIMAL(18,2)"},
                    {"name": "unchanged", "type": "INTEGER"},
                    {"name": "currency", "type": "VARCHAR(3)"},
                ],
            }
        ]
    }


def test_cli_json_reports_added_removed_and_type_changes(tmp_path, capsys):
    before = _write_json(tmp_path / "before.json", _before_snapshot())
    after = _write_json(tmp_path / "after.json", _after_snapshot())

    exit_code = main([str(before), str(after), "--json"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["summary"] == {"added": 1, "removed": 1, "modified": 1, "total": 3}
    assert {
        (
            change["model"],
            change["field"],
            change["change"],
            change["before_type"],
            change["after_type"],
        )
        for change in report["changes"]
    } == {
        ("orders", "currency", "added", None, "VARCHAR(3)"),
        ("orders", "legacy_status", "removed", "VARCHAR(16)", None),
        ("orders", "amount", "modified", "DECIMAL(10,2)", "DECIMAL(18,2)"),
    }


def test_cli_json_reports_no_changes(tmp_path, capsys):
    snapshot = _write_json(tmp_path / "snapshot.json", _before_snapshot())

    exit_code = main([str(snapshot), str(snapshot), "--json"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report == {
        "summary": {"added": 0, "removed": 0, "modified": 0, "total": 0},
        "changes": [],
    }


def test_directory_snapshots_are_loaded_in_filename_order(tmp_path):
    snapshot_dir = tmp_path / "snapshot"
    _write_json(
        snapshot_dir / "zeta.json",
        {"models": [{"name": "zeta", "fields": [{"name": "id", "type": "BIGINT"}]}]},
    )
    _write_json(
        snapshot_dir / "alpha.json",
        {"models": [{"name": "alpha", "fields": [{"name": "id", "type": "BIGINT"}]}]},
    )

    loaded = _load_path(snapshot_dir)

    assert list(loaded) == ["alpha", "zeta"]


def test_schema_snapshot_json_uses_table_name_and_mapping_fields(tmp_path):
    before = _write_json(
        tmp_path / "before.json",
        {
            "table_name": "orders",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT", "status": "VARCHAR(16)"},
        },
    )
    after = _write_json(
        tmp_path / "after.json",
        {
            "table_name": "orders",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT", "total": "DECIMAL(18,2)"},
        },
    )

    report = compare_schema_paths(before, after)

    assert report["summary"] == {"added": 1, "removed": 1, "modified": 0, "total": 2}
    assert {(item["model"], item["field"], item["change"]) for item in report["changes"]} == {
        ("orders", "status", "removed"),
        ("orders", "total", "added"),
    }


def test_compare_schemas_accepts_single_object_and_object_list():
    before = {
        "table_name": "orders",
        "source_db_id": "warehouse",
        "fields": {"id": "BIGINT"},
    }
    after = [
        {
            "table_name": "orders",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT"},
        },
        {
            "table_name": "customers",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT", "email": "VARCHAR(255)"},
        },
    ]

    report = compare_schemas(before, after)

    assert report["summary"] == {"added": 2, "removed": 0, "modified": 0, "total": 2}
    assert {(item["model"], item["field"]) for item in report["changes"]} == {
        ("customers", "id"),
        ("customers", "email"),
    }


def test_directory_accepts_schema_snapshot_objects(tmp_path):
    before_dir = tmp_path / "before"
    after_dir = tmp_path / "after"
    _write_json(
        before_dir / "02-orders.json",
        {
            "table_name": "orders",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT"},
        },
    )
    _write_json(
        before_dir / "01-customers.json",
        {
            "table_name": "customers",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT"},
        },
    )
    _write_json(
        after_dir / "01-customers.json",
        {
            "table_name": "customers",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT", "email": "VARCHAR(255)"},
        },
    )
    _write_json(
        after_dir / "02-orders.json",
        {
            "table_name": "orders",
            "source_db_id": "warehouse",
            "fields": {"id": "BIGINT", "total": "DECIMAL(18,2)"},
        },
    )

    report = compare_schema_paths(before_dir, after_dir)

    assert report["summary"] == {"added": 2, "removed": 0, "modified": 0, "total": 2}
    assert {(item["model"], item["field"]) for item in report["changes"]} == {
        ("customers", "email"),
        ("orders", "total"),
    }


def test_cli_output_file_writes_selected_json_report(tmp_path, capsys):
    before = _write_json(tmp_path / "before.json", _before_snapshot())
    after = _write_json(tmp_path / "after.json", _after_snapshot())
    output = tmp_path / "nested" / "report.json"

    exit_code = main([str(before), str(after), "--json", "--output", str(output)])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert output.exists()
    assert json.loads(output.read_text(encoding="utf-8"))["summary"]["total"] == 3


def test_cli_rejects_output_overwriting_an_input(tmp_path, capsys):
    before = _write_json(tmp_path / "before.json", _before_snapshot())
    after = _write_json(tmp_path / "after.json", _after_snapshot())
    before_bytes = before.read_bytes()

    exit_code = main([str(before), str(after), "--json", "--output", str(before)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "不能覆盖" in captured.err
    assert before.read_bytes() == before_bytes


def test_cli_rejects_output_overwriting_a_directory_input_file(tmp_path, capsys):
    before_dir = tmp_path / "before"
    after_dir = tmp_path / "after"
    before = _write_json(before_dir / "001.json", _before_snapshot())
    _write_json(after_dir / "001.json", _after_snapshot())
    before_bytes = before.read_bytes()

    exit_code = main(
        [str(before_dir), str(after_dir), "--json", "--output", str(before)]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "不能覆盖" in captured.err
    assert before.read_bytes() == before_bytes


def test_cli_reports_missing_input_with_exit_code_two(tmp_path, capsys):
    missing = tmp_path / "does-not-exist.json"
    valid = _write_json(tmp_path / "valid.json", _before_snapshot())

    exit_code = main([str(missing), str(valid), "--json"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "does not exist" in captured.err
