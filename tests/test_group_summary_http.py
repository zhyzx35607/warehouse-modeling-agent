import csv
import io
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server


SALES_CSV = Path(__file__).resolve().parents[1] / "examples/group-summary/sales.csv"


@pytest.fixture
def group_summary_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(tmp_path / ".demo-data"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def post_json(base_url, path, payload):
    request = Request(
        base_url + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request) as response:
        return response.read(), response.headers


def test_uploaded_sales_csv_summarizes_and_downloads_over_http(group_summary_api):
    upload, _ = post_json(group_summary_api, "/api/demo/join/datasets", {
        "name": SALES_CSV.name,
        "csv_text": SALES_CSV.read_text(encoding="utf-8"),
    })
    dataset_id = json.loads(upload)["dataset"]["id"]

    def summarize(aggregation):
        body, _ = post_json(group_summary_api, "/api/demo/group-summary/query", {
            "dataset_id": dataset_id,
            "group_field": "地区",
            "stat_field": "销售额" if aggregation != "count" else None,
            "aggregation": aggregation,
        })
        return json.loads(body)

    counts = summarize("count")
    sums = summarize("sum")
    averages = summarize("avg")
    maximums = summarize("max")
    minimums = summarize("min")
    assert counts["record_count"] == 9
    assert [(row["group_value"], row["stat_value"]) for row in counts["rows"]] == [
        ("华东", 3), ("华南", 2), (None, 2), ("华北", 2),
    ]
    assert [row["stat_value"] for row in sums["rows"]] == [300, 350, 120, 200]
    assert [row["stat_value"] for row in averages["rows"]] == [100, 175, 60, 100]
    assert [row["stat_value"] for row in maximums["rows"]] == [120, 200, 70, 110]
    assert [row["stat_value"] for row in minimums["rows"]] == [80, 150, 50, 90]

    downloaded, headers = post_json(group_summary_api, "/api/demo/group-summary/export.csv", {
        "dataset_id": dataset_id,
        "group_field": "地区",
        "stat_field": "销售额",
        "aggregation": "sum",
    })
    assert "text/csv" in headers["Content-Type"]
    exported_rows = list(csv.DictReader(io.StringIO(downloaded.decode("utf-8-sig"))))
    assert [(row["地区"], row["求和（销售额）"], row["记录数"]) for row in exported_rows] == [
        ("华东", "300", "3"), ("华南", "350", "2"), ("", "120", "2"), ("华北", "200", "2"),
    ]


def test_empty_uploaded_csv_returns_empty_summary_and_header_only_export(group_summary_api):
    upload, _ = post_json(group_summary_api, "/api/demo/join/datasets", {
        "name": "empty.csv",
        "csv_text": "地区,销售额\n",
    })
    dataset_id = json.loads(upload)["dataset"]["id"]
    payload = {
        "dataset_id": dataset_id,
        "group_field": "地区",
        "stat_field": "销售额",
        "aggregation": "sum",
    }

    summary, _ = post_json(group_summary_api, "/api/demo/group-summary/query", payload)
    summary = json.loads(summary)
    assert summary["rows"] == []
    assert summary["record_count"] == 0
    assert summary["group_count"] == 0

    downloaded, headers = post_json(group_summary_api, "/api/demo/group-summary/export.csv", payload)
    assert "text/csv" in headers["Content-Type"]
    assert list(csv.reader(io.StringIO(downloaded.decode("utf-8-sig")))) == [[
        "地区", "求和（销售额）", "记录数",
    ]]
