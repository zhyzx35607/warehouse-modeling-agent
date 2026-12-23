"""模型级下游影响查询的正式命令行入口。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .model_catalog import read_model_catalog
from .model_dependencies import model_dependencies


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 默认的 usage 标题翻译成中文。"""

    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


class ChineseArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"错误：命令行参数无效：{message}\n")


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="读取一个模型 JSON 或模型目录，查询指定模型的直接与间接下游影响。",
        epilog=(
            "示例：warehouse-model-downstream-impact examples/downstream_impact/catalog "
            "dwd_orders；使用 --markdown 导出复核清单，使用 --json --details 输出详细 JSON"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "model_path",
        type=Path,
        metavar="模型目录或JSON",
        help="包含模型定义的 JSON 文件或目录（只读取目录顶层 JSON）",
    )
    parser.add_argument("table", metavar="模型表", help="要查询影响范围的模型表名")
    format_group = parser.add_mutually_exclusive_group()
    format_group.add_argument(
        "--json",
        action="store_true",
        help="输出 JSON；省略时输出中文复核清单",
    )
    format_group.add_argument(
        "--markdown",
        action="store_true",
        help="输出 Markdown 复核清单",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="在 JSON 中附加路径、来源、边证据、循环和复核顺序",
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="文件",
        help="将所选格式写入文件；省略时写到标准输出",
    )
    return parser


def _display_value(value: Any, missing: str = "未声明") -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return missing
    return str(value)


def _render_dependency(item: Mapping[str, Any]) -> str:
    details = [f"层级：{_display_value(item.get('layer'))}"]
    details.append(f"来源：{_display_value(item.get('source'))}")
    if "distance" in item:
        details.append(f"距离：{_display_value(item.get('distance'))}")
    return f"{item.get('name', '未命名')}（{'，'.join(details)}）"


def _render_list(title: str, entries: list[dict[str, Any]]) -> list[str]:
    lines = [f"{title}（{len(entries)} 项）："]
    if not entries:
        lines.append("  - 无")
        return lines
    for entry in entries:
        lines.append(f"  - {_render_dependency(entry)}")
        lines.append(
            f"    模型路径：{entry['model_path']}；定义来源：{entry['definition_path']}"
        )
    return lines


def _add_provenance(result: dict[str, Any], provenance: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """仅在详细报告中补充定义来源，不改变默认 JSON。"""

    detailed = dict(result)
    detailed["table"] = {
        **result["table"],
        **provenance[result["table"]["name"]],
    }
    for key in ("upstream", "downstream"):
        detailed[key] = [
            {**item, **provenance[item["name"]]} for item in result[key]
        ]
    detailed["edges"] = [
        {**edge, "definition_path": provenance[edge["target"]]["definition_path"]}
        for edge in result["edges"]
    ]
    detailed["unresolved_references"] = [
        dict(item) for item in result["unresolved_references"]
    ]
    related_names = {
        result["table"]["name"],
        *(item["name"] for item in result["upstream"]),
        *(item["name"] for item in result["downstream"]),
        *(item["table"] for item in result["unresolved_references"]),
    }
    detailed["provenance"] = {
        name: dict(provenance[name]) for name in sorted(related_names)
    }
    return detailed


def _render_impact_details(result: Mapping[str, Any]) -> list[str]:
    downstream = result["downstream"]
    direct = [item for item in downstream if item.get("direct")]
    indirect = [item for item in downstream if not item.get("direct")]
    lines = [f"下游模型（{len(downstream)} 项）："]
    for title, entries in (("直接下游模型", direct), ("间接下游模型", indirect)):
        lines.append(f"{title}（{len(entries)} 项）：")
        for item in entries:
            lines.append(f"  - {_render_dependency(item)}")
            lines.append(
                f"    依赖路径：{' → '.join(item['path'])}；模型路径：{item['model_path']}"
                f"；定义来源：{item['definition_path']}"
            )
        if not entries:
            lines.append("  - 无")

    if not downstream:
        lines.append("无已知下游（当前目录中没有解析到从该模型出发的模型关系）。")

    lines.append("建议复核顺序（先上游，后下游）：")
    review_order = result.get("review_order", [])
    if review_order:
        lines.extend(f"  {index}. {name}" for index, name in enumerate(review_order, 1))
    else:
        lines.append("  - 无可排序模型；请先处理循环依赖或检查解析范围。")

    edges = result.get("edges", [])
    lines.append("依赖依据：")
    if edges:
        lines.extend(
            f"  - {edge['source']} → {edge['target']}"
            f"（依据：{edge['definition_path']} 中的 {edge['via']}）"
            for edge in edges
        )
    else:
        lines.append("  - 无已解析的模型边")

    cycles = result.get("cycles", [])
    if cycles:
        lines.append("循环依赖提示：")
        lines.extend(f"  - {' → '.join(path)}" for path in cycles)
        blocked = result.get("blocked", [])
        if blocked:
            lines.append(f"  - 受循环阻塞、未纳入线性顺序：{', '.join(blocked)}")

    unresolved = result["unresolved"]
    lines.append(f"未解析来源（{len(unresolved)} 项）：")
    all_unresolved = result["unresolved_references"]
    if all_unresolved:
        lines.append("未解析引用提示：")
        in_scope = {item["table"] for item in unresolved}
        for item in all_unresolved:
            scope = "当前可达范围" if item["table"] in in_scope else "目录其他模型"
            definition_path = result["provenance"][item["table"]]["definition_path"]
            lines.append(
                f"  - {item['table']} → {item['source']}（{scope}；原因：{item['reason']}；"
                f"依据：{definition_path} 中的 {item['via']}）"
            )
        lines.append("  - 分析不完整：解析不完整不等于没有影响，请补充模型定义后复核。")
    else:
        lines.append("  - 无")

    lines.append(
        "分析范围：仅依据已解析的 source/depends_on 模型级静态依赖；"
        "不包含字段级血缘、SQL 执行或实际运行结果。"
    )
    return lines


def _render_human(result: dict[str, Any]) -> str:
    table = result["table"]
    lines = [
        "模型下游影响分析",
        f"选中模型：{_display_value(table.get('name'))}",
        f"层级：{_display_value(table.get('layer'))}",
        f"来源：{_display_value(table.get('source'))}",
    ]
    lines.append(f"模型路径：{table['model_path']}")
    lines.append(f"定义来源：{table['definition_path']}")
    lines.extend(_render_list("上游模型", result.get("upstream", [])))
    lines.extend(_render_impact_details(result))
    return "\n".join(lines)


def _markdown_code(value: Any) -> str:
    text = _display_value(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    delimiter = "`"
    while delimiter in text:
        delimiter += "`"
    return f"{delimiter} {text} {delimiter}" if text.startswith("`") or text.endswith("`") else f"{delimiter}{text}{delimiter}"


def _render_markdown(result: Mapping[str, Any]) -> str:
    table = result["table"]
    lines = [
        "# 模型下游影响复核清单",
        "",
        f"- 选中模型：{_markdown_code(table['name'])}",
        f"- 层级：{_markdown_code(table.get('layer'))}",
        f"- 来源：{_markdown_code(table.get('source'))}",
        f"- 模型路径：{_markdown_code(table['model_path'])}",
        f"- 定义来源：{_markdown_code(table['definition_path'])}",
        "- 分析范围：仅依据已解析的 source/depends_on 模型级静态依赖；"
        "不包含字段级血缘、SQL 执行或实际运行结果。",
        "",
    ]
    downstream = list(result.get("downstream", []))
    for title, entries in (
        ("直接下游", [item for item in downstream if item.get("direct")]),
        ("间接下游", [item for item in downstream if not item.get("direct")]),
    ):
        lines.extend([f"## {title}", ""])
        if entries:
            lines.extend(
                [
                    "| 模型 | 距离 | 依赖路径 | 模型路径 | 定义来源 |",
                    "| --- | ---: | --- | --- | --- |",
                ]
            )
            for item in entries:
                path = " → ".join(_markdown_code(name) for name in item["path"])
                lines.append(
                    f"| {_markdown_code(item['name'])} | {item['distance']} | "
                    f"{path} | {_markdown_code(item['model_path'])} | "
                    f"{_markdown_code(item['definition_path'])} |"
                )
        else:
            lines.append("无已知下游。")
        lines.append("")

    lines.extend(["## 建议复核顺序", ""])
    review_order = result.get("review_order", [])
    if review_order:
        for index, name in enumerate(review_order, 1):
            provenance = result["provenance"][name]
            lines.append(
                f"- [ ] {index}. {_markdown_code(name)}；"
                f"模型路径：{_markdown_code(provenance['model_path'])}；"
                f"定义来源：{_markdown_code(provenance['definition_path'])}"
            )
    else:
        lines.append("暂无可排序顺序，请先处理循环依赖或检查解析范围。")
    lines.append("")

    lines.extend(["## 依赖依据", ""])
    edges = result.get("edges", [])
    if edges:
        lines.extend(
            f"- {_markdown_code(edge['source'])} → {_markdown_code(edge['target'])}"
            f"（依据：{_markdown_code(edge['definition_path'])} 中的 {_markdown_code(edge['via'])}）"
            for edge in edges
        )
    else:
        lines.append("- 无已解析的模型边。")
    lines.append("")

    cycles = result.get("cycles", [])
    if cycles:
        lines.extend(["## 循环依赖提示", ""])
        lines.extend("- " + " → ".join(_markdown_code(name) for name in path) for path in cycles)
        if result.get("blocked"):
            blocked_names = ", ".join(_markdown_code(name) for name in result["blocked"])
            lines.append(
                f"- 受循环阻塞、未纳入线性顺序：{blocked_names}"
            )
        lines.append("")

    unresolved = result.get("unresolved", [])
    all_unresolved = result["unresolved_references"]
    if all_unresolved:
        lines.extend(["## 未解析引用提示", ""])
        in_scope = {item["table"] for item in unresolved}
        for item in all_unresolved:
            scope = "当前可达范围" if item["table"] in in_scope else "目录其他模型"
            definition_path = result["provenance"][item["table"]]["definition_path"]
            lines.append(
                f"- {_markdown_code(item['table'])} → {_markdown_code(item['source'])}；"
                f"{scope}；原因：{_markdown_code(item['reason'])}；"
                f"依据：{_markdown_code(definition_path)} 中的 {_markdown_code(item['via'])}"
            )
        lines.append("- 分析不完整：解析不完整不等于没有影响；本清单只覆盖已解析的模型关系。")
        lines.append("")
    elif not downstream:
        lines.extend(["## 影响范围提示", "", "- 当前目录中无已知下游模型。", ""])

    return "\n".join(lines).rstrip()


def _write_output(content: str, output_path: Path | None, input_path: Path, input_files: list[Path]) -> None:
    if output_path is None:
        sys.stdout.write(content + "\n")
        return
    resolved_output = output_path.resolve()
    resolved_input = input_path.resolve()
    if resolved_output == resolved_input:
        raise ValueError("输出文件不能覆盖模型输入路径")
    if input_path.is_dir() and resolved_output.is_relative_to(resolved_input):
        raise ValueError("输出文件不能写入模型目录，以免修改输入目录")
    try:
        output_aliases_input = os.path.exists(output_path) and any(
            os.path.samefile(output_path, input_file)
            for input_file in [input_path, *input_files]
        )
    except OSError:
        output_aliases_input = False
    if output_aliases_input or any(resolved_output == file_path.resolve() for file_path in input_files):
        raise ValueError("输出文件不能覆盖模型输入文件")
    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=resolved_output.parent,
            prefix=".warehouse-impact-",
            suffix=".tmp",
            delete=False,
        ) as report_file:
            temporary_path = Path(report_file.name)
            report_file.write(content + "\n")
        temporary_path.replace(resolved_output)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    """执行下游影响查询，返回适合 shell 的退出码。"""

    parser = _parser()
    args = parser.parse_args(argv)
    if args.details and not args.json:
        parser.error("--details 只能与 --json 一起使用")
    try:
        blueprint, provenance, input_files = read_model_catalog(args.model_path)
        detailed = args.details or not args.json
        result = model_dependencies(blueprint, args.table, include_impact=detailed)
        if detailed:
            result = _add_provenance(result, provenance)
        if args.markdown:
            content = _render_markdown(result)
        elif args.json:
            content = json.dumps(result, ensure_ascii=False, indent=2)
        else:
            content = _render_human(result)
        _write_output(content, args.output, args.model_path, input_files)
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
