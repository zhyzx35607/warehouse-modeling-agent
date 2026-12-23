"""读取模型目录并保留模型定义来源与声明路径。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .model_version_diff_cli import _normalise_blueprint


def _input_files(path: Path) -> list[Path]:
    if path.is_dir():
        files = sorted(
            (candidate for candidate in path.glob("*.json") if candidate.is_file()),
            key=lambda candidate: candidate.name,
        )
        if not files:
            raise ValueError(f"模型目录中没有顶层 JSON 文件：{path}")
        return files
    if path.is_file():
        return [path]
    raise FileNotFoundError(f"模型路径不存在或不是文件/目录：{path}")


def read_model_catalog(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, str]], list[Path]]:
    """读取文件或目录中的模型蓝图，并返回模型定义来源映射。

    目录只读取顶层 JSON 文件，和版本比较 CLI 使用相同的蓝图规范化规则。
    ``model_path`` 是模型定义中声明的路径；没有声明时回退为包含它的 JSON 文件。
    ``definition_path`` 始终指向提供该模型定义的 JSON 文件。
    """

    files = _input_files(path)
    tables: list[Any] = []
    relationships: list[Any] = []
    provenance: dict[str, dict[str, str]] = {}
    for file_path in files:
        content = json.loads(file_path.read_text(encoding="utf-8-sig"))
        blueprint = _normalise_blueprint(content, file_path)
        tables.extend(blueprint["tables"])
        relationships.extend(blueprint["relationships"])
        for table in blueprint["tables"]:
            if not isinstance(table, Mapping):
                continue
            name = table.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            declared_path = table.get("path")
            model_path = (
                declared_path.strip()
                if isinstance(declared_path, str) and declared_path.strip()
                else str(file_path)
            )
            provenance[name] = {
                "model_path": model_path,
                "definition_path": str(file_path),
            }
    return {"tables": tables, "relationships": relationships}, provenance, files
