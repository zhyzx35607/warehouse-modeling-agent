"""关联指标影响分析的命令行入口。

该入口故意只负责参数解析和文件输出，关联计算交给
``join_metric_impact.core``。核心实现会把 CSV 导入内存 SQLite 后执行
关联查询，因此命令行结果和导出的 SQL 使用同一套语义。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from warehouse_demo.dialects import render_blueprint

from .core import analyze_join_metric_impact


class ChineseHelpFormatter(argparse.HelpFormatter):
    """将 argparse 默认的 usage 标题翻译成简体中文。"""

    def _format_usage(self, usage: str | None, actions: Any, groups: Any, prefix: str | None) -> str:
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace("usage:", "用法：", 1)


def _key_pair(value: str) -> dict[str, str]:
    left, separator, right = value.partition("=")
    left = left.strip()
    right = right.strip()
    if not separator or not left or not right:
        raise argparse.ArgumentTypeError("关联字段格式应为左表字段=右表字段")
    return {"left": left, "right": right}


def _measure(value: str) -> tuple[str, str]:
    side, separator, column = value.partition(":")
    side = side.strip().lower()
    column = column.strip()
    if not separator or side not in {"left", "right"} or not column:
        raise argparse.ArgumentTypeError("指标字段格式应为 left:字段名 或 right:字段名")
    return side, column


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")


def _json_ready(value: Any) -> Any:
    """把核心返回值转换为可序列化对象，同时保留 Decimal 的数值语义。"""

    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    # Decimal and other numeric scalar types are commonly returned by SQLite
    # adapters.  Converting only values that json cannot encode keeps integers
    # and floats readable while avoiding a hard dependency on a DB driver.
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        if hasattr(value, "__float__"):
            return float(value)
        return str(value)
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="使用真实 SQLite 关联两份 CSV，并核对指定指标在关联前后的变化。",
        epilog=(
            "示例：warehouse-join-metric-impact orders.csv customers.csv "
            "--model model.json --relation orders_customers --measure left:amount "
            "--join-type left --report-out report.json --sql-out verify.sql；"
            "兼容旧模式：--key customer_id=customer_id"
        ),
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument("left_csv", type=Path, metavar="左表CSV", help="左表 CSV 文件路径")
    parser.add_argument("right_csv", type=Path, metavar="右表CSV", help="右表 CSV 文件路径")
    parser.add_argument(
        "--key",
        type=_key_pair,
        metavar="左字段=右字段",
        help="旧模式的单个等值关联字段映射，格式为左表字段=右表字段",
    )
    parser.add_argument(
        "--model",
        type=Path,
        metavar="模型JSON",
        help="包含 tables 和 relationships 的模型 JSON 文件",
    )
    parser.add_argument(
        "--relation",
        metavar="关系名",
        help="模型模式下要分析的关系名称，须与 --model 同时提供",
    )
    parser.add_argument(
        "--measure",
        required=True,
        type=_measure,
        metavar="left:字段名|right:字段名",
        help="需要核对的数值字段，格式为 left:字段名 或 right:字段名",
    )
    parser.add_argument(
        "--join-type",
        "--type",
        choices=("left", "inner"),
        default="left",
        dest="join_type",
        help="关联方式，left 保留左表全部记录，inner 只保留匹配记录，默认 left",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        metavar="文件",
        help="分析报告 JSON 保存路径，省略时只输出到标准输出",
    )
    parser.add_argument(
        "--sql-out",
        type=Path,
        metavar="文件",
        help="真实 SQLite 校验 SQL 保存路径",
    )
    return parser


def _run(args: argparse.Namespace) -> dict[str, Any]:
    _validate_output_paths(args)
    if bool(args.model) != bool(args.relation):
        raise ValueError("--model 与 --relation 必须同时提供")
    if args.model:
        if args.key is not None:
            raise ValueError("模型模式不能与旧模式 --key 同时使用")
        if args.measure[0] != "left":
            raise ValueError("模型模式只支持左侧事实表指标，请使用 --measure left:字段名")
        relationship = _load_model_relationship(args.model, args.relation)
        left_name = relationship["source_table"]
        right_name = relationship["target_table"]
        key_pairs = [{
            "left": relationship["source_columns"][0],
            "right": relationship["target_columns"][0],
        }]
    else:
        if args.key is None:
            raise ValueError("旧模式必须提供 --key，或使用 --model 与 --relation")
        left_name = args.left_csv.stem
        right_name = args.right_csv.stem
        key_pairs = [args.key]

    # ``utf-8-sig`` handles files produced by spreadsheet tools while still
    # accepting regular UTF-8 CSV files.  The core performs CSV validation and
    # executes the resulting query in SQLite.
    left_text = args.left_csv.read_text(encoding="utf-8-sig")
    right_text = args.right_csv.read_text(encoding="utf-8-sig")
    measure_side, measure_column = args.measure
    result = analyze_join_metric_impact(
        left_text,
        right_text,
        key_pairs=key_pairs,
        join_type=args.join_type,
        measure_side=measure_side,
        measure_column=measure_column,
        left_name=left_name,
        right_name=right_name,
    )
    if not isinstance(result, Mapping):
        raise ValueError("关联指标分析返回了无效结果")
    report = dict(result)
    report.setdefault("left_csv", args.left_csv.name)
    report.setdefault("right_csv", args.right_csv.name)
    report["report_out"] = args.report_out.name if args.report_out else None
    report["sql_out"] = args.sql_out.name if args.sql_out else None
    measure_source = f"{left_name if measure_side == 'left' else right_name}.{measure_column}"
    if measure_side == "left":
        report["scope"] = (
            f"本报告分析左侧事实表 {measure_source} 经由 {right_name} 关联后的指标变化；"
            "右表重复关联键可能造成行扇出，inner 关联会丢弃未匹配的左表行。"
        )
    else:
        report["scope"] = (
            f"本报告分析右表 {measure_source} 经由左表 {left_name} 关联后的指标变化；"
            "左表重复关联键可能放大右表指标，未匹配的右表行不计入关联结果。"
        )
    breakdown = report.get("impact_breakdown", {})
    duplicate_impact = breakdown.get("duplicate_matches", {})
    unmatched_impact = breakdown.get("unmatched_rows", {})
    expanded_rows = duplicate_impact.get("additional_rows", 0)
    unmatched_rows = unmatched_impact.get("source_rows", 0)
    removed_rows = unmatched_impact.get("removed_rows", 0)
    measure_label = "左表" if measure_side == "left" else "右表"
    report["summary"] = [
        (
            f"重复键扇出增加 {expanded_rows} 行，指标变化为 "
            f"{duplicate_impact.get('sum_delta', 0)}。"
        ),
        (
            f"未匹配{measure_label}行共 {unmatched_rows} 行；其中 {removed_rows} 行未进入"
            f"关联结果，相关指标变化为 {unmatched_impact.get('sum_delta', 0)}。"
        ),
        f"关联前{measure_label} {measure_source} 指标合计为 "
        f"{report.get(measure_side, {}).get('sum')}，关联后为 {report.get('joined', {}).get('sum')}。",
    ]
    return report


def _load_model_relationship(model_path: Path, relation_name: str) -> dict[str, Any]:
    """沿用模型导出使用的蓝图校验，选取单键命名关系。"""

    model = json.loads(model_path.read_text(encoding="utf-8-sig"))
    if not isinstance(model, Mapping):
        raise ValueError("模型 JSON 顶层必须是对象")

    relationships = model.get("relationships")
    if not isinstance(relationships, Sequence) or isinstance(relationships, (str, bytes)):
        raise ValueError("模型 JSON 的 relationships 必须是数组")
    matches = [
        relationship
        for relationship in relationships
        if isinstance(relationship, Mapping) and relationship.get("name") == relation_name
    ]
    if len(matches) != 1:
        if not matches:
            raise ValueError(f"模型中不存在关系 {relation_name!r}")
        raise ValueError(f"模型中关系名 {relation_name!r} 不唯一")
    relationship = matches[0]

    source_columns = _model_single_column(
        relationship.get("source_columns", [relationship.get("source_column")]), "source_columns"
    )
    target_columns = _model_single_column(
        relationship.get("target_columns", [relationship.get("target_column")]), "target_columns"
    )
    try:
        render_blueprint(model, "sqlite")
    except ValueError as exc:
        raise ValueError(f"模型定义无效：{exc}") from None

    return {
        "source_table": relationship["source_table"],
        "source_columns": source_columns,
        "target_table": relationship["target_table"],
        "target_columns": target_columns,
    }


def _model_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"模型 {label} 必须是非空文本")
    return value


def _model_single_column(value: Any, label: str) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 1:
        raise ValueError(f"模型关系 {label} 必须且只能包含一个字段")
    return [_model_text(value[0], f"关系 {label} 字段")]


def _validate_output_paths(args: argparse.Namespace) -> None:
    input_paths = [args.left_csv.resolve(), args.right_csv.resolve()]
    if args.model is not None:
        input_paths.append(args.model.resolve())
    output_paths = [
        path.resolve() for path in (args.report_out, args.sql_out) if path is not None
    ]
    for index, output_path in enumerate(output_paths):
        protected_paths = input_paths + output_paths[:index]
        if any(
            output_path == protected_path
            or (
                output_path.exists()
                and protected_path.exists()
                and output_path.samefile(protected_path)
            )
            for protected_path in protected_paths
        ):
            raise ValueError("报告与 SQL 输出必须使用不同路径，且不能覆盖输入 CSV 或模型文件")


def main(argv: Sequence[str] | None = None) -> int:
    """执行关联指标影响分析并返回适合 shell 的退出码。"""

    parser = _parser()
    args = parser.parse_args(argv)
    try:
        result = _run(args)
        result = _json_ready(result)
        sql = result.get("verification_sql") or result.get("sql")
        if args.sql_out:
            if not isinstance(sql, str) or not sql.strip():
                raise ValueError("核心结果未提供可执行的 SQLite 校验 SQL")
            _write_text(args.sql_out, sql.rstrip() + "\n")
        if args.report_out:
            _write_text(args.report_out, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    except (OSError, UnicodeError, ValueError, TypeError, sqlite3.Error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
