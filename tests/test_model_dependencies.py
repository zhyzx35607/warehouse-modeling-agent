from pathlib import Path

import pytest

from warehouse_demo.model_dependencies import model_dependencies
from warehouse_demo.schema_profiler import profile_csv


def _retail_blueprint():
    retail = Path(__file__).resolve().parents[1] / "examples" / "retail"
    return profile_csv({
        path.stem: path.read_text(encoding="utf-8")
        for path in sorted(retail.glob("*.csv"))
    }).blueprint()


def test_retail_blueprint_reports_direct_and_transitive_source_chains():
    blueprint = _retail_blueprint()

    result = model_dependencies(blueprint, "ads_sales")

    assert result == {
        "table": {"name": "ads_sales", "layer": "ADS", "source": "dws_sales"},
        "upstream": [
            {"name": "dws_sales", "layer": "DWS", "source": "dwd_sales", "distance": 1},
            {"name": "dwd_sales", "layer": "DWD", "source": "ods_sales", "distance": 2},
            {"name": "ods_sales", "layer": "ODS", "source": "sales", "distance": 3},
        ],
        "downstream": [],
        "unresolved": [],
    }

    reverse = model_dependencies(blueprint, "ods_sales")
    assert reverse["upstream"] == []
    assert reverse["downstream"] == [
        {"name": "dwd_sales", "layer": "DWD", "source": "ods_sales", "distance": 1},
        {"name": "dws_sales", "layer": "DWS", "source": "dwd_sales", "distance": 2},
        {"name": "ads_sales", "layer": "ADS", "source": "dws_sales", "distance": 3},
    ]


def test_foreign_key_relationships_do_not_create_dependency_edges():
    blueprint = _retail_blueprint()
    blueprint["relationships"].append({
        "source_table": "dwd_sales",
        "source_column": "product_id",
        "target_table": "dim_products",
        "target_column": "product_id",
    })

    result = model_dependencies(blueprint, "dwd_sales")

    assert [table["name"] for table in result["upstream"]] == ["ods_sales"]
    assert [table["name"] for table in result["downstream"]] == ["dws_sales", "ads_sales"]
    assert "dim_products" not in {
        table["name"] for table in result["upstream"] + result["downstream"]
    }


def test_ods_external_same_name_input_is_not_a_model_dependency():
    blueprint = {
        "tables": [
            {"name": "sales", "layer": "DIM", "source": "external_sales"},
            {"name": "ods_sales", "layer": "ODS", "source": "sales"},
            {"name": "dwd_sales", "layer": "DWD", "source": "ods_sales"},
        ],
        "relationships": [],
    }

    result = model_dependencies(blueprint, "ods_sales")

    assert result["table"] == {"name": "ods_sales", "layer": "ODS", "source": "sales"}
    assert result["upstream"] == []
    assert result["downstream"] == [
        {"name": "dwd_sales", "layer": "DWD", "source": "ods_sales", "distance": 1},
    ]
    assert result["unresolved"] == []
    assert model_dependencies(blueprint, "sales")["downstream"] == []


def test_unknown_table_is_rejected_and_isolated_table_has_no_dependencies():
    blueprint = {"tables": [{"name": "standalone", "layer": "DWD", "source": "external"}]}

    with pytest.raises(ValueError):
        model_dependencies(blueprint, "missing")

    assert model_dependencies(blueprint, "standalone") == {
        "table": {"name": "standalone", "layer": "DWD", "source": "external"},
        "upstream": [],
        "downstream": [],
        "unresolved": [{
            "table": "standalone",
            "source": "external",
            "reason": "unknown_source_table",
        }],
    }


def test_missing_model_source_is_reported_for_reachable_tables_only():
    blueprint = {
        "tables": [
            {"name": "dwd_sales", "layer": "DWD", "source": "renamed_ods_sales"},
            {"name": "dws_sales", "layer": "DWS", "source": "dwd_sales"},
            {"name": "unrelated", "layer": "DWD", "source": "external"},
        ]
    }

    result = model_dependencies(blueprint, "dws_sales")

    assert result["unresolved"] == [{
        "table": "dwd_sales",
        "source": "renamed_ods_sales",
        "reason": "unknown_source_table",
    }]
