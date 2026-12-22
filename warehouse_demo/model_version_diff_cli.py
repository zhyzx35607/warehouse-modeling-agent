"""Compare two local warehouse model versions from JSON files or directories."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .model_version_diff import compare_model_versions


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
        description="比较两个本地模型版本的表、字段、关系和下游影响。",
        epilog=(
            "示例：warehouse-model-version-diff before.json after.json；"
            "使用 --json 输出 JSON，使用 --output FILE 保存当前格式"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "before", type=Path, metavar="变更前版本", help="模型 JSON 文件或目录"
    )
    parser.add_argument(
        "after", type=Path, metavar="变更后版本", help="模型 JSON 文件或目录"
    )
    parser.add_argument(
        "--json", action="store_true", help="输出 JSON；省略时输出中文差异清单"
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="文件",
        help="将所选格式写入文件；省略时写到标准输出",
    )
    return parser


def _normalise_blueprint(value: Any, source: Path) -> dict[str, Any]:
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
        for table in tables:
            if not isinstance(table, Mapping):
                raise ValueError(f"模型 JSON 中的表必须是对象：{source}")
            table_name = table.get("name")
            if not isinstance(table_name, str) or not table_name.strip():
                raise ValueError(f"模型 JSON 中的表必须有非空 name：{source}")
        for relationship in relationships:
            if not isinstance(relationship, Mapping):
                raise ValueError(f"模型 JSON 中的关系必须是对象：{source}")
        return {"tables": list(tables), "relationships": list(relationships)}

    if isinstance(blueprint, Mapping) and isinstance(blueprint.get("name"), str):
        if "columns" in blueprint or "fields" in blueprint:
            return {"tables": [dict(blueprint)], "relationships": []}

    raise ValueError(
        f"模型 JSON 必须包含 tables 数组、Studio blueprint 蓝图，"
        f"或单个含 name 与 columns/fields 的模型对象：{source}"
    )


def _read_snapshot(path: Path) -> tuple[dict[str, Any], list[Path]]:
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


def _display(value: Any) -> str:
    if value is None:
        return "未声明"
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _change_label(change: Mapping[str, Any]) -> str:
    labels = {"added": "新增", "removed": "删除", "modified": "修改"}
    return labels.get(str(change.get("change")), str(change.get("change", "变更")))


def _relationship_tables(change: Mapping[str, Any]) -> set[str]:
    tables: set[str] = set()
    for side in ("before", "after"):
        snapshot = change.get(side)
        if isinstance(snapshot, Mapping):
            for key in ("source_table", "target_table", "from_table", "to_table"):
                table_name = snapshot.get(key)
                if isinstance(table_name, str):
                    tables.add(table_name)
    return tables


def _render_human(report: dict[str, Any]) -> str:
    grouped: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for change in report.get("tables", []):
        grouped[str(change.get("name", "未命名"))]["tables"].append(change)
    for change in report.get("fields", []):
        grouped[str(change.get("table", "未命名"))]["fields"].append(change)
    for dependency in report.get("dependencies", []):
        grouped[str(dependency.get("table", "未命名"))]["dependencies"].append(dependency)
    for change in report.get("relationships", []):
        names = _relationship_tables(change) or {"未关联模型表"}
        for table_name in names:
            grouped[table_name]["relationships"].append(change)
    impacts = {
        str(item.get("table", "未命名")): item
        for item in report.get("downstream_impacts", [])
    }
    for table_name in impacts:
        grouped[table_name]

    summary = report.get("summary", {})
    lines = [
        "模型版本差异报告",
        (
            "变更摘要：新增 {added}，删除 {removed}，修改 {modified}，合计 {total} 项"
        ).format(
            added=summary.get("added", 0),
            removed=summary.get("removed", 0),
            modified=summary.get("modified", 0),
            total=summary.get("total", summary.get("change_count", 0)),
        ),
        "影响范围说明：下游影响按表级 source 依赖估算，不代表精确字段血缘。",
    ]
    if not grouped:
        lines.append("没有检测到模型变更。")
        return "\n".join(lines)

    for table_name in sorted(grouped):
        sections = grouped[table_name]
        lines.append(f"\n模型表：{table_name}")
        for change in sections.get("tables", []):
            lines.append(
                f"  表定义：{_change_label(change)}；"
                f"变更前 {_display(change.get('before'))}；"
                f"变更后 {_display(change.get('after'))}"
            )
        for change in sections.get("fields", []):
            lines.append(
                f"  字段 {change.get('name', '未命名')}：{_change_label(change)}；"
                f"变更前 {_display(change.get('before'))}；"
                f"变更后 {_display(change.get('after'))}"
            )
        for dependency in sections.get("dependencies", []):
            lines.append(
                f"  依赖变更：{_display(dependency.get('before'))} → "
                f"{_display(dependency.get('after'))}"
            )
        for change in sections.get("relationships", []):
            lines.append(
                f"  关系变更：{_change_label(change)}；"
                f"变更前 {_display(change.get('before'))}；"
                f"变更后 {_display(change.get('after'))}"
            )

        impact = impacts.get(table_name)
        if impact is not None:
            for version_key, version_label in (("before", "变更前版本"), ("after", "变更后版本")):
                entries = impact.get(version_key, [])
                lines.append(f"  {version_label}下游模型（{len(entries)} 项）：")
                if entries:
                    for entry in entries:
                        lines.append(
                            f"    - {entry.get('name', '未命名')}（距离："
                            f"{entry.get('distance', '未声明')}；层级："
                            f"{entry.get('layer') or '未声明'}；来源："
                            f"{entry.get('source') or '未声明'}）"
                        )
                else:
                    lines.append("    - 无")
            unresolved = impact.get("unresolved", {})
            for version_key, version_label in (("before", "变更前"), ("after", "变更后")):
                entries = unresolved.get(version_key, [])
                if entries:
                    lines.append(f"  {version_label}版本未解析来源：")
                    for entry in entries:
                        lines.append(
                            f"    - {entry.get('table', '未命名')} → "
                            f"{entry.get('source', '未声明')}"
                        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        before, before_files = _read_snapshot(args.before)
        after, after_files = _read_snapshot(args.after)
        report = compare_model_versions(before, after)
        content = (
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
            if args.json
            else _render_human(report)
        )
        if args.output is None:
            sys.stdout.write(content + "\n")
        else:
            output_path = args.output.resolve()
            input_paths = {file_path.resolve() for file_path in before_files + after_files}
            if output_path in input_paths:
                raise ValueError("输出文件不能覆盖任一输入模型文件")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(content + "\n", encoding="utf-8", newline="")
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
