"""Command-line JSON interface for lineage impact planning."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .planner import (
    Asset,
    Change,
    ChangeKind,
    LineageGraph,
    LineageNode,
    NodeKind,
    plan_impact,
)


def report(document: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise TypeError("input document must be a JSON object")
    for key in ("nodes", "edges", "changes"):
        if not isinstance(document.get(key), list):
            raise TypeError(f"{key} must be a JSON array")
    nodes = [
        LineageNode(
            id=item["id"],
            kind=NodeKind(item["kind"]),
            name=item["name"],
            data_type=item.get("data_type"),
            asset=(Asset(item["asset"]["name"], NodeKind(item["asset"].get("kind", "output")))
                   if item.get("asset") else None),
        )
        for item in document["nodes"]
    ]
    graph = LineageGraph.build(nodes, ((edge[0], edge[1]) for edge in document["edges"]))
    changes = [
        Change(**{**change, "kind": ChangeKind(change["kind"])})
        for change in document["changes"]
    ]
    impacts = plan_impact(graph, changes, max_depth=document.get("max_depth", 64))
    serialized = [
        {
            "name": impact.asset.name,
            "kind": impact.asset.kind.value,
            "severity": impact.severity,
            "change": impact.change.value,
            "path": list(impact.path),
            "explanation": impact.explanation,
        }
        for impact in impacts
    ]
    return {
        "impacted_assets": [
            item for item in serialized if item["kind"] in (NodeKind.OUTPUT.value, NodeKind.REPORT.value)
        ]
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", default="-", help="JSON graph file, or stdin")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        print(json.dumps(report(json.loads(raw)), sort_keys=True, indent=2))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
