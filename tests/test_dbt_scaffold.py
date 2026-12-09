from warehouse_modeling_agent.dbt_scaffold import generate_dbt_scaffold


def test_generates_casts_field_documentation_source_and_primary_key_tests():
    result = generate_dbt_scaffold(
        "orders.csv",
        [
            {
                "column": "order_id",
                "data_type": "integer",
                "chinese_name": "订单号",
                "description": "订单唯一编号",
            },
            {"column": "实付金额", "data_type": "number", "description": "以元计价"},
        ],
        "stg_orders",
        ["order_id"],
    )

    assert 'cast("order_id" as BIGINT) as "order_id"' in result["sql"]
    assert 'cast("实付金额" as NUMERIC) as "实付金额"' in result["sql"]
    assert "source('raw', 'orders')" in result["sql"]
    assert 'business_description: "订单唯一编号"' in result["schema_yml"]
    assert "primary_key_candidate: true" in result["schema_yml"]
    assert "          - not_null\n          - unique" in result["schema_yml"]


def test_composite_primary_key_suggests_not_null_and_optional_combination_test():
    result = generate_dbt_scaffold(
        "events.csv",
        [{"name": "tenant_id", "type": "text"}, {"name": "event_id", "type": "integer"}],
        "stg_events",
        ["tenant_id", "event_id"],
    )

    assert result["schema_yml"].count("          - not_null") == 2
    assert "#   - dbt_utils.unique_combination_of_columns:" in result["schema_yml"]
    assert "#         - \"tenant_id\"" in result["schema_yml"]
