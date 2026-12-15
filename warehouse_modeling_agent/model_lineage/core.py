"""Read-only, standard-library Mermaid export for reviewed model blueprints."""


def _name(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}必须是非空文本")
    return value


def _column_names(relationship, side, declared):
    values = relationship.get(f"{side}_columns", [relationship.get(f"{side}_column")])
    if not isinstance(values, list) or not values:
        raise ValueError("关系字段必须是非空列表")
    names = [_name(value, "关系字段名") for value in values]
    if len(set(names)) != len(names):
        raise ValueError("关系字段不能重复")
    if declared is not None and not set(names) <= declared:
        raise ValueError("关系字段必须属于对应模型表")
    return names


def _label(value):
    special = set('#&"<>\\[]{}|`%;\n\r\t')
    return "".join(f"#{ord(char)};" if char in special else char for char in value)


def export_mermaid(blueprint):
    """Return a deterministic graph of source reads and reviewed key relations.

    Read dependencies point upstream to downstream. Key relationships retain
    the blueprint's source (referencing) to target (referenced) direction and
    use dashed edges. Composite keys produce one edge with paired columns.
    External inputs and model tables have distinct identities, including when
    an ODS input has the same name as a model table. No input is modified.
    """
    if not isinstance(blueprint, dict) or not isinstance(blueprint.get("tables"), list):
        raise ValueError("模型必须包含 tables 列表")
    tables = {}
    columns = {}
    for table in blueprint["tables"]:
        if not isinstance(table, dict):
            raise ValueError("模型表必须是对象")
        name = _name(table.get("name"), "模型表名")
        if name in tables:
            raise ValueError("模型表名不能重复")
        tables[name] = table
        columns[name] = None
        if "columns" in table:
            if not isinstance(table["columns"], list):
                raise ValueError("模型字段必须是列表")
            names = []
            for column in table["columns"]:
                if not isinstance(column, dict):
                    raise ValueError("模型字段必须是对象")
                names.append(_name(column.get("name"), "模型字段名"))
            if len(set(names)) != len(names):
                raise ValueError("模型字段名不能重复")
            columns[name] = set(names)

    nodes = {("model", name) for name in tables}
    edges = set()
    for name, table in tables.items():
        source = table.get("source")
        if source is None:
            continue
        source = _name(source, "来源表名")
        source_kind = "source" if table.get("layer") == "ODS" or source not in tables else "model"
        source_node = (source_kind, source)
        nodes.add(source_node)
        edges.add((source_node, ("model", name), "source", ()))

    relationships = blueprint.get("relationships", [])
    if not isinstance(relationships, list):
        raise ValueError("模型关系必须是列表")
    for relationship in relationships:
        if not isinstance(relationship, dict):
            raise ValueError("模型关系必须是对象")
        source = _name(relationship.get("source_table"), "关系来源表名")
        target = _name(relationship.get("target_table"), "关系目标表名")
        if source not in tables or target not in tables:
            raise ValueError("关系两端必须是模型中声明的表")
        source_columns = _column_names(relationship, "source", columns[source])
        target_columns = _column_names(relationship, "target", columns[target])
        if len(source_columns) != len(target_columns):
            raise ValueError("关系两端的字段数量必须一致")
        pairs = tuple(sorted(zip(source_columns, target_columns)))
        edges.add((("model", source), ("model", target), "foreign_key", pairs))

    node_ids = {node: f"n{index}" for index, node in enumerate(sorted(nodes))}
    lines = ["flowchart LR"]
    for (kind, name), node_id in node_ids.items():
        label = _label(name)
        if kind == "model" and columns[name]:
            label += "".join(f"<br/>{_label(column)}" for column in sorted(columns[name]))
        shape = f'[("{label}")]' if kind == "source" else f'["{label}"]'
        lines.append(f"  {node_id}{shape}")
    result_relationships = []
    for source, target, kind, pairs in sorted(edges):
        source_id, target_id = node_ids[source], node_ids[target]
        result_relationships.append({
            "source_id": source_id,
            "target_id": target_id,
            "source_table": source[1],
            "target_table": target[1],
            "kind": kind,
            "source_columns": [left for left, _ in pairs],
            "target_columns": [right for _, right in pairs],
        })
        if kind == "source":
            lines.append(f"  {source_id} --> {target_id}")
        else:
            label = _label("关联 " + ", ".join(f"{left} → {right}" for left, right in pairs))
            lines.append(f'  {source_id} -.->|"{label}"| {target_id}')
    return {
        "mermaid": "\n".join(lines) + "\n",
        "table_count": len(nodes),
        "relationship_count": len(edges),
        "relationships": result_relationships,
    }
