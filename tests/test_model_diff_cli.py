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


def test_model_diff_cli_migration_writes_sql_to_stdout_and_status_to_stderr(
    tmp_path, monkeypatch, capsys
):
    before_path = tmp_path / "旧版.json"
    after_path = tmp_path / "新版.json"
    before_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    after_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    monkeypatch.setattr(
        "warehouse_demo.model_diff_cli._build_migration_preview",
        lambda report: {
            "sql": "ALTER TABLE orders ADD COLUMN channel TEXT;\n",
            "warnings": ["请先在测试环境验证"],
            "destructive_operations": [],
        },
    )

    exit_code = main([str(before_path), str(after_path), "--migration"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == "ALTER TABLE orders ADD COLUMN channel TEXT;\n"
    assert "迁移预览摘要：" in captured.err
    assert "警告：请先在测试环境验证" in captured.err


def test_model_diff_cli_migration_exports_sql_and_warns_about_destructive_changes(
    tmp_path, monkeypatch, capsys
):
    before_path = tmp_path / "旧版.json"
    after_path = tmp_path / "新版.json"
    output_path = tmp_path / "nested" / "migrations" / "draft.sql"
    before_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    after_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    monkeypatch.setattr(
        "warehouse_demo.model_diff_cli._build_migration_preview",
        lambda report: {
            "sql": "DROP TABLE old_orders;",
            "destructive_operations": ["删除表 old_orders"],
            "warnings": [],
        },
    )

    exit_code = main(
        [str(before_path), str(after_path), "--migration", "--output", str(output_path)]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == ""
    assert output_path.read_text(encoding="utf-8") == (
        "-- ⚠️ 破坏性操作：请在执行前人工审查以下迁移。\n"
        "DROP TABLE old_orders;\n"
    )
    assert "破坏性操作" in captured.err
    assert "删除表 old_orders" in captured.err
    assert str(output_path.resolve()) in captured.err


def test_model_diff_cli_migration_reports_empty_sql(tmp_path, monkeypatch, capsys):
    before_path = tmp_path / "旧版.json"
    after_path = tmp_path / "新版.json"
    before_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    after_path.write_text('{"tables": [], "relationships": []}', encoding="utf-8")
    monkeypatch.setattr(
        "warehouse_demo.model_diff_cli._build_migration_preview",
        lambda report: {
            "sql": "",
            "warnings": [],
            "destructive_operations": [],
        },
    )

    exit_code = main([str(before_path), str(after_path), "--migration"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == ""
    assert "没有可生成的迁移 SQL" in captured.err
