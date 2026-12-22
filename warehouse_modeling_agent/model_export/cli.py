"""模型字段字典与建表 SQL 导出命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from warehouse_demo.dialects import render_blueprint

from . import (
    build_field_dictionary,
    render_create_table_sql,
    render_dictionary_csv,
    render_dictionary_csv_models,
    render_dictionary_json,
    render_dictionary_markdown,
    render_ordered_create_table_sql,
)


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 的 usage 标题翻译成中文。"""

    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _parser(default_format: str = "json") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="读取 JSON 模型定义或模型目录，导出字段字典、字段说明或 CREATE TABLE SQL。",
        epilog=(
            "示例：warehouse-model-export model.json --format markdown --output model.md；"
            "warehouse-model-dictionary models/ --model orders_daily --output orders_daily.md；"
            "模型目录会按文件名顺序读取目录下一级 JSON 文件；"
            "多模型文件可使用 --model 指定模型名称；"
            "导出多模型 CSV 可使用 --all-models（与 --model 互斥）；"
            "多表蓝图可使用 --format sql --dialect sqlite 导出有序建表语句；"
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
        metavar="输入JSON或目录",
        help="JSON 模型文件或模型目录；目录读取一级 *.json 文件；使用 - 从标准输入读取",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown", "csv", "sql"),
        default=default_format,
        help="输出格式：json（字段字典）、markdown（字段说明）、csv（CSV 字段字典）或 sql（建表语句）；默认 %(default)s",
    )
    parser.add_argument(
        "--model",
        metavar="模型名",
        help="从含多个模型的 JSON 中按名称选择模型；单模型输入可省略",
    )
    parser.add_argument(
        "--all-models",
        action="store_true",
        help="将 JSON 中的全部模型合并导出为 CSV；与 --model 互斥",
    )
    parser.add_argument(
        "--dialect",
        choices=("sqlite", "postgresql", "doris", "duckdb"),
        metavar="方言",
        help="蓝图 SQL 方言：sqlite（默认）、postgresql、doris 或 duckdb",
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


def _read_model_directory(path: Path) -> dict[str, list[Any]]:
    model_paths = sorted(path.glob("*.json"), key=lambda candidate: candidate.name)
    if not model_paths:
        raise ValueError(f"模型目录“{path}”下没有一级 JSON 文件")

    models = []
    for model_path in model_paths:
        value = json.loads(_read_input(model_path))
        if isinstance(value, dict) and "tables" in value:
            raise ValueError(f"模型目录中的“{model_path.name}”是蓝图文件，不是模型定义 JSON")
        models.extend(_model_list(value))
    return {"models": models}


def _select_model(value: Any, requested_name: str | None) -> Any:
    models = _model_list(value)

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


def _model_list(value: Any) -> list[Any]:
    if isinstance(value, dict) and "models" in value:
        models = value["models"]
        if not isinstance(models, list):
            raise ValueError("JSON 中的 models 必须是数组")
        if not models:
            raise ValueError("JSON 中的 models 数组不能为空")
    else:
        models = [value]
    return models


def _render_markdown_models(models: Sequence[Any]) -> str:
    sections = [
        render_dictionary_markdown(build_field_dictionary(model)).rstrip()
        for model in models
    ]
    return "\n\n---\n\n".join(sections) + "\n"


def _write_output(content: str, output: Path | None) -> None:
    if content and not content.endswith("\n"):
        content += "\n"
    if output is None:
        sys.stdout.write(content)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8", newline="")


def _render_blueprint_sql(blueprint: dict[str, Any], dialect: str) -> str:
    try:
        parts = render_blueprint(blueprint, dialect)
    except ValueError as exc:
        messages = {
            "Blueprint contains a dependency cycle": "蓝图表依赖形成循环，无法生成有序建表 SQL",
            "Relationship endpoints must be blueprint tables": "关系引用了当前蓝图之外的表，无法生成有序建表 SQL",
        }
        raise ValueError(messages.get(str(exc), str(exc))) from None
    return "\n\n".join(
        statement.rstrip() + ";"
        for _, create_table, extras, _ in parts
        for statement in (create_table, *extras)
    )


def main(argv: Sequence[str] | None = None, *, default_format: str = "json") -> int:
    """执行模型制品导出，返回适合 shell 的退出码。"""

    args = _parser(default_format).parse_args(argv)
    try:
        if args.model is not None and args.all_models:
            raise ValueError("--model 与 --all-models 不能同时使用")
        renderers = {
            "json": render_dictionary_json,
            "markdown": render_dictionary_markdown,
            "csv": render_dictionary_csv,
            "sql": render_create_table_sql,
        }
        input_is_directory = args.input.is_dir()
        input_value = (
            _read_model_directory(args.input)
            if input_is_directory
            else json.loads(_read_input(args.input))
        )
        if args.all_models and args.format != "csv":
            raise ValueError("--all-models 仅支持 --format csv 导出")
        if isinstance(input_value, dict) and "tables" in input_value:
            if args.format != "sql":
                raise ValueError("顶层 tables 蓝图仅支持 --format sql 导出")
            if args.model is not None or args.all_models:
                raise ValueError("顶层 tables 蓝图不使用 --model 或 --all-models 选择模型")
            content = _render_blueprint_sql(input_value, args.dialect or "sqlite")
        elif (
            isinstance(input_value, dict)
            and "models" in input_value
            and args.format == "sql"
            and args.model is None
        ):
            if args.dialect is not None:
                raise ValueError("--dialect 仅适用于顶层 tables 蓝图的 SQL 导出")
            content = render_ordered_create_table_sql(_model_list(input_value))
        else:
            if args.dialect is not None:
                raise ValueError("--dialect 仅适用于顶层 tables 蓝图的 SQL 导出")
            if args.all_models:
                models = _model_list(input_value)
                dictionaries = []
                for model in models:
                    dictionary = build_field_dictionary(model)
                    dictionaries.append(dictionary)
                    if not dictionary["fields"]:
                        print(
                            "提示：模型没有字段；字段字典仍可导出，但无法生成建表 SQL。",
                            file=sys.stderr,
                        )
                    duplicate_count = _duplicate_relationship_count(dictionary)
                    if duplicate_count:
                        print(
                            f"提示：发现 {duplicate_count} 个重复关联；导出结果会保留重复项。",
                            file=sys.stderr,
                        )
                content = render_dictionary_csv_models(dictionaries)
            elif input_is_directory and args.format == "markdown" and args.model is None:
                content = _render_markdown_models(_model_list(input_value))
            else:
                model = _select_model(input_value, args.model)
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
                content = renderers[args.format](dictionary)
        _write_output(content, args.output)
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


def dictionary_main(argv: Sequence[str] | None = None) -> int:
    """运行默认输出 Markdown 的专用字典命令。"""

    return main(argv, default_format="markdown")


if __name__ == "__main__":
    raise SystemExit(main())
