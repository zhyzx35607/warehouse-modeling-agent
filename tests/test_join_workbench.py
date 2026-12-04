from warehouse_modeling_agent.join_workbench import export_csv, join_csv


def test_join_preview_reports_multi_key_duplicates_missing_and_suffixes():
    result = join_csv(
        "customer_id,region,name\n1,east,Ada\n1,east,Grace\n2,west,Lin\n,west,Missing\n",
        "id,zone,total\n1,east,10\n1,east,20\n2,north,30\n,west,40\n",
        "customers.csv",
        "orders.csv",
        [{"left": "customer_id", "right": "id"}, {"left": "region", "right": "zone"}],
        "left",
        {"left": "_customer", "right": "_order"},
    )

    assert result["columns"] == ["customer_id", "region", "name", "id", "zone", "total"]
    assert result["stats"] == {
        "left_row_count": 4,
        "right_row_count": 4,
        "output_row_count": 6,
        "matched_left_rows": 2,
        "unmatched_left_rows": 2,
        "matched_right_rows": 2,
        "unmatched_right_rows": 2,
        "left_duplicate_key_groups": 1,
        "right_duplicate_key_groups": 1,
        "many_to_many_key_groups": 1,
        "expanded_left_rows": 2,
        "extra_output_rows_from_duplicates": 2,
        "missing_left_key_rows": 1,
        "missing_right_key_rows": 1,
    }
    example = result["expansion_examples"][0]
    assert (example["left_count"], example["right_count"], example["output_row_count"]) == (2, 2, 4)
    assert [row["row"]["total"] for row in example["joined_rows"]] == ["10", "20", "10", "20"]
    assert result["rows"][-1]["id"] is None
    assert result["unmatched_left_examples"] == [
        {"row_number": 4, "values": {"customer_id": "2", "region": "west", "name": "Lin"}},
        {"row_number": 5, "values": {"customer_id": "", "region": "west", "name": "Missing"}},
    ]
    assert result["unmatched_right_examples"][0] == {
        "row_number": 4,
        "values": {"id": "2", "zone": "north", "total": "30"},
    }


def test_inner_join_and_csv_export_keep_selected_suffixes():
    result = join_csv(
        "id,value\n1,left\n2,unmatched\n",
        "id,value\n1,right\n3,unmatched\n",
        key_pairs=[{"left": "id", "right": "id"}],
        join_type="inner",
        suffixes={"left": "_customers", "right": "_orders"},
    )

    assert result["columns"] == ["id_customers", "value_customers", "id_orders", "value_orders"]
    assert result["rows"] == [{
        "id_customers": "1",
        "value_customers": "left",
        "id_orders": "1",
        "value_orders": "right",
    }]
    assert result["stats"]["unmatched_left_rows"] == 1
    assert result["stats"]["unmatched_right_rows"] == 1
    assert export_csv(result) == "id_customers,value_customers,id_orders,value_orders\n1,left,1,right\n"
