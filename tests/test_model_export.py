from datetime import datetime
from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from warehouse_modeling_agent.model_export import export_results_xlsx


def test_exports_multiple_query_results_with_headers_values_and_type_hints():
    exported = export_results_xlsx([
        {
            "name": "每日销售",
            "columns": ["销售时间", "销售额", "订单数"],
            "column_types": {
                "销售时间": "TIMESTAMP",
                "销售额": "DECIMAL(12, 2)",
                "订单数": "INTEGER",
            },
            "rows": [(datetime(2026, 12, 9, 10, 30), Decimal("128.50"), 3)],
        },
        {
            "name": "订单明细",
            "columns": ["订单编号", "客户名称"],
            "rows": [{"订单编号": 42, "客户名称": "王女士"}],
        },
    ])

    workbook = load_workbook(BytesIO(exported), data_only=False)

    assert workbook.sheetnames == ["每日销售", "订单明细"]
    sales = workbook["每日销售"]
    assert [cell.value for cell in sales[1]] == ["销售时间", "销售额", "订单数"]
    assert sales.max_row == 2
    assert sales["A2"].value == datetime(2026, 12, 9, 10, 30)
    assert sales["B2"].value == 128.5
    assert sales["C2"].value == 3
    assert sales["A1"].comment.text == "数据类型：TIMESTAMP"
    assert sales["B1"].comment.text == "数据类型：DECIMAL(12, 2)"
    assert sales["C1"].comment.text == "数据类型：INTEGER"

    orders = workbook["订单明细"]
    assert [cell.value for cell in orders[1]] == ["订单编号", "客户名称"]
    assert [cell.value for cell in orders[2]] == [42, "王女士"]
    assert orders["A1"].comment.text == "数据类型：整数"
    assert orders["B1"].comment.text == "数据类型：文本"
