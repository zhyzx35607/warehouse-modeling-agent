from warehouse_demo.model_diff import compare_models


def model(*tables):
    return {"tables": list(tables)}


def test_field_contracts_report_added_and_removed_fields_in_stable_order():
    before = model({
        "name": "orders",
        "columns": [
            {"name": "z_removed", "type": "text"},
            {"name": "shared", "type": "integer"},
        ],
    })
    after = model({
        "name": "orders",
        "columns": [
            {"name": "a_added", "data_type": "boolean", "nullable": False},
            {"name": "shared", "type": "integer"},
        ],
    })

    report = compare_models(before, after)

    assert report["field_contracts"] == [
        {
            "table": "orders",
            "field": "a_added",
            "change": "added",
            "change_types": ["added"],
            "before": None,
            "after": {"type": "BOOLEAN", "nullable": False, "source": None},
        },
        {
            "table": "orders",
            "field": "z_removed",
            "change": "removed",
            "change_types": ["removed"],
            "before": {"type": "TEXT", "nullable": None, "source": None},
            "after": None,
        },
    ]
    assert report["fields"] == [
        {"change": "added", "table": "orders", "name": "a_added", "before": None,
         "after": {"name": "a_added", "data_type": "boolean", "nullable": False}},
        {"change": "removed", "table": "orders", "name": "z_removed", "before": {
            "name": "z_removed", "type": "text"
        }, "after": None},
    ]


def test_field_contracts_normalize_type_nullable_aliases_and_source_metadata():
    before = model({
        "name": "dwd_orders",
        "source": "ods_orders",
        "columns": [{
            "name": "amount",
            "type": "decimal(12, 2)",
            "nullable": True,
            "source": "lineage:v1",
            "source_column": "amount_cents",
            "expression": "sum(amount_cents)",
        }],
    })
    after = model({
        "name": "dwd_orders",
        "source": "ods_orders_v2",
        "columns": [{
            "name": "amount",
            "data_type": "DECIMAL(18, 2)",
            "is_nullable": False,
            "source": "lineage:v2",
            "source_table": "ods_orders_v2",
            "source_column": "amount",
            "expression": "sum(amount)",
        }],
    })

    report = compare_models(before, after)

    assert report["field_contracts"] == [{
        "table": "dwd_orders",
        "field": "amount",
        "change": "modified",
        "change_types": ["type", "nullable", "source"],
        "before": {
            "type": "DECIMAL(12, 2)",
            "nullable": True,
            "source": {
                "source": "lineage:v1",
                "source_table": "ods_orders",
                "source_column": "amount_cents",
                "expression": "sum(amount_cents)",
            },
        },
        "after": {
            "type": "DECIMAL(18, 2)",
            "nullable": False,
            "source": {
                "source": "lineage:v2",
                "source_table": "ods_orders_v2",
                "source_column": "amount",
                "expression": "sum(amount)",
            },
        },
    }]


def test_field_contracts_inherit_table_source_and_ignore_equivalent_aliases():
    before = model({
        "name": "dwd_orders",
        "source": "ods_orders",
        "columns": [{"name": "id", "type": "integer", "nullable": "NO"}],
    })
    after = model({
        "name": "dwd_orders",
        "source": "ods_orders",
        "columns": [{"name": "id", "data_type": " INTEGER ", "is_nullable": False}],
    })

    report = compare_models(before, after)

    assert report["field_contracts"] == []
    assert report["fields"][0]["change"] == "modified"
    assert report["fields"][0]["changed_properties"] == ["data_type", "is_nullable", "nullable", "type"]
