#!/usr/bin/env python3
"""Smoke-test saved-model query preview through HTTP and the Studio browser UI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
RETAIL_DATA = ROOT / "examples" / "retail"
MODEL_BLUEPRINT = ROOT / "docs" / "ci-recovery" / "retail" / "model-blueprint.json"
QUERY_PATH = "/api/demo/v2/query-preview"
SELECT_SALES = (
    'SELECT sold_at, sum_sales_amount FROM "ads_sales" ORDER BY sold_at'
)
EMPTY_SALES = (
    'SELECT sold_at, sum_sales_amount FROM "ads_sales" '
    "WHERE sold_at = '2099-01-01' ORDER BY sold_at"
)
INVALID_SQL = 'SELECT missing_column FROM "ads_sales"'

BROWSER_SMOKE = r"""
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {join} from 'node:path'

const baseUrl = process.env.QUERY_PREVIEW_SMOKE_URL
const root = process.env.QUERY_PREVIEW_SMOKE_ROOT
const versionId = process.env.QUERY_PREVIEW_SMOKE_VERSION
const dashboardRequire = createRequire(join(root, 'dashboard/package.json'))
const {chromium} = dashboardRequire('playwright')
const browser = await chromium.launch({headless: true})
const pageErrors = []
const consoleErrors = []
const serverErrors = []
const expectedRequestErrors = []
let previewClientErrors = 0

try {
  const page = await browser.newPage()
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() !== 'error') return
    if (/Failed to load resource:.*(400|Bad Request)/i.test(message.text())) {
      expectedRequestErrors.push(message.text())
    } else {
      consoleErrors.push(message.text())
    }
  })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
    if (response.url().includes('/api/demo/v2/query-preview') && response.status() >= 400 && response.status() < 500) {
      previewClientErrors += 1
    }
  })
  await page.goto(`${baseUrl}/studio`, {waitUntil: 'networkidle'})

  const panel = page.locator('.model-query-preview')
  await panel.getByRole('heading', {name: '已保存模型查询结果预览'}).waitFor()
  const versionSelect = panel.locator('.controls label select').nth(0)
  await page.waitForFunction(versionId => {
    const select = document.querySelector('.model-query-preview .controls label select')
    return select && [...select.options].some(option => option.value === versionId)
  }, versionId)
  await versionSelect.selectOption(versionId)
  const modelSelect = panel.locator('.controls label select').nth(1)
  await page.waitForFunction(() => {
    const select = document.querySelectorAll('.model-query-preview .controls label select')[1]
    return select && [...select.options].some(option => option.value === 'ads_sales')
  })
  await modelSelect.selectOption('ads_sales')

  const sqlInput = panel.getByLabel('SQL 查询')
  const runButton = panel.getByRole('button', {name: '预览查询结果'})
  const summary = panel.locator('.query-result-summary')

  await sqlInput.fill('SELECT sold_at, sum_sales_amount FROM "ads_sales" ORDER BY sold_at')
  await runButton.click()
  await summary.filter({hasText: '查询完成，共 6 行'}).waitFor()
  assert.match(await summary.innerText(), /当前显示 6 行/)
  assert.equal(await panel.locator('.query-result-table tbody tr').count(), 6)
  assert.match(await panel.locator('.query-result-table tbody tr').first().innerText(), /2025-01-05/)

  await sqlInput.fill("SELECT sold_at, sum_sales_amount FROM \"ads_sales\" WHERE sold_at = '2099-01-01'")
  await runButton.click()
  await summary.filter({hasText: '查询完成，没有匹配的行。'}).waitFor()
  assert.equal(await panel.locator('.query-result-table tbody tr').count(), 0)

  await sqlInput.fill('SELECT missing_column FROM "ads_sales"')
  await runButton.click()
  const alert = panel.getByRole('alert')
  await alert.waitFor()
  const errorText = (await alert.innerText()).trim()
  assert.ok(errorText.length >= 5, errorText)
  assert.doesNotMatch(errorText, /Traceback|Internal Server Error/i)
  assert.deepEqual(pageErrors, [])
  assert.deepEqual(consoleErrors, [])
  assert.deepEqual(serverErrors, [])
  assert.equal(previewClientErrors, 1)
  assert.ok(expectedRequestErrors.length <= previewClientErrors, expectedRequestErrors)
  console.log('PASS: Studio saved-model query, empty-result feedback, and readable SQL error.')
} finally {
  await browser.close()
}
"""


def request_json(base_url: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base_url + path,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method="POST" if payload is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=30)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        result = json.loads(response_body.decode("utf-8"))
        assert isinstance(result, dict), (path, result)
        return response.status, result


def successful_json(base_url: str, path: str, payload: dict | None = None) -> dict:
    status, result = request_json(base_url, path, payload)
    assert status == 200, (path, status, result)
    return result


def assert_query_result(result: dict, *, expected_rows: int, returned_rows: int) -> None:
    assert result["columns"] == ["sold_at", "sum_sales_amount"], result
    assert result["total_count"] == expected_rows, result
    assert result["returned_count"] == returned_rows, result
    assert len(result["rows"]) == returned_rows, result
    assert result["truncated"] is (expected_rows > returned_rows), result


def run_browser_smoke(base_url: str, version_id: str) -> None:
    environment = os.environ.copy()
    environment.update({
        "QUERY_PREVIEW_SMOKE_URL": base_url,
        "QUERY_PREVIEW_SMOKE_ROOT": str(ROOT),
        "QUERY_PREVIEW_SMOKE_VERSION": version_id,
    })
    subprocess.run(
        ["node", "--input-type=module", "-e", BROWSER_SMOKE],
        cwd=ROOT,
        env=environment,
        check=True,
    )


def main() -> int:
    retail_tables = {
        path.stem: path.read_text(encoding="utf-8")
        for path in sorted(RETAIL_DATA.glob("*.csv"))
    }
    assert set(retail_tables) == {"customers", "products", "sales"}, retail_tables.keys()
    blueprint = json.loads(MODEL_BLUEPRINT.read_text(encoding="utf-8"))

    temporary_root = os.environ.get("TMPDIR")
    if temporary_root is not None:
        Path(temporary_root).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="model-query-preview-smoke-",
        dir=temporary_root,
    ) as temporary_directory:
        data_directory = Path(temporary_directory) / "studio-data"
        environment = os.environ.copy()
        environment["WAREHOUSE_STUDIO_DATA"] = str(data_directory)

        import socket

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "warehouse_demo",
                "--serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Studio server exited before becoming ready")
                try:
                    successful_json(base_url, "/health")
                    break
                except (URLError, TimeoutError, json.JSONDecodeError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("Studio server did not become ready")

            compiled = successful_json(
                base_url,
                "/api/demo/v2/compile",
                {"tables": retail_tables, "blueprint": blueprint},
            )
            model_version = compiled.get("model_version")
            assert isinstance(model_version, dict), compiled
            version_id = model_version.get("id")
            assert isinstance(version_id, str) and re.fullmatch(r"[0-9a-f]{32}", version_id), model_version

            versions = successful_json(base_url, "/api/demo/v2/model-versions")["versions"]
            assert any(version.get("id") == version_id for version in versions), versions

            populated = successful_json(base_url, QUERY_PATH, {
                "version_id": version_id,
                "sql": SELECT_SALES,
                "limit": 2,
            })
            assert_query_result(populated, expected_rows=6, returned_rows=2)
            assert populated["rows"][0][0] == "2025-01-05", populated
            assert float(populated["rows"][0][1]) == 20.0, populated
            assert populated["rows"][1][0] == "2025-01-12", populated
            assert float(populated["rows"][1][1]) == 35.0, populated

            empty = successful_json(base_url, QUERY_PATH, {
                "version_id": version_id,
                "sql": EMPTY_SALES,
                "limit": 2,
            })
            assert_query_result(empty, expected_rows=0, returned_rows=0)
            assert empty["message"] == "Query returned no rows", empty

            invalid_status, invalid = request_json(base_url, QUERY_PATH, {
                "version_id": version_id,
                "sql": INVALID_SQL,
                "limit": 2,
            })
            assert 400 <= invalid_status < 500, (invalid_status, invalid)
            detail = invalid.get("detail")
            assert isinstance(detail, str) and len(detail.strip()) >= 5, invalid
            assert not re.search(r"Traceback|Internal Server Error", detail, re.IGNORECASE), invalid
            print("PASS: saved-version API returns rows and counts, empty feedback, and a readable invalid-SQL error.")

            run_browser_smoke(base_url, version_id)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
