import csv
import io
import json

from warehouse_modeling_agent.model_export.cli import dictionary_main, main


def _write_models(path):
    models = {
        "models": [
            {
                "name": "其他模型",
                "fields": [{"name": "不应输出", "comment": "错误模型字段"}],
            },
            {
                "name": "目标模型",
                "fields": [
                    {
                        "name": "会员编号",
                        "type": "BIGINT",
                        "comment": "会员唯一编号",
                        "source_table": "会员",
                        "source_column": "id",
                        "nullable": False,
                    },
                    {
                        "name": "交易总额",
                        "type": "DECIMAL(12, 2)",
                        "source_expr": "SUM(amount)",
                    },
                    {
                        "name": "显式空值默认",
                        "type": "TEXT",
                        "default_value": None,
                    },
                ],
            },
        ]
    }
    path.write_text(json.dumps(models, ensure_ascii=False), encoding="utf-8")


def test_cli_filters_model_and_renders_markdown_fields_in_order(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    _write_models(input_path)

    assert main([str(input_path), "--model", "目标模型", "--format", "markdown"]) == 0

    output = capsys.readouterr()
    markdown = output.out
    assert "# 目标模型" in markdown
    assert "其他模型" not in markdown
    assert "不应输出" not in markdown
    assert markdown.index("| 会员编号 |") < markdown.index("| 交易总额 |")
    assert markdown.index("| 交易总额 |") < markdown.index("| 显式空值默认 |")
    assert "（未提供）" in markdown
    assert "（无默认值）" in markdown
    assert "| 显式空值默认 | TEXT | 是 | null |" in markdown
    assert output.err == ""


def test_cli_filters_model_and_renders_csv_fields_in_order(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    _write_models(input_path)

    assert main([str(input_path), "--model", "目标模型", "--format", "csv"]) == 0

    output = capsys.readouterr()
    rows = list(csv.reader(output.out.splitlines()))
    assert rows[0] == ["模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"]
    assert [row[1] for row in rows[1:]] == ["会员编号", "交易总额", "显式空值默认"]
    assert all(row[0] == "目标模型" for row in rows[1:])
    assert rows[1][5] == "会员唯一编号"
    assert rows[1][6] == "会员.id"
    assert rows[2][2] == "DECIMAL(12, 2)"
    assert rows[1][4] == ""
    assert rows[2][5] == ""
    assert rows[2][6] == "SUM(amount)"
    assert rows[3][4] == "null"
    assert rows[3][5] == ""
    assert rows[3][6] == ""
    assert "其他模型" not in output.out
    assert output.err == ""


def test_cli_all_models_merges_csv_rows_in_model_and_field_order(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    _write_models(input_path)

    assert main([str(input_path), "--all-models", "--format", "csv"]) == 0

    output = capsys.readouterr()
    rows = list(csv.reader(output.out.splitlines()))
    assert rows == [
        ["模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"],
        ["其他模型", "不应输出", "TEXT", "是", "", "错误模型字段", ""],
        ["目标模型", "会员编号", "BIGINT", "否", "", "会员唯一编号", "会员.id"],
        ["目标模型", "交易总额", "DECIMAL(12, 2)", "是", "", "", "SUM(amount)"],
        ["目标模型", "显式空值默认", "TEXT", "是", "null", "", ""],
    ]
    assert output.err == ""


def test_cli_csv_quotes_commas_quotes_and_newlines(tmp_path, capsys):
    input_path = tmp_path / "special-model.json"
    model = {
        "name": '模型, "每日"',
        "fields": [
            {
                "name": '字段, "名称"',
                "type": "DECIMAL(12, 2)",
                "comment": '说明, "核心"\n换行',
                "source_table": "来源,表",
                "source_column": '列"号',
                "source_expr": 'SUM("金额")',
                "nullable": False,
            }
        ],
    }
    input_path.write_text(
        json.dumps(model, ensure_ascii=False), encoding="utf-8"
    )

    assert main([str(input_path), "--format", "csv"]) == 0

    output = capsys.readouterr()
    rows = list(csv.reader(io.StringIO(output.out, newline="")))
    assert rows == [
        ["模型名", "字段名", "类型", "可空", "默认值", "描述", "来源位置"],
        [
            '模型, "每日"',
            '字段, "名称"',
            "DECIMAL(12, 2)",
            "否",
            "",
            '说明, "核心"\n换行',
            '来源,表.列"号（SUM("金额")）',
        ],
    ]
    assert '"模型, ""每日"""' in output.out
    assert output.err == ""


def test_cli_all_models_requires_csv_format(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    _write_models(input_path)

    assert main([str(input_path), "--all-models", "--format", "markdown"]) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert "--all-models 仅支持 --format csv 导出" in output.err


def test_cli_rejects_model_and_all_models_together(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    _write_models(input_path)

    assert main([
        str(input_path),
        "--model",
        "目标模型",
        "--all-models",
        "--format",
        "csv",
    ]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "--model 与 --all-models 不能同时使用" in output.err
    assert "--model" in output.err
    assert "--all-models" in output.err


def test_cli_writes_all_models_csv_to_requested_output_file(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    output_path = tmp_path / "nested" / "all-models.csv"
    _write_models(input_path)

    assert main([
        str(input_path),
        "--all-models",
        "--format",
        "csv",
        "--output",
        str(output_path),
    ]) == 0

    output = capsys.readouterr()
    assert output.out.startswith(f"已导出到：{output_path.resolve()}\n")
    assert "下一步：使用文本编辑器打开该文件查看。" in output.out
    assert output.err == ""
    rows = list(csv.reader(output_path.read_text(encoding="utf-8").splitlines()))
    assert [row[0] for row in rows[1:]] == [
        "其他模型",
        "目标模型",
        "目标模型",
        "目标模型",
    ]


def test_cli_reports_missing_model_and_requires_selection_for_multiple_models(tmp_path, capsys):
    input_path = tmp_path / "models.json"
    _write_models(input_path)

    assert main([str(input_path), "--model", "不存在的模型"]) == 2
    output = capsys.readouterr()
    assert "未找到名称为“不存在的模型”的模型" in output.err
    assert output.out == ""

    assert main([str(input_path)]) == 2
    output = capsys.readouterr()
    assert "输入包含多个模型，请使用 --model 指定模型名称" in output.err
    assert output.out == ""


def test_cli_reads_model_directory_and_renders_all_models_in_filename_order(tmp_path, capsys):
    models_directory = tmp_path / "models"
    models_directory.mkdir()
    (models_directory / "02-inventory.json").write_text(
        json.dumps({"name": "inventory_snapshot", "fields": [{"name": "sku", "type": "TEXT"}]}),
        encoding="utf-8",
    )
    (models_directory / "01-orders.json").write_text(
        json.dumps({"name": "orders_daily", "fields": [{"name": "order_id", "type": "BIGINT", "comment": "订单编号"}]}),
        encoding="utf-8",
    )

    assert main([str(models_directory), "--format", "markdown"]) == 0

    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.index("# orders_daily") < output.out.index("# inventory_snapshot")
    assert "| order_id | BIGINT | 是 | （无默认值） | 订单编号 | （未提供） |" in output.out


def test_dictionary_command_defaults_to_markdown_and_filters_directory_model(tmp_path, capsys):
    models_directory = tmp_path / "models"
    models_directory.mkdir()
    (models_directory / "orders.json").write_text(
        json.dumps({"name": "orders_daily", "fields": [{"name": "order_id", "type": "BIGINT"}]}),
        encoding="utf-8",
    )
    (models_directory / "inventory.json").write_text(
        json.dumps({"name": "inventory_snapshot", "fields": [{"name": "sku", "type": "TEXT"}]}),
        encoding="utf-8",
    )
    output_path = tmp_path / "nested" / "orders.md"

    assert dictionary_main([
        str(models_directory), "--model", "orders_daily", "--output", str(output_path)
    ]) == 0

    output = capsys.readouterr()
    markdown = output_path.read_text(encoding="utf-8")
    assert output.err == ""
    assert f"已导出到：{output_path.resolve()}" in output.out
    assert markdown.startswith("# orders_daily\n")
    assert "inventory_snapshot" not in markdown
