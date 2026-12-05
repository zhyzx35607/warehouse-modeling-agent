"""Small persistent store for analyst-saved conversion funnel definitions."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4


def list_definitions(data_directory: Path) -> list[dict]:
    path = data_directory / "conversion-funnels" / "definitions.json"
    if not path.exists():
        return []
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("Saved funnel definitions could not be read") from exc
    return values if isinstance(values, list) else []


def save_definition(data_directory: Path, name: str, definition: dict) -> dict:
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        raise ValueError("Funnel name must be 1 to 120 characters")
    if not isinstance(definition, dict):
        raise ValueError("Funnel definition must be an object")
    if len(json.dumps(definition, ensure_ascii=False)) > 16_384:
        raise ValueError("Funnel definition is too large")
    saved = {"id": uuid4().hex, "name": name.strip(), "definition": definition}
    path = data_directory / "conversion-funnels" / "definitions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    definitions = list_definitions(data_directory)
    definitions = [item for item in definitions if item.get("name", "").casefold() != saved["name"].casefold()]
    definitions.append(saved)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(definitions, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return saved
