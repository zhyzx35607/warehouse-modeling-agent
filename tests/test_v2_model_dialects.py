from copy import deepcopy

import pytest

from warehouse_demo.dialects import DIALECTS, compile_blueprint, validate_sql
from warehouse_demo.schema_profiler import profile_csv


def blueprint():
    return profile_csv({
        "customer": "customer_id,name\n1,Acme\n2,Beta\n",
        "sales": "sale_id,customer_id,region,amount\n1,1,west,4.5\n2,1,west,5.5\n3,2,east,2.0\n",
    }).blueprint()


@pytest.mark.parametrize("dialect", list(DIALECTS))
def test_compilers_emit_explicit_projection_and_deterministic_sql(dialect):
    model = blueprint()
    first = compile_blueprint(model, dialect)
    assert first == compile_blueprint(model, dialect)
    assert "SELECT *" not in first
    assert "CREATE TABLE" in first
    assert "INSERT INTO" in first


def test_postgresql_partition_ddl_and_validation():
    model = blueprint()
    table = next(t for t in model["tables"] if t["layer"] == "ODS" and t["source"] == "sales")
    table["partition"] = {"column": "sale_id", "boundaries": [10, 20]}
    sql = compile_blueprint(model, "postgresql")
    assert "PARTITION BY RANGE" in sql
    assert "sales_p_default" in sql


@pytest.mark.parametrize("bad", [
    {"column": "unknown", "boundaries": [1, 2]},
    {"column": "sale_id", "boundaries": [20, 10]},
    {"column": "sale_id", "boundaries": ["x", "y"]},
    {"column": "sale_id", "boundaries": []},
])
def test_invalid_partition_rejected(bad):
    model = blueprint()
    next(t for t in model["tables"] if t["layer"] == "ODS")["partition"] = bad
    with pytest.raises(ValueError):
        compile_blueprint(model, "postgresql")


def test_doris_duplicate_and_key_validation():
    model = blueprint()
    table = next(t for t in model["tables"] if t["layer"] == "ODS")
    table["doris"] = {"model": "UNIQUE", "keys": ["customer_id"], "distribution": ["customer_id"], "buckets": 4}
    sql = compile_blueprint(model, "doris")
    assert "UNIQUE KEY" in sql and "DISTRIBUTED BY HASH" in sql and "BUCKETS 4" in sql
    table["doris"]["distribution"] = ["name"]
    with pytest.raises(ValueError, match="distribution"):
        compile_blueprint(model, "doris")


def test_doris_aggregate_requires_every_value_aggregation():
    model = blueprint()
    table = next(t for t in model["tables"] if t["layer"] == "ODS")
    table["doris"] = {"model": "AGGREGATE", "keys": ["customer_id"], "distribution": ["customer_id"]}
    with pytest.raises(ValueError, match="aggregation"):
        compile_blueprint(model, "doris")


def test_doris_partition_key_rule_and_chinese_comments():
    model = blueprint()
    table = next(t for t in model["tables"] if t["layer"] == "ODS")
    table["doris"] = {"model": "UNIQUE", "keys": ["customer_id"], "distribution": ["customer_id"]}
    table["partition"] = {"column": "name", "boundaries": ["a"]}
    with pytest.raises(ValueError, match="partition"):
        compile_blueprint(model, "doris")
    table.pop("partition")
    table["comment"] = "Customer dimension"
    with pytest.raises(ValueError, match="Chinese"):
        compile_blueprint(model, "doris")


@pytest.mark.parametrize("sql,code", [
    ("select * from t", "select_star"),
    ("select t.* from t", "select_star"),
    ("select sum(a) from x join y on x.id=y.id", "fanout_join"),
    ("select a / b from t", "unsafe_division"),
    ("create table select (id integer)", "reserved_identifier"),
    ("create table t (id int) ENGINE=OLAP DUPLICATE KEY(id)", "missing_distribution_key"),
])
def test_static_gate_rejects_unsafe_sql(sql, code):
    assert code in {issue["code"] for issue in validate_sql(sql, "doris")}


def test_static_gate_proves_unique_join_grain():
    sql = "select sum(x.amount) from sales x join customer c on x.customer_id=c.customer_id"
    assert validate_sql(sql, unique_keys={"customer": [("customer_id",)]}) == []


def test_static_gate_accepts_safe_division():
    assert validate_sql("select amount / NULLIF(count, 0) from t") == []


def test_blueprint_rejects_bad_layer_cycle_and_aggregate_projection():
    model = blueprint()
    dwd = next(t for t in model["tables"] if t["layer"] == "DWD")
    dwd["source"] = next(t["name"] for t in model["tables"] if t["layer"] == "ADS")
    with pytest.raises(ValueError, match="source layer"):
        compile_blueprint(model, "sqlite")
    model = blueprint()
    dws = next(t for t in model["tables"] if t["layer"] == "DWS")
    dws["columns"][0]["expression"] = "average"
    with pytest.raises(ValueError):
        compile_blueprint(model, "sqlite")
