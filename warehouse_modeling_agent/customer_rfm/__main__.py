"""中文命令行入口：python -m warehouse_modeling_agent.customer_rfm。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .core import SEGMENT_LABELS, analyze_orders, export_csv


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="导入订单 CSV，汇总订单明细并计算客户 RFM 分组。",
        epilog=(
            "示例：python -m warehouse_modeling_agent.customer_rfm examples/customer_rfm/orders.csv "
            "--customer-column customer_id --order-column order_id --date-column order_date "
            "--value-column line_amount --analysis-date 2024-03-31 --segment 高价值 --output 高价值客户.csv"
        ),
    )
    parser.add_argument("csv_file", type=Path, help="订单 CSV 文件，编码为 UTF-8")
    parser.add_argument("--customer-column", required=True, help="客户编号字段名")
    parser.add_argument("--order-column", required=True, help="订单编号字段名")
    parser.add_argument("--date-column", required=True, help="订单日期字段名")
    parser.add_argument("--value-column", required=True, help="订单明细金额字段名，可包含负数退款")
    parser.add_argument("--analysis-date", required=True, help="统计日期，格式 YYYY-MM-DD")
    parser.add_argument("--recency-days", type=int, default=90, help="近期购买天数阈值，默认 90")
    parser.add_argument("--min-frequency", type=int, default=3, help="高频与高价值订单数阈值，默认 3")
    parser.add_argument("--min-monetary-value", default="500", help="高价值累计金额阈值，默认 500")
    parser.add_argument("--segment", choices=tuple(SEGMENT_LABELS.values()), help="只导出指定分组 CSV")
    parser.add_argument("--output", type=Path, help="导出文件路径；指定 --segment 后可用")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.output and not args.segment:
        parser.error("--output 需要同时指定 --segment")
    try:
        csv_text = args.csv_file.read_text(encoding="utf-8-sig")
        options = (
            csv_text, args.customer_column, args.order_column, args.date_column,
            args.value_column, args.analysis_date, args.recency_days,
            args.min_frequency, args.min_monetary_value,
        )
        if args.segment:
            segment = next(name for name, label in SEGMENT_LABELS.items() if label == args.segment)
            content = export_csv(*options[:6], segment, *options[6:])
            if args.output:
                args.output.write_text(content, encoding="utf-8-sig", newline="")
                print(f"已导出 {args.output}")
            else:
                sys.stdout.write(content)
            return 0
        result = analyze_orders(*options)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
