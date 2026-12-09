from warehouse_modeling_agent.sql_lineage import analyze_sql


def test_model_sql_maps_output_fields_to_aliased_input_columns():
    sql = """
        SELECT o.order_id, c.name AS customer_name,
               SUM(o.amount) AS order_total
        FROM sales.orders AS o
        JOIN crm.customers c ON c.id = o.customer_id
        GROUP BY o.order_id, c.name
    """

    lineage = analyze_sql(sql)

    assert {table["name"] for table in lineage["tables"]} == {
        "sales.orders", "crm.customers",
    }
    fields = {field["name"]: field for field in lineage["fields"]}
    assert fields["order_id"]["sources"] == [
        {"table": "sales.orders", "column": "order_id"},
    ]
    assert fields["customer_name"]["sources"] == [
        {"table": "crm.customers", "column": "name"},
    ]
    assert fields["order_total"]["sources"] == [
        {"table": "sales.orders", "column": "amount"},
    ]


def test_schema_expands_star_projection_to_browsable_fields():
    lineage = analyze_sql(
        "SELECT o.* FROM orders o",
        schemas={"orders": ["id", "customer_id", "amount"]},
    )

    assert [field["name"] for field in lineage["fields"]] == [
        "id", "customer_id", "amount",
    ]
    assert all(field["sources"][0]["table"] == "orders" for field in lineage["fields"])


def test_insert_target_columns_keep_select_projection_sources():
    lineage = analyze_sql(
        "INSERT INTO mart.orders (customer_key, total) "
        "SELECT c.id, SUM(o.amount) FROM customers c "
        "JOIN orders o ON c.id = o.customer_id GROUP BY c.id"
    )

    fields = {field["name"]: field for field in lineage["fields"]}
    assert fields["customer_key"]["sources"] == [
        {"table": "customers", "column": "id"},
    ]
    assert fields["total"]["sources"] == [
        {"table": "orders", "column": "amount"},
    ]


def test_nested_filter_and_join_subqueries_add_input_tables():
    filter_lineage = analyze_sql(
        "SELECT o.id FROM orders o WHERE EXISTS "
        "(SELECT 1 FROM returns r WHERE r.order_id = o.id)"
    )
    join_lineage = analyze_sql(
        "SELECT o.id FROM orders o JOIN customers c ON c.id = o.customer_id "
        "AND EXISTS (SELECT 1 FROM customer_status s WHERE s.customer_id = c.id)"
    )

    assert {table["name"] for table in filter_lineage["tables"]} == {
        "orders", "returns",
    }
    assert {table["name"] for table in join_lineage["tables"]} == {
        "orders", "customers", "customer_status",
    }


def test_schema_qualified_table_column_resolves_to_input_field():
    lineage = analyze_sql("SELECT sales.orders.order_id FROM sales.orders")
    bare_table_lineage = analyze_sql("SELECT orders.order_id FROM sales.orders")
    ambiguous_lineage = analyze_sql(
        "SELECT orders.order_id FROM sales.orders s "
        "JOIN archive.orders a ON a.id = s.id"
    )

    assert lineage["fields"][0]["sources"] == [
        {"table": "sales.orders", "column": "order_id"},
    ]
    assert bare_table_lineage["fields"][0]["sources"] == [
        {"table": "sales.orders", "column": "order_id"},
    ]
    assert ambiguous_lineage["fields"][0]["sources"] == []
