import json

import pytest

from warehouse_demo.model_version_diff_cli import _read_snapshot, main


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def _report():
    return {
        "summary": {"added": 0, "removed": 0, "modified": 1, "total": 1},
        "tables": [],
        "fields": [
            {
                "table": "orders",
                "name": "amount",
                "change": "modified",
                "before": {
                    "name": "amount",
                    "type": "INTEGER",
                    "nullable": True,
                    "description": "Original amount",
                },
                "after": {
                    "name": "amount",
                    "type": "BIGINT",
                    "nullable": False,
                    "description": "Updated amount",
                },
            }
        ],
        "relationships": [],
        "dependencies": [
            {"table": "orders", "before": "raw_orders", "after": "archive_orders"}
        ],
        "downstream_impacts": [
            {
                "table": "orders",
                "before": [
                    {
                        "name": "daily_orders",
                        "distance": 1,
                        "layer": "DWS",
                        "source": "orders",
                    }
                ],
                "after": [],
                "unresolved": {"before": [], "after": []},
            }
        ],
    }


def test_cli_json_output_preserves_comparison_report(tmp_path, monkeypatch, capsys):
    before = _write_json(
        tmp_path / "before.json",
        {
            "tables": [{"name": "orders", "columns": [{"name": "amount"}]}],
            "relationships": [],
        },
    )
    after = _write_json(
        tmp_path / "after.json",
        {
            "blueprint": {
                "tables": [
                    {"name": "orders", "columns": [{"name": "amount", "type": "BIGINT"}]}
                ],
                "relationships": [],
            }
        },
    )
    report = _report()
    seen = {}

    def compare(before_model, after_model):
        seen["before"] = before_model
        seen["after"] = after_model
        return report

    monkeypatch.setattr("warehouse_demo.model_version_diff_cli.compare_model_versions", compare)

    exit_code = main([str(before), str(after), "--json"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert json.loads(captured.out) == report
    assert captured.err == ""
    assert seen["before"]["tables"][0]["name"] == "orders"
    assert seen["after"]["tables"][0]["columns"][0]["type"] == "BIGINT"


def test_read_snapshot_merges_directory_files_in_sorted_order_and_accepts_table_object(
    tmp_path,
):
    snapshot_dir = tmp_path / "snapshot"
    _write_json(
        snapshot_dir / "zeta.json",
        {
            "tables": [{"name": "zeta", "columns": []}],
            "relationships": [{"name": "zeta-link"}],
        },
    )
    _write_json(
        snapshot_dir / "alpha.json",
        {
            "tables": [{"name": "alpha", "columns": []}],
            "relationships": [{"name": "alpha-link"}],
        },
    )
    table_object = _write_json(
        tmp_path / "table.json",
        {"name": "standalone", "fields": [{"name": "id", "type": "INTEGER"}]},
    )

    directory_model, files = _read_snapshot(snapshot_dir)
    table_model, table_files = _read_snapshot(table_object)

    assert [path.name for path in files] == ["alpha.json", "zeta.json"]
    assert [table["name"] for table in directory_model["tables"]] == ["alpha", "zeta"]
    assert [relation["name"] for relation in directory_model["relationships"]] == [
        "alpha-link",
        "zeta-link",
    ]
    assert table_model == {
        "tables": [{"name": "standalone", "fields": [{"name": "id", "type": "INTEGER"}]}],
        "relationships": [],
    }
    assert table_files == [table_object]


def test_read_snapshot_accepts_utf8_bom(tmp_path):
    snapshot = tmp_path / "bom.json"
    snapshot.write_bytes(b'\xef\xbb\xbf{"tables": [], "relationships": []}')

    model, files = _read_snapshot(snapshot)

    assert model == {"tables": [], "relationships": []}
    assert files == [snapshot]


def test_cli_human_output_includes_full_field_snapshots_and_separate_impact_sides(
    tmp_path, monkeypatch, capsys
):
    before = _write_json(tmp_path / "before.json", {"tables": [], "relationships": []})
    after = _write_json(tmp_path / "after.json", {"tables": [], "relationships": []})
    monkeypatch.setattr(
        "warehouse_demo.model_version_diff_cli.compare_model_versions", lambda *_: _report()
    )

    exit_code = main([str(before), str(after)])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "字段 amount：修改" in captured.out
    assert '变更前 {"description":"Original amount","name":"amount","nullable":true,"type":"INTEGER"}' in captured.out
    assert '变更后 {"description":"Updated amount","name":"amount","nullable":false,"type":"BIGINT"}' in captured.out
    assert "依赖变更：\"raw_orders\" → \"archive_orders\"" in captured.out
    assert "变更前版本下游模型（1 项）：" in captured.out
    assert "daily_orders（距离：1；层级：DWS；来源：orders）" in captured.out
    assert "变更后版本下游模型（0 项）：" in captured.out
    assert "影响范围说明：下游影响按表级 source 依赖估算，不代表精确字段血缘。" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("use_json", [False, True])
def test_cli_output_file_uses_selected_format_without_clobbering_input(
    tmp_path, monkeypatch, capsys, use_json
):
    before = _write_json(tmp_path / "before.json", {"tables": [], "relationships": []})
    after = _write_json(tmp_path / "after.json", {"tables": [], "relationships": []})
    output = tmp_path / "nested" / "report.out"
    original_before = before.read_bytes()
    report = _report()
    monkeypatch.setattr(
        "warehouse_demo.model_version_diff_cli.compare_model_versions", lambda *_: report
    )
    arguments = [str(before), str(after), "--output", str(output)]
    if use_json:
        arguments.append("--json")

    exit_code = main(arguments)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == ""
    assert captured.err == ""
    content = output.read_text(encoding="utf-8")
    if use_json:
        assert json.loads(content) == report
    else:
        assert content.startswith("模型版本差异报告\n")
        assert "daily_orders" in content
    assert before.read_bytes() == original_before


def test_cli_rejects_output_that_would_overwrite_an_input(tmp_path, capsys):
    before = _write_json(tmp_path / "before.json", {"tables": [], "relationships": []})
    after = _write_json(tmp_path / "after.json", {"tables": [], "relationships": []})
    original_before = before.read_bytes()

    exit_code = main([str(before), str(after), "--output", str(before)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "不能覆盖任一输入模型文件" in captured.err
    assert before.read_bytes() == original_before


def test_cli_reports_duplicate_tables_merged_from_directory(tmp_path, capsys):
    before = tmp_path / "before"
    _write_json(before / "one.json", {"tables": [{"name": "orders"}]})
    _write_json(before / "two.json", {"tables": [{"name": "orders"}]})
    after = _write_json(tmp_path / "after.json", {"tables": [], "relationships": []})

    exit_code = main([str(before), str(after)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "duplicate table name: orders" in captured.err


@pytest.mark.parametrize(
    ("input_kind", "error_text"),
    [
        ("malformed", "JSON 格式无效"),
        ("invalid_schema", "tables 必须是数组"),
        ("empty_directory", "没有顶层 JSON 文件"),
        ("missing", "路径不存在"),
    ],
)
def test_cli_reports_invalid_inputs_with_exit_code_two(
    tmp_path, monkeypatch, capsys, input_kind, error_text
):
    valid = _write_json(tmp_path / "valid.json", {"tables": [], "relationships": []})
    invalid = tmp_path / input_kind
    if input_kind == "malformed":
        invalid.write_text("{", encoding="utf-8")
    elif input_kind == "invalid_schema":
        _write_json(invalid, {"tables": "not-an-array"})
    elif input_kind == "empty_directory":
        invalid.mkdir()
    monkeypatch.setattr(
        "warehouse_demo.model_version_diff_cli.compare_model_versions",
        lambda *_: pytest.fail("comparison should not run for invalid input"),
    )

    exit_code = main([str(invalid), str(valid)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert error_text in captured.err


def test_cli_parser_reports_argument_errors_with_exit_code_two(capsys):
    with pytest.raises(SystemExit) as error:
        main(["only-one-input.json"])

    captured = capsys.readouterr()
    assert error.value.code == 2
    assert captured.out == ""
    assert "错误：命令行参数无效" in captured.err
