"""正式的数仓模型 schema 差异命令行入口。"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
import sys
from typing import Any

from .schema_diff import compare_schema_paths


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 的 usage 标题翻译成中文。"""

    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="比较两个数仓 schema 快照，显示模型字段的新增、删除和类型变更。",
        epilog=(
            "示例：warehouse-model-schema-diff before.json after.json；"
            "目录输入会按文件名顺序合并其中的 JSON 快照；"
            "使用 --json 输出机器可读的差异报告"
        ),
        formatter_class=ChineseHelpFormatter,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument(
        "before",
        type=Path,
        metavar="变更前快照",
        help="变更前的 JSON 文件或包含 JSON 快照的目录",
    )
    parser.add_argument(
        "after",
        type=Path,
        metavar="变更后快照",
        help="变更后的 JSON 文件或包含 JSON 快照的目录",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="将差异报告以 JSON 输出；省略时显示中文终端表格",
    )
    parser.add_argument(
        "--output",
        "--out",
        dest="output",
        type=Path,
        metavar="文件",
        help="将当前输出写入文件；省略时写到标准输出",
    )
    return parser


def _resolved(path: Path) -> Path:
    """Resolve a user path without requiring it to exist."""

    return path.expanduser().resolve(strict=False)


def _validate_output(output: Path | None, before: Path, after: Path) -> None:
    if output is None:
        return
    output_path = _resolved(output)
    input_paths = (_resolved(before), _resolved(after))
    if any(_output_matches_input(output_path, input_path) for input_path in input_paths):
        raise ValueError("--output 不能覆盖变更前或变更后的输入路径")


def _output_matches_input(output_path: Path, input_path: Path) -> bool:
    """Return whether an output path names an input file or snapshot itself."""

    if output_path == input_path:
        return True
    if not input_path.is_dir():
        return False
    # Directory snapshots are made up of their top-level JSON files.  Protect
    # those files too, since comparing first and writing afterward would still
    # silently destroy one of the inputs.
    return any(
        candidate.is_file() and _resolved(candidate) == output_path
        for candidate in input_path.iterdir()
        if candidate.suffix.casefold() == ".json"
    )


def _summary(report: dict[str, Any]) -> dict[str, int]:
    raw_summary = report.get("summary", {})
    if not isinstance(raw_summary, dict):
        return {"added": 0, "removed": 0, "modified": 0, "total": 0}
    summary: dict[str, int] = {}
    for key in ("added", "removed", "modified", "total"):
        # ``change_count`` was used by an earlier report producer.  Keep the
        # terminal adapter tolerant of that spelling while the JSON output
        # continues to preserve the producer's exact report.
        value = raw_summary.get(key)
        if key == "total" and value is None:
            value = raw_summary.get("change_count", raw_summary.get("count", 0))
        summary[key] = value if isinstance(value, int) else 0
    return summary


def _change_label(change: object) -> str:
    return {
        "added": "新增",
        "removed": "删除",
        "modified": "修改",
    }.get(str(change), str(change))


def _type_text(value: object) -> str:
    if value is None or value == "":
        return "—"
    return str(value)


def _change_value(change: dict[str, Any], key: str, *aliases: str) -> object:
    """Read a field from the current and legacy change-report spellings."""

    for candidate in (key, *aliases):
        if candidate in change:
            return change[candidate]
    return None


def _change_type(change: dict[str, Any], side: str) -> object:
    direct = _change_value(change, f"{side}_type")
    if direct is not None:
        return direct
    nested = change.get(side)
    if isinstance(nested, dict):
        return nested.get("type", nested.get("data_type"))
    return nested


def _render_terminal(report: dict[str, Any]) -> str:
    """Render a concise Chinese report suitable for a terminal or text file."""

    summary = _summary(report)
    lines = [
        "数仓 Schema 差异报告",
        (
            f"摘要：新增 {summary['added']}，删除 {summary['removed']}，"
            f"修改 {summary['modified']}，共 {summary['total']} 项"
        ),
    ]
    changes = report.get("changes", report.get("fields", []))
    if not isinstance(changes, list):
        changes = []
    if not changes:
        lines.append("未发现 schema 变更。")
        return "\n".join(lines) + "\n"

    lines.append("")
    lines.append("模型 | 字段 | 变更 | 变更前类型 | 变更后类型")
    lines.append("--- | --- | --- | --- | ---")
    for change in changes:
        if not isinstance(change, dict):
            continue
        lines.append(
            " | ".join(
                (
                    str(_change_value(change, "model", "table") or ""),
                    str(_change_value(change, "field", "name") or ""),
                    _change_label(change.get("change", "")),
                    _type_text(_change_type(change, "before")),
                    _type_text(_change_type(change, "after")),
                )
            )
        )
    return "\n".join(lines) + "\n"


def _render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        _validate_output(args.output, args.before, args.after)
        report = compare_schema_paths(args.before, args.after)
        if not isinstance(report, dict):
            raise TypeError("schema diff report must be a mapping")
        content = _render_json(report) if args.json else _render_terminal(report)
        if args.output is None:
            sys.stdout.write(content)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(content, encoding="utf-8", newline="")
            print(f"已导出到：{args.output.resolve()}")
    except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
