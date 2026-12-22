"""通过命令行预览并导出两份 CSV 的字段关联结果。"""
from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from . import export_csv, export_sql, preview_csv


def _key_pair(value: str) -> dict[str, str]:
    left, separator, right = value.partition("=")
    if not separator or not left or not right:
        raise argparse.ArgumentTypeError("关联字段格式应为左表字段=右表字段")
    return {"left": left, "right": right}


def _output_column(value: str) -> dict[str, str]:
    side, separator, column = value.partition(":")
    if not separator or side not in {"left", "right"} or not column:
        raise argparse.ArgumentTypeError("输出字段格式应为 left:字段名 或 right:字段名")
    return {"side": side, "column": column}


def _write_text(path: str, content: str) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8", newline="")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="按一个或多个字段关联两份 CSV，查看预览、未匹配记录和对应 SQL。",
        epilog=(
            "示例：python -m warehouse_modeling_agent.join_preview customers.csv orders.csv "
            "--key customer_id=customer_id --type left --csv-out joined.csv"
        ),
    )
    parser.add_argument("left_csv", help="左侧 CSV 文件路径")
    parser.add_argument("right_csv", help="右侧 CSV 文件路径")
    parser.add_argument(
        "--key", action="append", required=True, type=_key_pair, metavar="左字段=右字段",
        help="关联字段映射，可重复以组合多个字段",
    )
    parser.add_argument(
        "--type", choices=("inner", "left"), default="left", dest="join_type",
        help="连接方式，默认 left（左连接）",
    )
    parser.add_argument(
        "--column", action="append", type=_output_column, dest="output_columns",
        metavar="来源:字段名", help="输出字段，可重复；省略时输出全部字段",
    )
    parser.add_argument("--preview-limit", type=int, default=20, help="显示的结果行数，默认 20")
    parser.add_argument("--csv-out", help="完整关联结果 CSV 的保存路径")
    parser.add_argument("--sql-out", help="对应 SQL 的保存路径")
    args = parser.parse_args(argv)

    if args.preview_limit < 0:
        parser.error("--preview-limit 必须大于或等于 0")

    try:
        left_path = Path(args.left_csv)
        right_path = Path(args.right_csv)
        left_text = left_path.read_text(encoding="utf-8-sig")
        right_text = right_path.read_text(encoding="utf-8-sig")
        result = preview_csv(
            left_text,
            right_text,
            left_name=left_path.stem,
            right_name=right_path.stem,
            key_pairs=args.key,
            join_type=args.join_type,
            output_columns=args.output_columns,
        )
        sql = export_sql(result)
        if args.csv_out:
            _write_text(args.csv_out, export_csv(result))
        if args.sql_out:
            _write_text(args.sql_out, sql + "\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(json.dumps({
        "左表": {"名称": result["left_name"], "输入行数": result["stats"]["left_row_count"]},
        "右表": {"名称": result["right_name"], "输入行数": result["stats"]["right_row_count"]},
        "连接方式": "左连接" if args.join_type == "left" else "内连接",
        "关联字段": result["key_pairs"],
        "匹配情况": {
            "左表已匹配行数": result["stats"]["matched_left_rows"],
            "左表未匹配行数": result["stats"]["unmatched_left_rows"],
            "右表已匹配行数": result["stats"]["matched_right_rows"],
            "右表未匹配行数": result["stats"]["unmatched_right_rows"],
        },
        "关联后行数": result["stats"]["output_row_count"],
        "预览行": result["preview_rows"][:args.preview_limit],
        "左表未匹配明细": result["unmatched_left_examples"],
        "右表未匹配明细": result["unmatched_right_examples"],
        "重复键展开示例": result["expansion_examples"],
        "结果 CSV": args.csv_out,
        "SQL 文件": args.sql_out,
        "SQL": sql,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
