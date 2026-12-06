"""Build the dashboard and exercise upload, funnel, drill-through and export."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build_dashboard() -> None:
    dashboard = ROOT / "dashboard"
    output = dashboard / "dist" / "index.html"
    sources = [dashboard / "index.html", dashboard / "vite.config.js", dashboard / "package.json", dashboard / "package-lock.json"]
    sources.extend(path for path in (dashboard / "src").rglob("*") if path.is_file())
    if output.exists() and all(path.stat().st_mtime_ns <= output.stat().st_mtime_ns for path in sources):
        return
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("Node.js and npm are required to build the dashboard")
    if not (dashboard / "node_modules" / ".bin" / "vite").exists():
        subprocess.run([npm, "ci", "--ignore-scripts"], cwd=dashboard, check=True)
    build_env = os.environ.copy()
    node_options = [option for option in build_env.get("NODE_OPTIONS", "").split()
                    if not option.startswith("--max-old-space-size=")]
    build_env["NODE_OPTIONS"] = " ".join([*node_options, "--max-old-space-size=1536"])
    subprocess.run([npm, "run", "build"], cwd=dashboard, check=True, env=build_env)


def main() -> None:
    build_dashboard()
    example = ROOT / "examples" / "conversion_funnels" / "signup-to-purchase.csv"
    csv_text = example.read_text(encoding="utf-8")
    original_data_path = os.environ.get("WAREHOUSE_STUDIO_DATA")
    smoke_data = ROOT / f".demo-data-conversion-funnel-smoke-{uuid4().hex}"
    os.environ["WAREHOUSE_STUDIO_DATA"] = str(smoke_data)
    from warehouse_demo import server as module

    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    definition_name = f"smoke-conversion-funnel-{uuid4().hex}"

    def call(path: str, payload: dict | None = None, binary: bool = False):
        request = Request(
            base + path,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            assert response.code == 200, (path, response.code, body[:500])
            return (body, response.headers) if binary else json.loads(body)

    try:
        page, _ = call("/conversion-funnels", binary=True)
        assert b'<div id="app">' in page
        assets = sorted((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
        assert assets, "Built dashboard has no JavaScript entry asset"
        bundle = "\n".join(call(f"/assets/{asset.name}", binary=True)[0].decode("utf-8") for asset in assets)
        for marker in (
            "Conversion Funnels", "Choose an event CSV", "User identifier column", "Event name column",
            "Event timestamp column", "Observation start date", "Observation end date",
            "Completion window (days, optional)", "Calculate funnel", "Users who reached this step",
            "Users who dropped off before this step", "Incomplete-window drop-offs",
            "/api/demo/conversion-funnels/preview",
            "Download selected journey rows", "/api/demo/conversion-funnels/export/",
            "/api/demo/conversion-funnels/analyze", "/api/demo/conversion-funnels/definitions",
        ):
            assert marker in bundle, f"Dashboard bundle is missing {marker!r}"

        preview = call("/api/demo/conversion-funnels/preview", {"csv_text": csv_text})
        assert preview["columns"] == ["user_id", "event_name", "event_at", "device"]
        assert len(preview["preview"]) == 12
        uploaded = call("/api/demo/join/datasets", {"name": example.name, "csv_text": csv_text})
        dataset_id = uploaded["dataset"]["id"]
        assert any(item["id"] == dataset_id and item["name"] == example.name
                   for item in call("/api/demo/join/datasets")["datasets"])
        saved_csv, _ = call(f"/api/demo/join/datasets/{dataset_id}/csv", binary=True)
        assert saved_csv.decode("utf-8") == csv_text

        payload = {
            "csv_text": saved_csv.decode("utf-8"),
            "user_column": "user_id",
            "event_column": "event_name",
            "timestamp_column": "event_at",
            "steps": ["signup", "trial_started", "purchase"],
            "start_date": "2025-01-01",
            "end_date": "2025-01-14",
            "completion_window_days": 7,
            "source_name": example.name,
        }
        result = call("/api/demo/conversion-funnels/analyze", payload)
        steps = result["steps"]
        assert result["source_columns"] == ["user_id", "event_name", "event_at", "device"]
        assert result["entrant_count"] == 6
        assert [step["user_count"] for step in steps] == [6, 5, 3]
        assert steps[0]["overall_conversion_rate"] == 1
        assert steps[1]["step_conversion_rate"] == round(5 / 6, 6)
        assert abs(steps[2]["step_conversion_rate"] - 0.6) < 1e-5
        assert result["overall_conversion_rate"] == 0.5
        assert (steps[1]["drop_off_count"], steps[1]["incomplete_window_count"]) == (1, 1)
        assert (steps[2]["drop_off_count"], steps[2]["confirmed_drop_off_count"]) == (2, 2)

        journeys = {journey["user_id"]: journey for journey in result["journeys"]}
        assert journeys["u-102"]["completed"]
        assert journeys["u-102"]["steps"][0]["timestamp"] == "2025-01-02T09:00:00+00:00"
        assert journeys["u-102"]["steps"][2]["timestamp"] == "2025-01-09T09:00:00+00:00"
        assert [step["row_number"] for step in journeys["u-104"]["steps"]] == [6, 12, 13]
        assert [row["row_number"] for row in journeys["u-103"]["source_rows"]] == [7, 10, 11]
        assert journeys["u-105"]["steps"][2]["matched"] is False
        assert journeys["u-105"]["source_rows"][-1]["timestamp"] == "2025-01-11T08:00:01+00:00"
        assert journeys["u-106"]["window_observation"] == "incomplete"
        assert journeys["u-106"]["reached_step"] == 1

        saved = call("/api/demo/conversion-funnels/definitions", {
            "name": definition_name, "definition": result["definition"],
        })["saved"]
        assert saved["definition"] == result["definition"]
        listed = call("/api/demo/conversion-funnels/definitions")["definitions"]
        assert any(item["id"] == saved["id"] and item["name"] == definition_name for item in listed)

        counts_body, counts_headers = call("/api/demo/conversion-funnels/export/counts", payload, binary=True)
        assert counts_headers.get_content_type() == "text/csv"
        count_rows = list(csv.DictReader(io.StringIO(counts_body.decode("utf-8"))))
        assert [row["users"] for row in count_rows] == ["6", "5", "3"]
        assert [row["overall_conversion_pct"] for row in count_rows] == ["100.0", "83.33", "50.0"]

        converted_body, _ = call("/api/demo/conversion-funnels/export/journeys", {
            **payload, "step_number": 3, "journey_type": "converted",
        }, binary=True)
        converted = list(csv.DictReader(io.StringIO(converted_body.decode("utf-8"))))
        converted_users = {row["user_id"] for row in converted}
        converted_rows = {int(row["source_row_number"]) for row in converted}
        assert converted_users == {"u-101", "u-102", "u-104"}
        assert {2, 6, 12, 13} <= converted_rows
        assert all(row["journey_type"] == "converted" for row in converted)

        dropped_body, _ = call("/api/demo/conversion-funnels/export/journeys", {
            **payload, "step_number": 3, "journey_type": "dropped_off",
        }, binary=True)
        dropped = list(csv.DictReader(io.StringIO(dropped_body.decode("utf-8"))))
        assert {row["user_id"] for row in dropped} == {"u-103", "u-105"}
        assert {int(row["source_row_number"]) for row in dropped} == {7, 10, 11, 14, 15, 16}
        assert all(row["journey_type"] == "dropped_off" for row in dropped)

        incomplete_body, _ = call("/api/demo/conversion-funnels/export/journeys", {
            **payload, "step_number": 2, "journey_type": "dropped_off",
        }, binary=True)
        incomplete = list(csv.DictReader(io.StringIO(incomplete_body.decode("utf-8"))))
        assert len(incomplete) == 1
        assert (incomplete[0]["user_id"], incomplete[0]["window_observation"]) == ("u-106", "incomplete")
        assert incomplete[0]["source_row_number"] == "17"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        shutil.rmtree(smoke_data, ignore_errors=True)
        if original_data_path is None:
            os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
        else:
            os.environ["WAREHOUSE_STUDIO_DATA"] = original_data_path

    print("PASS: dashboard CSV mapping, 6→5→3 sequential counts, window boundary, source-row drill-through, saved definition, and CSV exports")


if __name__ == "__main__":
    main()
