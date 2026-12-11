"""字段分组汇总命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from .core import summarize_csv


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 的 usage 标题翻译成中文。"""

    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="读取 CSV，按字段分组统计记录数或数值，并输出 JSON 或汇总 CSV。",
        epilog=(
            "示例：python -m warehouse_modeling_agent.group_summary examples/group-summary/sales.csv "
            "--group 地区 --value 销售额 --aggregation 求和 --output 汇总.csv"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument("input", type=Path, metavar="输入CSV", help="要汇总的 UTF-8 CSV 文件")
    parser.add_argument(
        "--group",
        "--group-field",
        "--group-fields",
        dest="group_fields",
        action="append",
        required=True,
        metavar="字段",
        help="分组字段，可重复指定，也可用逗号分隔",
    )
    parser.add_argument(
        "--value",
        "--stat",
        "--stat-field",
        dest="stat_field",
        metavar="字段",
        help="统计字段；数量聚合可以省略",
    )
    parser.add_argument(
        "--aggregation",
        "--aggregate",
        "--agg",
        dest="aggregation",
        choices=("count", "数量", "sum", "求和", "avg", "average", "平均值", "max", "最大值", "min", "最小值"),
        default="count",
        metavar="方式",
        help="聚合方式：数量、求和、平均值、最大值或最小值，也支持 count、sum、avg、max、min",
    )
    parser.add_argument(
        "--format",
        choices=("csv", "json"),
        default="csv",
        help="输出格式：csv（汇总文件）或 json（结构化文本），默认输出汇总 CSV",
    )
    parser.add_argument(
        "--output",
        "--out",
        "--csv-out",
        dest="output",
        type=Path,
        metavar="文件",
        help="输出文件；省略时写到标准输出",
    )
    return parser


def _parse_group_fields(values: Sequence[str]) -> list[str]:
    fields: list[str] = []
    for value in values:
        fields.extend(part.strip() for part in value.split(",") if part.strip())
    if not fields:
        raise ValueError("至少指定一个分组字段")
    return fields


def _write_output(content: str, output: Path | None) -> None:
    if output is None:
        sys.stdout.write(content)
        if content and not content.endswith("\n"):
            sys.stdout.write("\n")
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8", newline="")


def main(argv: Sequence[str] | None = None) -> int:
    """执行分组汇总，返回适合 shell 的退出码。"""

    parser = _parser()
    args = parser.parse_args(argv)
    try:
        csv_text = args.input.read_text(encoding="utf-8-sig")
        group_fields = _parse_group_fields(args.group_fields)
        result = summarize_csv(
            csv_text,
            group_fields,
            stat_field=args.stat_field,
            aggregation=args.aggregation,
        )
        if args.format == "json":
            content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        else:
            content = result["csv"]
        _write_output(content, args.output)
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
