from types import MappingProxyType

from warehouse_demo.unused_models import find_unused_models


def test_finds_terminal_and_independent_models_with_dependency_details():
    blueprint = {
        "tables": [
            {"name": "ods_orders", "layer": "ODS", "source": "orders"},
            {"name": "dwd_orders", "layer": "DWD", "source": "ods_orders"},
            {"name": "ads_orders", "layer": "ADS", "source": "dwd_orders"},
            {"name": "standalone", "layer": "DWD", "source": "external_standalone"},
        ],
        "relationships": [{
            "source_table": "standalone",
            "source_column": "id",
            "target_table": "dwd_orders",
            "target_column": "id",
        }],
    }

    result = find_unused_models(blueprint, MappingProxyType({"ads_orders": "models/ads_orders.sql"}))

    assert result == [
        {
            "name": "ads_orders",
            "path": "models/ads_orders.sql",
            "layer": "ADS",
            "source": "dwd_orders",
            "upstream": [
                {"name": "dwd_orders", "layer": "DWD", "source": "ods_orders", "distance": 1},
                {"name": "ods_orders", "layer": "ODS", "source": "orders", "distance": 2},
            ],
            "unresolved": [],
        },
        {
            "name": "standalone",
            "path": "",
            "layer": "DWD",
            "source": "external_standalone",
            "upstream": [],
            "unresolved": [{
                "table": "standalone",
                "source": "external_standalone",
                "reason": "unknown_source_table",
            }],
        },
    ]


def test_models_with_downstream_consumers_are_not_candidates():
    blueprint = {
        "tables": [
            {"name": "source", "layer": "DWD", "source": None},
            {"name": "consumer", "layer": "ADS", "source": "source"},
        ]
    }

    result = find_unused_models(blueprint)

    assert [model["name"] for model in result] == ["consumer"]


def test_cycle_has_no_unused_candidates():
    blueprint = {
        "tables": [
            {"name": "first", "layer": "DWD", "source": "second"},
            {"name": "second", "layer": "DWS", "source": "first"},
        ]
    }

    assert find_unused_models(blueprint) == []
