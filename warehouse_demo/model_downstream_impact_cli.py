"""模型下游影响查询的命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .model_dependencies import model_dependencies


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 默认的 usage 标题翻译成中文。"""

    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="读取模型蓝图 JSON，查询指定模型的上游和下游影响范围。",
        epilog=(
            "示例：warehouse-model-downstream-impact blueprint.json dwd_orders；"
            "使用 --json 输出可供程序读取的 JSON 结果"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "model_json",
        type=Path,
        metavar="模型JSON",
        help="包含 tables 数组的模型蓝图 JSON 文件",
    )
    parser.add_argument(
        "table",
        metavar="模型表",
        help="要查询影响范围的模型表名",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="输出 JSON 结果，省略时输出中文清单",
    )
    return parser


def _read_blueprint(path: Path) -> Any:
    """读取 JSON 蓝图，兼容常见的 UTF-8 BOM。"""

    return json.loads(path.read_text(encoding="utf-8-sig"))


def _display_value(value: Any, missing: str = "未声明") -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return missing
    return str(value)


def _render_dependency(item: dict[str, Any]) -> str:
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
    lines.extend(f"  - {_render_dependency(entry)}" for entry in entries)
    return lines


def _render_human(result: dict[str, Any]) -> str:
    table = result["table"]
    lines = [
        "模型下游影响分析",
        f"选中模型：{_display_value(table.get('name'))}",
        f"层级：{_display_value(table.get('layer'))}",
        f"来源：{_display_value(table.get('source'))}",
    ]
    lines.extend(_render_list("上游模型", result.get("upstream", [])))
    lines.extend(_render_list("下游模型", result.get("downstream", [])))

    unresolved = result.get("unresolved", [])
    lines.append(f"未解析来源（{len(unresolved)} 项）：")
    if unresolved:
        for entry in unresolved:
            table_name = _display_value(entry.get("table"), "未命名")
            source = _display_value(entry.get("source"))
            reason = _display_value(entry.get("reason"))
            lines.append(f"  - {table_name} → {source}（原因：{reason}）")
    else:
        lines.append("  - 无")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """执行下游影响查询，返回适合 shell 的退出码。"""

    args = _parser().parse_args(argv)
    try:
        blueprint = _read_blueprint(args.model_json)
        result = model_dependencies(blueprint, args.table)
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
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
