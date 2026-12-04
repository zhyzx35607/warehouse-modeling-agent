import json

from warehouse_modeling_agent.data_quality import profile_csv, render_summary, write_findings


def test_profile_finds_common_csv_issues_and_exports_findings(tmp_path):
    source = tmp_path / "messy.csv"
    source.write_text(
        "customer_id,amount,region\n"
        "C1,10,west\n"
        "C2,not-a-number,\n"
        "C2,not-a-number,\n"
        "unknown,12,east\n",
        encoding="utf-8",
    )

    report = profile_csv(source)

    issue_rows = {issue["type"]: issue for issue in report["issues"]}
    assert issue_rows["missing_values"]["columns"] == ["region"]
    assert issue_rows["missing_values"]["example_rows"] == [2, 3]
    assert issue_rows["duplicate_rows"]["example_rows"] == [3]
    assert issue_rows["inconsistent_types"]["columns"] == ["amount"]
    assert issue_rows["suspicious_identifier"]["example_rows"] == [3, 4]

    summary = render_summary(report)
    assert "messy.csv: 4 rows, 3 columns" in summary
    assert "mixed value types" in summary

    output = tmp_path / "findings.json"
    write_findings([report], output)
    assert json.loads(output.read_text(encoding="utf-8")) == [report]
