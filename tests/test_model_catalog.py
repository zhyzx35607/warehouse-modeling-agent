import json

import pytest

from warehouse_demo.model_catalog import read_model_catalog


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def test_catalog_merges_top_level_files_in_filename_order_and_preserves_models(tmp_path):
    wrapped = _write_json(tmp_path / "30_wrapped.json", {
        "blueprint": {
            "tables": [{"name": "wrapped", "path": "models/wrapped.sql"}],
            "relationships": [{"name": "wrapped-link"}],
        }
    })
    single = _write_json(tmp_path / "20_single.json", {"name": "single", "fields": []})
    blueprint = _write_json(tmp_path / "10_blueprint.json", {
        "tables": [{"name": "first", "columns": []}],
        "relationships": [{"name": "first-link"}],
    })
    _write_json(tmp_path / "nested" / "01_ignored.json", {"tables": [{"name": "ignored"}]})
    (tmp_path / "notes.md").write_text("documentation", encoding="utf-8")
    (tmp_path / "40_directory.json").mkdir()

    model, provenance, files = read_model_catalog(tmp_path)

    assert files == [blueprint, single, wrapped]
    assert [table["name"] for table in model["tables"]] == ["first", "single", "wrapped"]
    assert model["tables"][1] == {"name": "single", "fields": []}
    assert model["tables"][2]["path"] == "models/wrapped.sql"
    assert model["relationships"] == [{"name": "first-link"}, {"name": "wrapped-link"}]
    assert set(provenance) == {"first", "single", "wrapped"}
    assert provenance["first"]["definition_path"] == str(blueprint)
    assert provenance["single"]["definition_path"] == str(single)
    assert provenance["wrapped"]["definition_path"] == str(wrapped)


@pytest.mark.parametrize("field_key", ["columns", "fields"])
def test_catalog_accepts_single_model_files(tmp_path, field_key):
    source = _write_json(tmp_path / "single.json", {"name": "orders", field_key: []})

    model, provenance, files = read_model_catalog(source)

    assert model == {"tables": [{"name": "orders", field_key: []}], "relationships": []}
    assert provenance["orders"]["definition_path"] == str(source)
    assert files == [source]


def test_catalog_reads_utf8_bom(tmp_path):
    source = tmp_path / "model.json"
    source.write_bytes(b'\xef\xbb\xbf{"tables": [{"name": "orders"}]}')

    model, provenance, files = read_model_catalog(source)

    assert model == {"tables": [{"name": "orders"}], "relationships": []}
    assert provenance["orders"]["definition_path"] == str(source)
    assert files == [source]


def test_catalog_rejects_an_empty_top_level_even_with_nested_models(tmp_path):
    _write_json(tmp_path / "nested" / "model.json", {"name": "orders", "columns": []})

    with pytest.raises(ValueError, match="没有顶层 JSON"):
        read_model_catalog(tmp_path)


def test_catalog_rejects_missing_input(tmp_path):
    with pytest.raises(FileNotFoundError, match="模型路径不存在"):
        read_model_catalog(tmp_path / "missing")


def test_catalog_reports_json_errors_without_mutating_sources(tmp_path):
    source = tmp_path / "invalid.json"
    original = '{"tables": ['
    source.write_text(original, encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        read_model_catalog(source)

    assert source.read_text(encoding="utf-8") == original
