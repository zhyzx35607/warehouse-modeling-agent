"""未引用模型清理候选清单的命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .unused_models import find_unused_models


class ChineseArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"错误：命令行参数无效：{message}\n")


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="根据当前蓝图 source 依赖，列出零下游引用的模型清理候选。",
        epilog=(
            "示例：warehouse-model-unused-models blueprint.json；"
            "目录模式会按文件名顺序合并顶层 JSON 文件"
        ),
        formatter_class=ChineseHelpFormatter,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument(
        "model_path",
        type=Path,
        metavar="MODEL_PATH",
        help="单个蓝图 JSON 文件，或包含蓝图 JSON 文件的目录",
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="PATH",
        help="将清单写入指定文件；省略时写到标准输出",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="输出 JSON；省略时输出简体中文 Markdown 清单",
    )
    return parser


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _read_blueprints(path: Path) -> tuple[dict[str, Any], dict[str, str], list[Path]]:
    if not path.exists():
        raise ValueError(f"路径不存在：{path}")
    if path.is_dir():
        files = sorted(path.glob("*.json"), key=lambda item: item.name)
        if not files:
            raise ValueError(f"目录中没有顶层 JSON 文件：{path}")
    elif path.is_file():
        files = [path]
    else:
        raise ValueError(f"路径既不是文件也不是目录：{path}")

    tables: list[Any] = []
    model_paths: dict[str, str] = {}
    for blueprint_path in files:
        blueprint = _read_json(blueprint_path)
        if not isinstance(blueprint, dict) or not isinstance(blueprint.get("tables"), list):
            raise ValueError(f"蓝图必须包含 tables 数组：{blueprint_path}")
        for table in blueprint["tables"]:
            tables.append(table)
            if not isinstance(table, dict):
                continue
            name = table.get("name")
            model_path = table.get("path")
            if isinstance(name, str):
                if isinstance(model_path, str) and model_path.strip():
                    model_paths[name] = model_path
                else:
                    model_paths[name] = str(blueprint_path)

    return {"tables": tables}, model_paths, files


def _markdown_cell(value: Any, missing: str = "—") -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        text = missing
    else:
        text = str(value)
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _render_upstream(upstream: Any) -> str:
    if not isinstance(upstream, list) or not upstream:
        return "无"
    entries: list[str] = []
    for item in upstream:
        if not isinstance(item, dict):
            continue
        name = _markdown_cell(item.get("name"), "未命名")
        distance = _markdown_cell(item.get("distance"), "未知")
        entries.append(f"{name}（{distance}）")
    return "；".join(entries) if entries else "无"


def _render_unresolved(unresolved: Any) -> str:
    if not isinstance(unresolved, list) or not unresolved:
        return "无"
    entries: list[str] = []
    for item in unresolved:
        if not isinstance(item, dict):
            continue
        source = _markdown_cell(item.get("source"), "未命名")
        reason = _markdown_cell(item.get("reason"), "原因未知")
        entries.append(f"{source}（{reason}）")
    return "；".join(entries) if entries else "无"


def _render_markdown(candidates: list[dict[str, Any]]) -> str:
    if not candidates:
        return "未发现未引用模型。"

    lines = [
        "# 未引用模型清理候选清单",
        "",
        "判定依据：当前蓝图的 source 依赖中零下游引用。此清单仅供审查，不会自动删除或修改模型。",
        "",
        "| 名称 | 路径 | 层级 / 来源 | 上游链路距离 | 未解析来源 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for candidate in candidates:
        name = _markdown_cell(candidate.get("name"), "未命名")
        path = _markdown_cell(candidate.get("path"))
        layer = _markdown_cell(candidate.get("layer"))
        source = _markdown_cell(candidate.get("source"))
        lines.append(
            "| "
            + " | ".join(
                (
                    name,
                    path,
                    f"{layer} / {source}",
                    _render_upstream(candidate.get("upstream")),
                    _render_unresolved(candidate.get("unresolved")),
                )
            )
            + " |"
        )
    return "\n".join(lines)


def _same_path(first: Path, second: Path) -> bool:
    return first.resolve() == second.resolve()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        blueprint, model_paths, input_files = _read_blueprints(args.model_path)
        if args.output is not None and any(
            _same_path(args.output, input_file) for input_file in input_files
        ):
            raise ValueError("输出文件不能覆盖输入蓝图 JSON")

        candidates = find_unused_models(blueprint, model_paths)
        if args.json:
            content = json.dumps(candidates, ensure_ascii=False, indent=2)
        else:
            content = _render_markdown(candidates)

        if args.output is None:
            sys.stdout.write(content + "\n")
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(content + "\n", encoding="utf-8", newline="")
            print(f"已导出到：{args.output.resolve()}")
    except json.JSONDecodeError as exc:
        print(
            f"错误：JSON 格式无效（第 {exc.lineno} 行，第 {exc.colno} 列）：{exc.msg}",
            file=sys.stderr,
        )
        return 2
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
