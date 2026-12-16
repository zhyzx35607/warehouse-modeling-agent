import json
from copy import deepcopy
from http.server import ThreadingHTTPServer
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server, studio


@pytest.fixture
def model_versions_api(tmp_path, monkeypatch):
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


def request(model_versions_api, path, payload=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        model_versions_api + path,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method="POST" if body is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.read(), response.headers


def post_json(model_versions_api, path, payload):
    status, body, headers = request(model_versions_api, path, payload)
    assert status == 200, body.decode("utf-8")
    return json.loads(body), headers


def test_model_versions_and_diffs_round_trip_over_http(model_versions_api):
    source = {"orders.csv": "id,amount,date\n1,10,2026-01-01\n2,20,2026-01-02\n"}
    profiled, _ = post_json(model_versions_api, "/api/demo/v2/profile", {"tables": source})
    blueprint = profiled["blueprint"]
    assert profiled["profile"]["tables"][0]["row_count"] == 2

    first_compile, _ = post_json(model_versions_api, "/api/demo/v2/compile", {
        "tables": source,
        "blueprint": blueprint,
    })
    first_version = first_compile["model_version"]
    first_id = first_version["id"]
    assert len(first_id) == 32
    assert first_version["table_count"] == len(blueprint["tables"])
    assert first_version["field_count"] == sum(
        len(table["columns"]) for table in blueprint["tables"]
    )
    assert first_compile["download"].endswith(first_id)

    status, body, _ = request(model_versions_api, "/api/demo/v2/model-versions")
    assert status == 200
    assert json.loads(body) == {"versions": [first_version]}

    status, body, _ = request(
        model_versions_api, f"/api/demo/v2/model-versions/{first_id}"
    )
    assert status == 200
    detail = json.loads(body)
    lineage, unresolved_lineage = studio.blueprint_lineage_details(blueprint)
    assert detail == {
        "version": first_version,
        "blueprint": blueprint,
        "lineage": lineage,
        "unresolved_lineage": unresolved_lineage,
    }

    revised_blueprint = deepcopy(blueprint)
    revised_blueprint["tables"][0]["comment"] += "（修订）"
    second_compile, _ = post_json(model_versions_api, "/api/demo/v2/compile", {
        "tables": source,
        "blueprint": revised_blueprint,
    })
    second_version = second_compile["model_version"]
    second_id = second_version["id"]
    assert second_id != first_id

    status, body, _ = request(model_versions_api, "/api/demo/v2/model-versions")
    assert status == 200
    listed_ids = {item["id"] for item in json.loads(body)["versions"]}
    assert listed_ids == {first_id, second_id}

    diff_payload = {"left_id": first_id, "right_id": second_id}
    diff, _ = post_json(model_versions_api, "/api/demo/v2/model-diff", diff_payload)
    assert diff["left"] == first_version
    assert diff["right"] == second_version
    assert diff["diff"]["summary"]["modified"] == 1
    assert diff["diff"]["tables"][0]["changed_properties"] == ["comment"]

    alias_diff, _ = post_json(model_versions_api, "/api/demo/v2/model-diff", {
        "before": first_id,
        "after": second_id,
    })
    assert alias_diff == diff

    status, body, headers = request(
        model_versions_api,
        f"/api/demo/v2/model-diff/{first_id}/{second_id}.json",
    )
    assert status == 200
    assert headers.get_content_type() == "application/json"
    assert headers.get("Content-Disposition") == 'attachment; filename="model-diff.json"'
    assert json.loads(body) == diff


def test_model_version_routes_validate_ids_and_missing_versions(model_versions_api):
    source = {"orders.csv": "id,amount,date\n1,10,2026-01-01\n"}
    profiled, _ = post_json(model_versions_api, "/api/demo/v2/profile", {"tables": source})
    compiled, _ = post_json(model_versions_api, "/api/demo/v2/compile", {
        "tables": source,
        "blueprint": profiled["blueprint"],
    })
    valid_id = compiled["model_version"]["id"]
    missing_id = "f" * 32
    if missing_id == valid_id:
        missing_id = "e" * 32

    status, body, _ = request(model_versions_api, "/api/demo/v2/model-versions/not-an-id")
    assert status == 400
    assert json.loads(body)["detail"] == "Invalid model version ID"

    status, body, _ = request(model_versions_api, f"/api/demo/v2/model-versions/{missing_id}")
    assert status == 404
    assert "detail" in json.loads(body)

    for payload in (
        {},
        {"left_id": "invalid", "right_id": valid_id},
        {"before": valid_id},
    ):
        status, body, _ = request(model_versions_api, "/api/demo/v2/model-diff", payload)
        assert status == 400
        assert "detail" in json.loads(body)

    status, body, _ = request(model_versions_api, "/api/demo/v2/model-diff", {
        "left_id": valid_id,
        "right_id": missing_id,
    })
    assert status == 404
    assert "detail" in json.loads(body)

    status, body, _ = request(model_versions_api, "/api/demo/v2/model-diff", {
        "left_id": valid_id,
        "right_id": valid_id,
    })
    assert status == 400
    assert "detail" in json.loads(body)

    status, body, _ = request(
        model_versions_api,
        f"/api/demo/v2/model-diff/{valid_id}/{missing_id}.json",
    )
    assert status == 404
    assert "detail" in json.loads(body)

    status, body, _ = request(
        model_versions_api,
        "/api/demo/v2/model-diff/not-an-id/00000000000000000000000000000000.json",
    )
    assert status == 400
    assert json.loads(body)["detail"] == "Invalid model version ID"

