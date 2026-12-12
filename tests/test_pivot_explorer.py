import csv
import io

import pytest

from warehouse_demo import pivot_explorer
from warehouse_demo.join_workbench import upload_dataset


SALES = """Month,Region,Channel,Sales
2025-01,North,Online,120
2025-01,South,Online,80
2025-02,North,Online,150
2025-02,South,In-store,110
"""


def saved_sales(tmp_path):
    return upload_dataset(tmp_path, "sales", SALES)["dataset"]["id"]


def online_definition():
    return {
        "row": "Region",
        "column": "Month",
        "measure": "Sales",
        "aggregation": "sum",
        "filters": [{"column": "Channel", "operator": "eq", "value": "Online"}],
        "presentation": "table",
    }


def test_query_applies_filters_before_aggregating_saved_csv(tmp_path):
    dataset_id = saved_sales(tmp_path)
    result = pivot_explorer.query(tmp_path, {"dataset_id": dataset_id, **online_definition()})

    assert result["columns"] == ["2025-01", "2025-02"]
    assert [(row["row"], row["total"]) for row in result["rows"]] == [("North", 270), ("South", 80)]
    assert result["totals"] == {"values": {"2025-01": 200, "2025-02": 150}, "total": 350}


def test_saved_view_reload_exports_its_filtered_result_and_is_dataset_scoped(tmp_path):
    dataset_id = saved_sales(tmp_path)
    view = pivot_explorer.save_view(tmp_path, {
        "dataset_id": dataset_id,
        "name": "Online sales",
        "definition": online_definition(),
    })

    assert pivot_explorer.get_view(tmp_path, view["id"])["definition"] == online_definition()
    assert [saved["id"] for saved in pivot_explorer.list_views(tmp_path, dataset_id)] == [view["id"]]
    rows = list(csv.reader(io.StringIO(pivot_explorer.export_csv(tmp_path, view["id"]).decode("utf-8-sig"))))
    assert rows[-1] == ["Grand total", "200", "150", "350"]
    with pytest.raises(ValueError, match="numeric"):
        pivot_explorer.query(tmp_path, {"dataset_id": dataset_id, **(online_definition() | {"measure": "Region"})})


def test_blank_categories_and_measures_keep_correct_totals_in_csv(tmp_path):
    csv_text = """Region,Month,Sales
North,2025-01,10
North,2025-02,
,2025-01,5
South,,7
South,2025-02,
"""
    dataset_id = upload_dataset(tmp_path, "sales-with-blanks", csv_text)["dataset"]["id"]
    definition = {
        "row": "Region",
        "column": "Month",
        "measure": "Sales",
        "aggregation": "sum",
    }

    result = pivot_explorer.query(tmp_path, {"dataset_id": dataset_id, **definition})
    assert result["columns"] == ["2025-01", "2025-02", "(Missing)"]
    assert [(row["row"], row["values"], row["total"]) for row in result["rows"]] == [
        ("North", {"2025-01": 10, "2025-02": 0, "(Missing)": 0}, 10),
        ("South", {"2025-01": 0, "2025-02": 0, "(Missing)": 7}, 7),
        ("(Missing)", {"2025-01": 5, "2025-02": 0, "(Missing)": 0}, 5),
    ]
    assert result["totals"] == {
        "values": {"2025-01": 15, "2025-02": 0, "(Missing)": 7},
        "total": 22,
    }

    view = pivot_explorer.save_view(tmp_path, {
        "dataset_id": dataset_id,
        "name": "Sales with blank categories",
        "definition": definition,
    })
    exported = list(csv.reader(io.StringIO(
        pivot_explorer.export_csv(tmp_path, view["id"]).decode("utf-8-sig")
    )))
    assert exported == [
        ["Region", "2025-01", "2025-02", "(Missing)", "Total"],
        ["North", "10", "0", "0", "10"],
        ["South", "0", "0", "7", "7"],
        ["(Missing)", "5", "0", "0", "5"],
        ["Grand total", "15", "0", "7", "22"],
    ]


def test_whitespace_only_cells_are_missing_for_categories_and_measures(tmp_path):
    csv_text = (
        "Region,Month,Sales\n"
        "North,2025-01,10\n"
        "North,2025-02,30\n"
        "South,2025-01,40\n"
        "   ,2025-01,5\n"
        "South,   ,   \n"
    )
    dataset_id = upload_dataset(tmp_path, "sales-with-whitespace", csv_text)["dataset"]["id"]
    definition = {
        "row": "Region",
        "column": "Month",
        "measure": "Sales",
        "aggregation": "avg",
    }

    result = pivot_explorer.query(tmp_path, {"dataset_id": dataset_id, **definition})
    assert result["columns"] == ["2025-01", "2025-02", "(Missing)"]
    assert [(row["row"], row["values"], row["total"]) for row in result["rows"]] == [
        ("North", {"2025-01": 10, "2025-02": 30, "(Missing)": None}, 20),
        ("South", {"2025-01": 40, "2025-02": None, "(Missing)": None}, 40),
        ("(Missing)", {"2025-01": 5, "2025-02": None, "(Missing)": None}, 5),
    ]
    assert result["totals"] == {
        "values": {"2025-01": "18.33333333333333333333333333", "2025-02": 30, "(Missing)": None},
        "total": "21.25",
    }

    count = pivot_explorer.query(tmp_path, {
        "dataset_id": dataset_id,
        "row": "Region",
        "column": "Month",
        "aggregation": "count",
    })
    assert [(row["row"], row["values"], row["total"]) for row in count["rows"]] == [
        ("North", {"2025-01": 1, "2025-02": 1, "(Missing)": 0}, 2),
        ("South", {"2025-01": 1, "2025-02": 0, "(Missing)": 1}, 2),
        ("(Missing)", {"2025-01": 1, "2025-02": 0, "(Missing)": 0}, 1),
    ]
    assert count["totals"] == {"values": {"2025-01": 3, "2025-02": 1, "(Missing)": 1}, "total": 5}


def test_missing_label_does_not_merge_a_literal_category(tmp_path):
    csv_text = """Region,Month,Sales
(Missing),(Missing),10
,(Missing),20
(Missing),,30
"""
    dataset_id = upload_dataset(tmp_path, "sales-with-label", csv_text)["dataset"]["id"]
    result = pivot_explorer.query(tmp_path, {
        "dataset_id": dataset_id,
        "row": "Region",
        "column": "Month",
        "measure": "Sales",
        "aggregation": "sum",
    })

    missing_label = "(Missing) [empty]"
    assert result["columns"] == ["(Missing)", missing_label]
    assert [(row["row"], row["values"], row["total"]) for row in result["rows"]] == [
        ("(Missing)", {"(Missing)": 10, missing_label: 30}, 40),
        (missing_label, {"(Missing)": 20, missing_label: 0}, 20),
    ]
    assert result["totals"] == {
        "values": {"(Missing)": 30, missing_label: 30},
        "total": 60,
    }
