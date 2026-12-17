import json
from http.server import ThreadingHTTPServer
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server


@pytest.fixture
def model_query_preview_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    data_directory = tmp_path / ".demo-data"
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(data_directory))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{httpd.server_port}"

    try:
        source = {
            "orders.csv": (
                "order_id,customer,amount\n"
                "1,Ada,10\n"
                "2,Ben,20\n"
                "3,Cam,30\n"
            )
        }
        blueprint = {
            "tables": [
                {
                    "name": "ods_orders",
                    "layer": "ODS",
                    "source": "orders",
                    "columns": [
                        {"name": "order_id", "type": "integer"},
                        {"name": "customer", "type": "text"},
                        {"name": "amount", "type": "integer"},
                    ],
                }
            ],
            "relationships": [],
        }
        status, compiled = post_json(
            base_url,
            "/api/demo/v2/compile",
            {"tables": source, "blueprint": blueprint},
        )
        assert status == 200
        yield base_url, compiled["model_version"]["id"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def post_json(base_url, path, payload):
    request = Request(
        base_url + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.loads(response.read())


def query(model_query_preview_api, sql, limit=100):
    base_url, version_id = model_query_preview_api
    return post_json(base_url, "/api/demo/v2/query-preview", {
        "version_id": version_id,
        "sql": sql,
        "limit": limit,
    })


def test_model_query_preview_returns_columns_limited_rows_and_counts(
    model_query_preview_api,
):
    status, result = query(
        model_query_preview_api,
        "SELECT order_id, customer, amount FROM ods_orders ORDER BY order_id",
        limit=2,
    )

    assert status == 200
    assert result["version_id"] == model_query_preview_api[1]
    assert result["columns"] == ["order_id", "customer", "amount"]
    assert result["rows"] == [[1, "Ada", 10], [2, "Ben", 20]]
    assert result["total_count"] == 3
    assert result["returned_count"] == 2
    assert result["truncated"] is True


def test_model_query_preview_empty_result_retains_columns_and_message(
    model_query_preview_api,
):
    status, result = query(
        model_query_preview_api,
        "SELECT order_id AS id, customer FROM ods_orders WHERE amount < 0",
    )

    assert status == 200
    assert result["columns"] == ["id", "customer"]
    assert result["rows"] == []
    assert result["total_count"] == 0
    assert result["returned_count"] == 0
    assert result["truncated"] is False
    assert result["message"] == "Query returned no rows"


@pytest.mark.parametrize("sql", [
    "SELECT missing_column FROM ods_orders",
    "DELETE FROM ods_orders",
])
def test_model_query_preview_rejects_invalid_or_write_queries(
    model_query_preview_api, sql,
):
    status, result = query(model_query_preview_api, sql)

    assert status == 400
    assert "detail" in result

    read_status, unchanged = query(
        model_query_preview_api,
        "SELECT order_id FROM ods_orders ORDER BY order_id",
    )
    assert read_status == 200
    assert unchanged["rows"] == [[1], [2], [3]]
