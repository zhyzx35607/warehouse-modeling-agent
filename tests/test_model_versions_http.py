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


def compile_model_version(model_versions_api, tables=None):
    source = tables or {"orders.csv": "id,amount,date\n1,10,2026-01-01\n"}
    profiled, _ = post_json(model_versions_api, "/api/demo/v2/profile", {"tables": source})
    compiled, _ = post_json(model_versions_api, "/api/demo/v2/compile", {
        "tables": source,
        "blueprint": profiled["blueprint"],
    })
    return compiled["model_version"]["id"], profiled["blueprint"]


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


def test_oversized_version_snapshot_is_rejected_before_materialization(model_versions_api, tmp_path):
    source = {"orders.csv": "id,amount,date\n1,10,2026-01-01\n"}
    profiled, _ = post_json(model_versions_api, "/api/demo/v2/profile", {"tables": source})
    blueprint = profiled["blueprint"] | {"compiler_ignored": ""}
    payload = {"tables": source, "blueprint": blueprint}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    blueprint["compiler_ignored"] = "x" * (studio.MAX_REQUEST - 1 - len(body))
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    version_id = "a" * 32
    metadata = studio._version_metadata(
        version_id, "2026-12-18T00:00:00.000000Z", blueprint
    )
    record = metadata | {"blueprint": blueprint}
    serialized_size = len((
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8"))
    assert len(body) == studio.MAX_REQUEST - 1
    assert serialized_size > studio._VERSION_FILE_LIMIT

    status, response_body, _ = request(model_versions_api, "/api/demo/v2/compile", payload)

    assert status == 400
    assert "detail" in json.loads(response_body)
    studio_directory = tmp_path / ".demo-data" / "studio"
    assert not list(studio_directory.glob("*.sqlite"))
    assert studio.list_model_versions(tmp_path / ".demo-data") == []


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


def test_model_test_results_are_empty_without_versioned_records(model_versions_api, tmp_path):
    version_id, blueprint = compile_model_version(model_versions_api)
    model_name = blueprint["tables"][0]["name"]

    historical_run = tmp_path / ".demo-data" / "ordinary-run"
    historical_run.mkdir(parents=True)
    (historical_run / "report.json").write_text(json.dumps({
        "status": "passed",
        "checks": [{"name": "ordinary check", "passed": True}],
    }), encoding="utf-8")

    status, body, _ = request(
        model_versions_api,
        f"/api/demo/v2/model-versions/{version_id}/models/{model_name}/test-results",
    )

    assert status == 200
    assert json.loads(body) == {
        "version_id": version_id,
        "model_name": model_name,
        "test_results": [],
    }


def test_model_test_results_are_scoped_to_version_and_model(model_versions_api, tmp_path):
    version_id, blueprint = compile_model_version(model_versions_api)
    model_name = blueprint["tables"][0]["name"]
    results = [{
        "name": "not_null_id",
        "status": "failed",
        "failure_reason": "1 row contained a null id",
        "executed_at": "2026-12-17T12:00:00Z",
    }]
    record_path = (
        tmp_path / ".demo-data" / "studio" / "model-test-results" / f"{version_id}.json"
    )
    record_path.parent.mkdir(parents=True)
    record_path.write_text(json.dumps({
        "version_id": version_id,
        "models": {
            model_name: results,
            "another_model": [{
                "name": "unrelated",
                "status": "passed",
                "failure_reason": None,
                "executed_at": None,
            }],
        },
    }), encoding="utf-8")

    status, body, _ = request(
        model_versions_api,
        f"/api/demo/v2/model-versions/{version_id}/models/{model_name}/test-results",
    )

    assert status == 200
    assert json.loads(body) == {
        "version_id": version_id,
        "model_name": model_name,
        "test_results": results,
    }


def test_model_test_results_post_round_trip_and_isolation(model_versions_api):
    tables = {
        "orders.csv": "id,amount,date\n1,10,2026-01-01\n",
        "customers.csv": "id,name\n1,Ada\n",
    }
    version_id, blueprint = compile_model_version(model_versions_api, tables)
    model_names = [table["name"] for table in blueprint["tables"]]
    assert len(model_names) >= 2
    first_model, second_model = model_names[:2]
    other_version_id, _ = compile_model_version(model_versions_api, tables)
    assert other_version_id != version_id

    first_results = [{
        "name": "not_null_id",
        "status": "failed",
        "failure_reason": "1 row contained a null id",
        "executed_at": "2026-12-17T12:00:00Z",
    }]
    second_results = [{
        "name": "unique_id",
        "status": "passed",
        "failure_reason": None,
        "executed_at": "2026-12-17T12:05:00Z",
    }]
    other_version_results = [{
        "name": "accepted_values_status",
        "status": "passed",
        "failure_reason": None,
        "executed_at": "2026-12-17T12:10:00Z",
    }]

    first_path = (
        f"/api/demo/v2/model-versions/{version_id}/models/{first_model}/test-results"
    )
    second_path = (
        f"/api/demo/v2/model-versions/{version_id}/models/{second_model}/test-results"
    )
    other_version_path = (
        f"/api/demo/v2/model-versions/{other_version_id}/models/{first_model}/test-results"
    )

    response, _ = post_json(model_versions_api, first_path, {"test_results": first_results})
    assert response == {
        "version_id": version_id,
        "model_name": first_model,
        "test_results": first_results,
    }
    response, _ = post_json(model_versions_api, second_path, {"test_results": second_results})
    assert response == {
        "version_id": version_id,
        "model_name": second_model,
        "test_results": second_results,
    }

    for path, expected_version, expected_model, expected_results in (
        (first_path, version_id, first_model, first_results),
        (second_path, version_id, second_model, second_results),
        (other_version_path, other_version_id, first_model, []),
    ):
        status, body, _ = request(model_versions_api, path)
        assert status == 200
        assert json.loads(body) == {
            "version_id": expected_version,
            "model_name": expected_model,
            "test_results": expected_results,
        }

    response, _ = post_json(
        model_versions_api,
        other_version_path,
        {"test_results": other_version_results},
    )
    assert response["test_results"] == other_version_results

    replacement_results = [{
        "name": "accepted_values_status",
        "status": "failed",
        "failure_reason": "Found an unsupported status",
        "executed_at": "2026-12-17T12:15:00Z",
    }]
    response, _ = post_json(
        model_versions_api, first_path, {"test_results": replacement_results}
    )
    assert response["test_results"] == replacement_results

    response, _ = post_json(model_versions_api, first_path, {"test_results": []})
    assert response["test_results"] == []
    status, body, _ = request(model_versions_api, first_path)
    assert status == 200
    assert json.loads(body)["test_results"] == []
    status, body, _ = request(model_versions_api, second_path)
    assert status == 200
    assert json.loads(body)["test_results"] == second_results
    status, body, _ = request(model_versions_api, other_version_path)
    assert status == 200
    assert json.loads(body)["test_results"] == other_version_results


def test_model_test_results_validate_version_and_model(model_versions_api):
    version_id, blueprint = compile_model_version(model_versions_api)
    model_name = blueprint["tables"][0]["name"]
    missing_id = "f" * 32
    if missing_id == version_id:
        missing_id = "e" * 32

    for requested_id, expected_status in (("not-a-version", 400), (missing_id, 404)):
        status, body, _ = request(
            model_versions_api,
            f"/api/demo/v2/model-versions/{requested_id}/models/{model_name}/test-results",
        )
        assert status == expected_status
        assert "detail" in json.loads(body)

    status, body, _ = request(
        model_versions_api,
        f"/api/demo/v2/model-versions/{version_id}/models/not-a-model/test-results",
    )
    assert status == 404
    assert "detail" in json.loads(body)

    status, body, _ = request(model_versions_api, f"/api/demo/v2/model-versions/{missing_id}")
    assert status == 404
    assert "detail" in json.loads(body)


def test_model_test_results_post_rejects_invalid_targets_and_payloads(model_versions_api):
    version_id, blueprint = compile_model_version(model_versions_api)
    model_name = blueprint["tables"][0]["name"]
    missing_id = "f" * 32
    if missing_id == version_id:
        missing_id = "e" * 32
    valid_path = (
        f"/api/demo/v2/model-versions/{version_id}/models/{model_name}/test-results"
    )
    missing_model_path = (
        f"/api/demo/v2/model-versions/{version_id}/models/not-a-model/test-results"
    )
    missing_version_path = (
        f"/api/demo/v2/model-versions/{missing_id}/models/{model_name}/test-results"
    )
    valid_results = [{
        "name": "not_null_id",
        "status": "passed",
        "failure_reason": None,
        "executed_at": "2026-12-17T12:00:00Z",
    }]

    invalid_payloads = (
        {},
        {"test_results": {}},
        {"test_results": ["not an object"]},
        {"test_results": [{"name": "", "status": "passed"}]},
        {"test_results": [{"name": "check", "status": "unknown"}]},
        {"test_results": valid_results, "extra": True},
    )
    for payload in invalid_payloads:
        status, body, _ = request(model_versions_api, valid_path, payload)
        assert status == 400
        assert "detail" in json.loads(body)

    for path, payload, expected_status in (
        (missing_model_path, {"test_results": valid_results}, 404),
        (missing_version_path, {"test_results": valid_results}, 404),
        (
            f"/api/demo/v2/model-versions/not-a-version/models/{model_name}/test-results",
            {"test_results": valid_results},
            400,
        ),
    ):
        status, body, _ = request(model_versions_api, path, payload)
        assert status == expected_status
        assert "detail" in json.loads(body)

    status, body, _ = request(model_versions_api, valid_path)
    assert status == 200
    assert json.loads(body)["test_results"] == []

