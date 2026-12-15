from pathlib import Path
import sys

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
from warehouse_demo.column_lineage import trace_impact


def test_impact_keeps_shortest_path_with_lexical_tie_breaking():
    nodes = [
        LineageNode("source", NodeKind.SOURCE_FIELD, "customer_id", "integer"),
        LineageNode("long_a", NodeKind.TRANSFORMATION, "long_a"),
        LineageNode("long_b", NodeKind.TRANSFORMATION, "long_b"),
        LineageNode("short_b", NodeKind.TRANSFORMATION, "short_b"),
        LineageNode("short_a", NodeKind.TRANSFORMATION, "short_a"),
        LineageNode("model", NodeKind.OUTPUT, "customer_model", asset=Asset("customer_model")),
    ]
    edges = [
        ("source", "long_a"),
        ("long_a", "long_b"),
        ("long_b", "model"),
        ("source", "short_b"),
        ("short_b", "model"),
        ("source", "short_a"),
        ("short_a", "model"),
    ]
    change = Change("source", ChangeKind.REMOVED)

    first = plan_impact(LineageGraph.build(nodes, edges), [change])
    second = plan_impact(LineageGraph.build(reversed(nodes), reversed(edges)), [change])

    assert len(first) == 1
    assert first[0].path == ("source", "short_a", "model")
    assert second == first


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (Change("transform", ChangeKind.REMOVED), "not a source field"),
        (Change("source", ChangeKind.RENAMED), "requires new_name"),
        (Change("source", ChangeKind.TYPE_INCOMPATIBLE), "requires new_type"),
    ],
)
def test_impact_rejects_invalid_change_targets_or_missing_details(change, message):
    graph = LineageGraph.build(
        [
            LineageNode("source", NodeKind.SOURCE_FIELD, "customer_id", "integer"),
            LineageNode("transform", NodeKind.TRANSFORMATION, "transform"),
        ],
        [("source", "transform")],
    )

    with pytest.raises(ValueError, match=message):
        plan_impact(graph, [change])


def test_impact_rejects_negative_max_depth():
    graph = LineageGraph.build(
        [LineageNode("source", NodeKind.SOURCE_FIELD, "customer_id", "integer")],
        [],
    )

    with pytest.raises(ValueError, match="max_depth must be non-negative"):
        plan_impact(graph, [], max_depth=-1)


def test_trace_impact_returns_shortest_field_paths_and_reachable_cycle_edges():
    graph = [
        {"source": "source.id", "target": "model.b", "formula": "id"},
        {"source": "source.id", "target": "model.a", "formula": "id"},
        {"source": "model.a", "target": "model.total", "formula": "SUM(a)"},
        {"source": "model.b", "target": "model.total", "formula": "SUM(b)"},
        {"source": "model.total", "target": "model.a", "formula": "cycle"},
        {"source": "unreachable.a", "target": "unreachable.b", "formula": "x"},
        {"source": "unreachable.b", "target": "unreachable.a", "formula": "y"},
    ]

    result = trace_impact(graph, "source.id")

    assert [reference["location"] for reference in result["references"]] == [
        "model.a", "model.b", "model.total"
    ]
    assert result["references"][2]["path"] == [
        "source.id", "model.a", "model.total"
    ]
    assert result["references"][2]["formula"] == "SUM(a)"
    assert result["cycle"] is True
    assert result["cycle_edges"] == [{"source": "model.total", "target": "model.a"}]


def test_trace_impact_empty_source_has_no_references_or_cycles():
    assert trace_impact([], "source.missing") == {
        "references": [], "cycle": False, "cycle_edges": []
    }
