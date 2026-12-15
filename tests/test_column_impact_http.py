import json
from http.server import ThreadingHTTPServer
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server, studio


@pytest.fixture
def column_impact_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    data_directory = tmp_path / ".demo-data"
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(data_directory))
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "source": "orders",
                "columns": [
                    {"name": "amount"},
                    {"name": "unused"},
                ],
            },
            {
                "name": "dwd_orders",
                "source": "ods_orders",
                "columns": [{"name": "amount", "source_column": "amount"}],
            },
            {
                "name": "dws_orders",
                "source": "dwd_orders",
                "group_by": ["order_date"],
                "columns": [{
                    "name": "sum_amount",
                    "source_column": "amount",
                    "expression": "sum",
                }],
            },
        ]
    }
    version_id = "a" * 32
    studio._persist_model_version(data_directory, version_id, blueprint)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", version_id
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def post_json(api, payload):
    base_url, _ = api
    request = Request(
        base_url + "/api/demo/v2/column-impact",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.loads(response.read())


def test_column_impact_http_reports_references_and_empty_results(column_impact_api):
    _, version_id = column_impact_api
    payload = {
        "version_id": version_id,
        "table": "ods_orders",
        "field": "amount",
        "change": "removed",
    }

    status, impact = post_json(column_impact_api, payload)

    assert status == 200
    assert impact["status"] == "impacts"
    assets = {item["location"]: item for item in impact["impacted_assets"]}
    assert set(assets) == {"dwd_orders.amount", "dws_orders.sum_amount"}
    assert assets["dws_orders.sum_amount"]["formula"] == "SUM(amount) GROUP BY order_date"
    assert assets["dws_orders.sum_amount"]["path"] == [
        "ods_orders.amount",
        "dwd_orders.amount",
        "dws_orders.sum_amount",
    ]
    assert impact["source_field"] == "ods_orders.amount"
    assert impact["change"] == "removed"

    status, no_impact = post_json(column_impact_api, {**payload, "field": "unused"})
    assert status == 200
    assert no_impact["status"] == "no_impact"
    assert no_impact["impacted_assets"] == []

    status, missing = post_json(column_impact_api, {**payload, "field": "missing"})
    assert status == 200
    assert missing["status"] == "missing_field"
    assert missing["impacted_assets"] == []


def test_column_impact_http_validates_change_details(column_impact_api):
    _, version_id = column_impact_api
    status, body = post_json(column_impact_api, {
        "version_id": version_id,
        "table": "ods_orders",
        "field": "amount",
        "change": "renamed",
    })

    assert status == 400
    assert "new_name" in body["detail"]

    status, body = post_json(column_impact_api, {
        "version_id": version_id,
        "table": "ods_orders",
        "field": "amount",
        "change": "type_incompatible",
        "new_type": "   ",
    })

    assert status == 400
    assert "new_type" in body["detail"]


def test_column_impact_http_reports_reachable_cycles(column_impact_api, monkeypatch):
    _, version_id = column_impact_api
    data_directory = studio.data_directory(server.ROOT)
    cyclic_blueprint = {
        "tables": [
            {
                "name": "table_a",
                "source": "table_b",
                "columns": [{"name": "a", "source_column": "b"}],
            },
            {
                "name": "table_b",
                "source": "table_a",
                "columns": [{"name": "b", "source_column": "a"}],
            },
        ]
    }
    cyclic_id = "b" * 32
    studio._persist_model_version(data_directory, cyclic_id, cyclic_blueprint)

    status, impact = post_json(column_impact_api, {
        "version_id": cyclic_id,
        "table": "table_a",
        "field": "a",
        "change": "removed",
    })

    assert status == 200
    assert impact["status"] == "cycle"
    assert impact["cycle_edges"] == [{"source": "table_b.b", "target": "table_a.a"}]
