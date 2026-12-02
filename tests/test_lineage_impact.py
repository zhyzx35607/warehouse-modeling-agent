import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lineage_impact import (
    Asset,
    Change,
    ChangeKind,
    LineageGraph,
    LineageNode,
    NodeKind,
    plan_impact,
)


def graph_fixture():
    nodes = [
        LineageNode("src.customer_id", NodeKind.SOURCE_FIELD, "customer_id", "integer"),
        LineageNode("clean", NodeKind.TRANSFORMATION, "clean_customers"),
        LineageNode("dim", NodeKind.OUTPUT, "dim_customer", asset=Asset("dim_customer")),
        LineageNode("report", NodeKind.REPORT, "customer_report", asset=Asset("customer_report", NodeKind.REPORT)),
        LineageNode("loop", NodeKind.TRANSFORMATION, "loop"),
    ]
    return LineageGraph.build(nodes, [
        ("src.customer_id", "clean"), ("clean", "dim"), ("clean", "report"),
        ("loop", "clean"), ("clean", "loop"),
    ])


def test_branching_cycles_and_change_classification():
    graph = graph_fixture()
    impact = plan_impact(graph, [Change("src.customer_id", ChangeKind.REMOVED)])
    assert [(item.asset.name, item.severity) for item in impact] == [
        ("customer_report", "critical"), ("dim_customer", "critical")
    ]
    assert impact[0].path == ("src.customer_id", "clean", "report")
    renamed = plan_impact(graph, [Change("src.customer_id", ChangeKind.RENAMED, new_name="client_id")])
    assert all("renamed to 'client_id'" in item.explanation for item in renamed)
    incompatible = plan_impact(graph, [Change("src.customer_id", ChangeKind.TYPE_INCOMPATIBLE, new_type="varchar")])
    assert all(item.severity == "high" for item in incompatible)


def test_depth_bound_and_missing_references():
    graph = graph_fixture()
    assert plan_impact(graph, [Change("src.customer_id", ChangeKind.REMOVED)], max_depth=1) == []
    with pytest.raises(ValueError, match="missing node"):
        LineageGraph.build([LineageNode("a", NodeKind.TRANSFORMATION, "a")], [("a", "missing")])
    with pytest.raises(ValueError, match="missing source field"):
        plan_impact(graph, [Change("missing", ChangeKind.REMOVED)])


def test_change_input_is_immutable_and_same_named_asset_kinds_are_distinct():
    nodes = [
        LineageNode("s.x", NodeKind.SOURCE_FIELD, "x", "int"),
        LineageNode("model", NodeKind.OUTPUT, "model", asset=Asset("shared")),
        LineageNode("report", NodeKind.REPORT, "report", asset=Asset("shared", NodeKind.REPORT)),
    ]
    graph = LineageGraph.build(nodes, [("s.x", "model"), ("s.x", "report")])
    change = Change("s.x", ChangeKind.REMOVED)
    impacts = plan_impact(graph, [change])
    assert change.old_name is None
    assert {(impact.asset.name, impact.asset.kind) for impact in impacts} == {
        ("shared", NodeKind.OUTPUT), ("shared", NodeKind.REPORT)
    }


def test_json_cli_reports_expected_output_paths(tmp_path):
    fixture = {
        "nodes": [
            {"id": "s.x", "kind": "source_field", "name": "x", "data_type": "int"},
            {"id": "t", "kind": "transformation", "name": "transform"},
            {"id": "m", "kind": "output", "name": "model", "asset": {"name": "model"}},
        ],
        "edges": [["s.x", "t"], ["t", "m"]],
        "changes": [{"field_id": "s.x", "kind": "removed"}],
    }
    input_path = tmp_path / "fixture.json"
    input_path.write_text(json.dumps(fixture), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "src.lineage_impact.cli", str(input_path)],
        check=True, capture_output=True, text=True,
    )
    output = json.loads(result.stdout)["impacted_assets"]
    assert output[0]["name"] == "model"
    assert output[0]["path"] == ["s.x", "t", "m"]
    assert output[0]["severity"] == "critical"
