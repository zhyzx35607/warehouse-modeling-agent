import json
from pathlib import Path

from warehouse_demo.model_downstream_impact_cli import main


def _blueprint_path() -> Path:
    return Path(__file__).resolve().parents[1] / "examples" / "downstream_impact" / "blueprint.json"


def test_cli_renders_selected_model_and_downstream_models(capsys):
    exit_code = main([str(_blueprint_path()), "dwd_orders"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "选中模型：dwd_orders" in captured.out
    assert "上游模型（1 项）：" in captured.out
    assert "ods_orders（层级：ODS，来源：orders，距离：1）" in captured.out
    assert "下游模型（2 项）：" in captured.out
    assert "dws_orders（层级：DWS，来源：dwd_orders，距离：1）" in captured.out
    assert "ads_orders（层级：ADS，来源：dws_orders，距离：2）" in captured.out
    assert "未解析来源（0 项）：" in captured.out
    assert captured.err == ""


def test_cli_json_output_preserves_dependency_result_shape(capsys):
    exit_code = main([str(_blueprint_path()), "dwd_orders", "--json"])

    captured = capsys.readouterr()
    assert exit_code == 0
    result = json.loads(captured.out)
    assert set(result) == {"table", "upstream", "downstream", "unresolved"}
    assert result["table"] == {
        "name": "dwd_orders",
        "layer": "DWD",
        "source": "ods_orders",
    }
    assert [item["name"] for item in result["downstream"]] == ["dws_orders", "ads_orders"]
    assert captured.err == ""


def test_cli_reports_unknown_model_with_exit_code_two(capsys):
    exit_code = main([str(_blueprint_path()), "missing_model"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err == "错误：模型表不存在：missing_model\n"


def test_cli_reports_invalid_json_with_exit_code_two(tmp_path, capsys):
    invalid_json = tmp_path / "invalid.json"
    invalid_json.write_text('{"tables": [}', encoding="utf-8")

    exit_code = main([str(invalid_json), "dwd_orders"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith("错误：JSON 格式无效（第 1 行，第 ")


def test_cli_reports_missing_file_with_exit_code_two(tmp_path, capsys):
    missing_json = tmp_path / "missing.json"

    exit_code = main([str(missing_json), "dwd_orders"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "错误：" in captured.err
    assert str(missing_json) in captured.err
