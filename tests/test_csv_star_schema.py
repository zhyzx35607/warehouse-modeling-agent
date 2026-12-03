from pathlib import Path

import duckdb

from warehouse_modeling_agent.csv_star_schema import (
    build_proposal,
    infer_relationships,
    profile_csvs,
    run_preview,
)

ROOT = Path(__file__).resolve().parents[1]
RETAIL = ROOT / "examples" / "retail"


def test_retail_profiles_and_relationships_are_observed():
    profiles = profile_csvs(RETAIL)
    relationships, warnings = infer_relationships(profiles)
    assert {(rel["from_column"], rel["to_table"]) for rel in relationships} == {
        ("product_id", "products"),
        ("customer_id", "customers"),
    }
    assert not warnings
    sales = next(table for table in profiles if table["name"] == "sales")
    assert sales["row_count"] == 6
    assert "sale_id" in sales["candidate_keys"]


def test_ambiguous_exact_key_is_warned_and_not_asserted():
    profiles = [
        {"name": "events", "candidate_keys": [], "columns": [{"name": "id"}]},
        {"name": "left_lookup", "candidate_keys": ["id"], "columns": []},
        {"name": "right_lookup", "candidate_keys": ["id"], "columns": []},
    ]
    relationships, warnings = infer_relationships(profiles)
    assert relationships == []
    assert any(
        "Ambiguous relationship for events.id" in warning for warning in warnings
    )


def test_generated_duckdb_star_reconciles_retail_sales(tmp_path):
    profiles = profile_csvs(RETAIL)
    relationships, warnings = infer_relationships(profiles)
    proposal = build_proposal(profiles, relationships, warnings)
    previews = run_preview(profiles, proposal, tmp_path / "warehouse-preview")

    db = duckdb.connect(
        str(tmp_path / "warehouse-preview" / "warehouse.duckdb"), read_only=True
    )
    try:
        count, total = db.execute(
            f"SELECT COUNT(*), SUM(sales_amount) FROM {proposal['fact_name']}"
        ).fetchone()
    finally:
        db.close()

    assert (count, total) == (6, 395.0)
    assert len(previews) == 3
    assert sum(float(row[-1]) for row in previews[0][1]) == 395.0
    assert {
        "staging.sql",
        "star_schema.sql",
        "model.sql",
        "preview_queries.sql",
        "relationships.mmd",
        "README.md",
        "warehouse.duckdb",
    } <= {path.name for path in (tmp_path / "warehouse-preview").iterdir()}
