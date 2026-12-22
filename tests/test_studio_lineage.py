import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server
from warehouse_demo.studio import blueprint_lineage, blueprint_lineage_details


@pytest.fixture
def studio_lineage_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(tmp_path / ".demo-data"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def _studio_request(base_url, path, payload=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base_url + path,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method="POST" if body is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.loads(response.read())


def test_blueprint_lineage_tracks_direct_and_aggregate_source_fields():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [
                    {"name": "order_date"},
                    {"name": "amount"},
                ],
            },
            {
                "name": "dws_orders",
                "layer": "DWS",
                "source": "ods_orders",
                "group_by": ["order_date"],
                "columns": [
                    {"name": "amount", "source_column": "amount"},
                    {
                        "name": "total_amount",
                        "source_column": "amount",
                        "expression": "sum",
                    },
                ],
            },
        ]
    }

    lineage = blueprint_lineage(blueprint)

    assert lineage == [
        {
            "source": "orders.order_date",
            "target": "ods_orders.order_date",
            "formula": None,
        },
        {
            "source": "orders.amount",
            "target": "ods_orders.amount",
            "formula": None,
        },
        {
            "source": "ods_orders.amount",
            "target": "dws_orders.amount",
            "formula": None,
        },
        {
            "source": "ods_orders.amount",
            "target": "dws_orders.total_amount",
            "formula": "SUM(amount) GROUP BY order_date",
        },
        {
            "source": "ods_orders.order_date",
            "target": "dws_orders.total_amount",
            "formula": "SUM(amount) GROUP BY order_date",
        },
    ]


def test_blueprint_lineage_accepts_fields_alias_for_columns():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "fields": [{"name": "amount"}],
            },
            {
                "name": "dws_orders",
                "layer": "DWS",
                "source": "ods_orders",
                "fields": [
                    {
                        "name": "total_amount",
                        "source_column": "amount",
                        "expression": "sum",
                    }
                ],
                "group_by": [],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert unresolved == []
    assert lineage == [
        {
            "source": "orders.amount",
            "target": "ods_orders.amount",
            "formula": None,
        },
        {
            "source": "ods_orders.amount",
            "target": "dws_orders.total_amount",
            "formula": "SUM(amount)",
        },
    ]


def test_blueprint_lineage_follows_multi_table_chains_without_relationship_edges():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "customer_id"}, {"name": "amount"}],
            },
            {
                "name": "ods_customers",
                "layer": "ODS",
                "source": "customers",
                "columns": [{"name": "customer_id"}, {"name": "region"}],
            },
            {
                "name": "dwd_orders",
                "layer": "DWD",
                "source": "ods_orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "ads_sales",
                "layer": "ADS",
                "source": "dwd_orders",
                "columns": [{"name": "sales", "source_column": "amount"}],
            },
        ],
        "relationships": [
            {
                "source_table": "ods_orders",
                "source_column": "customer_id",
                "target_table": "ods_customers",
                "target_column": "customer_id",
            }
        ],
    }

    lineage = blueprint_lineage(blueprint)

    assert lineage == [
        {
            "source": "orders.customer_id",
            "target": "ods_orders.customer_id",
            "formula": None,
        },
        {
            "source": "orders.amount",
            "target": "ods_orders.amount",
            "formula": None,
        },
        {
            "source": "customers.customer_id",
            "target": "ods_customers.customer_id",
            "formula": None,
        },
        {
            "source": "customers.region",
            "target": "ods_customers.region",
            "formula": None,
        },
        {
            "source": "ods_orders.amount",
            "target": "dwd_orders.amount",
            "formula": None,
        },
        {
            "source": "dwd_orders.amount",
            "target": "ads_sales.sales",
            "formula": None,
        },
    ]


def test_blueprint_lineage_reports_count_and_unresolved_references():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "dws_orders",
                "layer": "DWS",
                "source": "ods_orders",
                "columns": [
                    {"name": "row_count", "expression": "count"},
                    {
                        "name": "formula_total",
                        "source_column": "amount",
                        "expression": "sum(amount) + tax",
                    },
                    {"name": "missing_column", "source_column": "not_declared"},
                ],
            },
            {
                "name": "dwd_unknown",
                "layer": "DWD",
                "source": "missing_table",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "dwd_no_source",
                "layer": "DWD",
                "columns": [{"name": "amount"}],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert lineage == [
        {
            "source": "orders.amount",
            "target": "ods_orders.amount",
            "formula": None,
        }
    ]
    assert unresolved == [
        {
            "source": "ods_orders",
            "source_column": "row_count",
            "target": "dws_orders.row_count",
            "expression": "count",
            "reason": "count_has_no_field_reference",
        },
        {
            "source": "ods_orders",
            "source_column": "amount",
            "target": "dws_orders.formula_total",
            "expression": "sum(amount) + tax",
            "reason": "unsupported_expression",
        },
        {
            "source": "ods_orders",
            "source_column": "not_declared",
            "target": "dws_orders.missing_column",
            "expression": None,
            "reason": "unknown_source_column",
        },
        {
            "source": "missing_table",
            "source_column": "amount",
            "target": "dwd_unknown.amount",
            "expression": None,
            "reason": "unknown_source_table",
        },
        {
            "source": None,
            "source_column": "amount",
            "target": "dwd_no_source.amount",
            "expression": None,
            "reason": "missing_source_table",
        },
    ]


def test_blueprint_lineage_preserves_unsupported_expressions_and_metadata():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "dws_orders",
                "layer": "DWS",
                "source": "ods_orders",
                "columns": [
                    {
                        "name": "computed",
                        "source_column": "amount",
                        "expression": "  SUM(amount) + tax  ",
                    },
                    {
                        "name": "null_source",
                        "source_column": None,
                    },
                    {
                        "name": "non_string_expression",
                        "source_column": "amount",
                        "expression": ["sum", "tax"],
                    },
                ],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert lineage == [
        {
            "source": "orders.amount",
            "target": "ods_orders.amount",
            "formula": None,
        },
    ]
    assert unresolved == [
        {
            "source": "ods_orders",
            "source_column": "amount",
            "target": "dws_orders.computed",
            "expression": "  SUM(amount) + tax  ",
            "reason": "unsupported_expression",
        },
        {
            "source": "ods_orders",
            "source_column": None,
            "target": "dws_orders.null_source",
            "expression": None,
            "reason": "missing_source_column",
        },
        {
            "source": "ods_orders",
            "source_column": "amount",
            "target": "dws_orders.non_string_expression",
            "expression": ["sum", "tax"],
            "reason": "unsupported_expression",
        },
    ]


def test_blueprint_lineage_tolerates_malformed_blueprint_containers():
    assert blueprint_lineage_details({"tables": "not a list"}) == ([], [])
    assert blueprint_lineage_details({
        "tables": [
            None,
            {"name": "broken", "source": "source", "columns": {}},
            {"name": "also_broken", "columns": [None, {"name": 3}]},
        ]
    }) == ([], [])


def test_blueprint_lineage_resolves_qualified_references_in_expressions():
    expression = (
        "ROUND(SUM(DISTINCT ods_orders.amount) "
        "/ NULLIF(AVG(ods_tax.rate), 0), 2)"
    )
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "ods_tax",
                "layer": "ODS",
                "source": "taxes",
                "columns": [{"name": "rate"}],
            },
            {
                "name": "ads_revenue",
                "layer": "ADS",
                "columns": [{"name": "revenue", "expression": expression}],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert [edge for edge in lineage if edge["target"] == "ads_revenue.revenue"] == [
        {
            "source": "ods_orders.amount",
            "target": "ads_revenue.revenue",
            "formula": expression,
        },
        {
            "source": "ods_tax.rate",
            "target": "ads_revenue.revenue",
            "formula": expression,
        },
    ]
    assert unresolved == []


def test_blueprint_lineage_reports_unresolved_qualified_and_bare_references():
    expression = "ods_orders.amount + missing.tax + ods_orders.missing + bare_value"
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "ads_revenue",
                "layer": "ADS",
                "columns": [{"name": "revenue", "expression": expression}],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert [edge for edge in lineage if edge["target"] == "ads_revenue.revenue"] == [
        {
            "source": "ods_orders.amount",
            "target": "ads_revenue.revenue",
            "formula": expression,
        },
    ]
    assert unresolved == [
        {
            "source": None,
            "source_column": None,
            "target": "ads_revenue.revenue",
            "expression": expression,
            "reason": "unknown_source_table",
            "reference": "missing.tax",
        },
        {
            "source": None,
            "source_column": None,
            "target": "ads_revenue.revenue",
            "expression": expression,
            "reason": "unknown_source_column",
            "reference": "ods_orders.missing",
        },
        {
            "source": None,
            "source_column": None,
            "target": "ads_revenue.revenue",
            "expression": expression,
            "reason": "unqualified_source_column",
            "reference": "bare_value",
        },
    ]


def test_blueprint_lineage_marks_ambiguous_qualified_references_unresolved():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders_a",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders_b",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "ods_customers",
                "layer": "ODS",
                "source": "customers",
                "columns": [{"name": "region"}, {"name": "region"}],
            },
            {
                "name": "ads_summary",
                "layer": "ADS",
                "columns": [{
                    "name": "total",
                    "expression": "ods_orders.amount + ods_customers.region",
                }],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert not [edge for edge in lineage if edge["target"] == "ads_summary.total"]
    assert [item["reason"] for item in unresolved] == [
        "ambiguous_source_table",
        "ambiguous_source_column",
    ]
    assert [item["reference"] for item in unresolved] == [
        "ods_orders.amount",
        "ods_customers.region",
    ]


def test_blueprint_lineage_does_not_guess_references_from_unsupported_sql():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "ads_summary",
                "layer": "ADS",
                "columns": [
                    {
                        "name": "case_total",
                        "expression": (
                            "CASE WHEN ods_orders.amount > 0 "
                            "THEN ods_orders.amount ELSE 0 END"
                        ),
                    },
                    {
                        "name": "wildcard_total",
                        "expression": "SUM(*) + ods_orders.amount",
                    },
                    {
                        "name": "count_total",
                        "expression": "COUNT(*) + ods_orders.amount",
                    },
                    {
                        "name": "extra_comma",
                        "expression": "COALESCE(ods_orders.amount,, 0)",
                    },
                    {
                        "name": "malformed_nesting",
                        "expression": "ROUND((ods_orders.amount, 2)",
                    },
                ],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert not [edge for edge in lineage if edge["target"].startswith("ads_summary.")]
    assert [item["reason"] for item in unresolved] == [
        "unsupported_expression",
        "unsupported_expression",
        "unsupported_expression",
        "unsupported_expression",
        "unsupported_expression",
    ]
    assert [item["expression"] for item in unresolved] == [
        "CASE WHEN ods_orders.amount > 0 THEN ods_orders.amount ELSE 0 END",
        "SUM(*) + ods_orders.amount",
        "COUNT(*) + ods_orders.amount",
        "COALESCE(ods_orders.amount,, 0)",
        "ROUND((ods_orders.amount, 2)",
    ]


def test_blueprint_lineage_does_not_invent_unconfirmed_group_edges():
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders",
                "columns": [{"name": "amount"}],
            },
            {
                "name": "dws_orders",
                "source": "ods_orders",
                "group_by": ["unlisted_date"],
                "columns": [{
                    "name": "total_amount",
                    "source_column": "amount",
                    "expression": "sum",
                }],
            },
        ]
    }

    lineage, unresolved = blueprint_lineage_details(blueprint)

    assert lineage == [
        {
            "source": "orders.amount",
            "target": "ods_orders.amount",
            "formula": None,
        },
        {
            "source": "ods_orders.amount",
            "target": "dws_orders.total_amount",
            "formula": "SUM(amount) GROUP BY unlisted_date",
        },
    ]
    assert unresolved == [{
        "source": "ods_orders",
        "source_column": "amount",
        "target": "dws_orders.total_amount",
        "expression": "sum",
        "reason": "unknown_group_by_column",
        "group_by_column": "unlisted_date",
    }]


def test_model_dependencies_use_a_saved_version_over_http(studio_lineage_api):
    retail_directory = Path(__file__).resolve().parents[1] / "examples" / "retail"
    source_tables = {
        path.stem: path.read_text(encoding="utf-8")
        for path in sorted(retail_directory.glob("*.csv"))
    }
    status, profiled = _studio_request(
        studio_lineage_api,
        "/api/demo/v2/profile",
        {"tables": source_tables},
    )
    assert status == 200
    blueprint = profiled["blueprint"]
    ods_sales = next(table for table in blueprint["tables"] if table["name"] == "ods_sales")
    blueprint["tables"].append({**ods_sales, "name": "isolated_sales"})

    status, compiled = _studio_request(
        studio_lineage_api,
        "/api/demo/v2/compile",
        {"tables": source_tables, "blueprint": blueprint},
    )
    assert status == 200
    version_id = compiled["model_version"]["id"]

    status, saved_version = _studio_request(
        studio_lineage_api,
        f"/api/demo/v2/model-versions/{version_id}",
    )
    assert status == 200
    saved_blueprint = saved_version["blueprint"]

    status, result = _studio_request(
        studio_lineage_api,
        "/api/demo/v2/model-dependencies",
        {"blueprint": saved_blueprint, "table": "dwd_sales"},
    )
    assert status == 200
    assert result["table"]["name"] == "dwd_sales"
    assert [(item["name"], item["distance"]) for item in result["upstream"]] == [
        ("ods_sales", 1),
    ]
    assert [(item["name"], item["distance"]) for item in result["downstream"]] == [
        ("dws_sales", 1),
        ("ads_sales", 2),
    ]

    status, isolated = _studio_request(
        studio_lineage_api,
        "/api/demo/v2/model-dependencies",
        {"blueprint": saved_blueprint, "table": "isolated_sales"},
    )
    assert status == 200
    assert isolated == {
        "table": {"name": "isolated_sales", "layer": "ODS", "source": "sales"},
        "upstream": [],
        "downstream": [],
        "unresolved": [],
    }

    for payload in (
        {},
        {"blueprint": saved_blueprint},
        {"table": "dwd_sales"},
        {"blueprint": [], "table": "dwd_sales"},
        {"blueprint": saved_blueprint, "table": " "},
    ):
        status, error = _studio_request(
            studio_lineage_api,
            "/api/demo/v2/model-dependencies",
            payload,
        )
        assert status == 400
        assert "detail" in error

    missing_version = "f" * 32
    if missing_version == version_id:
        missing_version = "e" * 32
    status, error = _studio_request(
        studio_lineage_api,
        f"/api/demo/v2/model-versions/{missing_version}",
    )
    assert status == 404
    assert "detail" in error
