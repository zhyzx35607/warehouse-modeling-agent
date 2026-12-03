"""Customer RFM segments from an uploaded orders CSV."""
from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from io import StringIO

MAX_CSV_BYTES = 4 * 1024 * 1024
SEGMENT_NAMES = ("High value", "Frequent", "Recent", "Lapsed")


def _read_csv(csv_text: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV content is required")
    if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("CSV must be 4 MiB or smaller")
    try:
        rows = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline="")))
    except csv.Error as exc:
        raise ValueError(f"Could not read CSV: {exc}") from exc
    if not rows:
        raise ValueError("CSV must include a header row")
    columns = [column.strip() for column in rows[0]]
    if not columns or any(not column for column in columns):
        raise ValueError("CSV column names must not be blank")
    if len(set(columns)) != len(columns):
        raise ValueError("CSV column names must be unique")

    records = []
    for row_number, values in enumerate(rows[1:], start=2):
        if not values or all(not value.strip() for value in values):
            continue
        if len(values) != len(columns):
            raise ValueError(f"CSV row {row_number} has {len(values)} values, expected {len(columns)}")
        records.append(dict(zip(columns, values)))
    if not records:
        raise ValueError("CSV must include at least one data row")
    return columns, records


def preview_csv(csv_text: str) -> dict:
    """Return mapped-column choices and a small sample for the upload screen."""
    columns, records = _read_csv(csv_text)
    return {"columns": columns, "preview": records[:12], "row_count": len(records)}


def _decimal_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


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
    """Calculate customer RFM measures and exclusive segments as of a date.

    Rows after ``analysis_date`` are outside the analysis. Frequency counts
    distinct order IDs, recency uses each customer's latest eligible order
    date, and monetary value sums the mapped signed value for eligible rows.
    """
    columns, records = _read_csv(csv_text)
    mapping = (customer_column, order_column, date_column, value_column)
    if any(column not in columns for column in mapping):
        missing = next(column for column in mapping if column not in columns)
        raise ValueError(f"Unknown mapped column: {missing}")
    if len(set(mapping)) != 4:
        raise ValueError("Customer, order, date, and value columns must be different")
    try:
        as_of = date.fromisoformat(analysis_date)
    except (TypeError, ValueError) as exc:
        raise ValueError("Analysis date must use YYYY-MM-DD") from exc
    if type(recency_days) is not int or recency_days < 0:
        raise ValueError("Recency threshold must be a non-negative whole number of days")
    if type(min_frequency) is not int or min_frequency < 1:
        raise ValueError("Frequency threshold must be a positive whole number of orders")
    try:
        monetary_threshold = Decimal(str(min_monetary_value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Monetary threshold must be a finite non-negative number") from exc
    if not monetary_threshold.is_finite() or monetary_threshold < 0:
        raise ValueError("Monetary threshold must be a finite non-negative number")

    parsed = []
    for row_number, row in enumerate(records, start=2):
        customer = row[customer_column].strip()
        order = row[order_column].strip()
        raw_date = row[date_column].strip()
        raw_value = row[value_column].strip()
        if not customer or not order:
            raise ValueError(f"CSV row {row_number} needs a customer ID and order ID")
        try:
            ordered_on = (date.fromisoformat(raw_date) if len(raw_date) == 10
                          else datetime.fromisoformat(raw_date.replace("Z", "+00:00")).date())
        except ValueError as exc:
            raise ValueError(f"Invalid order date in CSV row {row_number}: {raw_date}") from exc
        try:
            amount = Decimal(raw_value)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid order value in CSV row {row_number}: {raw_value}") from exc
        if not amount.is_finite():
            raise ValueError(f"Invalid order value in CSV row {row_number}: {raw_value}")
        if ordered_on <= as_of:
            parsed.append((row_number, customer, order, ordered_on, amount))

    max_scale = max((max(0, -amount.as_tuple().exponent) for _, _, _, _, amount in parsed), default=0)
    max_integral = max((max(0, len(amount.as_tuple().digits) + amount.as_tuple().exponent) for _, _, _, _, amount in parsed), default=0)
    precision = max(28, max_integral + max_scale + len(str(len(parsed))) + 8)
    with localcontext() as context:
        context.prec = precision
        customers: dict[str, dict] = {}
        order_owners: dict[str, str] = {}
        for row_number, customer, order, ordered_on, amount in parsed:
            owner = order_owners.setdefault(order, customer)
            if owner != customer:
                raise ValueError(f"Order ID {order} belongs to more than one customer (CSV row {row_number})")
            entry = customers.setdefault(customer, {"orders": set(), "latest_order_date": ordered_on, "monetary": Decimal(0)})
            entry["orders"].add(order)
            entry["latest_order_date"] = max(entry["latest_order_date"], ordered_on)
            entry["monetary"] += amount

        customer_rows = []
        for customer, measures in customers.items():
            frequency = len(measures["orders"])
            recency = (as_of - measures["latest_order_date"]).days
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

    return {
        "analysis_date": as_of.isoformat(),
        "thresholds": {
            "recency_days": recency_days,
            "min_frequency": min_frequency,
            "min_monetary_value": _decimal_text(monetary_threshold),
        },
        "source_row_count": len(records),
        "eligible_row_count": len(parsed),
        "excluded_future_row_count": len(records) - len(parsed),
        "eligible_order_count": len({order for _, _, order, _, _ in parsed}),
        "customer_count": len(customer_rows),
        "total_monetary_value": _decimal_text(total_monetary),
        "segments": segments,
        "customers": [
            {**row, "monetary_value": _decimal_text(row["monetary_value"])}
            for row in customer_rows
        ],
    }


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
    """Export one segment's customer measures for follow-up."""
    if segment not in SEGMENT_NAMES:
        raise ValueError("Choose one of the available customer segments")
    result = analyze_orders(
        csv_text, customer_column, order_column, date_column, value_column,
        analysis_date, recency_days, min_frequency, min_monetary_value,
    )
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["customer_id", "last_order_date", "recency_days", "frequency", "monetary_value", "segment"])
    for row in result["customers"]:
        if row["segment"] == segment:
            writer.writerow([row[key] for key in ("customer_id", "last_order_date", "recency_days", "frequency", "monetary_value", "segment")])
    return output.getvalue()
