#!/usr/bin/env python3
"""Smoke-test single-model SQL preview in a real, isolated Studio process."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SERVER_URL = re.compile(r"http://127\.0\.0\.1:(\d+)/demo")
STARTUP_TIMEOUT = 15


def server_output(log_path: Path) -> str:
    return log_path.read_text(encoding="utf-8", errors="replace")


def start_studio(process: subprocess.Popen, log_path: Path) -> str:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Studio exited during startup:\n{server_output(log_path)}")

        match = SERVER_URL.search(server_output(log_path))
        if match:
            base_url = f"http://127.0.0.1:{match.group(1)}"
            try:
                with urlopen(f"{base_url}/health", timeout=1) as response:
                    if response.status == 200:
                        health = json.loads(response.read())
                        assert health["mode"] == "offline-demo", health
                        return base_url
            except (OSError, ValueError, KeyError):
                pass
        time.sleep(0.1)

    raise RuntimeError(f"Studio did not start within {STARTUP_TIMEOUT}s:\n{server_output(log_path)}")


def request_json(base_url: str, path: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url}{path}",
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method="POST" if body is not None else "GET",
    )
    with urlopen(request, timeout=10) as response:
        assert response.status == 200
        result = json.loads(response.read())
    assert isinstance(result, dict), result
    return result


def directory_state(directory: Path) -> tuple[tuple[str, str, bytes | None], ...]:
    state = []
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if path.is_dir():
            state.append((relative, "directory", None))
        elif path.is_file():
            state.append((relative, "file", path.read_bytes()))
        else:
            state.append((relative, "other", None))
    return tuple(state)


def main() -> int:
    dashboard_index = ROOT / "dashboard" / "dist" / "index.html"
    if not dashboard_index.is_file():
        raise SystemExit("Build the Studio first: npm --prefix dashboard run build")
    if shutil.which("node") is None:
        raise SystemExit("Node.js is required to run the Studio browser smoke test")

    with tempfile.TemporaryDirectory(
        prefix="model-sql-preview-smoke-",
        dir=os.environ.get("TMPDIR"),
    ) as temp_directory:
        temp_path = Path(temp_directory)
        data_directory = temp_path / "studio-data"
        log_path = temp_path / "server.log"
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(data_directory)

        with log_path.open("w", encoding="utf-8") as log_file:
            studio = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "warehouse_demo",
                    "--serve",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "0",
                ],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                base_url = start_studio(studio, log_path)
                versions_before = request_json(base_url, "/api/demo/v2/model-versions")
                assert versions_before == {"versions": []}, versions_before
                tables = {
                    path.stem: path.read_text(encoding="utf-8")
                    for path in sorted((ROOT / "examples" / "retail").glob("*.csv"))
                }
                blueprint = json.loads(
                    (ROOT / "docs" / "ci-recovery" / "retail" / "model-blueprint.json")
                    .read_text(encoding="utf-8")
                )
                compiled = request_json(base_url, "/api/demo/v2/compile", {
                    "tables": tables,
                    "blueprint": blueprint,
                })
                model_version = compiled.get("model_version")
                assert isinstance(model_version, dict), compiled
                version_id = model_version.get("id")
                assert isinstance(version_id, str) and re.fullmatch(r"[0-9a-f]{32}", version_id), model_version
                versions_before_preview = request_json(base_url, "/api/demo/v2/model-versions")
                assert versions_before_preview == {"versions": [model_version]}, versions_before_preview
                data_before_preview = directory_state(data_directory)

                subprocess.run(
                    [
                        "node",
                        str(ROOT / "scripts" / "smoke_model_sql_preview_browser.mjs"),
                        base_url,
                        version_id,
                        "ads_sales",
                    ],
                    cwd=ROOT,
                    check=True,
                    timeout=180,
                )

                versions_after = request_json(base_url, "/api/demo/v2/model-versions")
                assert versions_after == versions_before_preview, versions_after
                assert directory_state(data_directory) == data_before_preview
            finally:
                studio.terminate()
                try:
                    studio.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    studio.kill()
                    studio.wait(timeout=5)

    print(
        "PASS: real Studio browser smoke verified saved-model SQL display, copy and download; "
        "the isolated model version and data files stayed unchanged."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
