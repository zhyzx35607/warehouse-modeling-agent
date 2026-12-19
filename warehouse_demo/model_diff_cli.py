"""模型定义 JSON 的结构差异命令行入口。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
import unicodedata
from collections.abc import Sequence

from .model_diff import compare_models, serialize_report


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="比较两个 JSON 模型定义，导出结构差异报告或迁移 SQL 草稿。",
        epilog=(
            "示例：warehouse-model-diff before.json after.json "
            "--output model-diff.json；迁移 SQL：warehouse-model-diff "
            "before.json after.json --migration [--output migration.sql]"
        ),
        formatter_class=ChineseHelpFormatter,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("before", type=Path, metavar="变更前模型JSON", help="基准模型定义文件")
    parser.add_argument("after", type=Path, metavar="变更后模型JSON", help="目标模型定义文件")
    parser.add_argument(
        "--migration",
        action="store_true",
        help="生成迁移 SQL 草稿；默认输出到标准输出",
    )
    parser.add_argument(
        "--output",
        "--out",
        dest="output",
        type=Path,
        metavar="文件",
        help="差异报告 JSON 文件，或迁移 SQL 模式下的 SQL 文件；省略时写到标准输出",
    )
    return parser


def _read_model(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _display_width(value: str) -> int:
    return sum(
        0
        if unicodedata.combining(character)
        else 2
        if unicodedata.east_asian_width(character) in {"F", "W"}
        else 1
        for character in value
    )


def _wrap_terminal_line(value: str, width: int, continuation: str = "    ") -> list[str]:
    width = max(1, width)
    if _display_width(continuation) >= width:
        continuation = " " * max(0, width - 1)
    lines: list[str] = []
    line = ""
    line_width = 0
    for character in value:
        character_width = _display_width(character)
        if line and line_width + character_width > width:
            lines.append(line)
            line = continuation
            line_width = _display_width(continuation)
        line += character
        line_width += character_width
    if line:
        lines.append(line)
    return lines


def _change_label(change: dict) -> str:
    if change["change"] == "added":
        return "新增"
    if change["change"] == "removed":
        return "删除"
    if "type" in change.get("changed_properties", []):
        return "类型变更"
    return "字段修改"


def _field_type(field: object) -> str:
    if not isinstance(field, dict):
        return "—"
    value = field.get("type", field.get("data_type"))
    if value is None or not str(value).strip():
        return "未声明"
    return str(value).strip()


def _render_field_changes(report: dict, width: int) -> str:
    changes = report.get("fields", [])
    lines = [f"字段变更（{len(changes)} 项）："]
    if not changes:
        lines.append("  无字段变更")
    elif width >= 120:
        for change in changes:
            before_type = _field_type(change.get("before"))
            after_type = _field_type(change.get("after"))
            row = (
                f"{_change_label(change)} {change['table']}.{change['name']} | "
                f"{before_type} → {after_type}"
            )
            lines.extend(_wrap_terminal_line(row, width, continuation="  "))
    else:
        for change in changes:
            lines.extend(
                _wrap_terminal_line(
                    f"  字段：{change['table']}.{change['name']}", width
                )
            )
            lines.extend(_wrap_terminal_line(f"  类别：{_change_label(change)}", width))
            lines.extend(
                _wrap_terminal_line(
                    f"  变更前：{_field_type(change.get('before'))}", width
                )
            )
            lines.extend(
                _wrap_terminal_line(
                    f"  变更后：{_field_type(change.get('after'))}", width
                )
            )
    return "\n".join(lines)


def _build_migration_preview(report: dict) -> dict:
    from .model_migration_preview import build_migration_preview

    return build_migration_preview(report)


def _prepare_migration_sql(sql: str, destructive_operations: list[str]) -> str:
    if not sql:
        return ""
    if destructive_operations and not sql.lstrip().startswith("-- ⚠️ 破坏性操作"):
        sql = "-- ⚠️ 破坏性操作：请在执行前人工审查以下迁移。\n" + sql
    if not sql.endswith("\n"):
        sql += "\n"
    return sql


def _print_migration_status(preview: dict, report: dict, sql: str) -> None:
    summary_text = json.dumps(report["summary"], ensure_ascii=False, sort_keys=True)
    print(f"迁移预览摘要：{summary_text}", file=sys.stderr)

    destructive = preview["destructive_operations"]
    if destructive:
        print("⚠️ 破坏性操作：以下迁移可能删除或不可逆地修改数据结构。", file=sys.stderr)
        for operation in destructive:
            print(f"  - {operation}", file=sys.stderr)

    for warning in preview["warnings"]:
        print(f"警告：{warning}", file=sys.stderr)

    if not sql.strip():
        print("没有可生成的迁移 SQL。", file=sys.stderr)


def _write_migration_preview(preview: dict, report: dict, output: Path | None) -> None:
    sql = preview["sql"]
    if not isinstance(sql, str):
        raise TypeError("migration preview sql must be a string")
    destructive = preview["destructive_operations"]
    content = _prepare_migration_sql(sql, destructive)
    if output is None:
        sys.stdout.write(content)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8", newline="")
    _print_migration_status(preview, report, sql)
    if output is not None:
        print(f"已导出到：{output.resolve()}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = compare_models(_read_model(args.before), _read_model(args.after))
        if args.migration:
            _write_migration_preview(_build_migration_preview(report), report, args.output)
        else:
            content = serialize_report(report, indent=2)
            if args.output is None:
                print(content)
            else:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(content + "\n", encoding="utf-8", newline="")
                if sys.stdout.isatty():
                    terminal_width = shutil.get_terminal_size(fallback=(80, 24)).columns
                    print(_render_field_changes(report, terminal_width))
                print(f"已导出到：{args.output.resolve()}")
                print("下一步：使用文本编辑器打开该 JSON 文件查看模型结构变更。")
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
