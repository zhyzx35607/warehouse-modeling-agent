"""Revenue change breakdowns from a user-supplied CSV."""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation, localcontext
from html import escape
from io import StringIO


def _read_csv(csv_text: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV content is required")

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


def preview_csv(csv_text: str, period_column: str | None = None) -> dict:
    """Return headers, a small row sample, and all period choices if mapped."""
    columns, records = _read_csv(csv_text)
    if period_column is not None and period_column not in columns:
        raise ValueError(f"Unknown period column: {period_column}")
    periods = sorted({row[period_column].strip() for row in records if row[period_column].strip()}) if period_column else []
    return {
        "columns": columns,
        "preview": records[:12],
        "row_count": len(records),
        "period_values": periods,
    }


def _decimal_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _require_column(columns: list[str], column: str, name: str) -> None:
    if column not in columns:
        raise ValueError(f"Unknown {name} column: {column}")


def analyze_csv(
    csv_text: str,
    amount_column: str,
    period_column: str,
    dimension_column: str,
    baseline_period: str,
    current_period: str,
) -> dict:
    """Calculate each dimension group's signed arithmetic contribution."""
    columns, records = _read_csv(csv_text)
    _require_column(columns, amount_column, "amount")
    _require_column(columns, period_column, "period")
    _require_column(columns, dimension_column, "dimension")
    if len({amount_column, period_column, dimension_column}) != 3:
        raise ValueError("Amount, period, and dimension columns must be different")
    if not baseline_period or not current_period or baseline_period == current_period:
        raise ValueError("Choose two different periods")

    period_values = {row[period_column].strip() for row in records}
    if baseline_period not in period_values or current_period not in period_values:
        raise ValueError("Both selected periods must be present in the CSV")

    selected = []
    for row_number, row in enumerate(records, start=2):
        period = row[period_column].strip()
        if period not in {baseline_period, current_period}:
            continue
        raw_amount = row[amount_column].strip()
        try:
            amount = Decimal(raw_amount)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid amount in CSV row {row_number}: {raw_amount}") from exc
        if not amount.is_finite():
            raise ValueError(f"Invalid amount in CSV row {row_number}: {raw_amount}")
        dimension = row[dimension_column].strip() or "(blank)"
        selected.append((period, dimension, amount))

    max_scale = max((max(0, -amount.as_tuple().exponent) for _, _, amount in selected), default=0)
    max_integral = max((max(0, len(amount.as_tuple().digits) + amount.as_tuple().exponent) for _, _, amount in selected), default=0)
    precision = max(28, max_integral + max_scale + len(str(len(selected))) + 4)
    with localcontext() as context:
        context.prec = precision
        totals: dict[str, dict[str, Decimal]] = {}
        for period, dimension, amount in selected:
            group = totals.setdefault(dimension, {baseline_period: Decimal(0), current_period: Decimal(0)})
            group[period] += amount

        groups = [
            {
                "dimension": dimension,
                "baseline": values[baseline_period],
                "current": values[current_period],
                "contribution": values[current_period] - values[baseline_period],
            }
            for dimension, values in totals.items()
        ]
        groups.sort(key=lambda group: (-abs(group["contribution"]), group["dimension"].casefold(), group["dimension"]))
        baseline_total = sum((group["baseline"] for group in groups), Decimal(0))
        current_total = sum((group["current"] for group in groups), Decimal(0))
        total_change = current_total - baseline_total
        contribution_total = sum((group["contribution"] for group in groups), Decimal(0))
        reconciliation_delta = contribution_total - total_change

    return {
        "columns": columns,
        "preview": records[:12],
        "row_count": len(records),
        "amount_column": amount_column,
        "period_column": period_column,
        "dimension_column": dimension_column,
        "baseline_period": baseline_period,
        "current_period": current_period,
        "baseline_total": _decimal_text(baseline_total),
        "current_total": _decimal_text(current_total),
        "total_change": _decimal_text(total_change),
        "contribution_total": _decimal_text(contribution_total),
        "reconciliation_delta": _decimal_text(reconciliation_delta),
        "groups": [
            {
                "dimension": group["dimension"],
                "baseline": _decimal_text(group["baseline"]),
                "current": _decimal_text(group["current"]),
                "contribution": _decimal_text(group["contribution"]),
            }
            for group in groups
        ],
    }


def export_csv(
    csv_text: str,
    amount_column: str,
    period_column: str,
    dimension_column: str,
    baseline_period: str,
    current_period: str,
) -> str:
    result = analyze_csv(csv_text, amount_column, period_column, dimension_column, baseline_period, current_period)
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["dimension", f"baseline ({baseline_period})", f"current ({current_period})", "contribution"])
    for group in result["groups"]:
        writer.writerow([group["dimension"], group["baseline"], group["current"], group["contribution"]])
    writer.writerow(["TOTAL", result["baseline_total"], result["current_total"], result["total_change"]])
    return output.getvalue()


def _waterfall_svg(result: dict) -> str:
    groups = result["groups"]
    values = [Decimal(result["baseline_total"]), Decimal(result["current_total"])]
    running = Decimal(result["baseline_total"])
    bars = [("Baseline", Decimal(0), running, "total")]
    for group in groups:
        contribution = Decimal(group["contribution"])
        next_value = running + contribution
        bars.append((group["dimension"], running, next_value, "up" if contribution >= 0 else "down"))
        values.extend((running, next_value))
        running = next_value
    bars.append(("Current", Decimal(0), running, "total"))
    minimum, maximum = min(values + [Decimal(0)]), max(values + [Decimal(0)])
    if minimum == maximum:
        minimum, maximum = Decimal(-1), Decimal(1)
    span = maximum - minimum
    width = max(640, len(bars) * 100)
    height, left, right, top, bottom = 340, 66, 24, 25, 100
    plot_height = height - top - bottom
    y = lambda value: top + float((maximum - value) / span) * plot_height
    zero_y = y(Decimal(0))
    slot = (width - left - right) / len(bars)
    bar_width = min(48, slot * 0.58)
    elements = [f'<line x1="{left}" y1="{zero_y:.1f}" x2="{width-right}" y2="{zero_y:.1f}" stroke="#9ca3af"/>']
    for index, (label, start, end, kind) in enumerate(bars):
        x = left + index * slot + (slot - bar_width) / 2
        if index:
            connector_value = end if index == len(bars) - 1 and kind == "total" else start
            connector_y = y(connector_value)
            previous_x = left + (index - 1) * slot + (slot - bar_width) / 2 + bar_width
            elements.append(f'<line x1="{previous_x:.1f}" y1="{connector_y:.1f}" x2="{x:.1f}" y2="{connector_y:.1f}" stroke="#9ca3af" stroke-dasharray="3 3"/>')
        y_top, y_bottom = min(y(start), y(end)), max(y(start), y(end))
        color = {"total": "#315c73", "up": "#178b72", "down": "#cc5d57"}[kind]
        elements.append(f'<rect x="{x:.1f}" y="{y_top:.1f}" width="{bar_width:.1f}" height="{max(2, y_bottom-y_top):.1f}" fill="{color}" rx="3"/>')
        amount = end if kind == "total" else end - start
        label_y = max(top + 12, y_top - 7) if amount >= 0 else min(height - bottom + 16, y_bottom + 17)
        elements.append(f'<text x="{x+bar_width/2:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="11">{escape(_decimal_text(amount))}</text>')
        elements.append(f'<text x="{x+bar_width/2:.1f}" y="{height-bottom+22}" text-anchor="end" transform="rotate(-38 {x+bar_width/2:.1f} {height-bottom+22})" font-size="11">{escape(label)}</text>')
    return f'<svg role="img" aria-label="Revenue contribution waterfall" viewBox="0 0 {width} {height}" width="100%" height="{height}">{"".join(elements)}</svg>'


def export_html(
    csv_text: str,
    amount_column: str,
    period_column: str,
    dimension_column: str,
    baseline_period: str,
    current_period: str,
) -> str:
    result = analyze_csv(csv_text, amount_column, period_column, dimension_column, baseline_period, current_period)
    rows = "".join(
        "<tr>" + "".join(f"<td>{escape(str(group[key]))}</td>" for key in ("dimension", "baseline", "current", "contribution")) + "</tr>"
        for group in result["groups"]
    )
    totals = "<tr><th>TOTAL</th>" + "".join(
        f"<th>{escape(result[key])}</th>" for key in ("baseline_total", "current_total", "total_change")
    ) + "</tr>"
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Revenue change breakdown</title>
<style>body{{font:16px system-ui,sans-serif;max-width:1100px;margin:36px auto;padding:0 20px;color:#17232b}}p{{line-height:1.6;color:#46545d}}table{{border-collapse:collapse;width:100%;margin-top:24px}}td,th{{padding:10px;border-bottom:1px solid #d8e0e4;text-align:right}}td:first-child,th:first-child{{text-align:left}}svg{{margin-top:15px;overflow:visible}}</style>
<h1>Revenue change breakdown</h1>
<p>{escape(dimension_column)} contribution from {escape(baseline_period)} to {escape(current_period)}. This is an arithmetic breakdown of the selected periods and does not establish a causal explanation.</p>
<p>{escape(result['baseline_total'])} → {escape(result['current_total'])} · total change {escape(result['total_change'])}</p>
{_waterfall_svg(result)}
<table><thead><tr><th>{escape(dimension_column)}</th><th>Baseline</th><th>Current</th><th>Contribution</th></tr></thead><tbody>{rows}{totals}</tbody></table>
</html>"""


__all__ = ["analyze_csv", "export_csv", "export_html", "preview_csv"]
