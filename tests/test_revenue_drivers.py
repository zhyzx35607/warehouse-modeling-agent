from warehouse_modeling_agent.revenue_drivers import analyze_csv, export_csv, export_html, preview_csv


CSV = """Region,Product,Period,Revenue
East,Widget,Q1,100
West,Widget,Q1,-20
Old,Thing,Q1,30
East,Widget,Q2,-40
West,Widget,Q2,-10
New,Thing,Q2,50
"""


def test_contributions_reconcile_with_negative_and_period_only_groups():
    result = analyze_csv(CSV, "Revenue", "Period", "Region", "Q1", "Q2")

    assert result["baseline_total"] == "110"
    assert result["current_total"] == "0"
    assert result["total_change"] == "-110"
    assert result["contribution_total"] == result["total_change"]
    assert result["reconciliation_delta"] == "0"
    groups = {row["dimension"]: row for row in result["groups"]}
    assert groups["East"] == {"dimension": "East", "baseline": "100", "current": "-40", "contribution": "-140"}
    assert groups["West"]["contribution"] == "10"
    assert groups["Old"]["current"] == "0"
    assert groups["Old"]["contribution"] == "-30"
    assert groups["New"]["baseline"] == "0"
    assert groups["New"]["contribution"] == "50"


def test_preview_periods_zero_baseline_and_exports():
    source = "Period,Region,Revenue\n2025-01,A,0\n2025-02,A,12.50\n"
    preview = preview_csv(source, "Period")
    assert preview["columns"] == ["Period", "Region", "Revenue"]
    assert preview["period_values"] == ["2025-01", "2025-02"]

    result = analyze_csv(source, "Revenue", "Period", "Region", "2025-01", "2025-02")
    assert result["baseline_total"] == "0"
    assert result["total_change"] == "12.5"
    assert "percent" not in result
    assert "12.5" in export_csv(source, "Revenue", "Period", "Region", "2025-01", "2025-02")
    html = export_html(source, "Revenue", "Period", "Region", "2025-01", "2025-02")
    assert "does not establish a causal explanation" in html
    assert "Revenue change breakdown" in html
