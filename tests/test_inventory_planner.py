from pathlib import Path

import pytest

from warehouse_modeling_agent.inventory_planner import analyze_inventory, preview_inventory_csv


SALES = "Date,SKU,Units\n2026-03-01,A,2\n2026-03-03,A,4\n2026-03-05,A,6\n2026-03-07,A,4\n2026-03-09,A,4\n2026-03-02,B,2\n2026-03-06,B,2\n2026-03-10,B,2\n2026-03-04,C,0\n"
STOCK = "SKU,Supplier,On Hand,On Order,Lead Time,Pack\nA,North,5,4,3,6\nB,North,1,5,5,4\nC,South,10,0,4,2\nD,South,3,0,7,1\n"
SALES_MAP = {"sku": "SKU", "date": "Date", "quantity": "Units"}
STOCK_MAP = {
    "sku": "SKU", "on_hand": "On Hand", "on_order": "On Order", "supplier": "Supplier",
    "lead_time_days": "Lead Time", "pack_size": "Pack",
}


def test_sample_join_breakdown_pack_rounding_and_ordered_stock():
    root = Path(__file__).resolve().parents[1]
    result = analyze_inventory(
        (root / "examples/inventory_planner/sales.csv").read_text(),
        (root / "examples/inventory_planner/stock.csv").read_text(),
        sales_columns={"sku": "SKU", "date": "Date", "quantity": "Units"},
        stock_columns={
            "sku": "SKU", "on_hand": "On Hand", "on_order": "On Order", "supplier": "Supplier",
            "lead_time_days": "Lead Time Days", "pack_size": "Pack Size",
        },
        target_cover_days=7,
    )
    rows = {row["sku"]: row for row in result["rows"]}
    # TEA: 20 units / 10 days × (3 lead + 7 cover) = 20; 20 - 5 on hand - 4 on order = 11, rounded to a six-pack.
    assert rows["TEA-100"]["daily_sales"] == "2"
    assert rows["TEA-100"]["net_need"] == "11"
    assert rows["TEA-100"]["suggested_quantity"] == "12"
    assert rows["TEA-100"]["breakdown"]["on_order"] == "4"
    # COFFEE: 6 / 10 × (5 + 7) = 7.2; 1 + 5 already on hand/order, so 1.2 rounds to 4.
    assert rows["COFFEE-200"]["target_stock"] == "7.2"
    assert rows["COFFEE-200"]["net_need"] == "1.2"
    assert rows["COFFEE-200"]["suggested_quantity"] == "4"
    assert rows["SOAP-300"]["history_status"] == "zero_demand"
    assert rows["SOAP-300"]["suggested_quantity"] == "0"
    assert rows["MUG-400"]["history_status"] == "no_history"
    assert rows["MUG-400"]["suggested_quantity"] is None
    assert result["period"]["days"] == 10


def test_supplier_settings_and_csv_mapping_preview():
    preview = preview_inventory_csv("SKU,On Hand\nA,3\n")
    assert preview["columns"] == ["SKU", "On Hand"]
    result = analyze_inventory(
        SALES,
        STOCK,
        sales_columns=SALES_MAP,
        stock_columns=STOCK_MAP,
        target_cover_days=7,
        supplier_settings={"North": {"lead_time_days": 10}},
        sku_settings={"A": {"pack_size": 5}},
    )
    rows = {row["sku"]: row for row in result["rows"]}
    assert rows["A"]["lead_time_days"] == "10"
    assert rows["A"]["pack_size"] == "5"
    assert rows["A"]["suggested_quantity"] == "25"


def test_invalid_stock_join_inputs_are_rejected():
    with pytest.raises(ValueError, match="Duplicate stock SKU"):
        analyze_inventory(SALES, STOCK + "A,North,0,0,1,1\n", sales_columns=SALES_MAP, stock_columns=STOCK_MAP)
