import csv
import io
import sqlite3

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


def execute_sql_against_csv(sql, dataset_name, csv_text):
    table_name = dataset_name[:-4] if dataset_name.lower().endswith(".csv") else dataset_name
    quote = lambda value: '"' + value.replace('"', '""') + '"'
    reader = csv.DictReader(io.StringIO(csv_text))
    columns = reader.fieldnames
    rows = list(reader)
    connection = sqlite3.connect(":memory:")
    try:
        definitions = ", ".join(f"{quote(column)} TEXT" for column in columns)
        connection.execute(f"CREATE TABLE {quote(table_name)} ({definitions})")
        column_list = ", ".join(quote(column) for column in columns)
        placeholders = ", ".join("?" for _ in columns)
        connection.executemany(
            f"INSERT INTO {quote(table_name)} ({column_list}) VALUES ({placeholders})",
            [tuple(row[column] for column in columns) for row in rows],
        )
        cursor = connection.execute(sql)
        return [description[0] for description in cursor.description], cursor.fetchall()
    finally:
        connection.close()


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
    assert result["sql"] == (
        'SELECT CASE WHEN TRIM(CAST("Region" AS TEXT)) = \'\' THEN NULL ELSE CAST("Region" AS TEXT) END AS "row", '
        'CASE WHEN TRIM(CAST("Month" AS TEXT)) = \'\' THEN NULL ELSE CAST("Month" AS TEXT) END AS "column", '
        'COALESCE(SUM(CAST(NULLIF(TRIM("Sales"), \'\') AS NUMERIC)), 0) AS "value"\n'
        'FROM "sales"\n'
        'WHERE "Channel" = \'Online\'\n'
        'GROUP BY CASE WHEN TRIM(CAST("Region" AS TEXT)) = \'\' THEN NULL ELSE CAST("Region" AS TEXT) END, '
        'CASE WHEN TRIM(CAST("Month" AS TEXT)) = \'\' THEN NULL ELSE CAST("Month" AS TEXT) END\n'
        'ORDER BY CASE WHEN TRIM(CAST("Region" AS TEXT)) = \'\' THEN NULL ELSE CAST("Region" AS TEXT) END, '
        'CASE WHEN TRIM(CAST("Month" AS TEXT)) = \'\' THEN NULL ELSE CAST("Month" AS TEXT) END;'
    )
    sql_columns, sql_rows = execute_sql_against_csv(result["sql"], "sales.csv", SALES)
    assert sql_columns == ["row", "column", "value"]
    assert {(row, column): value for row, column, value in sql_rows} == {
        ("North", "2025-01"): 120,
        ("North", "2025-02"): 150,
        ("South", "2025-01"): 80,
    }


def test_query_sql_is_available_for_empty_count_results_and_escapes_filters(tmp_path):
    dataset_id = saved_sales(tmp_path)
    result = pivot_explorer.query(tmp_path, {
        "dataset_id": dataset_id,
        "row": "Region",
        "aggregation": "count",
        "filters": [{"column": "Channel", "operator": "eq", "value": "O'Reilly"}],
    })

    assert result["rows"] == []
    assert result["sql"].startswith('SELECT CASE WHEN TRIM(CAST("Region" AS TEXT))')
    assert 'COUNT(*) AS "value"' in result["sql"]
    assert 'WHERE "Channel" = \'O\'\'Reilly\'' in result["sql"]
    assert 'FROM "sales"' in result["sql"]
    sql_columns, sql_rows = execute_sql_against_csv(result["sql"], "sales.csv", SALES)
    assert sql_columns == ["row", "value"]
    assert sql_rows == []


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
    sql_columns, sql_rows = execute_sql_against_csv(
        result["sql"], "sales-with-blanks.csv", csv_text
    )
    assert sql_columns == ["row", "column", "value"]
    assert {(row, column): value for row, column, value in sql_rows} == {
        ("North", "2025-01"): 10,
        ("North", "2025-02"): 0,
        ("South", None): 7,
        ("South", "2025-02"): 0,
        (None, "2025-01"): 5,
    }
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
