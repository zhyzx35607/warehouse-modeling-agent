import csv
import subprocess
import sys
from pathlib import Path

from warehouse_modeling_agent.cohort_explorer import analyze_orders


EXAMPLE = Path(__file__).parents[1] / "examples" / "cohorts" / "orders.csv"


def _month(value):
    return str(value)[:7]


def test_monthly_cohorts_count_customers_once_and_mark_latest_period_incomplete():
    result = analyze_orders(
        EXAMPLE.read_text(encoding="utf-8"), "customer_id", "ordered_at", "amount"
    )
    rows = result["rows"]
    alice_feb = next(
        row for row in rows
        if _month(row["cohort_month"]) == "2024-01"
        and _month(row["activity_month"]) == "2024-02"
    )
    assert alice_feb["age_month"] == 1
    assert alice_feb["cohort_size"] == 2
    assert alice_feb["returning_customers"] == 1  # two February orders, one customer
    assert alice_feb["retention_rate"] == 0.5
    assert alice_feb["repeat_revenue"] == 50

    latest_period = [row for row in rows if _month(row["activity_month"]) == "2024-03"]
    assert latest_period and all(not row["period_complete"] for row in latest_period)
    march_cohort = next(row for row in rows if _month(row["cohort_month"]) == "2024-03")
    assert not march_cohort["cohort_complete"]


def test_cli_writes_standalone_report_and_downloadable_cohort_table(tmp_path):
    html = tmp_path / "cohorts.html"
    table = tmp_path / "cohorts.csv"
    sql = tmp_path / "cohorts.sql"
    subprocess.run(
        [
            sys.executable, "-m", "warehouse_modeling_agent.cohort_explorer",
            str(EXAMPLE), "--customer", "customer_id", "--date", "ordered_at",
            "--value", "amount", "--out", str(html), "--csv-out", str(table),
            "--sql-out", str(sql),
        ],
        check=True,
        cwd=EXAMPLE.parents[2],
        capture_output=True,
        text=True,
    )
    assert "incomplete" in html.read_text(encoding="utf-8").lower()
    assert "SELECT" in sql.read_text(encoding="utf-8").upper()
    with table.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    alice_feb = next(
        row for row in rows
        if row["cohort_month"].startswith("2024-01")
        and row["activity_month"].startswith("2024-02")
    )
    assert int(alice_feb["returning_customers"]) == 1
