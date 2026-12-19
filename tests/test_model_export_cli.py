import json

from warehouse_modeling_agent.model_export.cli import main


def _model():
    return {
        "name": "销售模型",
        "fields": [{"name": "订单编号", "type": "BIGINT", "primary_key": True}],
        "relationships": [
            {
                "left_table": "订单",
                "right_table": "客户",
                "keys": [{"left_column": "customer_id", "right_column": "id"}],
            },
            {
                "left_table": "订单",
                "right_table": "客户",
                "keys": [{"left_column": "customer_id", "right_column": "id"}],
            },
        ],
    }


def test_cli_writes_json_to_stdout_and_warns_about_duplicate_relationships(tmp_path, capsys):
    input_path = tmp_path / "model.json"
    input_path.write_text(json.dumps(_model(), ensure_ascii=False), encoding="utf-8")

    assert main([str(input_path)]) == 0

    output = capsys.readouterr()
    assert json.loads(output.out)["name"] == "销售模型"
    assert "1 个重复关联" in output.err
    assert "保留重复项" in output.err


def test_cli_exports_markdown_and_sql_to_output_file(tmp_path, capsys):
    input_path = tmp_path / "model.json"
    input_path.write_text(json.dumps(_model(), ensure_ascii=False), encoding="utf-8")
    markdown_path = tmp_path / "out" / "model.md"
    sql_path = tmp_path / "out" / "model.sql"

    assert main([str(input_path), "--format", "markdown", "--output", str(markdown_path)]) == 0
    markdown_output = capsys.readouterr().out
    assert main([str(input_path), "--format", "sql", "--output", str(sql_path)]) == 0
    sql_output = capsys.readouterr().out

    assert "# 销售模型" in markdown_path.read_text(encoding="utf-8")
    assert 'CREATE TABLE IF NOT EXISTS "销售模型"' in sql_path.read_text(encoding="utf-8")
    assert str(markdown_path.resolve()) in markdown_output
    assert "文本编辑器" in markdown_output
    assert str(sql_path.resolve()) in sql_output
    assert "文本编辑器" in sql_output


def test_cli_reports_malformed_json(tmp_path, capsys):
    input_path = tmp_path / "broken.json"
    input_path.write_text('{"name": ', encoding="utf-8")

    assert main([str(input_path)]) == 2

    assert "JSON 格式无效" in capsys.readouterr().err


def test_cli_reports_empty_fields_and_rejects_sql_export(tmp_path, capsys):
    input_path = tmp_path / "empty.json"
    input_path.write_text('{"name": "空模型", "fields": []}', encoding="utf-8")

    assert main([str(input_path), "--format", "markdown"]) == 0
    output = capsys.readouterr()
    assert "模型没有字段" in output.err
    assert "（暂无字段）" in output.out

    assert main([str(input_path), "--format", "sql"]) == 2
    output = capsys.readouterr()
    assert "模型没有字段" in output.err
    assert "至少需要一个字段" in output.err


def test_cli_reads_json_from_standard_input(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", type("Input", (), {"read": lambda self: json.dumps(_model())})())

    assert main(["-", "--format", "markdown"]) == 0

    assert "# 销售模型" in capsys.readouterr().out
