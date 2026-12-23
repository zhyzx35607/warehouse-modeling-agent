from copy import deepcopy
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


def _branching_blueprint():
    return {
        "tables": [
            {"name": "ads_report", "layer": "ADS", "source": "ads_summary",
             "depends_on": ["dws_region"]},
            {"name": "dws_region", "layer": "DWS", "source": "dwd_orders"},
            {"name": "isolated", "layer": "DWD"},
            {"name": "ads_summary", "layer": "ADS", "source": "dwd_orders",
             "depends_on": ["dws_region", "dws_daily"]},
            {"name": "dwd_orders", "layer": "DWD", "source": "ods_orders"},
            {"name": "ods_orders", "layer": "ODS", "source": "orders"},
            {"name": "dws_daily", "layer": "DWS", "source": "dwd_orders"},
        ],
        "relationships": [],
    }


def test_impact_is_opt_in_keyword_only_and_does_not_modify_the_blueprint():
    blueprint = _branching_blueprint()
    original = deepcopy(blueprint)

    legacy = model_dependencies(blueprint, "dwd_orders")
    explicit_legacy = model_dependencies(blueprint, "dwd_orders", include_impact=False)
    detailed = model_dependencies(blueprint, "dwd_orders", include_impact=True)

    assert legacy == explicit_legacy
    assert set(legacy) == {"table", "upstream", "downstream", "unresolved"}
    assert set(detailed) == {
        *legacy, "edges", "review_order", "blocked", "cycles",
        "unresolved_references", "analysis",
    }
    for key in ("table", "upstream", "unresolved"):
        assert detailed[key] == legacy[key]
    assert [
        {key: value for key, value in item.items() if key not in {"path", "direct"}}
        for item in detailed["downstream"]
    ] == legacy["downstream"]
    assert blueprint == original

    with pytest.raises(TypeError):
        model_dependencies(blueprint, "dwd_orders", True)


def test_branching_and_merging_impact_reports_shortest_paths_and_topological_order():
    result = model_dependencies(_branching_blueprint(), "dwd_orders", include_impact=True)

    assert result["downstream"] == [
        {
            "name": "ads_summary", "layer": "ADS", "source": "dwd_orders",
            "distance": 1, "path": ["dwd_orders", "ads_summary"], "direct": True,
        },
        {
            "name": "dws_daily", "layer": "DWS", "source": "dwd_orders",
            "distance": 1, "path": ["dwd_orders", "dws_daily"], "direct": True,
        },
        {
            "name": "dws_region", "layer": "DWS", "source": "dwd_orders",
            "distance": 1, "path": ["dwd_orders", "dws_region"], "direct": True,
        },
        {
            "name": "ads_report", "layer": "ADS", "source": "ads_summary",
            "distance": 2, "path": ["dwd_orders", "ads_summary", "ads_report"],
            "direct": False,
        },
    ]
    assert result["review_order"] == [
        "dwd_orders", "dws_daily", "dws_region", "ads_summary", "ads_report",
    ]
    assert {
        (edge["source"], edge["target"], edge["via"])
        for edge in result["edges"]
    } == {
        ("ods_orders", "dwd_orders", "source"),
        ("dwd_orders", "dws_daily", "source"),
        ("dwd_orders", "dws_region", "source"),
        ("dwd_orders", "ads_summary", "source"),
        ("dws_daily", "ads_summary", "depends_on"),
        ("dws_region", "ads_summary", "depends_on"),
        ("dws_region", "ads_report", "depends_on"),
        ("ads_summary", "ads_report", "source"),
    }
    positions = {name: position for position, name in enumerate(result["review_order"])}
    assert all(positions[edge["source"]] < positions[edge["target"]]
               for edge in result["edges"]
               if edge["source"] in positions and edge["target"] in positions)
    assert result["cycles"] == []
    assert result["blocked"] == []
    assert result["analysis"]["level"] == "model"
    assert result["analysis"]["complete"] is True


def test_impact_retains_shared_upstream_evidence_without_expanding_review_scope():
    blueprint = {
        "tables": [
            {"name": "orders"},
            {"name": "calendar"},
            {"name": "summary", "source": "orders", "depends_on": ["calendar"]},
        ],
    }

    result = model_dependencies(blueprint, "orders", include_impact=True)

    assert result["upstream"] == []
    assert [item["name"] for item in result["downstream"]] == ["summary"]
    assert result["downstream"][0]["path"] == ["orders", "summary"]
    assert result["review_order"] == ["orders", "summary"]
    assert result["edges"] == [
        {"source": "calendar", "target": "summary", "via": "depends_on"},
        {"source": "orders", "target": "summary", "via": "source"},
    ]
    assert result["analysis"]["complete"] is True


def test_impact_order_and_paths_are_independent_of_definition_and_reference_order():
    blueprint = _branching_blueprint()
    reordered = deepcopy(blueprint)
    reordered["tables"].reverse()
    for table in reordered["tables"]:
        if "depends_on" in table:
            table["depends_on"].reverse()

    assert model_dependencies(blueprint, "dwd_orders", include_impact=True) == (
        model_dependencies(reordered, "dwd_orders", include_impact=True)
    )


@pytest.mark.parametrize("depends_on", [["base"], ["base", "base"]])
def test_source_and_depends_on_preserve_distinct_evidence_without_duplicate_models(depends_on):
    blueprint = {
        "tables": [
            {"name": "base"},
            {"name": "child", "source": "base", "depends_on": depends_on},
            {"name": "leaf", "source": "child"},
        ],
    }

    result = model_dependencies(blueprint, "base", include_impact=True)

    assert [(item["name"], item["distance"]) for item in result["downstream"]] == [
        ("child", 1), ("leaf", 2),
    ]
    assert result["edges"] == [
        {"source": "base", "target": "child", "via": "depends_on"},
        {"source": "base", "target": "child", "via": "source"},
        {"source": "child", "target": "leaf", "via": "source"},
    ]
    assert result["review_order"] == ["base", "child", "leaf"]
    assert [item["name"] for item in model_dependencies(blueprint, "child")["upstream"]] == [
        "base",
    ]


@pytest.mark.parametrize("external_source", ["raw_input", "missing_external_input"])
def test_ods_source_is_external_but_explicit_depends_on_is_a_model_reference(external_source):
    blueprint = {
        "tables": [
            {"name": "raw_input"},
            {"name": "dependency"},
            {"name": "ods_feed", "layer": "ODS", "source": external_source,
             "depends_on": ["dependency"]},
            {"name": "consumer", "source": "ods_feed"},
        ],
    }

    result = model_dependencies(blueprint, "ods_feed", include_impact=True)

    assert [item["name"] for item in result["upstream"]] == ["dependency"]
    assert [item["name"] for item in result["downstream"]] == ["consumer"]
    assert result["edges"] == [
        {"source": "dependency", "target": "ods_feed", "via": "depends_on"},
        {"source": "ods_feed", "target": "consumer", "via": "source"},
    ]
    assert result["unresolved"] == []
    assert result["unresolved_references"] == []
    assert result["analysis"]["complete"] is True


def test_impact_reports_catalog_unresolved_references_separately_from_related_scope():
    blueprint = {
        "tables": [
            {"name": "unrelated", "source": "missing_unrelated"},
            {"name": "selected", "source": "ancestor",
             "depends_on": ["missing_selected", "missing_selected"]},
            {"name": "child", "source": "selected", "depends_on": ["missing_child"]},
            {"name": "ancestor", "source": "missing_ancestor"},
            {"name": "isolated"},
        ],
    }

    result = model_dependencies(blueprint, "selected", include_impact=True)

    assert result["unresolved_references"] == [
        {"table": "ancestor", "source": "missing_ancestor",
         "reason": "unknown_source_table", "via": "source"},
        {"table": "child", "source": "missing_child",
         "reason": "unknown_source_table", "via": "depends_on"},
        {"table": "selected", "source": "missing_selected",
         "reason": "unknown_source_table", "via": "depends_on"},
        {"table": "unrelated", "source": "missing_unrelated",
         "reason": "unknown_source_table", "via": "source"},
    ]
    assert result["unresolved"] == [
        {key: value for key, value in item.items() if key != "via"}
        for item in result["unresolved_references"][:3]
    ]
    assert model_dependencies(blueprint, "selected")["unresolved"] == result["unresolved"]
    assert result["analysis"]["complete"] is False
    assert result["analysis"]["in_scope_unresolved"] == 3
    assert result["analysis"]["out_of_scope_unresolved"] == 1
    assert all(not edge["source"].startswith("missing_") for edge in result["edges"])

    isolated = model_dependencies(blueprint, "isolated", include_impact=True)

    assert isolated["upstream"] == []
    assert isolated["downstream"] == []
    assert isolated["edges"] == []
    assert isolated["review_order"] == ["isolated"]
    assert isolated["blocked"] == []
    assert isolated["cycles"] == []
    assert isolated["unresolved"] == []
    assert isolated["unresolved_references"] == result["unresolved_references"]
    assert isolated["analysis"]["complete"] is False
    assert isolated["analysis"]["in_scope_unresolved"] == 0
    assert isolated["analysis"]["out_of_scope_unresolved"] == 4


def test_self_cycle_is_reported_and_blocks_its_downstream_without_repeating_the_selection():
    blueprint = {
        "tables": [
            {"name": "loop", "source": "loop"},
            {"name": "consumer", "source": "loop"},
            {"name": "isolated"},
        ],
    }

    result = model_dependencies(blueprint, "loop", include_impact=True)

    assert result["upstream"] == []
    assert result["downstream"] == [{
        "name": "consumer", "layer": None, "source": "loop", "distance": 1,
        "path": ["loop", "consumer"], "direct": True,
    }]
    assert result["cycles"] == [["loop", "loop"]]
    assert result["blocked"] == ["consumer", "loop"]
    assert result["review_order"] == []
    assert result["analysis"]["complete"] is False


@pytest.mark.parametrize(
    ("selected", "review_order"),
    [("root", ["root", "safe"]), ("report", [])],
)
def test_scc_cycles_block_all_members_and_descendants_but_not_acyclic_ancestors(
    selected, review_order,
):
    blueprint = {
        "tables": [
            {"name": "root"},
            {"name": "safe", "source": "root"},
            {"name": "cycle_a", "depends_on": ["root", "cycle_b", "cycle_c"]},
            {"name": "cycle_b", "source": "cycle_a"},
            {"name": "cycle_c", "source": "cycle_a"},
            {"name": "report", "source": "cycle_c"},
            {"name": "tail", "source": "report"},
            {"name": "unrelated_a", "source": "unrelated_b"},
            {"name": "unrelated_b", "source": "unrelated_a"},
        ],
    }

    result = model_dependencies(blueprint, selected, include_impact=True)

    assert result["cycles"] == [["cycle_a", "cycle_b", "cycle_a"]]
    assert result["blocked"] == ["cycle_a", "cycle_b", "cycle_c", "report", "tail"]
    assert result["review_order"] == review_order
    assert result["analysis"]["complete"] is False
    assert selected not in {item["name"] for item in result["upstream"] + result["downstream"]}
    known_edges = {(edge["source"], edge["target"]) for edge in result["edges"]}
    assert all(
        (source, target) in known_edges
        for path in result["cycles"]
        for source, target in zip(path, path[1:])
    )


@pytest.mark.parametrize("include_impact", [False, True])
@pytest.mark.parametrize(
    "depends_on",
    [None, "base", {}, ("base",), [None], [1], [False], [""], ["  "], [["base"]]],
)
def test_invalid_depends_on_metadata_is_rejected(depends_on, include_impact):
    blueprint = {
        "tables": [
            {"name": "base"},
            {"name": "child", "depends_on": depends_on},
        ],
    }

    with pytest.raises(ValueError, match="depends_on"):
        model_dependencies(blueprint, "base", include_impact=include_impact)
