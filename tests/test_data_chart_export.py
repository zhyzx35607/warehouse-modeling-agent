import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server
from warehouse_modeling_agent.data_chart_export import build_chart_data


SALES_CSV = Path(__file__).resolve().parents[1] / "examples/pivot-explorer/sales.csv"


def test_selected_fields_aggregate_the_real_sales_csv():
    csv_text = SALES_CSV.read_text(encoding="utf-8")
    assert build_chart_data(csv_text, "Region", "Sales") == {
        "categories": ["North", "South"], "values": [440.0, 380.0],
    }
    assert build_chart_data(csv_text, "Month", "Sales") == {
        "categories": ["2025-01", "2025-02"], "values": [380.0, 440.0],
    }


def test_missing_or_non_numeric_field_cannot_generate_a_chart():
    csv_text = SALES_CSV.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="不存在"):
        build_chart_data(csv_text, "Missing", "Sales")
    with pytest.raises(ValueError, match="没有可绘制的数值"):
        build_chart_data(csv_text, "Region", "Channel")


def test_uploaded_csv_chart_endpoint_returns_summary_and_chinese_field_error(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(tmp_path / ".demo-data"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_port}"

    def request(path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            response = urlopen(req, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    try:
        status, uploaded = request("/api/demo/join/datasets", {
            "name": SALES_CSV.name,
            "csv_text": SALES_CSV.read_text(encoding="utf-8"),
        })
        assert status == 200
        dataset_id = uploaded["dataset"]["id"]

        status, chart = request(f"/api/demo/data-chart/{dataset_id}?category=Region&value=Sales")
        assert status == 200
        assert chart == {
            "categories": ["North", "South"], "values": [440.0, 380.0],
            "category_field": "Region", "value_field": "Sales",
        }

        status, error = request(f"/api/demo/data-chart/{dataset_id}?category=Region&value=Channel")
        assert status == 400
        assert error["detail"] == "字段“Channel”中没有可绘制的数值，请选择包含数字的字段"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)
