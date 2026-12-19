"""模型定义 JSON 的结构差异命令行入口。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from collections.abc import Sequence

from .model_diff import compare_models, serialize_report


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="比较两个 JSON 模型定义，导出字段、表和关系的结构变更报告。",
        epilog=(
            "示例：warehouse-model-diff before.json after.json "
            "--output model-diff.json；输入为含 tables 和 relationships 的模型定义"
        ),
        formatter_class=ChineseHelpFormatter,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("before", type=Path, metavar="变更前模型JSON", help="基准模型定义文件")
    parser.add_argument("after", type=Path, metavar="变更后模型JSON", help="目标模型定义文件")
    parser.add_argument(
        "--output",
        "--out",
        dest="output",
        type=Path,
        metavar="文件",
        help="差异报告 JSON 文件；省略时写到标准输出",
    )
    return parser


def _read_model(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = compare_models(_read_model(args.before), _read_model(args.after))
        content = serialize_report(report, indent=2)
        if args.output is None:
            print(content)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(content + "\n", encoding="utf-8", newline="")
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
