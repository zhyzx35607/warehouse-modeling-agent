import json
from pathlib import Path
import subprocess
import sys


def _write_json(path: Path, value: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    repository = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "-m", "warehouse_demo.model_unused_models_cli", *arguments],
        cwd=repository,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_cli_subprocess_merges_directory_and_renders_markdown_candidates(tmp_path):
    blueprints = tmp_path / "蓝图目录"
    _write_json(
        blueprints / "02-marts.json",
        {
            "tables": [
                {
                    "name": "ads_orders",
                    "layer": "ADS",
                    "source": "dwd_orders",
                    "path": "models/ads_orders.sql",
                },
                {
                    "name": "standalone",
                    "layer": "DIM",
                    "source": "external_dimension",
                    "path": "models/dim/standalone.sql",
                },
            ]
        },
    )
    _write_json(
        blueprints / "01-base.json",
        {
            "tables": [
                {
                    "name": "ods_orders",
                    "layer": "ODS",
                    "source": "orders",
                    "path": "models/ods_orders.sql",
                },
                {
                    "name": "dwd_orders",
                    "layer": "DWD",
                    "source": "ods_orders",
                    "path": "models/dwd_orders.sql",
                },
            ]
        },
    )

    completed = _run_cli(str(blueprints))

    assert completed.returncode == 0
    assert completed.stderr == ""
    assert "# 未引用模型清理候选清单" in completed.stdout
    assert "当前蓝图的 source 依赖中零下游引用" in completed.stdout
    assert "不会自动删除或修改模型" in completed.stdout
    assert "ads_orders" in completed.stdout
    assert "models/ads_orders.sql" in completed.stdout
    assert "dwd_orders（1）" in completed.stdout
    assert "standalone" in completed.stdout
    assert "external_dimension（unknown_source_table）" in completed.stdout


def test_cli_subprocess_writes_json_output_file(tmp_path):
    blueprint = _write_json(
        tmp_path / "blueprint.json",
        {
            "tables": [
                {"name": "source", "layer": "DWD", "source": None, "path": "source.sql"},
                {
                    "name": "unused",
                    "layer": "ADS",
                    "source": "source",
                    "path": "models/unused.sql",
                },
            ]
        },
    )
    output = tmp_path / "reports" / "unused.json"

    completed = _run_cli(str(blueprint), "--json", "--output", str(output))

    assert completed.returncode == 0
    assert completed.stderr == ""
    assert "已导出到：" in completed.stdout
    result = json.loads(output.read_text(encoding="utf-8"))
    assert [item["name"] for item in result] == ["unused"]
    assert result[0]["path"] == "models/unused.sql"


def test_cli_uses_blueprint_file_as_path_when_table_path_is_missing(tmp_path):
    blueprint = _write_json(
        tmp_path / "models" / "unused.json",
        {
            "tables": [
                {"name": "source", "layer": "DWD", "source": None},
                {"name": "unused", "layer": "ADS", "source": "source"},
            ]
        },
    )

    completed = _run_cli(str(blueprint), "--json")

    assert completed.returncode == 0
    result = json.loads(completed.stdout)
    assert result[0]["path"] == str(blueprint)


def test_cli_subprocess_empty_outputs_and_rejects_overwriting_input(tmp_path):
    blueprint = _write_json(
        tmp_path / "cycle.json",
        {
            "tables": [
                {"name": "first", "layer": "DWD", "source": "second"},
                {"name": "second", "layer": "DWS", "source": "first"},
            ]
        },
    )

    markdown = _run_cli(str(blueprint))
    json_output = _run_cli(str(blueprint), "--json")
    original = blueprint.read_bytes()
    overwrite = _run_cli(str(blueprint), "--output", str(blueprint))

    assert markdown.returncode == 0
    assert markdown.stdout == "未发现未引用模型。\n"
    assert markdown.stderr == ""
    assert json_output.returncode == 0
    assert json.loads(json_output.stdout) == []
    assert overwrite.returncode == 2
    assert overwrite.stdout == ""
    assert "输出文件不能覆盖输入蓝图 JSON" in overwrite.stderr
    assert blueprint.read_bytes() == original
