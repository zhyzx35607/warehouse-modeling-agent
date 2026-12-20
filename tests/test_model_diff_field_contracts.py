from warehouse_demo.model_diff import compare_models


def model(*tables, relationships=()):
    return {"tables": list(tables), "relationships": list(relationships)}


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
            "after": {"type": "BOOLEAN", "nullable": False, "description": None, "source": None},
        },
        {
            "table": "orders",
            "field": "z_removed",
            "change": "removed",
            "change_types": ["removed"],
            "before": {"type": "TEXT", "nullable": None, "description": None, "source": None},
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
            "description": None,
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
            "description": None,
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


def test_field_contracts_report_trimmed_description_changes():
    before = model({
        "name": "orders",
        "columns": [{"name": "amount", "type": "integer", "description": "  Order total  "}],
    })
    after = model({
        "name": "orders",
        "columns": [{"name": "amount", "type": "integer", "description": "  Net amount  "}],
    })

    report = compare_models(before, after)

    assert report["field_contracts"] == [{
        "table": "orders",
        "field": "amount",
        "change": "modified",
        "change_types": ["description"],
        "before": {
            "type": "INTEGER",
            "nullable": None,
            "description": "Order total",
            "source": None,
        },
        "after": {
            "type": "INTEGER",
            "nullable": None,
            "description": "Net amount",
            "source": None,
        },
    }]


def test_field_contracts_treat_blank_and_absent_descriptions_as_equivalent():
    before = model({
        "name": "orders",
        "columns": [{"name": "amount", "type": "integer", "description": " \t "}],
    })
    after = model({
        "name": "orders",
        "columns": [{"name": "amount", "type": "integer"}],
    })

    report = compare_models(before, after)

    assert report["field_contracts"] == []


def test_schema_diff_reports_table_relationship_changes_and_summary_counts():
    before = model(
        {
            "name": "customers",
            "layer": "ODS",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        {
            "name": "orders",
            "layer": "DWD",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        {
            "name": "legacy_orders",
            "layer": "ODS",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        relationships=[
            {
                "name": "orders_customer",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
                "cardinality": "many_to_one",
            },
            {
                "name": "legacy_customer",
                "source_table": "legacy_orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            },
        ],
    )
    after = model(
        {
            "name": "customers",
            "layer": "ODS",
            "description": "customer master",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        {
            "name": "orders",
            "layer": "DWD",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        {
            "name": "payments",
            "layer": "DWD",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        relationships=[
            {
                "name": "orders_customer",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
                "cardinality": "one_to_many",
            },
            {
                "name": "payments_customer",
                "source_table": "payments",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            },
        ],
    )

    report = compare_models(before, after)

    assert [(item["change"], item["name"]) for item in report["tables"]] == [
        ("modified", "customers"),
        ("removed", "legacy_orders"),
        ("added", "payments"),
    ]
    customer_change = next(item for item in report["tables"] if item["name"] == "customers")
    assert customer_change["changed_properties"] == ["description"]
    assert [(item["change"], item["name"]) for item in report["relationships"]] == [
        ("added", "payments_customer"),
        ("modified", "orders_customer"),
        ("removed", "legacy_customer"),
    ]
    relationship_change = next(
        item for item in report["relationships"] if item["name"] == "orders_customer"
    )
    assert relationship_change["changes"]["cardinality"] == {
        "before": "many_to_one",
        "after": "one_to_many",
    }
    assert report["summary"] == {
        "added": 3,
        "removed": 3,
        "modified": 2,
        "total": 8,
        "change_count": 8,
        "tables": {
            "added": 1,
            "removed": 1,
            "modified": 1,
            "total": 3,
            "change_count": 3,
            "before": 3,
            "after": 3,
        },
        "fields": {
            "added": 1,
            "removed": 1,
            "modified": 0,
            "total": 2,
            "change_count": 2,
            "before": 3,
            "after": 3,
        },
        "relationships": {
            "added": 1,
            "removed": 1,
            "modified": 1,
            "total": 3,
            "change_count": 3,
            "before": 2,
            "after": 2,
        },
        "before": {"tables": 3, "fields": 3, "relationships": 2},
        "after": {"tables": 3, "fields": 3, "relationships": 2},
    }


def test_schema_diff_ignores_table_field_and_relationship_order():
    before = model(
        {
            "name": "orders",
            "columns": [
                {"name": "amount", "type": "INTEGER"},
                {"name": "id", "type": "INTEGER"},
            ],
        },
        {
            "name": "customers",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        relationships=[
            {
                "name": "orders_customer",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            },
            {
                "name": "orders_billing",
                "source_table": "orders",
                "source_columns": ["billing_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            },
        ],
    )
    after = model(
        {
            "name": "customers",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        {
            "name": "orders",
            "columns": [
                {"name": "id", "type": "INTEGER"},
                {"name": "amount", "type": "INTEGER"},
            ],
        },
        relationships=[
            {
                "name": "orders_billing",
                "source_table": "orders",
                "source_columns": ["billing_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            },
            {
                "name": "orders_customer",
                "source_table": "orders",
                "source_columns": ["customer_id"],
                "target_table": "customers",
                "target_columns": ["id"],
            },
        ],
    )

    report = compare_models(before, after)

    assert report["tables"] == []
    assert report["fields"] == []
    assert report["field_contracts"] == []
    assert report["relationships"] == []
    assert report["summary"]["added"] == 0
    assert report["summary"]["removed"] == 0
    assert report["summary"]["modified"] == 0
    assert report["summary"]["before"] == {
        "tables": 2,
        "fields": 3,
        "relationships": 2,
    }
    assert report["summary"]["after"] == report["summary"]["before"]
