"""Read-only model dependencies derived from reviewed table source reads."""

from __future__ import annotations

import heapq
from collections import deque


def model_dependencies(blueprint, table_name, *, include_impact=False):
    """Return model-level dependency information for one table.

    The default result intentionally keeps the historical four-key shape.  When
    ``include_impact`` is true, the result also includes dependency evidence,
    shortest downstream paths, cycle diagnostics, and a topological review
    order.  No SQL is executed and the blueprint is never modified.
    """
    if not isinstance(blueprint, dict) or not isinstance(blueprint.get("tables"), list):
        raise ValueError("模型必须包含 tables 列表")
    if not isinstance(table_name, str) or not table_name.strip():
        raise ValueError("所选模型表名必须是非空文本")

    tables = {}
    for table in blueprint["tables"]:
        if not isinstance(table, dict):
            raise ValueError("模型表必须是对象")
        name = table.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("模型表名必须是非空文本")
        if name in tables:
            raise ValueError("模型表名不能重复")
        tables[name] = table

    if table_name not in tables:
        raise ValueError(f"模型表不存在：{table_name}")

    downstream_edges = {name: set() for name in tables}
    upstream_edges = {name: set() for name in tables}
    edge_evidence = []
    unresolved_references = []
    seen_references = set()

    def add_reference(source, target, via):
        reference = (source, target, via)
        if reference in seen_references:
            return
        seen_references.add(reference)
        if source not in tables:
            unresolved_references.append(
                {
                    "table": target,
                    "source": source,
                    "reason": "unknown_source_table",
                    "via": via,
                }
            )
            return
        downstream_edges[source].add(target)
        upstream_edges[target].add(source)
        edge_evidence.append(
            {
                "source": source,
                "target": target,
                "via": via,
            }
        )

    for name, table in tables.items():
        source = table.get("source")
        if source is None:
            source_is_valid = True
        else:
            source_is_valid = isinstance(source, str) and bool(source.strip())
        if not source_is_valid:
            raise ValueError("来源表名必须是非空文本")

        depends_on = table.get("depends_on", [])
        if not isinstance(depends_on, list):
            raise ValueError(f"模型 {name} 的 depends_on 必须是列表")
        if any(
            not isinstance(dependency, str) or not dependency.strip()
            for dependency in depends_on
        ):
            raise ValueError(f"模型 {name} 的 depends_on 必须包含非空文本")

        if source is not None and table.get("layer") != "ODS":
            add_reference(source, name, "source")
        for dependency in depends_on:
            add_reference(dependency, name, "depends_on")

    def reachable_paths(adjacency):
        distances = {table_name: 0}
        paths = {table_name: [table_name]}
        queue = deque([table_name])
        while queue:
            current = queue.popleft()
            for neighbor in sorted(adjacency[current]):
                if neighbor in distances:
                    continue
                distances[neighbor] = distances[current] + 1
                paths[neighbor] = paths[current] + [neighbor]
                queue.append(neighbor)
        distances.pop(table_name)
        paths.pop(table_name)
        entries = [
            {
                "name": name,
                "layer": tables[name].get("layer"),
                "source": tables[name].get("source"),
                "distance": distance,
            }
            for name, distance in sorted(
                distances.items(), key=lambda item: (item[1], item[0])
            )
        ]
        return entries, paths

    selected = tables[table_name]
    upstream, _ = reachable_paths(upstream_edges)
    downstream, downstream_paths = reachable_paths(downstream_edges)
    related_tables = {table_name}
    related_tables.update(item["name"] for item in upstream)
    related_tables.update(item["name"] for item in downstream)
    unresolved_references = sorted(
        unresolved_references,
        key=lambda item: (item["table"], item["source"], item["reason"], item["via"]),
    )
    unresolved = [
        {
            "table": item["table"],
            "source": item["source"],
            "reason": item["reason"],
        }
        for item in unresolved_references
        if item["table"] in related_tables
    ]
    result = {
        "table": {
            "name": table_name,
            "layer": selected.get("layer"),
            "source": selected.get("source"),
        },
        "upstream": upstream,
        "downstream": downstream,
        "unresolved": unresolved,
    }
    if not include_impact:
        return result

    result["downstream"] = [
        {
            **item,
            "path": downstream_paths[item["name"]],
            "direct": item["distance"] == 1,
        }
        for item in downstream
    ]

    relevant_edges = sorted(
        (
            edge
            for edge in edge_evidence
            if edge["target"] in related_tables
        ),
        key=lambda edge: (edge["source"], edge["target"], edge["via"]),
    )

    def strongly_connected_components(adjacency):
        index = 0
        indices = {}
        lowlinks = {}
        stack = []
        on_stack = set()
        components = []

        def visit(node):
            nonlocal index
            indices[node] = index
            lowlinks[node] = index
            index += 1
            stack.append(node)
            on_stack.add(node)
            for neighbor in sorted(adjacency[node]):
                if neighbor not in related_tables:
                    continue
                if neighbor not in indices:
                    visit(neighbor)
                    lowlinks[node] = min(lowlinks[node], lowlinks[neighbor])
                elif neighbor in on_stack:
                    lowlinks[node] = min(lowlinks[node], indices[neighbor])
            if lowlinks[node] != indices[node]:
                return
            component = []
            while True:
                neighbor = stack.pop()
                on_stack.remove(neighbor)
                component.append(neighbor)
                if neighbor == node:
                    break
            components.append(sorted(component))

        for node in sorted(related_tables):
            if node not in indices:
                visit(node)
        return components

    def cycle_path(component):
        component_set = set(component)
        start = min(component)
        if start in downstream_edges[start]:
            return [start, start]
        path = [start]
        visited = {start}

        def visit(node):
            for neighbor in sorted(downstream_edges[node]):
                if neighbor not in component_set:
                    continue
                if neighbor == start:
                    return path + [start]
                if neighbor in visited:
                    continue
                visited.add(neighbor)
                path.append(neighbor)
                found = visit(neighbor)
                if found:
                    return found
                path.pop()
            return None

        found = visit(start)
        return found or [*component, start]

    cycle_paths = [
        cycle_path(component)
        for component in strongly_connected_components(downstream_edges)
        if len(component) > 1
        or (component and component[0] in downstream_edges[component[0]])
    ]
    cycle_paths.sort()
    cycle_nodes = {
        name
        for path in cycle_paths
        for name in path[:-1]
    }

    blocked = set(cycle_nodes)
    queue = deque(sorted(cycle_nodes))
    while queue:
        current = queue.popleft()
        for neighbor in sorted(downstream_edges[current]):
            if neighbor in related_tables and neighbor not in blocked:
                blocked.add(neighbor)
                queue.append(neighbor)

    impact_tables = {table_name}
    impact_tables.update(item["name"] for item in downstream)
    review_nodes = impact_tables - blocked
    review_indegree = {name: 0 for name in review_nodes}
    for source in review_nodes:
        for target in downstream_edges[source]:
            if target in review_nodes:
                review_indegree[target] += 1
    ready = [name for name, degree in review_indegree.items() if degree == 0]
    heapq.heapify(ready)
    review_order = []
    while ready:
        current = heapq.heappop(ready)
        review_order.append(current)
        for neighbor in sorted(downstream_edges[current]):
            if neighbor not in review_indegree:
                continue
            review_indegree[neighbor] -= 1
            if review_indegree[neighbor] == 0:
                heapq.heappush(ready, neighbor)

    in_scope_unresolved = [
        item for item in unresolved_references if item["table"] in related_tables
    ]
    result.update(
        {
            "edges": relevant_edges,
            "review_order": review_order,
            "blocked": sorted(blocked),
            "cycles": cycle_paths,
            "unresolved_references": unresolved_references,
            "analysis": {
                "level": "model",
                "complete": not unresolved_references and not cycle_paths,
                "scope": "仅依据已解析的模型 source/depends_on 关系；不包含字段级血缘、SQL 执行或实际运行结果",
                "in_scope_unresolved": len(in_scope_unresolved),
                "out_of_scope_unresolved": len(unresolved_references)
                - len(in_scope_unresolved),
            },
        }
    )
    return result
