from warehouse_demo.column_lineage import impact, trace_impact, trace_lineage
from warehouse_demo.studio import blueprint_lineage_details


def _blueprint_with_field_chain():
    return {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "dwd_orders",
                "layer": "DWD",
                "source": "ods_orders",
                "columns": [{"name": "amount", "source_column": "amount"}],
            },
            {
                "name": "ads_sales",
                "layer": "ADS",
                "columns": [
                    {
                        "name": "gross_amount",
                        "expression": "SUM(dwd_orders.amount)",
                    }
                ],
            },
        ]
    }


def test_column_trace_reports_field_positions_across_multi_hop_models():
    graph, unresolved = blueprint_lineage_details(_blueprint_with_field_chain())

    result = trace_impact(graph, "orders.amount")

    assert unresolved == []
    assert [reference["location"] for reference in result["references"]] == [
        "ads_sales.gross_amount",
        "dwd_orders.amount",
        "ods_orders.amount",
    ]
    final_field = next(
        reference
        for reference in result["references"]
        if reference["location"] == "ads_sales.gross_amount"
    )
    assert final_field == {
        "model": "ads_sales",
        "field": "gross_amount",
        "location": "ads_sales.gross_amount",
        "formula": "SUM(dwd_orders.amount)",
        "path": [
            "orders.amount",
            "ods_orders.amount",
            "dwd_orders.amount",
            "ads_sales.gross_amount",
        ],
    }


def test_column_impact_traces_upstream_and_downstream_and_ignores_missing_fields():
    graph, _ = blueprint_lineage_details(_blueprint_with_field_chain())

    downstream = impact(graph, "orders.amount", "downstream")
    upstream = impact(graph, "ads_sales.gross_amount", "upstream")

    assert {edge["target"] for edge in downstream} == {
        "ods_orders.amount",
        "dwd_orders.amount",
        "ads_sales.gross_amount",
    }
    assert {edge["source"] for edge in upstream} == {
        "orders.amount",
        "ods_orders.amount",
        "dwd_orders.amount",
    }
    assert impact(graph, "orders.missing", "downstream") == []
    assert impact(graph, "ads_sales.missing", "upstream") == []
    assert trace_impact(graph, "orders.missing")["references"] == []


def test_upstream_trace_attaches_formula_to_the_produced_field():
    graph = [
        {
            "source": "dwd_orders.amount",
            "target": "dws_orders.revenue",
            "formula": "SUM(amount) GROUP BY order_date",
        },
        {"source": "dws_orders.revenue", "target": "ads_orders.revenue"},
    ]

    result = trace_lineage(graph, "ads_orders.revenue", "upstream")
    references = {reference["location"]: reference for reference in result["references"]}

    assert references["dws_orders.revenue"]["formula"] == (
        "SUM(amount) GROUP BY order_date"
    )
    assert references["dwd_orders.amount"]["formula"] is None


def test_incomplete_model_source_is_reported_without_inventing_field_lineage():
    blueprint = _blueprint_with_field_chain()
    blueprint["tables"].append(
        {
            "name": "ads_orphan",
            "layer": "ADS",
            "source": "missing_model",
            "columns": [{"name": "amount", "source_column": "amount"}],
        }
    )

    graph, unresolved = blueprint_lineage_details(blueprint)

    assert not any(edge["target"] == "ads_orphan.amount" for edge in graph)
    assert unresolved == [
        {
            "source": "missing_model",
            "source_column": "amount",
            "target": "ads_orphan.amount",
            "expression": None,
            "reason": "unknown_source_table",
        }
    ]
