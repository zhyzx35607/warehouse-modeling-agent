from warehouse_demo.model_version_diff import compare_model_versions


def model(*tables, relationships=()):
    return {"tables": list(tables), "relationships": list(relationships)}


def downstream_names(impact, side):
    return [item["name"] for item in impact[side]]


def test_unchanged_versions_preserve_base_schema_and_have_no_impacts():
    snapshot = model(
        {"name": "orders", "layer": "DWD", "columns": [{"name": "id"}]},
        {"name": "daily_orders", "layer": "DWS", "source": "orders"},
    )

    report = compare_model_versions(snapshot, snapshot)

    assert report["tables"] == []
    assert report["fields"] == []
    assert report["field_contracts"] == []
    assert report["relationships"] == []
    assert report["summary"]["total"] == 0
    assert report["dependencies"] == []
    assert report["downstream_impacts"] == []


def test_deleted_table_reports_its_old_downstream_impact():
    before = model(
        {"name": "base", "layer": "DWD"},
        {"name": "middle", "layer": "DWS", "source": "base"},
        {"name": "top", "layer": "ADS", "source": "middle"},
    )
    after = model(
        {"name": "middle", "layer": "DWS"},
        {"name": "top", "layer": "ADS", "source": "middle"},
    )

    report = compare_model_versions(before, after)

    assert report["dependencies"] == [
        {"table": "middle", "before": "base", "after": None}
    ]
    impact = next(item for item in report["downstream_impacts"] if item["table"] == "base")
    assert downstream_names(impact, "before") == ["middle", "top"]
    assert impact["after"] == []
    assert impact["unresolved"] == {"before": [], "after": []}


def test_source_changes_query_each_version_graph_independently():
    before = model(
        {"name": "old_root", "layer": "ODS"},
        {"name": "new_root", "layer": "ODS"},
        {"name": "child", "layer": "DWD", "source": "old_root"},
        {"name": "leaf", "layer": "DWS", "source": "child"},
    )
    after = model(
        {"name": "old_root", "layer": "ODS"},
        {"name": "new_root", "layer": "ODS"},
        {"name": "child", "layer": "DWD", "source": "new_root"},
        {"name": "leaf", "layer": "DWS", "source": "child"},
    )

    report = compare_model_versions(before, after)

    assert report["dependencies"] == [
        {"table": "child", "before": "old_root", "after": "new_root"}
    ]
    impacts = {item["table"]: item for item in report["downstream_impacts"]}
    assert downstream_names(impacts["old_root"], "before") == ["child", "leaf"]
    assert impacts["old_root"]["after"] == []
    assert impacts["new_root"]["before"] == []
    assert downstream_names(impacts["new_root"], "after") == ["child", "leaf"]
    assert downstream_names(impacts["child"], "before") == ["leaf"]
    assert downstream_names(impacts["child"], "after") == ["leaf"]


def test_ods_sources_are_external_and_do_not_become_dependencies():
    before = model(
        {"name": "ods_orders", "layer": "ODS", "source": "orders_v1"},
        {"name": "dwd_orders", "layer": "DWD", "source": "ods_orders"},
    )
    after = model(
        {"name": "ods_orders", "layer": "ODS", "source": "orders_v2"},
        {"name": "dwd_orders", "layer": "DWD", "source": "ods_orders"},
    )

    report = compare_model_versions(before, after)

    assert report["dependencies"] == []


def test_cycles_terminate_and_unresolved_sources_are_reported_per_version():
    before = model(
        {
            "name": "a",
            "layer": "DWD",
            "source": "b",
            "columns": [{"name": "id", "type": "INTEGER"}],
        },
        {"name": "b", "layer": "DWS", "source": "a"},
        {"name": "c", "layer": "ADS", "source": "missing_old"},
    )
    after = model(
        {
            "name": "a",
            "layer": "DWD",
            "source": "b",
            "columns": [{"name": "id", "type": "BIGINT"}],
        },
        {"name": "b", "layer": "DWS", "source": "a"},
        {"name": "c", "layer": "ADS", "source": "missing_new"},
    )

    report = compare_model_versions(before, after)

    impacts = {item["table"]: item for item in report["downstream_impacts"]}
    assert downstream_names(impacts["a"], "before") == ["b"]
    assert downstream_names(impacts["a"], "after") == ["b"]
    assert impacts["c"]["unresolved"] == {
        "before": [{
            "table": "c",
            "source": "missing_old",
            "reason": "unknown_source_table",
        }],
        "after": [{
            "table": "c",
            "source": "missing_new",
            "reason": "unknown_source_table",
        }],
    }


def test_relationship_endpoint_changes_include_old_and_new_tables():
    before = model(
        {"name": "left", "layer": "DWD"},
        {"name": "right", "layer": "DWD"},
        relationships=[{
            "name": "join",
            "source_table": "left",
            "source_columns": ["id"],
            "target_table": "right",
            "target_columns": ["id"],
        }],
    )
    after = model(
        {"name": "left", "layer": "DWD"},
        {"name": "right", "layer": "DWD"},
        {"name": "other", "layer": "DIM"},
        relationships=[{
            "name": "join",
            "source_table": "left",
            "source_columns": ["id"],
            "target_table": "other",
            "target_columns": ["id"],
        }],
    )

    report = compare_model_versions(before, after)

    assert {item["table"] for item in report["downstream_impacts"]} == {
        "left",
        "other",
        "right",
    }
    impacts = {item["table"]: item for item in report["downstream_impacts"]}
    assert impacts["right"]["before"] == []
    assert impacts["right"]["after"] == []
    assert impacts["other"]["before"] == []
    assert impacts["other"]["after"] == []
