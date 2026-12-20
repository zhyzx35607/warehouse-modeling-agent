import json
import sqlite3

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


def test_cli_exports_multiple_sql_models_in_dependency_order(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    input_path.write_text(json.dumps({"models": [
        {"name": "sales", "depends_on": ["customer"], "fields": [{"name": "id"}]},
        {"name": "independent", "fields": [{"name": "id"}]},
        {"name": "customer", "fields": [{"name": "id"}]},
    ]}), encoding="utf-8")
    output_path = tmp_path / "ordered.sql"

    assert main([str(input_path), "--format", "sql", "--output", str(output_path)]) == 0

    output = output_path.read_text(encoding="utf-8")
    names = ['"independent"', '"customer"', '"sales"']
    assert [output.index(name) for name in names] == sorted(output.index(name) for name in names)
    assert capsys.readouterr().out


def test_cli_exports_executable_blueprint_sql_in_dependency_order(tmp_path, capsys):
    input_path = tmp_path / "blueprint.json"
    input_path.write_text(json.dumps({
        "tables": [
            {
                "name": "orders",
                "layer": "ODS",
                "source": "orders_source",
                "columns": [{"name": "customer_id", "type": "integer"}],
            },
            {
                "name": "customers",
                "layer": "ODS",
                "source": "customers_source",
                "columns": [{"name": "customer_id", "type": "integer"}],
                "primary_key": ["customer_id"],
            },
        ],
        "relationships": [{
            "source_table": "orders",
            "source_columns": ["customer_id"],
            "target_table": "customers",
            "target_columns": ["customer_id"],
            "enforce": True,
        }],
    }), encoding="utf-8")
    output_path = tmp_path / "blueprint.sql"

    assert main([
        str(input_path), "--format", "sql", "--dialect", "sqlite", "--output", str(output_path)
    ]) == 0

    sql = output_path.read_text(encoding="utf-8")
    assert sql.index('CREATE TABLE "customers"') < sql.index('CREATE TABLE "orders"')
    with sqlite3.connect(":memory:") as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(sql)
        assert connection.execute('PRAGMA foreign_key_list("orders")').fetchone()[2:5] == (
            "customers", "customer_id", "customer_id"
        )
    assert capsys.readouterr().out


def test_cli_model_selection_still_exports_a_single_model_from_bundle(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    input_path.write_text(json.dumps({"models": [
        {"name": "first", "fields": [{"name": "id"}]},
        {"name": "second", "fields": [{"name": "id"}]},
    ]}), encoding="utf-8")
    output_path = tmp_path / "selected.sql"

    assert main([
        str(input_path), "--model", "second", "--format", "sql", "--output", str(output_path)
    ]) == 0

    output = output_path.read_text(encoding="utf-8")
    assert 'CREATE TABLE IF NOT EXISTS "second"' in output
    assert 'CREATE TABLE IF NOT EXISTS "first"' not in output
    assert capsys.readouterr().out


def test_cli_cycle_error_does_not_overwrite_output_file(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    input_path.write_text(json.dumps({"models": [
        {"name": "alpha", "depends_on": ["beta"], "fields": [{"name": "id"}]},
        {"name": "beta", "depends_on": ["alpha"], "fields": [{"name": "id"}]},
    ]}), encoding="utf-8")
    output_path = tmp_path / "ordered.sql"
    output_path.write_text("existing output", encoding="utf-8")

    assert main([str(input_path), "--format", "sql", "--output", str(output_path)]) == 2

    assert output_path.read_text(encoding="utf-8") == "existing output"
    assert "模型依赖形成循环" in capsys.readouterr().err


def test_cli_rejects_relationship_endpoint_outside_blueprint_without_overwriting_output(
    tmp_path, capsys
):
    input_path = tmp_path / "blueprint.json"
    input_path.write_text(json.dumps({
        "tables": [
            {
                "name": "sales",
                "layer": "ODS",
                "source": "sales_source",
                "columns": [{"name": "customer_id", "type": "integer"}],
            },
        ],
        "relationships": [{
            "source_table": "sales",
            "source_columns": ["customer_id"],
            "target_table": "missing",
            "target_columns": ["id"],
            "enforce": True,
        }],
    }), encoding="utf-8")
    output_path = tmp_path / "blueprint.sql"
    output_path.write_text("existing output", encoding="utf-8")

    assert main([
        str(input_path), "--format", "sql", "--dialect", "sqlite", "--output", str(output_path)
    ]) == 2

    assert output_path.read_text(encoding="utf-8") == "existing output"
    assert "错误：关系引用了当前蓝图之外的表，无法生成有序建表 SQL" in capsys.readouterr().err
