"""DuckDB cohort analysis for an orders CSV."""
from __future__ import annotations

import csv
import io
import tempfile
from pathlib import Path
from typing import Any

import duckdb


COLUMNS = [
    "cohort_month",
    "activity_month",
    "age_month",
    "cohort_size",
    "returning_customers",
    "retention_rate",
    "repeat_revenue",
    "period_complete",
    "cohort_complete",
]


def _identifier(name: str) -> str:
    if not name or not name.strip():
        raise ValueError("column names cannot be empty")
    return '"' + name.replace('"', '""') + '"'


def _path_literal(path: str | Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def build_cohort_sql(
    csv_path: str | Path,
    customer_column: str,
    date_column: str,
    value_column: str | None = None,
) -> str:
    """Build the DuckDB query used for the long-form cohort table."""
    customer = _identifier(customer_column)
    order_date = _identifier(date_column)
    revenue = f"try_cast({_identifier(value_column)} AS DOUBLE)" if value_column else "NULL::DOUBLE"
    return f"""-- Latest observed month is marked incomplete because the CSV may contain a partial month.
WITH source AS (
    SELECT
        NULLIF(TRIM(CAST({customer} AS VARCHAR)), '') AS customer_id,
        try_cast({order_date} AS DATE) AS order_date,
        {revenue} AS order_value
    FROM read_csv_auto({_path_literal(csv_path)}, header = true)
), clean AS (
    SELECT customer_id, order_date, date_trunc('month', order_date)::DATE AS activity_month,
           coalesce(order_value, 0) AS order_value
    FROM source
    WHERE customer_id IS NOT NULL AND order_date IS NOT NULL
), first_purchase AS (
    SELECT customer_id, min(activity_month) AS cohort_month
    FROM clean GROUP BY customer_id
), cohort_sizes AS (
    SELECT cohort_month, count(*)::INTEGER AS cohort_size
    FROM first_purchase GROUP BY cohort_month
), customer_month AS (
    SELECT customer_id, activity_month, sum(order_value) AS month_revenue
    FROM clean GROUP BY customer_id, activity_month
), activity AS (
    SELECT f.cohort_month, m.activity_month,
           count(*)::INTEGER AS returning_customers,
           sum(CASE WHEN m.activity_month > f.cohort_month THEN m.month_revenue ELSE 0 END) AS repeat_revenue
    FROM first_purchase f
    JOIN customer_month m USING (customer_id)
    GROUP BY f.cohort_month, m.activity_month
), bounds AS (
    SELECT max(activity_month) AS latest_month FROM clean
), grid AS (
    SELECT c.cohort_month, c.cohort_size, months.activity_month, b.latest_month
    FROM cohort_sizes c CROSS JOIN bounds b
    CROSS JOIN LATERAL generate_series(c.cohort_month, b.latest_month, INTERVAL '1 month') AS months(activity_month)
)
SELECT strftime(g.cohort_month, '%Y-%m') AS cohort_month,
       strftime(g.activity_month, '%Y-%m') AS activity_month,
       date_diff('month', g.cohort_month, g.activity_month)::INTEGER AS age_month,
       g.cohort_size,
       coalesce(a.returning_customers, 0)::INTEGER AS returning_customers,
       CASE WHEN g.cohort_size = 0 THEN 0.0
            ELSE coalesce(a.returning_customers, 0)::DOUBLE / g.cohort_size END AS retention_rate,
       round(coalesce(a.repeat_revenue, 0), 2) AS repeat_revenue,
       g.activity_month < g.latest_month AS period_complete,
       g.cohort_month < g.latest_month AS cohort_complete
FROM grid g
LEFT JOIN activity a USING (cohort_month, activity_month)
ORDER BY g.cohort_month, g.activity_month"""


def _to_result(rows: list[tuple[Any, ...]], sql: str) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for row in rows:
        records.append({
            "cohort_month": str(row[0])[:7],
            "activity_month": str(row[1])[:7],
            "age_month": int(row[2]),
            "cohort_size": int(row[3]),
            "returning_customers": int(row[4]),
            "retention_rate": float(row[5]),
            "repeat_revenue": float(row[6]),
            "period_complete": bool(row[7]),
            "cohort_complete": bool(row[8]),
        })
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    months = sorted({row["cohort_month"] for row in records})
    latest_month = max((row["activity_month"] for row in records), default=None)
    customers = sum(row["cohort_size"] for row in records if row["age_month"] == 0)
    return {
        "columns": list(COLUMNS),
        "rows": records,
        "csv": output.getvalue(),
        "sql": sql,
        "customer_count": customers,
        "cohort_months": months,
        "latest_month": latest_month,
    }


def _analyze_path(
    csv_path: str | Path,
    customer_column: str,
    date_column: str,
    value_column: str | None,
    sql_path: str | Path,
) -> dict[str, Any]:
    path = Path(csv_path)
    if not path.is_file():
        raise ValueError(f"CSV file not found: {path}")
    sql = build_cohort_sql(sql_path, customer_column, date_column, value_column)
    try:
        with duckdb.connect(database=":memory:") as connection:
            rows = connection.execute(build_cohort_sql(path, customer_column, date_column, value_column)).fetchall()
    except duckdb.Error as exc:
        raise ValueError(str(exc)) from exc
    if not rows:
        raise ValueError("CSV has no rows with a customer ID and valid order date")
    return _to_result(rows, sql)


def analyze_orders(
    csv_text: str,
    customer_column: str,
    date_column: str,
    value_column: str | None = None,
    source_name: str = "orders.csv",
) -> dict[str, Any]:
    """Analyze an uploaded CSV string and return its cohort table and exports."""
    if not csv_text.strip():
        raise ValueError("CSV is empty")
    with tempfile.TemporaryDirectory(prefix="cohort-explorer-") as directory:
        path = Path(directory) / "orders.csv"
        path.write_text(csv_text, encoding="utf-8-sig", newline="")
        sql_source = Path(source_name).name or "orders.csv"
        return _analyze_path(path, customer_column, date_column, value_column, sql_source)


def analyze_orders_file(
    csv_path: str | Path,
    customer_column: str,
    date_column: str,
    value_column: str | None = None,
) -> dict[str, Any]:
    """Analyze a CSV file while keeping the actual input path in the SQL export."""
    return _analyze_path(csv_path, customer_column, date_column, value_column, Path(csv_path))
