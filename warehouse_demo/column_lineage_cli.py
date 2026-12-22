"""本地仓库模型字段血缘命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .column_lineage import blueprint_lineage_details, trace_lineage


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


class ChineseArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"错误：命令行参数无效：{message}\n")


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="读取本地模型 JSON 文件或目录，查询指定字段的上游或下游血缘。",
        epilog=(
            "示例：warehouse-column-lineage --models ./models --model dwd_orders "
            "--field amount --direction upstream；使用 --json 输出 JSON 结果"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "--models",
        type=Path,
        required=True,
        metavar="文件或目录",
        help="包含模型蓝图的 JSON 文件，或含 JSON 文件的目录",
    )
    parser.add_argument(
        "--model",
        metavar="模型名",
        help="要查询的模型表名；省略时仅在输入只有一个模型时自动选择",
    )
    parser.add_argument("--field", required=True, metavar="字段名", help="要查询的字段名")
    parser.add_argument(
        "--direction",
        choices=("upstream", "downstream"),
        default="downstream",
        metavar="方向",
        help="查询方向：upstream（上游）或 downstream（下游），默认 downstream",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON；省略时输出中文清单")
    return parser


def _normalise_blueprint(value: Any, source: Path) -> dict[str, list[Any]]:
    if not isinstance(value, Mapping):
        raise ValueError(f"模型 JSON 顶层必须是对象：{source}")

    blueprint: Any = value
    if "tables" not in value and "relationships" not in value:
        wrapped_blueprint = value.get("blueprint")
        if wrapped_blueprint is not None:
            blueprint = wrapped_blueprint

    if isinstance(blueprint, Mapping) and "tables" in blueprint:
        tables = blueprint.get("tables")
        relationships = blueprint.get("relationships", [])
        if not isinstance(tables, list):
            raise ValueError(f"模型 JSON 的 tables 必须是数组：{source}")
        if not isinstance(relationships, list):
            raise ValueError(f"模型 JSON 的 relationships 必须是数组：{source}")
        return {"tables": list(tables), "relationships": list(relationships)}

    if isinstance(blueprint, Mapping) and isinstance(blueprint.get("name"), str):
        if "columns" in blueprint or "fields" in blueprint:
            return {"tables": [dict(blueprint)], "relationships": []}

    models = blueprint.get("models") if isinstance(blueprint, Mapping) else None
    if isinstance(models, list):
        if not all(isinstance(model, Mapping) for model in models):
            raise ValueError(f"模型 JSON 中的 models 必须仅包含对象：{source}")
        return {"tables": [dict(model) for model in models], "relationships": []}

    raise ValueError(
        f"模型 JSON 必须包含 tables 数组、blueprint 蓝图、models 数组，"
        f"或单个含 name 与 columns/fields 的模型对象：{source}"
    )


def _read_blueprint(path: Path) -> tuple[dict[str, list[Any]], list[Path]]:
    if path.is_dir():
        files = sorted(
            (candidate for candidate in path.glob("*.json") if candidate.is_file()),
            key=lambda candidate: candidate.name,
        )
        if not files:
            raise ValueError(f"模型目录中没有顶层 JSON 文件：{path}")
    elif path.is_file():
        files = [path]
    else:
        raise FileNotFoundError(f"模型路径不存在或不是文件/目录：{path}")

    tables: list[Any] = []
    relationships: list[Any] = []
    for file_path in files:
        content = json.loads(file_path.read_text(encoding="utf-8-sig"))
        blueprint = _normalise_blueprint(content, file_path)
        tables.extend(blueprint["tables"])
        relationships.extend(blueprint["relationships"])
    return {"tables": tables, "relationships": relationships}, files


def _model_names(blueprint: Mapping[str, Any]) -> list[str]:
    names = []
    for table in blueprint.get("tables", []):
        if isinstance(table, Mapping):
            name = table.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name)
    return names


def _select_model(blueprint: Mapping[str, Any], requested: str | None) -> str:
    names = _model_names(blueprint)
    if requested is not None:
        if requested not in names:
            raise ValueError(f"未找到名称为“{requested}”的模型；可用模型：{', '.join(names) or '无'}")
        return requested
    unique_names = list(dict.fromkeys(names))
    if len(unique_names) != 1:
        raise ValueError("输入包含多个模型，请使用 --model 指定模型名称")
    return unique_names[0]


def _render_path(path: Sequence[Any], direction: str) -> list[str]:
    if direction == "upstream":
        direction_label = "上游路径（从当前字段逐段回溯）"
    else:
        direction_label = "下游路径（从当前字段逐段展开）"
    lines = [f"    {direction_label}："]
    if path:
        lines.extend(f"      {index}. {location}" for index, location in enumerate(path, 1))
    else:
        lines.append("      - 无")
    return lines


def _render_human(result: Mapping[str, Any]) -> str:
    direction = result["direction"]
    direction_label = "上游" if direction == "upstream" else "下游"
    references = result["references"]
    lines = [
        "字段血缘分析",
        f"选中模型：{result['model']}",
        f"选中字段：{result['field']}",
        f"查询方向：{direction_label}",
        f"血缘字段（{len(references)} 项）：",
    ]
    if references:
        for reference in references:
            formula = reference.get("formula")
            suffix = f"（公式：{formula}）" if formula else ""
            lines.append(f"  - {reference['location']}{suffix}")
            lines.extend(_render_path(reference.get("path", []), direction))
    else:
        lines.append("  - 无")
    if result["cycle"]:
        lines.append("检测到循环依赖。")
    unresolved = result.get("unresolved", [])
    lines.append(f"未解析依赖（{len(unresolved)} 项）：")
    if unresolved:
        for dependency in unresolved:
            target = dependency.get("target", "未声明")
            source = dependency.get("source", "未声明")
            reason = dependency.get("reason", "未解析")
            lines.append(f"  - {target} ← {source}（原因：{reason}）")
    else:
        lines.append("  - 无")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """执行字段血缘查询并返回适合 shell 的退出码。"""

    args = _parser().parse_args(argv)
    try:
        blueprint, _ = _read_blueprint(args.models)
        model = _select_model(blueprint, args.model)
        field = f"{model}.{args.field}"
        graph, unresolved = blueprint_lineage_details(blueprint)
        traced = trace_lineage(graph, field, args.direction)
        result = {
            "model": model,
            "field": args.field,
            "direction": args.direction,
            "unresolved": unresolved,
            **traced,
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(_render_human(result))
    except json.JSONDecodeError as exc:
        print(
            f"错误：JSON 格式无效（第 {exc.lineno} 行，第 {exc.colno} 列）：{exc.msg}",
            file=sys.stderr,
        )
        return 2
    except (OSError, UnicodeError, ValueError, TypeError, KeyError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
