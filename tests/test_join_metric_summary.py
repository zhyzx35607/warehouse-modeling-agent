from __future__ import annotations

import csv
import sqlite3
from decimal import Decimal
from io import StringIO

import pytest

from warehouse_demo.join_workbench import (
    execute_join,
    export_join_csv,
    export_join_sql,
    get_dataset,
    preview_join,
    save_join,
    upload_dataset,
)
from warehouse_modeling_agent.query_presets import create_preset


def _csv_text(columns, rows):
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue()


def _payload(data_directory, left_csv, right_csv, *, names=("orders.csv", "customers.csv")):
    left = upload_dataset(data_directory, names[0], left_csv)["dataset"]
    right = upload_dataset(data_directory, names[1], right_csv)["dataset"]
    return {
        "left_dataset_id": left["id"],
        "right_dataset_id": right["id"],
        "key_pairs": [{"left": "订单号", "right": "订单号"}],
        "join_type": "left",
        "summary": {"group_column": "地区", "value_column": "金额"},
    }


@pytest.fixture
def join_payload(tmp_path):
    return _payload(
        tmp_path,
        "订单号,地区,金额\n1,华东,100\n2,华东,50\n3,华南,80\n",
        "订单号,客户\n1,甲\n2,乙\n3,丙\n",
    )


def _metrics(rows, group_column="地区"):
    return {
        row[group_column]: (
            None if row["金额合计"] in (None, "") else Decimal(str(row["金额合计"])),
            int(row["记录数"]),
        )
        for row in rows
    }


def _run_exported_sql(data_directory, payload, sql, *, table_names=None):
    with sqlite3.connect(":memory:") as connection:
        for index, side in enumerate(("left", "right")):
            source = get_dataset(data_directory, payload[f"{side}_dataset_id"])
            table_name = (
                table_names[index] if table_names else source["dataset"]["name"][:-4]
            )
            columns = source["dataset"]["columns"]
            quoted_table = '"' + table_name.replace('"', '""') + '"'
            quoted_columns = ['"' + column.replace('"', '""') + '"' for column in columns]
            connection.execute(
                f"CREATE TABLE {quoted_table} ("
                + ", ".join(f"{column} TEXT" for column in quoted_columns)
                + ")"
            )
            connection.executemany(
                f"INSERT INTO {quoted_table} VALUES ("
                + ", ".join("?" for column in columns)
                + ")",
                list(csv.reader(StringIO(source["csv_text"])))[1:],
            )
        connection.execute("PRAGMA query_only = ON")
        cursor = connection.execute(sql)
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, values)) for values in cursor]


def test_summary_preview_export_execution_and_saved_dataset_agree(tmp_path, join_payload):
    expected = {"华东": (150, 2), "华南": (80, 1)}
    preview = preview_join(tmp_path, join_payload)
    exported_sql = export_join_sql(tmp_path, join_payload)
    executed = execute_join(tmp_path, join_payload)
    exported_csv = export_join_csv(tmp_path, join_payload)
    saved = save_join(tmp_path, {**join_payload, "name": "地区汇总"})["dataset"]

    assert preview["columns"] == ["地区", "金额合计", "记录数"]
    assert _metrics(preview["rows"]) == expected
    assert _metrics(executed["rows"]) == expected
    assert _metrics(_run_exported_sql(tmp_path, join_payload, exported_sql)) == expected
    assert _metrics(csv.DictReader(StringIO(exported_csv))) == expected
    assert _metrics(csv.DictReader(StringIO(get_dataset(tmp_path, saved["id"])["csv_text"]))) == expected
    assert preview["sql"] == executed["sql"] == exported_sql
    assert "SUM(" in exported_sql and "COUNT(*)" in exported_sql and "GROUP BY" in exported_sql
    assert preview["stats"]["output_row_count"] == saved["row_count"] == 2
    assert preview["stats"]["joined_row_count"] == 3
    assert executed["truncated"] is False


@pytest.mark.parametrize("join_type", ["left", "inner"])
def test_summary_counts_duplicate_fanout_and_unmatched_rows(tmp_path, join_type):
    payload = _payload(
        tmp_path,
        "订单号,地区,金额\n1,华东,100\n1,华东,50\n2,华南,80\n",
        "订单号,客户\n1,甲\n1,乙\n3,丙\n",
    )
    payload["join_type"] = join_type
    preview = preview_join(tmp_path, payload)
    expected = {"华东": (300, 4)}
    if join_type == "left":
        expected["华南"] = (80, 1)

    assert _metrics(preview["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, preview["sql"])) == expected
    assert preview["stats"]["joined_row_count"] == (5 if join_type == "left" else 4)
    assert preview["stats"]["expanded_left_rows"] == 2
    assert preview["stats"]["right_duplicate_key_groups"] == 1


def test_left_preset_applies_to_all_summary_outputs(tmp_path, join_payload):
    preset = create_preset(
        tmp_path,
        join_payload["left_dataset_id"],
        "仅华东",
        [{"field": "地区", "operator": "eq", "value": "华东"}],
    )
    payload = {**join_payload, "query_presets": {"left": preset["id"]}}
    expected = {"华东": (150, 2)}
    preview = preview_join(tmp_path, payload)

    assert _metrics(preview["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, export_join_sql(tmp_path, payload))) == expected
    assert _metrics(csv.DictReader(StringIO(export_join_csv(tmp_path, payload)))) == expected
    saved = save_join(tmp_path, {**payload, "name": "华东汇总"})["dataset"]
    assert _metrics(csv.DictReader(StringIO(get_dataset(tmp_path, saved["id"])["csv_text"]))) == expected
    assert preview["stats"]["left_row_count"] == 2
    assert len(list(csv.DictReader(StringIO(get_dataset(tmp_path, payload["left_dataset_id"])["csv_text"])))) == 3
    assert _metrics(preview_join(tmp_path, join_payload)["rows"]) == {"华东": (150, 2), "华南": (80, 1)}


@pytest.mark.parametrize("join_type", ["left", "inner"])
def test_independent_presets_filter_sources_before_the_join(tmp_path, join_type):
    payload = _payload(
        tmp_path,
        "订单号,地区,金额\n1,华东,100\n2,华南,80\n3,华北,50\n",
        "订单号,客户\n1,保留\n1,排除\n2,排除\n3,保留\n",
    )
    left_preset = create_preset(
        tmp_path, payload["left_dataset_id"], "大额",
        [{"field": "金额", "operator": "gte", "value": "80"}],
    )
    right_preset = create_preset(
        tmp_path, payload["right_dataset_id"], "保留客户",
        [{"field": "客户", "operator": "eq", "value": "保留"}],
    )
    payload.update({
        "join_type": join_type,
        "query_presets": {"left": left_preset["id"], "right": right_preset["id"]},
    })
    expected = {"华东": (100, 1)}
    if join_type == "left":
        expected["华南"] = (80, 1)

    preview = preview_join(tmp_path, payload)
    assert _metrics(preview["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, export_join_sql(tmp_path, payload))) == expected
    assert preview["stats"]["left_row_count"] == preview["stats"]["right_row_count"] == 2


@pytest.mark.parametrize("join_type", ["left", "inner"])
def test_empty_right_preset_retains_left_join_semantics(tmp_path, join_payload, join_type):
    preset = create_preset(
        tmp_path, join_payload["right_dataset_id"], "无匹配客户",
        [{"field": "客户", "operator": "eq", "value": "不存在"}],
    )
    payload = {
        **join_payload,
        "join_type": join_type,
        "query_presets": {"right": preset["id"]},
    }
    expected = {"华东": (150, 2), "华南": (80, 1)} if join_type == "left" else {}
    preview = preview_join(tmp_path, payload)

    assert preview["columns"] == ["地区", "金额合计", "记录数"]
    assert _metrics(preview["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, preview["sql"])) == expected
    assert _metrics(csv.DictReader(StringIO(export_join_csv(tmp_path, payload)))) == expected
    assert preview["stats"]["matched_left_rows"] == 0
    assert preview["stats"]["right_row_count"] == 0


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ({"field": "标签", "operator": "contains", "value": "STRASSE"}, {"华东": (10, 1)}),
        ({"field": "标签", "operator": "empty", "value": ""}, {"华南": (20, 1), "华北": (30, 1)}),
        ({"field": "金额", "operator": "gt", "value": "20"}, {"华北": (30, 1)}),
    ],
)
def test_exported_sql_preserves_preset_unicode_missing_and_numeric_semantics(tmp_path, condition, expected):
    payload = _payload(
        tmp_path,
        "订单号,地区,金额,标签\n1,华东,10,Straße\n2,华南,20,NA\n3,华北,30,?\n",
        "订单号,客户\n1,甲\n2,乙\n3,丙\n",
    )
    preset = create_preset(tmp_path, payload["left_dataset_id"], "条件", [condition])
    payload["query_presets"] = {"left": preset["id"]}

    assert _metrics(preview_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, export_join_sql(tmp_path, payload))) == expected


def test_summary_aggregates_all_source_rows_not_only_the_first_hundred(tmp_path):
    payload = _payload(
        tmp_path,
        _csv_text(["订单号", "地区", "金额"], [(index, "华东", index) for index in range(1, 252)]),
        _csv_text(["订单号", "客户"], [(index, f"客户{index}") for index in range(1, 252)]),
    )
    expected = {"华东": (sum(range(1, 252)), 251)}

    assert _metrics(preview_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(csv.DictReader(StringIO(export_join_csv(tmp_path, payload)))) == expected


def test_many_groups_keep_bounded_preview_but_export_and_save_every_group(tmp_path):
    payload = _payload(
        tmp_path,
        _csv_text(["订单号", "地区", "金额"], [(index, f"地区{index:03}", index) for index in range(1, 126)]),
        _csv_text(["订单号", "客户"], [(index, f"客户{index}") for index in range(1, 126)]),
    )
    preview = preview_join(tmp_path, payload)
    executed = execute_join(tmp_path, payload)
    exported = list(csv.DictReader(StringIO(export_join_csv(tmp_path, payload))))
    saved = save_join(tmp_path, {**payload, "name": "全部分组"})["dataset"]
    expected = {f"地区{index:03}": (index, 1) for index in range(1, 126)}

    assert len(preview["rows"]) == len(executed["rows"]) == 100
    assert preview["stats"]["output_row_count"] == executed["stats"]["output_row_count"] == 125
    assert preview["stats"]["joined_row_count"] == 125
    assert executed["truncated"] is True
    assert _metrics(exported) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, preview["sql"])) == expected
    assert saved["row_count"] == 125
    assert _metrics(csv.DictReader(StringIO(get_dataset(tmp_path, saved["id"])["csv_text"]))) == expected


def test_summary_resolves_selected_suffixed_aliases_and_right_side_measure(tmp_path):
    payload = _payload(
        tmp_path,
        "订单号,地区,金额\n1,华东,100\n2,华南,50\n",
        "订单号,地区,金额\n1,客户区,7\n1,客户区,8\n",
    )
    payload.update({
        "suffixes": {"left": "_订单", "right": "_客户"},
        "output_columns": [{"side": "left", "column": "地区"}, {"side": "right", "column": "金额"}],
        "summary": {"group_column": "地区_订单", "value_column": "金额_客户"},
    })
    expected = {"华东": (15, 2), "华南": (None, 1)}

    assert _metrics(preview_join(tmp_path, payload)["rows"], "地区_订单") == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"], "地区_订单") == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, export_join_sql(tmp_path, payload)), "地区_订单") == expected


@pytest.mark.parametrize("operation", [preview_join, execute_join, export_join_csv, export_join_sql])
@pytest.mark.parametrize("invalid_value", ["not a number", "NaN", "Infinity", "1_000", "12x"])
def test_nonnumeric_measure_is_rejected_in_every_entrypoint(tmp_path, operation, invalid_value):
    payload = _payload(
        tmp_path,
        _csv_text(["订单号", "地区", "金额"], [(1, "华东", invalid_value)]),
        "订单号,客户\n1,甲\n",
    )
    with pytest.raises(ValueError, match="数字"):
        operation(tmp_path, payload)


def test_numeric_measure_handles_commas_scientific_notation_and_blank_cells(tmp_path):
    payload = _payload(
        tmp_path,
        _csv_text(["订单号", "地区", "金额"], [
            (1, "华东", "1,000.5"), (2, "华东", "+2"), (3, "华东", "1e2"),
            (4, "华东", ""), (5, "华东", "\t30\u3000"),
        ]),
        "订单号,客户\n1,甲\n2,乙\n3,丙\n4,丁\n5,戊\n",
    )
    expected = {"华东": (Decimal("1132.5"), 5)}

    assert _metrics(preview_join(tmp_path, payload)["rows"]) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"]) == expected


@pytest.mark.parametrize("summary", [
    None, {}, [], {"group_column": "地区"},
    {"group_column": "地区", "value_column": "金额", "sql": "DROP TABLE orders"},
    {"group_column": "missing", "value_column": "金额"},
    {"group_column": "地区", "value_column": "missing"},
    {"group_column": "地区", "value_column": "地区"},
    {"group_column": ["地区"], "value_column": "金额"},
    {"group_column": '地区"; DROP TABLE orders; --', "value_column": "金额"},
])
def test_invalid_summary_settings_are_rejected(tmp_path, join_payload, summary):
    with pytest.raises(ValueError):
        preview_join(tmp_path, {**join_payload, "summary": summary})


def test_summary_cannot_reference_unselected_columns(tmp_path, join_payload):
    payload = {**join_payload, "output_columns": [{"side": "left", "column": "地区"}]}
    with pytest.raises(ValueError, match="输出字段"):
        preview_join(tmp_path, payload)


@pytest.mark.parametrize("selection", [[], "preset", {"middle": "id"}, {"left": 7}, {"left": "missing"}])
def test_invalid_preset_selection_is_rejected(tmp_path, join_payload, selection):
    with pytest.raises(ValueError):
        preview_join(tmp_path, {**join_payload, "query_presets": selection})


def test_preset_ids_cannot_be_borrowed_from_the_other_dataset(tmp_path, join_payload):
    preset = create_preset(
        tmp_path, join_payload["left_dataset_id"], "仅华东",
        [{"field": "地区", "operator": "eq", "value": "华东"}],
    )
    with pytest.raises(ValueError, match="筛选方案"):
        export_join_sql(tmp_path, {**join_payload, "query_presets": {"right": preset["id"]}})


def test_summary_and_preset_sql_quote_identifiers_and_values(tmp_path):
    group_column = '地区"); DROP TABLE customers; --'
    value_column = '金额"总额'
    group_value = "华东'); DROP TABLE orders; --"
    payload = _payload(
        tmp_path,
        _csv_text(["订单号", group_column, value_column], [(1, group_value, 10), (2, "其他", 20)]),
        "订单号,客户\n1,甲\n2,乙\n",
    )
    payload["summary"] = {"group_column": group_column, "value_column": value_column}
    preset = create_preset(
        tmp_path, payload["left_dataset_id"], "特殊文字",
        [{"field": group_column, "operator": "eq", "value": group_value}],
    )
    payload["query_presets"] = {"left": preset["id"]}
    expected = {group_value: (10, 1)}

    assert _metrics(preview_join(tmp_path, payload)["rows"], group_column) == expected
    assert _metrics(execute_join(tmp_path, payload)["rows"], group_column) == expected
    assert _metrics(_run_exported_sql(tmp_path, payload, export_join_sql(tmp_path, payload)), group_column) == expected
    assert get_dataset(tmp_path, payload["right_dataset_id"])["dataset"]["row_count"] == 2


def test_summary_sql_disambiguates_equal_source_table_names(tmp_path):
    payload = _payload(
        tmp_path,
        "订单号,地区,金额\n1,华东,100\n",
        "订单号,客户\n1,甲\n1,乙\n",
        names=("orders.csv", "orders.csv"),
    )
    expected = {"华东": (200, 2)}
    exported_sql = export_join_sql(tmp_path, payload)

    assert preview_join(tmp_path, payload)["sql"] == execute_join(tmp_path, payload)["sql"] == exported_sql
    assert _metrics(_run_exported_sql(tmp_path, payload, exported_sql, table_names=("orders", "orders_2"))) == expected


def test_detail_mode_keeps_string_projection_nulls_and_preset_filtering(tmp_path):
    payload = _payload(
        tmp_path,
        "订单号,地区,金额\n1,华东,100\n2,华南,80\n",
        "订单号,客户\n1,甲\n1,乙\n2,丙\n",
    )
    payload.pop("summary")
    payload["output_columns"] = [{"side": "left", "column": "金额"}, {"side": "right", "column": "客户"}]
    preset = create_preset(
        tmp_path, payload["right_dataset_id"], "仅客户甲",
        [{"field": "客户", "operator": "eq", "value": "甲"}],
    )
    payload["query_presets"] = {"right": preset["id"]}
    preview = preview_join(tmp_path, payload)
    expected = [{"金额": "100", "客户": "甲"}, {"金额": "80", "客户": None}]

    assert preview["columns"] == ["金额", "客户"]
    assert preview["rows"] == expected
    assert execute_join(tmp_path, payload)["rows"] == expected
    assert _run_exported_sql(tmp_path, payload, export_join_sql(tmp_path, payload)) == expected
    assert preview["stats"]["output_row_count"] == 2
    assert "joined_row_count" not in preview["stats"]
    assert "SUM(" not in preview["sql"] and "GROUP BY" not in preview["sql"]
