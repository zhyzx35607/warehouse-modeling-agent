import json

from warehouse_demo.model_diff_cli import main


def test_model_diff_cli_reads_relative_inputs_and_reports_output_location(tmp_path, monkeypatch, capsys):
    workspace = tmp_path / "工作目录 空格"
    workspace.mkdir()
    before_path = workspace / "旧版 模型.json"
    after_path = workspace / "新版 模型.json"
    output_path = workspace / "导出结果 空间" / "结构差异.json"
    before_path.write_text(
        json.dumps(
            {
                "tables": [{"name": "订单", "columns": [{"name": "金额", "type": "INTEGER"}]}],
                "relationships": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    after_path.write_text(
        json.dumps(
            {
                "tables": [{
                    "name": "订单",
                    "columns": [
                        {"name": "金额", "type": "DECIMAL(12, 2)"},
                        {"name": "渠道", "type": "TEXT"},
                    ],
                }],
                "relationships": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.chdir(workspace)
    exit_code = main([before_path.name, after_path.name, "--output", str(output_path)])

    assert exit_code == 0
    output = capsys.readouterr().out
    assert str(output_path.resolve()) in output
    assert "文本编辑器" in output
    report = json.loads(output_path.read_text(encoding="utf-8"))
    contracts = {contract["field"]: contract for contract in report["field_contracts"]}
    assert contracts["金额"]["change"] == "modified"
    assert "type" in contracts["金额"]["change_types"]
    assert contracts["渠道"]["change"] == "added"


def test_model_diff_cli_writes_json_to_stdout_for_absolute_inputs(tmp_path, capsys):
    before_path = tmp_path / "旧版.json"
    after_path = tmp_path / "新版.json"
    before_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    after_path.write_text(
        '{"tables": [{"name": "表"}], "relationships": []}', encoding="utf-8"
    )

    exit_code = main([str(before_path), str(after_path)])

    assert exit_code == 0
    assert json.loads(capsys.readouterr().out)["summary"]["tables"]["added"] == 1


def test_model_diff_cli_reports_invalid_json(tmp_path, capsys):
    before_path = tmp_path / "invalid.json"
    after_path = tmp_path / "valid.json"
    before_path.write_text("{", encoding="utf-8")
    after_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")

    exit_code = main([str(before_path), str(after_path)])

    assert exit_code == 2
    assert "JSON 格式无效" in capsys.readouterr().err
