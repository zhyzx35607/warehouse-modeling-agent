import re

from warehouse_modeling_agent.dbt_scaffold import generate_dbt_scaffold


def test_unicode_names_generate_distinct_ascii_dbt_identifiers():
    fields = [{"name": "订单号", "type": "VARCHAR", "description": "订单标识"}]
    first = generate_dbt_scaffold("订单模型", fields, source_table="订单.csv")
    second = generate_dbt_scaffold("订单模型", fields, source_table="销售.csv")
    ascii_collision = generate_dbt_scaffold(
        "订单模型", fields, source_table=first["source_table"]
    )

    assert re.fullmatch(r"[a-z0-9_]+", first["model_name"])
    assert first["source_table"] != second["source_table"]
    assert first["source_table"] != ascii_collision["source_table"]
    assert first["source_table"] in first["sql"] and first["source_table"] in first["schema_yml"]
