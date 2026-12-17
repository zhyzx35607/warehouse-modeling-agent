"""Read-only model dependencies derived from reviewed table source reads."""

from collections import deque


def model_dependencies(blueprint, table_name):
    """Return the selected model table and its transitive dependencies."""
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
    unresolved_sources = {}
    for name, table in tables.items():
        source = table.get("source")
        if source is None:
            continue
        if not isinstance(source, str) or not source.strip():
            raise ValueError("来源表名必须是非空文本")
        if table.get("layer") == "ODS":
            continue
        if source not in tables:
            unresolved_sources[name] = {
                "table": name,
                "source": source,
                "reason": "unknown_source_table",
            }
            continue
        downstream_edges[source].add(name)
        upstream_edges[name].add(source)

    def reachable(adjacency):
        distances = {table_name: 0}
        queue = deque([table_name])
        while queue:
            current = queue.popleft()
            for neighbor in adjacency[current]:
                if neighbor in distances:
                    continue
                distances[neighbor] = distances[current] + 1
                queue.append(neighbor)
        distances.pop(table_name)
        return [
            {
                "name": name,
                "layer": tables[name].get("layer"),
                "source": tables[name].get("source"),
                "distance": distance,
            }
            for name, distance in sorted(distances.items(), key=lambda item: (item[1], item[0]))
        ]

    selected = tables[table_name]
    upstream = reachable(upstream_edges)
    downstream = reachable(downstream_edges)
    related_tables = {table_name}
    related_tables.update(item["name"] for item in upstream)
    related_tables.update(item["name"] for item in downstream)
    return {
        "table": {
            "name": table_name,
            "layer": selected.get("layer"),
            "source": selected.get("source"),
        },
        "upstream": upstream,
        "downstream": downstream,
        "unresolved": [
            unresolved_sources[name]
            for name in sorted(related_tables & unresolved_sources.keys())
        ],
    }
