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
