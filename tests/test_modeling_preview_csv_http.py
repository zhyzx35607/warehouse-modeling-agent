import csv
import io
import json
from http.server import ThreadingHTTPServer
import threading
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server


@pytest.fixture
def modeling_preview_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setenv("WAREHOUSE_STUDIO_DATA", str(tmp_path / ".demo-data"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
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
    with urlopen(request, timeout=3) as response:
        return response.read(), response.headers


def test_modeling_sql_preview_csv_round_trips_filtered_results_over_http(modeling_preview_api):
    source = io.StringIO(newline="")
    writer = csv.writer(source, lineterminator="\n")
    writer.writerow(["id", "description", "optional"])
    writer.writerow([1, "東京, 店", 'She said "hello"\nand left'])
    writer.writerow([2, "filtered out", "keep"])
    writer.writerow([3, "final row", None])

    uploaded, _ = post_json(modeling_preview_api, "/api/demo/join/datasets", {
        "name": "round_trip.csv",
        "csv_text": source.getvalue(),
    })
    dataset_id = json.loads(uploaded)["dataset"]["id"]

    downloaded, headers = post_json(
        modeling_preview_api,
        f"/api/demo/dbt-scaffold/{dataset_id}/preview.csv",
        {
            "sql": "SELECT description, optional "
            "FROM {{ source('imported_data', 'round_trip') }} "
            "WHERE id IN (1, 3) ORDER BY id",
        },
    )

    assert headers.get_content_type() == "text/csv"
    assert headers.get_content_charset() == "utf-8"
    assert headers.get("Content-Disposition") == 'attachment; filename="sql-preview.csv"'
    rows = list(csv.reader(io.StringIO(downloaded.decode("utf-8-sig"), newline="")))
    assert rows == [
        ["description", "optional"],
        ["東京, 店", 'She said "hello"\nand left'],
        ["final row", ""],
    ]
