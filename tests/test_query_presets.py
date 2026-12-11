from __future__ import annotations

import pytest

from warehouse_modeling_agent.query_presets import (
    apply_preset,
    create_preset,
    delete_preset,
    list_presets,
    rename_preset,
)


def test_saved_preset_survives_reload_and_exports_filtered_csv(tmp_path):
    dataset_id = "a" * 32
    csv_text = "name,amount,region\nAda,20,west\nLin,5,west\nMika,35,east\n"
    preset = create_preset(
        tmp_path,
        dataset_id,
        "大额西区",
        [
            {"field": "amount", "operator": "gte", "value": "20"},
            {"field": "region", "operator": "eq", "value": "west"},
        ],
    )

    assert list_presets(tmp_path, dataset_id) == [preset]
    renamed = rename_preset(tmp_path, dataset_id, preset["id"], "西区大额")
    result = apply_preset(csv_text, list_presets(tmp_path, dataset_id)[0])

    assert renamed["name"] == "西区大额"
    assert result["columns"] == ["name", "amount", "region"]
    assert result["rows"] == [{"name": "Ada", "amount": "20", "region": "west"}]
    assert result["row_count"] == 1
    assert result["csv"] == "name,amount,region\nAda,20,west\n"

    delete_preset(tmp_path, dataset_id, preset["id"])
    assert list_presets(tmp_path, dataset_id) == []


def test_applying_preset_rejects_unknown_fields_and_invalid_conditions():
    with pytest.raises(ValueError, match="不存在字段"):
        apply_preset(
            "name\nAda\n",
            {"conditions": [{"field": "amount", "operator": "eq", "value": "20"}]},
        )
    with pytest.raises(ValueError, match="操作符无效"):
        create_preset(
            ".",
            "b" * 32,
            "bad",
            [{"field": "amount", "operator": "near", "value": "20"}],
        )


def test_applying_preset_rejects_unknown_field_when_dataset_has_no_rows():
    with pytest.raises(ValueError, match="不存在字段"):
        apply_preset(
            "name\n",
            {"conditions": [{"field": "amount", "operator": "eq", "value": "20"}]},
        )


def test_numeric_comparison_ignores_non_numeric_cells():
    result = apply_preset(
        "amount\nnot-a-number\n2\n10\n",
        {"conditions": [{"field": "amount", "operator": "gte", "value": "3"}]},
    )

    assert result["rows"] == [{"amount": "10"}]


def test_empty_preset_uses_shared_missing_value_markers():
    csv_text = 'comment\n""\nNA\nn/a\nNULL\nNone\n?\nready\n'
    empty = apply_preset(
        csv_text,
        {"conditions": [{"field": "comment", "operator": "empty", "value": ""}]},
    )
    not_empty = apply_preset(
        csv_text,
        {"conditions": [{"field": "comment", "operator": "not_empty", "value": ""}]},
    )

    assert [row["comment"] for row in empty["rows"]] == ["", "NA", "n/a", "NULL", "None", "?"]
    assert [row["comment"] for row in not_empty["rows"]] == ["ready"]
