"""按订单明细计算客户 RFM 指标与跟进分组。"""
from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from io import StringIO

MAX_CSV_BYTES = 4 * 1024 * 1024
SEGMENT_NAMES = ("High value", "Frequent", "Recent", "Lapsed")
SEGMENT_LABELS = {
    "High value": "高价值",
    "Frequent": "高频",
    "Recent": "近期",
    "Lapsed": "流失风险",
}


def _read_csv(csv_text: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("请提供订单 CSV 内容")
    if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("CSV 不得超过 4 MiB")
    try:
        rows = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True))
    except csv.Error as exc:
        raise ValueError(f"无法读取 CSV：{exc}") from exc
    if not rows:
        raise ValueError("CSV 必须包含表头")
    columns = [column.strip() for column in rows[0]]
    if any(not column for column in columns):
        raise ValueError("CSV 列名不能为空")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV 列名必须唯一")

    records = []
    for row_number, values in enumerate(rows[1:], start=2):
        if not values or all(not value.strip() for value in values):
            continue
        if len(values) != len(columns):
            raise ValueError(f"CSV 第 {row_number} 行包含 {len(values)} 个值，预期 {len(columns)} 个")
        records.append(dict(zip(columns, values)))
    if not records:
        raise ValueError("CSV 必须至少包含一条订单明细")
    return columns, records


def preview_csv(csv_text: str) -> dict:
    """返回字段映射选项和最多 12 行样例。"""
    columns, records = _read_csv(csv_text)
    return {"columns": columns, "preview": records[:12], "row_count": len(records)}


def _decimal_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _parse_order_date(raw_date: str, row_number: int) -> date:
    try:
        return (
            date.fromisoformat(raw_date)
            if len(raw_date) == 10
            else datetime.fromisoformat(raw_date.replace("Z", "+00:00")).date()
        )
    except ValueError as exc:
        raise ValueError(f"CSV 第 {row_number} 行的订单日期无效：{raw_date}") from exc


def _thresholds(recency_days: int, min_frequency: int, min_monetary_value: str | int | float):
    if type(recency_days) is not int or recency_days < 0:
        raise ValueError("最近购买天数阈值必须是大于等于 0 的整数")
    if type(min_frequency) is not int or min_frequency < 1:
        raise ValueError("购买订单数阈值必须是大于等于 1 的整数")
    try:
        monetary_threshold = Decimal(str(min_monetary_value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("消费金额阈值必须是非负有限数值") from exc
    if not monetary_threshold.is_finite() or monetary_threshold < 0:
        raise ValueError("消费金额阈值必须是非负有限数值")
    return monetary_threshold


def analyze_orders(
    csv_text: str,
    customer_column: str,
    order_column: str,
    date_column: str,
    value_column: str,
    analysis_date: str,
    recency_days: int = 90,
    min_frequency: int = 3,
    min_monetary_value: str | int | float = "500",
) -> dict:
    """汇总订单明细后计算客户 RFM 值和互斥分组。

    R 为统计日期与最近订单日期的日历日差，F 为不同订单数，M 为
    统计日期内订单金额合计。订单金额是映射金额列的明细行合计。
    """
    columns, records = _read_csv(csv_text)
    mapping = (customer_column, order_column, date_column, value_column)
    missing = next((column for column in mapping if column not in columns), None)
    if missing is not None:
        raise ValueError(f"字段映射不存在：{missing}")
    if len(set(mapping)) != 4:
        raise ValueError("客户、订单、日期和金额字段必须各不相同")
    try:
        as_of = date.fromisoformat(analysis_date)
    except (TypeError, ValueError) as exc:
        raise ValueError("统计日期须使用 YYYY-MM-DD 格式") from exc
    monetary_threshold = _thresholds(recency_days, min_frequency, min_monetary_value)

    eligible_rows = []
    for row_number, row in enumerate(records, start=2):
        ordered_on = _parse_order_date(row[date_column].strip(), row_number)
        if ordered_on > as_of:
            continue
        customer = row[customer_column].strip()
        order = row[order_column].strip()
        if not customer or not order:
            raise ValueError(f"CSV 第 {row_number} 行缺少客户 ID 或订单 ID")
        try:
            amount = Decimal(row[value_column].strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"CSV 第 {row_number} 行的订单金额无效：{row[value_column]}") from exc
        if not amount.is_finite():
            raise ValueError(f"CSV 第 {row_number} 行的订单金额无效：{row[value_column]}")
        eligible_rows.append((row_number, customer, order, ordered_on, amount))

    max_scale = max((max(0, -amount.as_tuple().exponent) for _, _, _, _, amount in eligible_rows), default=0)
    max_integral = max(
        (max(0, len(amount.as_tuple().digits) + amount.as_tuple().exponent)
         for _, _, _, _, amount in eligible_rows),
        default=0,
    )
    precision = max(28, max_integral + max_scale + len(str(len(eligible_rows))) + 8)
    with localcontext() as context:
        context.prec = precision
        orders: dict[tuple[str, str], dict] = {}
        order_owners: dict[str, str] = {}
        for row_number, customer, order, ordered_on, amount in eligible_rows:
            owner = order_owners.setdefault(order, customer)
            if owner != customer:
                raise ValueError(f"订单号 {order} 在不同客户之间重复（CSV 第 {row_number} 行）")
            order_key = (customer, order)
            order_data = orders.get(order_key)
            if order_data is None:
                orders[order_key] = {"date": ordered_on, "amount": amount, "line_count": 1}
            else:
                if order_data["date"] != ordered_on:
                    raise ValueError(f"订单号 {order} 的日期不一致（CSV 第 {row_number} 行）")
                order_data["amount"] += amount
                order_data["line_count"] += 1

        customer_totals: dict[str, dict] = {}
        for (customer, _), order_data in orders.items():
            measures = customer_totals.setdefault(
                customer,
                {"latest_order_date": order_data["date"], "monetary": Decimal(0), "frequency": 0},
            )
            measures["latest_order_date"] = max(measures["latest_order_date"], order_data["date"])
            measures["monetary"] += order_data["amount"]
            measures["frequency"] += 1

        customer_rows = []
        for customer, measures in customer_totals.items():
            recency = (as_of - measures["latest_order_date"]).days
            frequency = measures["frequency"]
            monetary = measures["monetary"]
            if recency > recency_days:
                segment = "Lapsed"
            elif frequency >= min_frequency and monetary >= monetary_threshold:
                segment = "High value"
            elif frequency >= min_frequency:
                segment = "Frequent"
            else:
                segment = "Recent"
            customer_rows.append({
                "customer_id": customer,
                "last_order_date": measures["latest_order_date"].isoformat(),
                "recency_days": recency,
                "frequency": frequency,
                "monetary_value": monetary,
                "segment": segment,
            })
        customer_rows.sort(key=lambda row: (row["customer_id"].casefold(), row["customer_id"]))

        totals = {name: Decimal(0) for name in SEGMENT_NAMES}
        counts = {name: 0 for name in SEGMENT_NAMES}
        for row in customer_rows:
            totals[row["segment"]] += row["monetary_value"]
            counts[row["segment"]] += 1
        total_monetary = sum(totals.values(), Decimal(0))
        segments = []
        for name in SEGMENT_NAMES:
            share = totals[name] * Decimal(100) / total_monetary if total_monetary else Decimal(0)
            segments.append({
                "name": name,
                "customer_count": counts[name],
                "revenue_contribution": _decimal_text(totals[name]),
                "revenue_share_pct": _decimal_text(share.quantize(Decimal("0.01"))),
            })
        order_preview = [
            {
                "customer_id": customer,
                "order_id": order,
                "order_date": order_data["date"].isoformat(),
                "line_count": order_data["line_count"],
                "monetary_value": _decimal_text(order_data["amount"]),
            }
            for (customer, order), order_data in sorted(
                orders.items(), key=lambda item: (item[1]["date"], item[0][0].casefold(), item[0][1])
            )[:12]
        ]

    return {
        "analysis_date": as_of.isoformat(),
        "thresholds": {
            "recency_days": recency_days,
            "min_frequency": min_frequency,
            "min_monetary_value": _decimal_text(monetary_threshold),
        },
        "source_row_count": len(records),
        "eligible_row_count": len(eligible_rows),
        "excluded_future_row_count": len(records) - len(eligible_rows),
        "eligible_order_count": len(orders),
        "order_preview": order_preview,
        "customer_count": len(customer_rows),
        "total_monetary_value": _decimal_text(total_monetary),
        "segments": segments,
        "customers": [
            {**row, "monetary_value": _decimal_text(row["monetary_value"])}
            for row in customer_rows
        ],
    }


def _segment_rule(segment: str, result: dict) -> str:
    recency = result["thresholds"]["recency_days"]
    frequency = result["thresholds"]["min_frequency"]
    monetary = result["thresholds"]["min_monetary_value"]
    rules = {
        "High value": f"最近购买不超过 {recency} 天、购买订单数不少于 {frequency} 笔、累计消费金额不少于 {monetary}",
        "Frequent": f"最近购买不超过 {recency} 天、购买订单数不少于 {frequency} 笔、累计消费金额低于 {monetary}",
        "Recent": f"最近购买不超过 {recency} 天、购买订单数少于 {frequency} 笔",
        "Lapsed": f"最近购买超过 {recency} 天",
    }
    return rules[segment]


def export_csv(
    csv_text: str,
    customer_column: str,
    order_column: str,
    date_column: str,
    value_column: str,
    analysis_date: str,
    segment: str,
    recency_days: int = 90,
    min_frequency: int = 3,
    min_monetary_value: str | int | float = "500",
) -> str:
    """导出一个分组的客户名单，并附统计日期和本次分组规则。"""
    if segment not in SEGMENT_NAMES:
        raise ValueError("请选择有效的客户分组")
    result = analyze_orders(
        csv_text, customer_column, order_column, date_column, value_column,
        analysis_date, recency_days, min_frequency, min_monetary_value,
    )
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["# 统计日期", result["analysis_date"]])
    writer.writerow(["# 导出分组", SEGMENT_LABELS[segment]])
    writer.writerow(["# 分组规则", _segment_rule(segment, result)])
    writer.writerow(["customer_id", "last_order_date", "recency_days", "frequency", "monetary_value", "segment"])
    for row in result["customers"]:
        if row["segment"] == segment:
            writer.writerow([
                row["customer_id"], row["last_order_date"], row["recency_days"],
                row["frequency"], row["monetary_value"], SEGMENT_LABELS[row["segment"]],
            ])
    return output.getvalue()
