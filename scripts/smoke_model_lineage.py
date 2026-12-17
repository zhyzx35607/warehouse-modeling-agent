#!/usr/bin/env python3
"""Exercise the model dependency browser through the real Studio UI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES_PATH = "/api/demo/v2/model-dependencies"
BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const [baseUrl, root, artifacts] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
const fixture = JSON.parse(await readFile(join(artifacts, 'fixture.json'), 'utf8'))
const browser = await chromium.launch({headless: true})
try {
  const context = await browser.newContext({baseURL: baseUrl})
  const page = await context.newPage()
  const pageErrors = [], consoleErrors = [], serverErrors = [], dependencyRequests = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })
  page.on('request', request => {
    if (new URL(request.url()).pathname === fixture.dependencies_path && request.method() === 'POST') {
      dependencyRequests.push(request.postDataJSON())
    }
  })

  await page.goto('/studio')
  await page.getByRole('heading', {name: '数仓建模工作台'}).waitFor()
  await page.locator('section[aria-labelledby="import-title"] input[type="file"]')
    .setInputFiles(fixture.csv_paths)
  const profilePromise = page.waitForResponse(
    response => new URL(response.url()).pathname === '/api/demo/v2/profile',
  )
  await page.getByRole('button', {name: '探查源数据', exact: true}).click()
  const profileResponse = await profilePromise
  assert.equal(profileResponse.status(), 200)

  await page.getByText('编辑蓝图 JSON', {exact: true}).click()
  const editor = page.getByLabel('模型定义', {exact: true})
  const blueprint = (await profileResponse.json()).blueprint
  const salesSource = blueprint.tables.find(table => table.name === 'ods_sales')
  assert.ok(salesSource, 'profile did not produce ods_sales')
  blueprint.tables.push({...structuredClone(salesSource), name: fixture.isolated_table})
  await editor.fill(JSON.stringify(blueprint, null, 2))

  const compilePromise = page.waitForResponse(
    response => new URL(response.url()).pathname === '/api/demo/v2/compile',
  )
  await page.getByRole('button', {name: '编译并执行 SQLite', exact: true}).click()
  const compileResponse = await compilePromise
  assert.equal(compileResponse.status(), 200, await compileResponse.text())

  const panel = page.getByTestId('model-dependencies-panel')
  await panel.waitFor()
  const selector = panel.locator('select')
  assert.equal(await selector.count(), 1, 'expected one model selector')

  const expected = {
    dwd_sales: {
      upstream: [['ods_sales', 1]],
      downstream: [['dws_sales', 1], ['ads_sales', 2]],
    },
    dws_sales: {
      upstream: [['dwd_sales', 1], ['ods_sales', 2]],
      downstream: [['ads_sales', 1]],
    },
    isolated_sales: {upstream: [], downstream: []},
    unexpandable_sales: {upstream: [], downstream: []},
  }
  const selectModel = async name => {
    const responsePromise = page.waitForResponse(response => {
      const request = response.request()
      if (new URL(response.url()).pathname !== fixture.dependencies_path || request.method() !== 'POST') {
        return false
      }
      return request.postDataJSON()?.table === name
    })
    await selector.selectOption(name)
    const response = await responsePromise
    assert.equal(response.status(), 200, await response.text())
    const result = await response.json()
    assert.equal(result.table.name, name)
    const table = blueprint.tables.find(item => item.name === name)
    assert.equal(result.table.layer, table.layer)
    assert.equal(result.table.source, table.source)
    for (const direction of ['upstream', 'downstream']) {
      assert.deepEqual(result[direction].map(item => [item.name, item.distance]), expected[name][direction])
    }
    assert.deepEqual(result.unresolved, name === 'unexpandable_sales'
      ? [{table: name, source: 'missing_sales_source', reason: 'unknown_source_table'}]
      : [])
    const latestRequest = dependencyRequests.at(-1)
    assert.equal(latestRequest.table, name)
    assert.deepEqual(latestRequest.blueprint, blueprint)
    return result
  }

  const dwd = await selectModel('dwd_sales')
  await panel.getByTestId('model-dependencies-upstream').getByText('ods_sales', {exact: true}).waitFor()
  await panel.getByTestId('model-dependencies-downstream').getByText('dws_sales', {exact: true}).waitFor()
  await panel.getByTestId('model-dependencies-downstream').getByText('ads_sales', {exact: true}).waitFor()
  assert.deepEqual(
    await panel.getByTestId('model-dependency-map-node').allTextContents(),
    ['ods_sales', 'dwd_sales', 'dws_sales', 'ads_sales'],
  )
  assert.deepEqual(
    await panel.getByTestId('model-dependency-map-edge').evaluateAll(edges =>
      edges.map(edge => [edge.dataset.source, edge.dataset.target])),
    [['ods_sales', 'dwd_sales'], ['dwd_sales', 'dws_sales'], ['dws_sales', 'ads_sales']],
  )

  const graphNode = panel.getByTestId('model-dependency-map-node').filter({hasText: 'dws_sales'})
  const graphNavigationPromise = page.waitForResponse(response => {
    const request = response.request()
    return new URL(response.url()).pathname === fixture.dependencies_path
      && request.method() === 'POST' && request.postDataJSON()?.table === 'dws_sales'
  })
  await graphNode.click()
  const graphNavigation = await graphNavigationPromise
  assert.equal(graphNavigation.status(), 200, await graphNavigation.text())
  assert.equal(await selector.inputValue(), 'dws_sales')
  await selectModel('dwd_sales')

  const relatedModel = panel.getByTestId('model-dependency-link').filter({hasText: 'dws_sales'})
  const dwsPromise = page.waitForResponse(response => {
    const request = response.request()
    return new URL(response.url()).pathname === fixture.dependencies_path
      && request.method() === 'POST' && request.postDataJSON()?.table === 'dws_sales'
  })
  await relatedModel.click()
  const dws = await dwsPromise
  assert.equal(dws.status(), 200, await dws.text())
  assert.equal(await selector.inputValue(), 'dws_sales')
  const dwsResult = await dws.json()
  assert.deepEqual(dwsResult, {
    table: {name: 'dws_sales', layer: 'DWS', source: 'dwd_sales'},
    upstream: [
      {name: 'dwd_sales', layer: 'DWD', source: 'ods_sales', distance: 1},
      {name: 'ods_sales', layer: 'ODS', source: 'sales', distance: 2},
    ],
    downstream: [{name: 'ads_sales', layer: 'ADS', source: 'dws_sales', distance: 1}],
    unresolved: [],
  })
  assert.deepEqual(dependencyRequests.at(-1), {blueprint, table: 'dws_sales'})
  await panel.getByTestId('model-dependencies-upstream').getByText('dwd_sales', {exact: true}).waitFor()
  await panel.getByTestId('model-dependencies-downstream').getByText('ads_sales', {exact: true}).waitFor()

  await selectModel(fixture.isolated_table)
  await panel.getByTestId('model-dependencies-empty').waitFor({state: 'visible'})
  assert.equal(await panel.getByTestId('model-dependency-link').count(), 0)

  const dwdTable = blueprint.tables.find(table => table.name === 'dwd_sales')
  assert.ok(dwdTable, 'profile did not produce dwd_sales')
  blueprint.tables.push({
    ...structuredClone(dwdTable),
    name: 'unexpandable_sales',
    source: 'missing_sales_source',
  })
  await editor.fill(JSON.stringify(blueprint, null, 2))
  await selectModel('unexpandable_sales')
  const unresolvedPanel = panel.getByTestId('model-dependencies-unresolved')
  await unresolvedPanel.getByText('missing_sales_source').waitFor()
  const unresolvedText = await unresolvedPanel.innerText()
  assert.ok(unresolvedText.includes('无法继续展开'), unresolvedText)
  assert.equal(await panel.getByTestId('model-dependencies-empty').count(), 0)
  await page.waitForLoadState('networkidle')
  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)
  assert.ok(dwd, 'dwd_sales dependency response missing')
  console.log('浏览器通过：真实 Studio 编译、依赖图与导航、孤立模型空态和未解析来源提示。')
} finally {
  await browser.close()
}
"""


def main() -> int:
    if not (ROOT / "dashboard/dist/index.html").is_file():
        raise RuntimeError(
            "缺少看板构建文件，请先执行 cd dashboard && npm ci --ignore-scripts --include=optional && npm run build，再回到仓库根目录重试。"
        )
    with tempfile.TemporaryDirectory(
        prefix="model-dependencies-smoke-", dir=os.environ.get("TMPDIR")
    ) as temporary:
        artifacts = Path(temporary)
        fixture = {
            "csv_paths": [str(path) for path in sorted((ROOT / "examples/retail").glob("*.csv"))],
            "dependencies_path": DEPENDENCIES_PATH,
            "isolated_table": "isolated_sales",
        }
        assert len(fixture["csv_paths"]) == 3, fixture["csv_paths"]
        (artifacts / "fixture.json").write_text(json.dumps(fixture), encoding="utf-8")

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["TMPDIR"] = temporary
        environment["WAREHOUSE_STUDIO_DATA"] = str(artifacts / "studio-data")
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
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("看板服务意外退出")
                try:
                    with urlopen(f"{base_url}/health", timeout=1) as response:
                        if json.load(response).get("status") == "ok":
                            break
                except (URLError, TimeoutError, json.JSONDecodeError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("看板服务未能启动")

            subprocess.run(
                ["node", "--input-type=module", "-", base_url, str(ROOT), temporary],
                input=BROWSER_SOURCE,
                text=True,
                cwd=ROOT / "dashboard",
                env=environment,
                check=True,
                timeout=180,
            )
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
