import json
from http.server import ThreadingHTTPServer
import threading
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server


@pytest.fixture
def model_preview_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    data_directory = tmp_path / ".demo-data"
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(data_directory))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", data_directory
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_model_preview_compiles_only_without_materializing_or_persisting(
    model_preview_api, monkeypatch
):
    base_url, data_directory = model_preview_api
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders.csv",
                "columns": [{"name": "order_id", "type": "integer"}],
            },
            {
                "name": "ods_customers",
                "layer": "ODS",
                "source": "customers.csv",
                "columns": [{"name": "customer_id", "type": "integer"}],
            },
        ],
        "relationships": [],
    }

    def unexpected_operation(*args, **kwargs):
        raise AssertionError("Preview must not materialize data or persist a model version")

    from warehouse_demo import schema_profiler

    monkeypatch.setattr(schema_profiler, "materialize_sqlite", unexpected_operation)
    monkeypatch.setattr(server.studio, "_persist_model_version", unexpected_operation)
    request = Request(
        base_url + "/api/demo/v2/preview",
        data=json.dumps({
            "blueprint": blueprint,
            "dialect": "sqlite",
            "model_name": "ods_orders",
        }).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urlopen(request, timeout=3) as response:
        result = json.loads(response.read())

    assert result == {
        "dialect": "sqlite",
        "model_name": "ods_orders",
        "sql": '-- Load the source data into this ODS table before running the INSERT statements.\n'
        'CREATE TABLE "ods_orders" (\n  "order_id" INTEGER\n);\n',
    }
    assert "ods_customers" not in result["sql"]
    assert not data_directory.exists()


def test_model_preview_returns_selected_derived_model_ddl_extras_and_load_sql(
    model_preview_api,
):
    base_url, _ = model_preview_api
    blueprint = {
        "tables": [
            {
                "name": "ods_orders",
                "layer": "ODS",
                "source": "orders.csv",
                "columns": [
                    {"name": "order_id", "type": "integer"},
                    {"name": "amount", "type": "decimal", "precision": 10, "scale": 2},
                ],
            },
            {
                "name": "dwd_orders",
                "layer": "DWD",
                "source": "ods_orders",
                "columns": [
                    {"name": "order_id", "type": "integer"},
                    {"name": "amount", "type": "decimal", "precision": 10, "scale": 2},
                ],
                "indexes": [["order_id"]],
            },
            {
                "name": "ods_customers",
                "layer": "ODS",
                "source": "customers.csv",
                "columns": [{"name": "customer_id", "type": "integer"}],
            },
            {
                "name": "dwd_customers",
                "layer": "DWD",
                "source": "ods_customers",
                "columns": [{"name": "customer_id", "type": "integer"}],
            },
        ],
        "relationships": [],
    }
    request = Request(
        base_url + "/api/demo/v2/preview",
        data=json.dumps({
            "blueprint": blueprint,
            "dialect": "sqlite",
            "model_name": "dwd_orders",
        }).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urlopen(request, timeout=3) as response:
        result = json.loads(response.read())

    assert result == {
        "dialect": "sqlite",
        "model_name": "dwd_orders",
        "sql": (
            'CREATE TABLE "dwd_orders" (\n'
            '  "order_id" INTEGER,\n'
            '  "amount" DECIMAL(10,2)\n'
            ");\n\n"
            'CREATE INDEX "dwd_orders_idx_1" ON "dwd_orders" ("order_id");\n\n'
            'INSERT INTO "dwd_orders" ("order_id", "amount")\n'
            'SELECT "order_id" AS "order_id", "amount" AS "amount"\n'
            'FROM "ods_orders";\n'
        ),
    }
    assert "dwd_customers" not in result["sql"]
    assert "ods_customers" not in result["sql"]
