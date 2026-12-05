"""Build the dashboard and exercise its retention upload/API/export flow."""
from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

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
    subprocess.run([npm, "run", "build"], cwd=dashboard, check=True)


def main() -> None:
    build_dashboard()
    from warehouse_demo import server as module

    source = ROOT / "examples" / "retention_cohorts" / "activity.csv"
    csv_text = source.read_text(encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    dataset_id = None
    data_directory = module.studio.data_directory(ROOT)

    def call(path: str, payload: dict | None = None, binary: bool = False, expected: int = 200):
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
            assert response.code == expected, (path, response.code, body[:500])
            return (body, response.headers) if binary else json.loads(body)

    try:
        page, _ = call("/cohort-explorer", binary=True)
        assert b'<div id="app">' in page
        assets = sorted((ROOT / "dashboard" / "dist" / "assets").glob("*.js"))
        assert assets, "Built dashboard has no JavaScript entry asset"
        bundle = "\n".join(call(f"/assets/{asset.name}", binary=True)[0].decode("utf-8") for asset in assets)
        for marker in (
            "Retention Cohorts", "Saved CSV dataset", "Customer identifier column", "Activity timestamp column",
            "Signup date", "Signup period", "Week (Monday start)", "Timezone", "Interpreted date preview",
            "Retained customers", "Retention percentage", "Not observed", "Partial", "Contributing customers",
            "Contributing source rows", "/api/demo/retention-cohorts/analyze", "Download counts",
            "Download calculation summary", "retention-matrix.csv",
        ):
            assert marker in bundle, f"Dashboard bundle is missing {marker!r}"

        saved = call("/api/demo/join/datasets", {"name": source.name, "csv_text": csv_text})
        dataset_id = saved["dataset"]["id"]
        datasets = call("/api/demo/join/datasets")["datasets"]
        assert any(dataset["id"] == dataset_id and dataset["name"] == source.name for dataset in datasets)
        uploaded, _ = call(f"/api/demo/join/datasets/{dataset_id}/csv", binary=True)
        assert uploaded.decode("utf-8") == csv_text

        def analyze(period: str) -> dict:
            return call("/api/demo/retention-cohorts/analyze", {
                "csv_text": csv_text,
                "user_column": "user_id",
                "signup_column": "signup_date",
                "timestamp_column": "event_at",
                "period": period,
                "timezone_name": "UTC",
                "source_name": source.name,
            })

        weekly = analyze("week")
        assert weekly["user_count"] == 5
        assert weekly["timezone_name"] == "UTC"
        assert weekly["cutoff"] == "2024-02-12T14:00:00+00:00"
        assert weekly["date_preview"][0]["period"] == "2024-01-01"
        boundary = weekly["date_preview"][-1]
        assert boundary["original_timestamp"] == "2024-02-01T00:30:00+02:00"
        assert boundary["interpreted_timestamp"] == "2024-01-31T22:30:00+00:00"
        assert boundary["period"] == "2024-01-29"
        week_boundary = weekly["date_preview"][-2]
        assert week_boundary["interpreted_timestamp"] == "2024-01-07T22:30:00+00:00"
        assert week_boundary["period"] == "2024-01-01"
        cells = {(row["cohort_period"], row["age_period"]): row for row in weekly["rows"]}
        assert (cells["2024-01-01", 0]["cohort_size"], cells["2024-01-01", 0]["retained_users"]) == (2, 2)
        assert cells["2024-01-01", 1]["users"] == ["alice", "bob"]
        assert cells["2024-01-01", 1]["source_rows"] == [4, 6]
        assert cells["2024-01-01", 1]["source_row_details"][0]["values"]["event"] == "open"
        assert (cells["2024-01-29", 0]["cohort_size"], cells["2024-01-29", 0]["retained_users"]) == (2, 2)
        assert cells["2024-01-29", 1]["retained_users"] == 0
        assert cells["2024-01-29", 2]["period_status"] == "incomplete"
        assert cells["2024-01-15", 5]["observed"] is False
        assert cells["2024-01-15", 5]["retained_users"] is None
        weekly_matrix = list(csv.DictReader(io.StringIO(weekly["matrix_csv"])))
        january = next(row for row in weekly_matrix if row["cohort_period"] == "2024-01-01")
        assert january["period_0_users"] == "2" and january["period_1_users"] == "2"
        assert january["period_0_retention_pct"] == "100.0"
        assert january["period_1_status"] == "complete"

        monthly = analyze("month")
        cells = {(row["cohort_period"], row["age_period"]): row for row in monthly["rows"]}
        assert (cells["2024-01", 0]["cohort_size"], cells["2024-01", 0]["retained_users"]) == (4, 4)
        assert cells["2024-01", 1]["retained_users"] == 3
        assert cells["2024-01", 1]["retention_rate"] == 0.75
        assert cells["2024-02", 0]["observed"] is True
        assert cells["2024-02", 0]["period_status"] == "incomplete"
        assert cells["2024-02", 0]["retained_users"] == 1
        assert cells["2024-02", 1]["observed"] is False
        assert cells["2024-02", 1]["period_status"] == "future"
        assert cells["2024-02", 1]["retained_users"] is None
        assert "signup_date" in monthly["summary"]["cohort_definition"]
        assert "Observation cutoff" in monthly["summary_text"]
        monthly_matrix = list(csv.DictReader(io.StringIO(monthly["matrix_csv"])))
        january = next(row for row in monthly_matrix if row["cohort_period"] == "2024-01")
        february = next(row for row in monthly_matrix if row["cohort_period"] == "2024-02")
        assert january["cohort_size"] == "4" and january["period_1_users"] == "3"
        assert january["period_1_status"] == "incomplete"
        assert february["period_0_users"] == "1" and february["period_0_status"] == "incomplete"
        assert february["period_1_users"] == "" and february["period_1_status"] == "future"
        call("/api/demo/retention-cohorts/analyze", {
            "csv_text": csv_text, "user_column": "user_id", "timestamp_column": "event_at", "period": "year",
        }, expected=400)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        if dataset_id:
            csv_path, metadata_path = module.join_workbench._paths(data_directory, dataset_id)
            csv_path.unlink(missing_ok=True)
            metadata_path.unlink(missing_ok=True)

    print("PASS: saved CSV flow, weekly/monthly mapping, timezone preview, unique returners, source-row details, incomplete/future cells, and count/percentage export")


if __name__ == "__main__":
    main()
