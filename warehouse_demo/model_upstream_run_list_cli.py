"""指定模型的上游运行清单命令行入口。"""

from __future__ import annotations

import argparse
import heapq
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
    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


class ChineseArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"错误：命令行参数无效：{message}\n")


def _parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        description="列出指定模型及其全部上游模型的静态运行顺序与纳入原因。",
        epilog=(
            "示例：warehouse-model-upstream-run-list examples/upstream_run_list/catalog "
            "ads_report；使用 --json 输出 JSON，使用 --markdown 输出 Markdown 清单"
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
    parser.add_argument("target", metavar="目标模型", help="要生成上游运行清单的模型表名")
    format_group = parser.add_mutually_exclusive_group()
    format_group.add_argument(
        "--json", action="store_true", help="输出 JSON；省略时输出中文清单"
    )
    format_group.add_argument(
        "--markdown", action="store_true", help="输出 Markdown 清单"
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="文件",
        help="将所选格式写入文件；省略时写到标准输出",
    )
    return parser


def _cycle_paths(nodes: set[str], outgoing: Mapping[str, set[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in sorted(outgoing[node]):
            if neighbor not in indices:
                visit(neighbor)
                lowlinks[node] = min(lowlinks[node], lowlinks[neighbor])
            elif neighbor in on_stack:
                lowlinks[node] = min(lowlinks[node], indices[neighbor])
        if lowlinks[node] != indices[node]:
            return
        component = []
        while True:
            member = stack.pop()
            on_stack.remove(member)
            component.append(member)
            if member == node:
                break
        components.append(sorted(component))

    for node in sorted(nodes):
        if node not in indices:
            visit(node)

    paths = []
    for component in components:
        component_nodes = set(component)
        start = component[0]
        if len(component) == 1:
            if start in outgoing[start]:
                paths.append([start, start])
            continue

        path = [start]
        visited = {start}

        def find_path(node: str) -> list[str] | None:
            for neighbor in sorted(outgoing[node]):
                if neighbor not in component_nodes:
                    continue
                if neighbor == start:
                    return [*path, start]
                if neighbor in visited:
                    continue
                visited.add(neighbor)
                path.append(neighbor)
                found = find_path(neighbor)
                if found is not None:
                    return found
                path.pop()
            return None

        cycle = find_path(start)
        if cycle is not None:
            paths.append(cycle)
    return sorted(paths)


def _build_report(
    blueprint: Mapping[str, Any],
    provenance: Mapping[str, Mapping[str, str]],
    target: str,
) -> dict[str, Any]:
    dependency_report = model_dependencies(blueprint, target, include_impact=True)
    closure = {target, *(item["name"] for item in dependency_report["upstream"])}
    table_by_name = {table["name"]: table for table in blueprint["tables"]}

    edges = sorted(
        (
            dict(edge)
            for edge in dependency_report["edges"]
            if edge["source"] in closure and edge["target"] in closure
        ),
        key=lambda edge: (edge["source"], edge["target"], edge["via"]),
    )
    unresolved_references = [
        dict(reference)
        for reference in dependency_report["unresolved_references"]
        if reference["table"] in closure
    ]

    outgoing = {name: set() for name in closure}
    indegree = {name: 0 for name in closure}
    for edge in edges:
        source = edge["source"]
        dependent = edge["target"]
        if dependent in outgoing[source]:
            continue
        outgoing[source].add(dependent)
        indegree[dependent] += 1

    ready = [name for name, degree in indegree.items() if degree == 0]
    heapq.heapify(ready)
    ordered_models = []
    while ready:
        current = heapq.heappop(ready)
        ordered_models.append(current)
        for dependent in sorted(outgoing[current]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(ready, dependent)
    run_order = ordered_models if len(ordered_models) == len(closure) else None

    cycles = _cycle_paths(closure, outgoing)

    reasons_by_model: dict[str, list[dict[str, str]]] = {
        name: [] for name in closure
    }
    reasons_by_model[target].append({"model": target, "via": "selected"})
    for edge in edges:
        if edge["source"] != target:
            reasons_by_model[edge["source"]].append(
                {"model": edge["target"], "via": edge["via"]}
            )

    model_names = run_order if run_order is not None else sorted(closure)
    models = []
    external_sources = []
    for name in model_names:
        table = table_by_name[name]
        model_provenance = provenance[name]
        models.append(
            {
                "name": name,
                "layer": table.get("layer"),
                "source": table.get("source"),
                "model_path": model_provenance["model_path"],
                "definition_path": model_provenance["definition_path"],
                "reasons": sorted(
                    reasons_by_model[name],
                    key=lambda reason: (reason["model"], reason["via"]),
                ),
            }
        )
        source = table.get("source")
        if table.get("layer") == "ODS" and isinstance(source, str) and source.strip():
            external_sources.append({"model": name, "source": source})

    return {
        "target_model": target,
        "models": models,
        "external_sources": external_sources,
        "edges": edges,
        "unresolved_references": unresolved_references,
        "run_order": run_order,
        "cycles": cycles,
    }


def _display_value(value: Any, missing: str = "未声明") -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return missing
    return str(value)


def _reason_text(reason: Mapping[str, Any], target: str) -> str:
    if reason.get("via") == "selected" and reason.get("model") == target:
        return "用户选择的目标模型"
    return f"由 {reason.get('model', '未命名')} 的 {reason.get('via', '未知')} 依赖纳入"


def _render_human(report: Mapping[str, Any]) -> str:
    target = report["target_model"]
    models = report["models"]
    lines = [
        "模型上游运行清单",
        f"目标模型：{target}",
        "",
    ]
    if models:
        if report["run_order"] is None:
            lines.append(f"闭包内模型（顺序不可用；{len(models)} 项）：")
            lines.extend(
                f"  - {model['name']}（层级：{_display_value(model.get('layer'))}；"
                f"模型路径：{model['model_path']}）"
                for model in models
            )
        else:
            lines.append(f"可运行模型（{len(models)} 项）：")
            lines.extend(
                f"  {index}. {model['name']}（层级：{_display_value(model.get('layer'))}；"
                f"模型路径：{model['model_path']}）"
                for index, model in enumerate(models, 1)
            )
    else:
        lines.append("闭包内模型（0 项）：\n  - 无")

    lines.extend(["", f"外部前置源（{len(report['external_sources'])} 项）："])
    if report["external_sources"]:
        lines.extend(
            f"  - {item['model']} ← {item['source']}（ODS 外部来源）"
            for item in report["external_sources"]
        )
    else:
        lines.append("  - 无")

    lines.extend(["", "纳入原因："])
    for model in models:
        lines.append(f"  - {model['name']}：")
        for reason in model["reasons"]:
            lines.append(f"    - {_reason_text(reason, target)}")

    if report["cycles"]:
        lines.extend(["", "循环依赖警告："])
        lines.extend(f"  - {' → '.join(path)}" for path in report["cycles"])
        lines.append("  - 闭包内存在循环，无法生成线性运行顺序。")
    else:
        lines.extend(["", "运行顺序：" + " → ".join(report["run_order"])])

    if report["unresolved_references"]:
        lines.extend(["", "未解析引用提示："])
        lines.extend(
            f"  - {item['table']} → {item['source']}（{item['via']}；{item['reason']}）"
            for item in report["unresolved_references"]
        )
        lines.append("  - 依赖分析不完整，请补充缺失模型后复核。")
    return "\n".join(lines)


def _markdown_code(value: Any) -> str:
    text = _display_value(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    delimiter = "`"
    while delimiter in text:
        delimiter += "`"
    if text.startswith("`") or text.endswith("`"):
        return f"{delimiter} {text} {delimiter}"
    return f"{delimiter}{text}{delimiter}"


def _render_markdown(report: Mapping[str, Any]) -> str:
    target = report["target_model"]
    lines = [
        "# 模型上游运行清单",
        "",
        f"- 目标模型：{_markdown_code(target)}",
        "- 范围：目标模型及其全部可解析上游；仅依据模型级 `source` / `depends_on`，不执行 SQL。",
        "",
        (
            "## 可运行模型"
            if report["run_order"] is not None
            else "## 闭包内模型（顺序不可用）"
        ),
        "",
    ]
    models = report["models"]
    if models:
        if report["run_order"] is None:
            lines.extend(["| 模型 | 层级 | 模型路径 | 定义来源 |", "| --- | --- | --- | --- |"])
            for model in models:
                lines.append(
                    f"| {_markdown_code(model['name'])} | "
                    f"{_markdown_code(model.get('layer'))} | "
                    f"{_markdown_code(model['model_path'])} | "
                    f"{_markdown_code(model['definition_path'])} |"
                )
        else:
            lines.extend(["| 顺序 | 模型 | 层级 | 模型路径 | 定义来源 |", "| ---: | --- | --- | --- | --- |"])
            for index, model in enumerate(models, 1):
                lines.append(
                    f"| {index} | {_markdown_code(model['name'])} | "
                    f"{_markdown_code(model.get('layer'))} | "
                    f"{_markdown_code(model['model_path'])} | "
                    f"{_markdown_code(model['definition_path'])} |"
                )
    else:
        lines.append("无模型。")
    if report["run_order"] is None:
        lines.append("")
        lines.append("线性运行顺序不可用：闭包内存在循环依赖。")
    else:
        lines.append("")
        lines.append(
            "运行顺序：" + " → ".join(_markdown_code(name) for name in report["run_order"])
        )

    lines.extend(["", "## 外部前置源", ""])
    if report["external_sources"]:
        lines.extend(
            f"- {_markdown_code(item['model'])} 读取外部源 {_markdown_code(item['source'])}"
            for item in report["external_sources"]
        )
    else:
        lines.append("无。")

    lines.extend(["", "## 纳入原因", ""])
    for model in models:
        for reason in model["reasons"]:
            lines.append(
                f"- {_markdown_code(model['name'])}："
                f"{_markdown_code(_reason_text(reason, target))}"
            )

    lines.extend(["", "## 循环依赖警告", ""])
    if report["cycles"]:
        lines.extend(
            "- " + " → ".join(_markdown_code(name) for name in path)
            for path in report["cycles"]
        )
        lines.append("- 请先解除以上循环，再按运行顺序执行。")
    else:
        lines.append("未发现闭包内循环。")

    if report["edges"]:
        lines.extend(["", "## 依赖边", ""])
        lines.extend(
            f"- {_markdown_code(edge['source'])} → {_markdown_code(edge['target'])} "
            f"（依据：{_markdown_code(edge['via'])}）"
            for edge in report["edges"]
        )
    if report["unresolved_references"]:
        lines.extend(["", "## 未解析引用", ""])
        lines.extend(
            f"- {_markdown_code(item['table'])} → {_markdown_code(item['source'])} "
            f"（{_markdown_code(item['via'])}；{_markdown_code(item['reason'])}）"
            for item in report["unresolved_references"]
        )
        lines.append("- 依赖分析不完整，请补充缺失模型后复核。")
    return "\n".join(lines).rstrip()


def _write_output(
    content: str,
    output_path: Path | None,
    input_path: Path,
    input_files: list[Path],
) -> None:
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
    if output_aliases_input or any(
        resolved_output == file_path.resolve() for file_path in input_files
    ):
        raise ValueError("输出文件不能覆盖模型输入文件")

    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=resolved_output.parent,
            prefix=".warehouse-upstream-run-list-",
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
    """生成指定模型及其 upstream closure 的运行清单。"""

    args = _parser().parse_args(argv)
    try:
        blueprint, provenance, input_files = read_model_catalog(args.model_path)
        report = _build_report(blueprint, provenance, args.target)
        if args.json:
            content = json.dumps(report, ensure_ascii=False, indent=2)
        elif args.markdown:
            content = _render_markdown(report)
        else:
            content = _render_human(report)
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
