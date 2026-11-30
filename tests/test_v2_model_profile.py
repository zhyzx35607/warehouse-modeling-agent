import json
import sqlite3

import pytest

from warehouse_demo.schema_profiler import materialize_sqlite, profile_csv, profile_sqlite


def fixture_csv():
    return {
        "account.csv": "account_id,name,status\n1,Acme,active\n2,Beta,inactive\n",
        "invoice": "invoice_id,account_id,issued_at,total_cents\n10,1,2025-01-01T10:00:00,1200\n11,1,2025-01-02T11:00:00,300\n12,2,2025-01-03T12:00:00,450\n",
    }


def test_generic_profiling_and_relationships():
    dataset = profile_csv(fixture_csv())
    tables = {table["name"]: table for table in dataset.profile["tables"]}
    assert tables["account"]["kind"] == "dimension"
    assert tables["invoice"]["kind"] == "fact"
    assert tables["invoice"]["columns"][2]["time_granularity"] == "hour"
    assert tables["invoice"]["columns"][3]["unit"] == "cents"
    rel, = dataset.profile["relationships"]
    assert (rel["source_column"], rel["target_table"], rel["target_column"]) == ("account_id", "account", "account_id")
    assert rel["inclusion"] == 1


def test_profiles_and_blueprints_are_json_serializable_and_reviewable():
    dataset = profile_csv(fixture_csv())
    profile, blueprint = dataset.profile, dataset.blueprint()
    json.dumps(profile)
    json.dumps(blueprint, ensure_ascii=False)
    next(t for t in blueprint["tables"] if t["layer"] == "DWS")["name"] = "reviewed_invoices"
    ads = next(t for t in blueprint["tables"] if t["layer"] == "ADS")
    assert ads["source"] == "dws_invoice"


def test_null_uniqueness_distribution_and_boolean():
    data = profile_csv({"flags": "id,enabled,label\n1,true,x\n2,false,x\n3,,y\n"})
    table = data.profile["tables"][0]
    assert table["columns"][1]["type"] == "boolean"
    assert table["columns"][1]["null_count"] == 1
    assert table["columns"][1]["null_rate"] == pytest.approx(1/3)
    assert table["columns"][2]["distribution"] == [{"value": "x", "count": 2}, {"value": "y", "count": 1}]


@pytest.mark.parametrize("csv", [
    {"t": "a,a\n1,2"},
    {"t": "a,b\n1"},
    {"t": "a\n1\n2\n", "T": "a\n3\n"},
    {"t": ""},
])
def test_rejects_invalid_csv_contracts(csv):
    with pytest.raises(ValueError):
        profile_csv(csv)


def test_inclusion_threshold_avoids_partial_relationship():
    csv = {"parent": "parent_id\n1\n2\n", "event": "event_id,parent_id\n1,1\n2,99\n"}
    assert profile_csv(csv).profile["relationships"] == []
    assert profile_csv(csv, inclusion_threshold=.5).profile["relationships"]


def test_relationship_ambiguity_is_not_guessed():
    csv = {"user": "user_id\n1\n", "member": "member_id\n1\n",
           "fact": "id,user_id,member_id,total\n1,1,1,9\n"}
    assert profile_csv(csv).profile["relationships"] == []


def test_composite_sqlite_keys_and_declared_foreign_key(tmp_path):
    path = tmp_path / "source.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE tenant(id INTEGER, region TEXT, label TEXT, PRIMARY KEY(id, region));
            CREATE TABLE usage(id INTEGER PRIMARY KEY, tenant_id INTEGER, tenant_region TEXT, amount INTEGER,
              FOREIGN KEY(tenant_id, tenant_region) REFERENCES tenant(id, region));
            INSERT INTO tenant VALUES(1, 'west', 'A');
            INSERT INTO usage VALUES(10, 1, 'west', 12);
        """)
    dataset = profile_sqlite(path)
    tenant = next(t for t in dataset.profile["tables"] if t["name"] == "tenant")
    assert tenant["primary_key_columns"] == ["id", "region"]
    relationship = next(r for r in dataset.profile["relationships"] if r["declared"])
    assert relationship["source_columns"] == ["tenant_id", "tenant_region"]
    assert relationship["target_columns"] == ["id", "region"]


def test_sqlite_materialization_executes_aggregates(tmp_path):
    dataset = profile_csv(fixture_csv())
    blueprint = dataset.blueprint()
    counts = materialize_sqlite(dataset, blueprint, tmp_path / "model.sqlite")
    assert counts["ods_invoice"] == counts["dwd_invoice"] == 3
    with sqlite3.connect(tmp_path / "model.sqlite") as connection:
        assert connection.execute("select sum_total_cents, row_count from ads_invoice order by account_id").fetchall() == [(1500, 2), (450, 1)]


def test_failed_materialization_rolls_back():
    dataset = profile_csv(fixture_csv())
    blueprint = dataset.blueprint()
    blueprint["tables"][-1]["source"] = "unknown"
    with sqlite3.connect(":memory:") as connection:
        with pytest.raises(ValueError):
            materialize_sqlite(dataset, blueprint, connection)
        assert connection.execute("select name from sqlite_master where type='table'").fetchall() == []
