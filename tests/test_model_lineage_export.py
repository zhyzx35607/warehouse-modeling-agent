from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server
from warehouse_demo.schema_profiler import profile_csv
from warehouse_modeling_agent.model_lineage import export_mermaid


EXPORT_PATH = "/api/demo/v2/model-lineage-export"


def test_retail_blueprint_exports_source_reads_and_reviewed_relationships():
    retail = Path(__file__).resolve().parents[1] / "examples" / "retail"
    blueprint = profile_csv({
        path.stem: path.read_text(encoding="utf-8") for path in sorted(retail.glob("*.csv"))
    }).blueprint()
    blueprint["relationships"].append({
        "source_table": "dwd_sales",
        "source_column": "product_id",
        "target_table": "dim_products",
        "target_column": "product_id",
    })
    reviewed_blueprint = deepcopy(blueprint)

    result = export_mermaid(blueprint)

    assert blueprint == reviewed_blueprint
    assert result["table_count"] == 11
    assert result["relationship_count"] == 9
    assert {
        (edge["source_table"], edge["target_table"], edge["kind"])
        for edge in result["relationships"]
    } == {
        ("customers", "ods_customers", "source"),
        ("ods_customers", "dim_customers", "source"),
        ("products", "ods_products", "source"),
        ("ods_products", "dim_products", "source"),
        ("sales", "ods_sales", "source"),
        ("ods_sales", "dwd_sales", "source"),
        ("dwd_sales", "dws_sales", "source"),
        ("dws_sales", "ads_sales", "source"),
        ("dwd_sales", "dim_products", "foreign_key"),
    }
    mermaid = result["mermaid"]
    assert mermaid.startswith("flowchart LR\n")
    assert mermaid.count(" --> ") == 8
    assert mermaid.count(' -.->|"关联 product_id → product_id"| ') == 1
    for table in blueprint["tables"]:
        label = "<br/>".join([
            table["name"], *sorted(column["name"] for column in table["columns"]),
        ])
        assert f'["{label}"]' in mermaid
    for source in ("customers", "products", "sales"):
        assert f'[("{source}")]' in mermaid


@pytest.mark.parametrize("tables", [
    [],
    [{"name": "isolated_sales", "columns": []}],
    [{"name": "isolated_sales"}],
    [{"name": "isolated_sales", "columns": [{"name": "quantity"}, {"name": "product_id"}]}],
])
def test_blueprint_without_relationships_keeps_all_declared_tables(tables):
    result = export_mermaid({"tables": tables, "relationships": []})

    assert result["table_count"] == len(tables)
    assert result["relationship_count"] == 0
    assert result["relationships"] == []
    assert result["mermaid"].splitlines()[0] == "flowchart LR"
    assert len(result["mermaid"].splitlines()) == 1 + len(tables)
    for table in tables:
        label = "<br/>".join([
            table["name"], *sorted(column["name"] for column in table.get("columns", [])),
        ])
        assert f'["{label}"]' in result["mermaid"]


def test_order_and_duplicate_relationships_preserve_composite_key_pairs():
    tables = [
        {"name": "sales", "layer": "ODS", "source": "sales", "columns": [
            {"name": "store_id"}, {"name": "product_id"}, {"name": "quantity"},
        ]},
        {"name": "dwd_sales", "source": "sales", "columns": [
            {"name": "store_id"}, {"name": "product_id"}, {"name": "quantity"},
        ]},
        {"name": "dim_products", "columns": [
            {"name": "branch_id"}, {"name": "id"}, {"name": "product_name"},
        ]},
    ]
    relationship = {
        "source_table": "dwd_sales",
        "source_columns": ["store_id", "product_id"],
        "target_table": "dim_products",
        "target_columns": ["branch_id", "id"],
    }
    reordered = {
        **relationship,
        "source_columns": list(reversed(relationship["source_columns"])),
        "target_columns": list(reversed(relationship["target_columns"])),
    }

    result = export_mermaid({"tables": tables, "relationships": [relationship]})

    assert result == export_mermaid({
        "tables": [
            {**table, "columns": list(reversed(table["columns"]))}
            for table in reversed(tables)
        ],
        "relationships": [reordered, relationship],
    })
    assert result["table_count"] == 4
    assert result["relationship_count"] == 3
    foreign_key, = [edge for edge in result["relationships"] if edge["kind"] == "foreign_key"]
    assert set(zip(foreign_key["source_columns"], foreign_key["target_columns"])) == {
        ("store_id", "branch_id"), ("product_id", "id"),
    }
    raw_read, = [edge for edge in result["relationships"] if edge["target_table"] == "sales"]
    modeled_read, = [
        edge for edge in result["relationships"] if edge["target_table"] == "dwd_sales"
    ]
    assert raw_read["source_id"] != raw_read["target_id"] == modeled_read["source_id"]
    assert f'{raw_read["source_id"]}[("sales")]' in result["mermaid"]
    assert f'{raw_read["target_id"]}["sales<br/>product_id<br/>quantity<br/>store_id"]' in result["mermaid"]


@pytest.mark.parametrize(("source_columns", "target_columns", "detail"), [
    (["store_id", "product_id"], ["id"], "字段数量必须一致"),
    (["missing"], ["id"], "字段必须属于对应模型表"),
    (["product_id"], ["missing"], "字段必须属于对应模型表"),
])
def test_export_rejects_invalid_relationship_columns(source_columns, target_columns, detail):
    blueprint = {
        "tables": [
            {"name": "sales", "columns": [{"name": "store_id"}, {"name": "product_id"}]},
            {"name": "products", "columns": [{"name": "id"}]},
        ],
        "relationships": [{
            "source_table": "sales",
            "source_columns": source_columns,
            "target_table": "products",
            "target_columns": target_columns,
        }],
    }

    with pytest.raises(ValueError, match=detail):
        export_mermaid(blueprint)


def test_mermaid_escapes_delimiters_in_table_and_column_labels():
    table_name = '销售["A"]| #34; & <B>\n年度'
    column_name = '金额 "Q1"|'
    note_column_name = '备注<br/>#34; & [值] {x} \\ ` %;\n\r\t'
    result = export_mermaid({
        "tables": [
            {"name": table_name, "columns": [
                {"name": column_name}, {"name": note_column_name},
            ]},
            {"name": "产品", "columns": [{"name": "编号"}]},
        ],
        "relationships": [{
            "source_table": table_name,
            "source_column": column_name,
            "target_table": "产品",
            "target_column": "编号",
        }],
    })

    mermaid = result["mermaid"]
    assert len(mermaid.splitlines()) == 4
    assert (
        '["销售#91;#34;A#34;#93;#124; #35;34#59; #38; #60;B#62;#10;年度'
        '<br/>备注#60;br/#62;#35;34#59; #38; #91;值#93; #123;x#125; #92; #96; #37;#59;#10;#13;#9;'
        '<br/>金额 #34;Q1#34;#124;"]'
    ) in mermaid
    assert '["产品<br/>编号"]' in mermaid
    assert '|"关联 金额 #34;Q1#34;#124; → 编号"|' in mermaid
    edge, = result["relationships"]
    assert edge["source_table"] == table_name
    assert edge["source_columns"] == [column_name]


@pytest.fixture
def lineage_api(tmp_path, monkeypatch):
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(tmp_path / "studio-data"))
    with ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as httpd:
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}{EXPORT_PATH}"
        finally:
            httpd.shutdown()
            worker.join(timeout=2)


@pytest.mark.parametrize(("payload", "status"), [
    ({"blueprint": {"tables": [{"name": "产品"}]}}, 200),
    ({}, 400),
    ({"blueprint": {"tables": [{"name": "sales"}], "relationships": [{
        "source_table": "sales", "target_table": "missing",
        "source_column": "product_id", "target_column": "id",
    }]}}, 400),
])
def test_model_lineage_export_http(lineage_api, tmp_path, payload, status):
    request = Request(
        lineage_api,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == status
        assert response.headers.get_content_type() == "application/json"
        result = json.load(response)

    if status == 200:
        assert result == export_mermaid(payload["blueprint"])
    else:
        assert result["detail"]
    assert not (tmp_path / "studio-data").exists()
