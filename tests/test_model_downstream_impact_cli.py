import json
from pathlib import Path

import pytest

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


def _catalog_path() -> Path:
    return _blueprint_path().parent / "catalog"


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def test_cli_legacy_json_keeps_exact_nested_dependency_shapes(capsys):
    exit_code = main([str(_catalog_path()), "dwd_orders", "--json"])

    captured = capsys.readouterr()
    assert exit_code == 0
    result = json.loads(captured.out)
    assert set(result) == {"table", "upstream", "downstream", "unresolved"}
    assert set(result["table"]) == {"name", "layer", "source"}
    assert all(
        set(item) == {"name", "layer", "source", "distance"}
        for item in result["upstream"] + result["downstream"]
    )
    assert result["unresolved"] == [
        {
            "table": "ads_summary",
            "source": "missing_calendar",
            "reason": "unknown_source_table",
        }
    ]
    assert captured.err == ""


def test_cli_detailed_json_retains_paths_provenance_and_all_edge_evidence(capsys):
    exit_code = main([str(_catalog_path()), "dwd_orders", "--json", "--details"])

    captured = capsys.readouterr()
    assert exit_code == 0
    result = json.loads(captured.out)
    assert result["table"]["model_path"] == "models/dwd_orders.sql"
    assert result["table"]["definition_path"] == str(
        _catalog_path() / "02_dwd_orders.json"
    )
    downstream = {item["name"]: item for item in result["downstream"]}
    assert set(downstream) == {"dws_daily", "dws_region", "ads_summary", "ads_report"}
    assert downstream["ads_summary"]["path"] == ["dwd_orders", "ads_summary"]
    assert downstream["ads_summary"]["model_path"] == "models/ads_summary.sql"
    assert downstream["ads_summary"]["definition_path"] == str(
        _catalog_path() / "05_ads_summary.json"
    )
    assert downstream["ads_summary"]["direct"] is True
    assert downstream["ads_report"]["path"] == [
        "dwd_orders", "ads_summary", "ads_report"
    ]
    assert downstream["ads_report"]["direct"] is False
    assert result["review_order"] == [
        "dwd_orders", "dws_daily", "dws_region", "ads_summary", "ads_report"
    ]
    assert {
        (edge["source"], edge["target"], edge["via"])
        for edge in result["edges"]
    } >= {
        ("dwd_orders", "ads_summary", "source"),
        ("dws_daily", "ads_summary", "depends_on"),
        ("dws_region", "ads_summary", "depends_on"),
        ("ads_summary", "ads_report", "source"),
        ("dws_region", "ads_report", "depends_on"),
    }
    assert result["analysis"]["complete"] is False
    assert result["analysis"]["level"] == "model"
    assert captured.err == ""


def test_cli_directory_default_explains_review_order_and_dependency_evidence(capsys):
    exit_code = main([str(_catalog_path()), "dwd_orders"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "直接下游模型（3 项）：" in captured.out
    assert "间接下游模型（1 项）：" in captured.out
    assert "dwd_orders → ads_summary → ads_report" in captured.out
    assert "models/ads_summary.sql" in captured.out
    assert "05_ads_summary.json" in captured.out
    assert "dws_daily → ads_summary" in captured.out
    assert "depends_on" in captured.out
    assert "分析不完整" in captured.out
    assert "missing_calendar" in captured.out
    assert "字段级血缘" in captured.out
    assert captured.err == ""


def test_cli_markdown_is_a_review_checklist_with_paths_and_evidence(capsys):
    exit_code = main([str(_catalog_path()), "dwd_orders", "--markdown"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out.startswith("# ")
    assert "- [ ]" in captured.out
    assert "直接下游" in captured.out
    assert "间接下游" in captured.out
    assert "建议复核顺序" in captured.out
    assert "models/ads_summary.sql" in captured.out
    assert "05_ads_summary.json" in captured.out
    assert "`dws_daily` → `ads_summary`" in captured.out
    assert "depends_on" in captured.out
    assert "分析不完整" in captured.out
    assert "missing_calendar" in captured.out
    assert "字段级血缘" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("format_args", [[], ["--markdown"]])
def test_cli_isolated_model_reports_unknown_catalog_references(format_args, capsys):
    exit_code = main([str(_catalog_path()), "standalone_model", *format_args])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "无已知下游" in captured.out
    assert "分析不完整" in captured.out
    assert "missing_calendar" in captured.out
    assert captured.err == ""


def test_cli_detailed_json_exposes_global_incompleteness_for_isolated_model(capsys):
    exit_code = main([
        str(_catalog_path()), "standalone_model", "--json", "--details"
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    result = json.loads(captured.out)
    assert result["upstream"] == []
    assert result["downstream"] == []
    assert result["unresolved"] == []
    assert result["unresolved_references"] == [
        {
            "table": "ads_summary",
            "source": "missing_calendar",
            "reason": "unknown_source_table",
            "via": "depends_on",
        }
    ]
    assert result["analysis"]["complete"] is False
    assert result["analysis"]["in_scope_unresolved"] == 0
    assert result["analysis"]["out_of_scope_unresolved"] == 1
    assert captured.err == ""


@pytest.mark.parametrize("format_args", [[], ["--markdown"]])
def test_cli_cycle_warning_includes_blocked_descendants(format_args, capsys):
    exit_code = main([str(_catalog_path()), "cycle_a", *format_args])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "循环" in captured.out
    assert "阻塞" in captured.out
    assert "cycle_a" in captured.out
    assert "cycle_b" in captured.out
    assert "cycle_report" in captured.out
    assert captured.err == ""


def test_cli_detailed_json_does_not_order_cycle_or_blocked_descendants(capsys):
    exit_code = main([str(_catalog_path()), "cycle_a", "--json", "--details"])

    captured = capsys.readouterr()
    assert exit_code == 0
    result = json.loads(captured.out)
    assert result["cycles"] == [["cycle_a", "cycle_b", "cycle_a"]]
    assert result["blocked"] == ["cycle_a", "cycle_b", "cycle_report"]
    assert result["review_order"] == []
    assert result["analysis"]["complete"] is False
    assert captured.err == ""


def test_cli_directory_accepts_mixed_model_formats_and_skips_nested_json(
    tmp_path, capsys
):
    catalog = tmp_path / "catalog"
    _write_json(catalog / "20_wrapped.json", {
        "blueprint": {"tables": [{"name": "summary", "source": "orders"}]}
    })
    _write_json(catalog / "10_single.json", {"name": "orders", "fields": []})
    _write_json(catalog / "nested" / "ignored.json", {"tables": [{"name": "orders"}]})
    (catalog / "notes.txt").write_text("not JSON", encoding="utf-8")

    exit_code = main([str(catalog), "orders", "--json", "--details"])

    captured = capsys.readouterr()
    assert exit_code == 0
    result = json.loads(captured.out)
    assert [item["name"] for item in result["downstream"]] == ["summary"]
    assert result["table"]["model_path"] == str(catalog / "10_single.json")
    assert result["table"]["definition_path"] == str(catalog / "10_single.json")
    assert captured.err == ""


@pytest.mark.parametrize(
    "format_args", [[], ["--markdown"], ["--json"], ["--json", "--details"]]
)
def test_cli_output_writes_requested_format_without_stdout_or_input_changes(
    tmp_path, capsys, format_args
):
    source = _write_json(tmp_path / "catalog" / "model.json", {
        "tables": [{"name": "orders"}, {"name": "summary", "source": "orders"}]
    })
    before = source.read_bytes()
    output = tmp_path / "reports" / "impact.txt"

    exit_code = main(
        [str(source.parent), "orders", *format_args, "--output", str(output)]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == ""
    assert captured.err == ""
    assert source.read_bytes() == before
    assert sorted(path.name for path in source.parent.iterdir()) == ["model.json"]
    assert sorted(path.name for path in output.parent.iterdir()) == ["impact.txt"]
    report = output.read_text(encoding="utf-8")
    assert report.endswith("\n")
    if "--json" in format_args:
        result = json.loads(report)
        assert result["table"]["name"] == "orders"
        assert ("analysis" in result) is ("--details" in format_args)
    elif "--markdown" in format_args:
        assert report.startswith("# ")
        assert "- [ ]" in report
    else:
        assert "选中模型：orders" in report


def test_cli_output_does_not_change_non_json_catalog_file_through_hardlink(
    tmp_path, capsys
):
    catalog = tmp_path / "catalog"
    source = _write_json(catalog / "model.json", {"tables": [{"name": "orders"}]})
    original_model = source.read_bytes()
    notes = catalog / "notes.txt"
    notes.write_text("保留目录说明\n", encoding="utf-8")
    original_notes = notes.read_bytes()
    output = tmp_path / "impact.json"
    output.hardlink_to(notes)

    exit_code = main([str(catalog), "orders", "--json", "--output", str(output)])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == ""
    assert captured.err == ""
    assert source.read_bytes() == original_model
    assert notes.read_bytes() == original_notes
    assert not output.samefile(notes)
    assert json.loads(output.read_text(encoding="utf-8"))["table"]["name"] == "orders"
    assert sorted(path.name for path in catalog.iterdir()) == ["model.json", "notes.txt"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["catalog", "impact.json"]


def test_cli_output_cleans_temporary_report_when_replacement_fails(
    tmp_path, capsys, monkeypatch
):
    source = _write_json(tmp_path / "catalog" / "model.json", {
        "tables": [{"name": "orders"}]
    })
    original_model = source.read_bytes()
    output = tmp_path / "impact.json"
    output.write_text("原有报告\n", encoding="utf-8")

    def fail_replace(source_path, target_path):
        raise OSError("无法替换报告")

    monkeypatch.setattr(Path, "replace", fail_replace)

    exit_code = main([str(source.parent), "orders", "--json", "--output", str(output)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "无法替换报告" in captured.err
    assert source.read_bytes() == original_model
    assert output.read_text(encoding="utf-8") == "原有报告\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["catalog", "impact.json"]


@pytest.mark.parametrize("output_kind", ["same", "symlink", "hardlink"])
def test_cli_output_cannot_overwrite_input_file_through_aliases(
    tmp_path, capsys, output_kind
):
    source = _write_json(tmp_path / "model.json", {"tables": [{"name": "orders"}]})
    before = source.read_bytes()
    output = source
    if output_kind == "symlink":
        output = tmp_path / "alias.json"
        output.symlink_to(source)
    elif output_kind == "hardlink":
        output = tmp_path / "alias.json"
        output.hardlink_to(source)

    exit_code = main([str(source), "orders", "--json", "--output", str(output)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "输出" in captured.err
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "output_kind", ["existing", "new", "nested", "directory_alias", "file_alias"]
)
def test_cli_output_cannot_change_input_catalog(tmp_path, capsys, output_kind):
    catalog = tmp_path / "catalog"
    source = _write_json(catalog / "model.json", {"tables": [{"name": "orders"}]})
    before = source.read_bytes()
    if output_kind == "existing":
        output = source
    elif output_kind == "new":
        output = catalog / "report.md"
    elif output_kind == "nested":
        output = catalog / "reports" / "report.md"
    elif output_kind == "directory_alias":
        alias = tmp_path / "catalog_alias"
        alias.symlink_to(catalog, target_is_directory=True)
        output = alias / "report.md"
    else:
        output = tmp_path / "input_alias.json"
        output.symlink_to(source)

    exit_code = main([str(catalog), "orders", "--markdown", "--output", str(output)])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith("错误：")
    assert "输出" in captured.err
    assert source.read_bytes() == before
    assert sorted(path.name for path in catalog.iterdir()) == ["model.json"]


@pytest.mark.parametrize(
    "format_args", [["--details"], ["--markdown", "--details"], ["--json", "--markdown"]]
)
def test_cli_rejects_conflicting_or_incomplete_format_options(format_args, capsys):
    with pytest.raises(SystemExit) as exc_info:
        main([str(_blueprint_path()), "dwd_orders", *format_args])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert "错误：" in captured.err


def test_cli_rejects_duplicate_model_names_across_catalog_files(tmp_path, capsys):
    _write_json(tmp_path / "a.json", {"name": "orders", "columns": []})
    _write_json(tmp_path / "b.json", {"tables": [{"name": "orders"}]})

    exit_code = main([str(tmp_path), "orders", "--json"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "错误：" in captured.err
    assert "重复" in captured.err


@pytest.mark.parametrize(
    "payload", [{"tables": "invalid"}, {"blueprint": []}, [], {"name": "orders"}]
)
def test_cli_invalid_catalog_content_is_a_chinese_error(tmp_path, capsys, payload):
    source = _write_json(tmp_path / "model.json", payload)

    exit_code = main([str(source), "orders", "--json"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.startswith("错误：")


def test_cli_empty_catalog_is_not_reported_as_no_impact(tmp_path, capsys):
    exit_code = main([str(tmp_path), "orders"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "错误：" in captured.err
    assert "JSON" in captured.err
