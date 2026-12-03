"""Deterministic reorder worksheets from sales and stock CSV files."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, localcontext
from io import StringIO
from typing import Mapping


def preview_inventory_csv(csv_text: str) -> dict:
    """Return headers and a small sample for the upload column-mapping screen."""
    columns, records = _read_csv(csv_text)
    return {"columns": columns, "preview": records[:8], "row_count": len(records)}


def _read_csv(csv_text: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV content is required")
    try:
        rows = list(csv.reader(StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True))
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
        records.append(dict(zip(columns, (value.strip() for value in values))))
    if not records:
        raise ValueError("CSV must include at least one data row")
    return columns, records


def _mapped_columns(columns: list[str], mapping: Mapping[str, str], required: tuple[str, ...], label: str) -> None:
    if not isinstance(mapping, Mapping):
        raise ValueError(f"{label} column mapping is required")
    for field in required:
        column = mapping.get(field)
        if not isinstance(column, str) or column not in columns:
            raise ValueError(f"Choose a valid {label} {field} column")
    selected = [column for column in mapping.values() if isinstance(column, str) and column]
    if len(selected) != len(set(selected)):
        raise ValueError(f"{label} column mappings must use different columns")
    for field, column in mapping.items():
        if column and column not in columns:
            raise ValueError(f"Unknown {label} {field} column: {column}")


def _number(raw: str, label: str, row_number: int, *, minimum: Decimal = Decimal(0), strictly_positive: bool = False) -> Decimal:
    try:
        value = Decimal(raw or "0")
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid {label} in CSV row {row_number}: {raw}") from exc
    if not value.is_finite() or value < minimum or (strictly_positive and value <= 0):
        constraint = "greater than zero" if strictly_positive else "zero or greater"
        raise ValueError(f"{label.title()} in CSV row {row_number} must be {constraint}")
    return value


def _text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if value == 0:
        return "0"
    rendered = format(value, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _iso_day(raw: str, row_number: int) -> date:
    try:
        # CSV exports often include a timestamp; demand is observed by calendar day.
        return date.fromisoformat(raw[:10])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid sales date in CSV row {row_number}: {raw}") from exc


def _setting_value(
    sku: str,
    supplier: str,
    key: str,
    row_value: Decimal | None,
    sku_settings: Mapping,
    supplier_settings: Mapping,
    default: Decimal,
) -> Decimal:
    value = row_value if row_value is not None else default
    supplier_config = supplier_settings.get(supplier, {}) if supplier else {}
    if isinstance(supplier_config, Mapping) and key in supplier_config:
        value = _number(str(supplier_config[key]), key.replace("_", " "), 0, strictly_positive=(key == "pack_size"))
    sku_config = sku_settings.get(sku, {})
    if isinstance(sku_config, Mapping) and key in sku_config:
        value = _number(str(sku_config[key]), key.replace("_", " "), 0, strictly_positive=(key == "pack_size"))
    if key == "pack_size" and value <= 0:
        raise ValueError(f"Pack size for SKU {sku} must be greater than zero")
    return value


def analyze_inventory(
    sales_csv: str,
    stock_csv: str,
    *,
    sales_columns: Mapping[str, str],
    stock_columns: Mapping[str, str],
    target_cover_days: int | float | str = 14,
    sku_settings: Mapping[str, Mapping[str, int | float | str]] | None = None,
    supplier_settings: Mapping[str, Mapping[str, int | float | str]] | None = None,
    default_lead_time_days: int | float | str = 7,
    default_pack_size: int | float | str = 1,
) -> dict:
    """Join sales and stock by SKU and calculate a transparent reorder suggestion.

    Daily demand uses the inclusive span from the first to last valid sales date.
    A SKU absent from sales has no usable history and receives no numeric suggestion;
    a SKU with recorded zero sales gets a zero rate and a zero suggestion.
    ``supplier_settings`` are applied over stock-file settings, then ``sku_settings``
    take precedence over both.
    """
    sales_headers, sales_records = _read_csv(sales_csv)
    stock_headers, stock_records = _read_csv(stock_csv)
    _mapped_columns(sales_headers, sales_columns, ("sku", "date", "quantity"), "sales")
    _mapped_columns(stock_headers, stock_columns, ("sku", "on_hand"), "stock")
    if sku_settings is None:
        sku_settings = {}
    if supplier_settings is None:
        supplier_settings = {}
    if not isinstance(sku_settings, Mapping) or not isinstance(supplier_settings, Mapping):
        raise ValueError("SKU and supplier settings must be objects keyed by SKU or supplier")
    if any(not isinstance(settings, Mapping) for settings in sku_settings.values()):
        raise ValueError("Each SKU setting must be an object")
    if any(not isinstance(settings, Mapping) for settings in supplier_settings.values()):
        raise ValueError("Each supplier setting must be an object")
    cover_days = _number(str(target_cover_days), "target cover days", 0)
    lead_default = _number(str(default_lead_time_days), "default lead time", 0)
    pack_default = _number(str(default_pack_size), "default pack size", 0, strictly_positive=True)

    sales: dict[str, list[tuple[date, Decimal]]] = {}
    all_days: list[date] = []
    for row_number, row in enumerate(sales_records, start=2):
        sku = row[sales_columns["sku"]].strip()
        if not sku:
            raise ValueError(f"Sales SKU is blank in CSV row {row_number}")
        sold_on = _iso_day(row[sales_columns["date"]], row_number)
        raw_quantity = row[sales_columns["quantity"]]
        if not raw_quantity:
            raise ValueError(f"Sales quantity is blank in CSV row {row_number}")
        quantity = _number(raw_quantity, "sales quantity", row_number)
        all_days.append(sold_on)
        sales.setdefault(sku, []).append((sold_on, quantity))

    period_start, period_end = min(all_days), max(all_days)
    period_days = (period_end - period_start).days + 1
    stock_by_sku: dict[str, dict] = {}
    for row_number, row in enumerate(stock_records, start=2):
        sku = row[stock_columns["sku"]].strip()
        if not sku:
            raise ValueError(f"Stock SKU is blank in CSV row {row_number}")
        if sku in stock_by_sku:
            raise ValueError(f"Duplicate stock SKU: {sku}")
        supplier = row[stock_columns["supplier"]].strip() if stock_columns.get("supplier") else "Unassigned"
        raw_on_hand = row[stock_columns["on_hand"]]
        if not raw_on_hand:
            raise ValueError(f"On-hand stock is blank in CSV row {row_number}")
        raw_lead_time = row[stock_columns["lead_time_days"]] if stock_columns.get("lead_time_days") else ""
        raw_pack_size = row[stock_columns["pack_size"]] if stock_columns.get("pack_size") else ""
        lead_time = _number(raw_lead_time, "lead time", row_number) if raw_lead_time else None
        pack_size = _number(raw_pack_size, "pack size", row_number, strictly_positive=True) if raw_pack_size else None
        stock_by_sku[sku] = {
            "supplier": supplier or "Unassigned",
            "on_hand": _number(raw_on_hand, "on-hand stock", row_number),
            "on_order": _number(row[stock_columns["on_order"]], "stock on order", row_number) if stock_columns.get("on_order") else Decimal(0),
            "lead_time_days": lead_time,
            "pack_size": pack_size,
        }

    with localcontext() as context:
        context.prec = 28
        result_rows = []
        for sku, stock in stock_by_sku.items():
            supplier = stock["supplier"]
            lead = _setting_value(sku, supplier, "lead_time_days", stock["lead_time_days"], sku_settings, supplier_settings, lead_default)
            pack = _setting_value(sku, supplier, "pack_size", stock["pack_size"], sku_settings, supplier_settings, pack_default)
            sku_sales = sales.get(sku, [])
            observed_units = sum((quantity for _, quantity in sku_sales), Decimal(0))
            if not sku_sales:
                history_status = "no_history"
                daily_rate = target_units = net_need = suggested = None
                days_cover = None
                history_reason = "No matching SKU was found in the uploaded sales history."
            else:
                daily_rate = max(Decimal(0), observed_units / period_days)
                history_status = "zero_demand" if observed_units == 0 else "observed"
                target_units = daily_rate * (lead + cover_days)
                net_need = max(Decimal(0), target_units - stock["on_hand"] - stock["on_order"])
                suggested = (net_need / pack).to_integral_value(rounding=ROUND_CEILING) * pack
                days_cover = ((stock["on_hand"] + stock["on_order"]) / daily_rate) if daily_rate > 0 else None
                history_reason = "Sales rows are present and total mapped quantity is zero." if observed_units == 0 else "Sales rows are present for this SKU."
            result_rows.append({
                "sku": sku,
                "supplier": supplier,
                "history_status": history_status,
                "history_reason": history_reason,
                "units_sold": _text(observed_units) if sku_sales else None,
                "sales_days": len({sold_on for sold_on, _ in sku_sales}),
                "daily_sales": _text(daily_rate),
                "days_cover": _text(days_cover),
                "on_hand": _text(stock["on_hand"]),
                "on_order": _text(stock["on_order"]),
                "lead_time_days": _text(lead),
                "target_cover_days": _text(cover_days),
                "required_cover_days": _text(lead + cover_days),
                "target_stock": _text(target_units),
                "net_need": _text(net_need),
                "pack_size": _text(pack),
                "suggested_quantity": _text(suggested),
                "breakdown": {
                    "formula": "ceil(max(0, daily_sales_rate × (lead_time_days + target_cover_days) − on_hand − on_order) ÷ pack_size) × pack_size",
                    "period_days": period_days,
                    "units_sold": _text(observed_units) if sku_sales else None,
                    "daily_sales": _text(daily_rate),
                    "lead_time_days": _text(lead),
                    "target_cover_days": _text(cover_days),
                    "target_stock": _text(target_units),
                    "on_hand": _text(stock["on_hand"]),
                    "on_order": _text(stock["on_order"]),
                    "net_need_before_pack_rounding": _text(net_need),
                    "pack_size": _text(pack),
                    "suggested_quantity": _text(suggested),
                },
            })

    result_rows.sort(key=lambda row: (row["supplier"].casefold(), row["sku"].casefold(), row["sku"]))
    return {
        "period": {"start": period_start.isoformat(), "end": period_end.isoformat(), "days": period_days},
        "target_cover_days": _text(cover_days),
        "assumptions": [
            "Observed daily sales rate equals total mapped sales units divided by the inclusive calendar-day span in the sales CSV.",
            "Required stock covers lead time plus target cover days; current on-hand and on-order units are subtracted.",
            "Suggested quantity rounds the remaining need up to the next pack-size multiple.",
            "A SKU absent from sales has no usable history; its suggestion is blank. Recorded zero sales means zero demand and a zero suggestion.",
            "Days of cover uses on-hand plus on-order units divided by observed daily sales; it is blank when demand is zero or history is absent.",
            "Suggestions are planning estimates only; review and edit them before creating any purchase order.",
        ],
        "rows": result_rows,
    }


__all__ = ["analyze_inventory", "preview_inventory_csv"]
