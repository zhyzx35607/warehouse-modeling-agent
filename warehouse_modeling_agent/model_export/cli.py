"""模型字段字典与建表 SQL 导出命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import (
    build_field_dictionary,
    render_create_table_sql,
    render_dictionary_csv,
    render_dictionary_json,
    render_dictionary_markdown,
)


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 的 usage 标题翻译成中文。"""

    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="读取 JSON 模型定义，导出字段字典、字段说明或 CREATE TABLE SQL。",
        epilog=(
            "示例：warehouse-model-export model.json --format markdown --output model.md；"
            "多模型文件可使用 --model 指定模型名称；"
            "也可将输入路径设为 -，从标准输入读取"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "input",
        type=Path,
        metavar="输入JSON",
        help="JSON 模型文件路径；使用 - 从标准输入读取",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown", "csv", "sql"),
        default="json",
        help="输出格式：json（字段字典，默认）、markdown（字段说明）、csv（CSV 字段字典）或 sql（建表语句）",
    )
    parser.add_argument(
        "--model",
        metavar="模型名",
        help="从含多个模型的 JSON 中按名称选择模型；单模型输入可省略",
    )
    parser.add_argument(
        "--output",
        "--out",
        dest="output",
        type=Path,
        metavar="文件",
        help="输出文件；成功后显示完整路径，省略时写到标准输出",
    )
    return parser


def _relationship_signature(relationship: dict[str, Any]) -> tuple[Any, ...]:
    return (
        relationship["left_table"].casefold(),
        relationship["right_table"].casefold(),
        relationship["join_type"],
        tuple(sorted(
            (key["left_column"].casefold(), key["right_column"].casefold())
            for key in relationship["keys"]
        )),
    )


def _duplicate_relationship_count(dictionary: dict[str, Any]) -> int:
    seen = set()
    duplicates = 0
    for relationship in dictionary["relationships"]:
        signature = _relationship_signature(relationship)
        if signature in seen:
            duplicates += 1
        else:
            seen.add(signature)
    return duplicates


def _read_input(path: Path) -> str:
    if str(path) == "-":
        return sys.stdin.read().lstrip("\ufeff")
    return path.read_text(encoding="utf-8-sig")


def _select_model(value: Any, requested_name: str | None) -> Any:
    if isinstance(value, dict) and "models" in value:
        models = value["models"]
        if not isinstance(models, list):
            raise ValueError("JSON 中的 models 必须是数组")
        if not models:
            raise ValueError("JSON 中的 models 数组不能为空")
    else:
        models = [value]

    if requested_name is None:
        if len(models) > 1:
            raise ValueError("输入包含多个模型，请使用 --model 指定模型名称")
        return models[0]

    requested_name = requested_name.strip()
    if not requested_name:
        raise ValueError("--model 模型名不能为空")
    matches = [
        model
        for model in models
        if isinstance(model, dict)
        and isinstance(model.get("name"), str)
        and model["name"].strip() == requested_name
    ]
    if not matches:
        raise ValueError(f"未找到名称为“{requested_name}”的模型")
    if len(matches) > 1:
        raise ValueError(f"模型名称“{requested_name}”不唯一")
    return matches[0]


def _write_output(content: str, output: Path | None) -> None:
    if content and not content.endswith("\n"):
        content += "\n"
    if output is None:
        sys.stdout.write(content)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8", newline="")


def main(argv: Sequence[str] | None = None) -> int:
    """执行模型制品导出，返回适合 shell 的退出码。"""

    args = _parser().parse_args(argv)
    try:
        model = _select_model(json.loads(_read_input(args.input)), args.model)
        dictionary = build_field_dictionary(model)
        if not dictionary["fields"]:
            print(
                "提示：模型没有字段；字段字典仍可导出，但无法生成建表 SQL。",
                file=sys.stderr,
            )
        duplicate_count = _duplicate_relationship_count(dictionary)
        if duplicate_count:
            export_note = (
                "字段字典会保留重复项，SQL 不包含关联关系"
                if args.format == "sql"
                else "导出结果会保留重复项"
            )
            print(
                f"提示：发现 {duplicate_count} 个重复关联；{export_note}。",
                file=sys.stderr,
            )

        renderers = {
            "json": render_dictionary_json,
            "markdown": render_dictionary_markdown,
            "csv": render_dictionary_csv,
            "sql": render_create_table_sql,
        }
        _write_output(renderers[args.format](dictionary), args.output)
        if args.output is not None:
            print(f"已导出到：{args.output.resolve()}")
            print("下一步：使用文本编辑器打开该文件查看。")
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
