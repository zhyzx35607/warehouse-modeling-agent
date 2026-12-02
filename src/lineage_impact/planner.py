"""Typed, bounded lineage traversal and schema-change impact classification."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Iterable


class NodeKind(str, Enum):
    SOURCE_FIELD = "source_field"
    TRANSFORMATION = "transformation"
    OUTPUT = "output"
    REPORT = "report"


class ChangeKind(str, Enum):
    REMOVED = "removed"
    RENAMED = "renamed"
    TYPE_INCOMPATIBLE = "type_incompatible"


@dataclass(frozen=True, slots=True)
class Field:
    """Typed source-field value object for callers building schemas."""

    name: str
    data_type: str


@dataclass(frozen=True, slots=True)
class Asset:
    """A downstream model or report exposed in the impact result."""

    name: str
    kind: NodeKind = NodeKind.OUTPUT


@dataclass(frozen=True, slots=True)
class LineageNode:
    id: str
    kind: NodeKind
    name: str
    data_type: str | None = None
    asset: Asset | None = None


@dataclass(frozen=True, slots=True)
class Change:
    field_id: str
    kind: ChangeKind
    old_name: str | None = None
    new_name: str | None = None
    old_type: str | None = None
    new_type: str | None = None


@dataclass(frozen=True, slots=True)
class Impact:
    asset: Asset
    severity: str
    change: ChangeKind
    path: tuple[str, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class LineageGraph:
    nodes: dict[str, LineageNode]
    edges: dict[str, tuple[str, ...]]

    @classmethod
    def build(
        cls,
        nodes: Iterable[LineageNode],
        edges: Iterable[tuple[str, str]],
    ) -> "LineageGraph":
        node_map: dict[str, LineageNode] = {}
        for node in nodes:
            if not node.id or node.id in node_map:
                raise ValueError(f"empty or duplicate node id: {node.id!r}")
            if node.kind == NodeKind.SOURCE_FIELD and not node.data_type:
                raise ValueError(f"source field {node.id!r} requires a data type")
            if node.kind in (NodeKind.OUTPUT, NodeKind.REPORT) and node.asset is None:
                raise ValueError(f"output node {node.id!r} requires an asset")
            node_map[node.id] = node
        adjacency: dict[str, set[str]] = {node_id: set() for node_id in node_map}
        for source, target in edges:
            if source not in node_map or target not in node_map:
                raise ValueError(f"lineage edge references missing node: {source!r} -> {target!r}")
            adjacency[source].add(target)
        return cls(node_map, {key: tuple(sorted(value)) for key, value in adjacency.items()})


_SEVERITY = {
    ChangeKind.REMOVED: "critical",
    ChangeKind.RENAMED: "high",
    ChangeKind.TYPE_INCOMPATIBLE: "high",
}


def _validate_change(graph: LineageGraph, change: Change) -> LineageNode:
    node = graph.nodes.get(change.field_id)
    if node is None:
        raise ValueError(f"change references missing source field {change.field_id!r}")
    if node.kind != NodeKind.SOURCE_FIELD:
        raise ValueError(f"change target {change.field_id!r} is not a source field")
    if change.kind == ChangeKind.RENAMED and not change.new_name:
        raise ValueError("renamed change requires new_name")
    if change.kind == ChangeKind.TYPE_INCOMPATIBLE and not change.new_type:
        raise ValueError("type-incompatible change requires new_type")
    if change.kind == ChangeKind.REMOVED and change.old_name is None:
        object.__setattr__(change, "old_name", node.name)
    return node


def plan_impact(
    graph: LineageGraph,
    changes: Iterable[Change],
    *,
    max_depth: int = 64,
) -> list[Impact]:
    """Return shortest deterministic paths to impacted assets.

    A per-path visited set prevents cycles while allowing distinct branches to
    explain independent dependency paths. Repeated asset/change results retain
    the shortest path, with lexicographic tie-breaking.
    """
    if max_depth < 0:
        raise ValueError("max_depth must be non-negative")
    best: dict[tuple[str, ChangeKind], Impact] = {}
    for change in sorted(changes, key=lambda item: (item.field_id, item.kind.value)):
        source = _validate_change(graph, change)
        queue = deque([(source.id, (source.id,), frozenset((source.id,)))])
        while queue:
            node_id, path, visited = queue.popleft()
            node = graph.nodes[node_id]
            if node.asset is not None:
                explanation = _explanation(source, change, path)
                candidate = Impact(node.asset, _SEVERITY[change.kind], change.kind, path, explanation)
                key = (node.asset.name, change.kind)
                current = best.get(key)
                if current is None or (len(path), path) < (len(current.path), current.path):
                    best[key] = candidate
            if len(path) - 1 >= max_depth:
                continue
            for child in graph.edges[node_id]:
                if child not in visited:
                    queue.append((child, path + (child,), visited | {child}))
    return sorted(best.values(), key=lambda impact: (impact.asset.name, impact.change.value, impact.path))


def _explanation(source: LineageNode, change: Change, path: tuple[str, ...]) -> str:
    if change.kind == ChangeKind.REMOVED:
        detail = f"source field {source.name!r} was removed"
    elif change.kind == ChangeKind.RENAMED:
        old_name = change.old_name or source.name
        detail = f"source field {old_name!r} was renamed to {change.new_name!r}"
    else:
        old_type = change.old_type or source.data_type or "unknown"
        detail = f"source field {source.name!r} changed type from {old_type!r} to {change.new_type!r}"
    return f"{detail}; dependency path: {' -> '.join(path)}"
