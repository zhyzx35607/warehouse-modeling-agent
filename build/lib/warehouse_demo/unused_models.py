"""Read-only discovery of models with no downstream model consumers."""

from collections.abc import Mapping

from warehouse_demo.model_dependencies import model_dependencies


def find_unused_models(blueprint, model_paths=None):
    """Return models that are not used as a source by any other model."""
    if not isinstance(blueprint, dict) or not isinstance(blueprint.get("tables"), list):
        raise ValueError("模型必须包含 tables 列表")
    if model_paths is None:
        model_paths = {}
    elif not isinstance(model_paths, Mapping):
        raise TypeError("模型路径必须是映射")

    unused = []
    for table in blueprint["tables"]:
        name = table.get("name") if isinstance(table, dict) else None
        dependencies = model_dependencies(blueprint, name)
        if dependencies["downstream"]:
            continue

        model = dependencies["table"]
        unused.append({
            "name": model["name"],
            "path": model_paths.get(model["name"], ""),
            "layer": model["layer"],
            "source": model["source"],
            "upstream": dependencies["upstream"],
            "unresolved": dependencies["unresolved"],
        })
    return unused
