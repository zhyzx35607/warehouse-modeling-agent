import csv
import json

from warehouse_modeling_agent.model_export.cli import main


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
    assert rows[2][2] == "DECIMAL(12, 2)"
    assert rows[1][4] == "（无默认值）"
    assert rows[2][5] == "（未提供）"
    assert rows[3][4] == "null"
    assert "其他模型" not in output.out
    assert output.err == ""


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
