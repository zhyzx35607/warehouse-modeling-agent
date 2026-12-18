#!/usr/bin/env python3
"""Exercise saved field lineage and model dependencies through the Studio UI."""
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
import { createHash } from 'node:crypto'
import { readFile, readdir } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const [baseUrl, root, artifacts] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
const fixture = JSON.parse(await readFile(join(artifacts, 'fixture.json'), 'utf8'))
const digest = contents => createHash('sha256').update(contents).digest('hex')
const sourceDigests = await Promise.all(fixture.csv_paths.map(async path => digest(await readFile(path))))
const snapshotDirectory = async (directory, prefix = '') => {
  const entries = await readdir(directory, {withFileTypes: true})
  entries.sort((left, right) => left.name.localeCompare(right.name))
  const snapshot = []
  for (const entry of entries) {
    const relativePath = join(prefix, entry.name)
    const path = join(directory, entry.name)
    if (entry.isDirectory()) {
      snapshot.push([relativePath, 'directory'], ...await snapshotDirectory(path, relativePath))
    } else {
      assert.ok(entry.isFile(), `unexpected persisted entry: ${path}`)
      snapshot.push([relativePath, digest(await readFile(path))])
    }
  }
  return snapshot
}
const browser = await chromium.launch({headless: true})
try {
  const context = await browser.newContext({
    baseURL: baseUrl,
    permissions: ['clipboard-read', 'clipboard-write'],
  })
  const page = await context.newPage()
  const pageErrors = [], consoleErrors = [], serverErrors = [], dependencyRequests = [], writeRequests = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (!['GET', 'HEAD'].includes(request.method())) {
      writeRequests.push({method: request.method(), path})
    }
    if (path === fixture.dependencies_path && request.method() === 'POST') {
      dependencyRequests.push(request.postDataJSON())
    }
  })
  const getJson = async path => {
    const response = await page.request.get(path)
    assert.equal(response.status(), 200, await response.text())
    return response.json()
  }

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
  const compiled = await compileResponse.json()
  const versionId = compiled.model_version?.id
  assert.match(versionId || '', /^[0-9a-f]{32}$/)
  const formula = 'SUM(sales_amount) GROUP BY sold_at'
  assert.ok(compiled.lineage.some(edge => edge.source === 'dwd_sales.sales_amount'
    && edge.target === 'dws_sales.sum_sales_amount' && edge.formula === formula))
  assert.ok(compiled.unresolved_lineage.some(item => item.target === 'dws_sales.row_count'
    && item.reason === 'count_has_no_field_reference'))
  await page.waitForLoadState('networkidle')
  const savedVersions = await getJson('/api/demo/v2/model-versions')
  assert.deepEqual(savedVersions.versions.map(version => version.id), [versionId])
  const savedDetail = await getJson(`/api/demo/v2/model-versions/${versionId}`)
  assert.deepEqual(savedDetail.blueprint, blueprint)
  assert.deepEqual(savedDetail.lineage, compiled.lineage)
  assert.deepEqual(savedDetail.unresolved_lineage, compiled.unresolved_lineage)
  const dataDirectory = join(artifacts, 'studio-data')
  const savedFiles = await snapshotDirectory(dataDirectory)
  assert.ok(savedFiles.some(([path]) => path === join('studio', 'versions', `${versionId}.json`)))
  assert.ok(savedFiles.some(([path]) => path === join('studio', `${versionId}.sqlite`)))
  const readonlyRequestOffset = writeRequests.length
  const reviewedBlueprint = await editor.inputValue()

  const lineage = page.locator('section[aria-labelledby="lineage-title"]')
  const graph = lineage.locator('svg')
  const explanation = lineage.locator('.impact:not(.column-impact-result)')
  const upstreamPaths = explanation.getByTestId('lineage-upstream-paths')
  const downstreamPaths = explanation.getByTestId('lineage-downstream-paths')
  const upstreamAmount = 'sales.sales_amount → ods_sales.sales_amount → dwd_sales.sales_amount → dws_sales.sum_sales_amount'
  const upstreamGrouping = 'sales.sold_at → ods_sales.sold_at → dwd_sales.sold_at → dws_sales.sum_sales_amount'
  const downstreamAmount = 'dws_sales.sum_sales_amount → ads_sales.sum_sales_amount'
  const sumNodes = graph.getByRole('button', {name: 'sum_sales_amount', exact: true})
  assert.equal(await sumNodes.count(), 2, 'expected DWS and ADS aggregate fields')
  await sumNodes.first().click()
  await explanation.getByRole('heading', {name: 'dws_sales.sum_sales_amount', exact: true}).waitFor()
  assert.deepEqual(await upstreamPaths.locator('.lineage-path-text').allTextContents(), [upstreamAmount, upstreamGrouping])
  assert.deepEqual(await downstreamPaths.locator('.lineage-path-text').allTextContents(), [downstreamAmount])
  const aggregateSource = explanation.locator('.lineage-sources > li').filter({
    has: page.getByText('dwd_sales', {exact: true}),
  }).filter({
    has: page.getByText('sales_amount', {exact: true}),
  }).filter({hasText: formula})
  await aggregateSource.getByText('dwd_sales', {exact: true}).waitFor()
  await aggregateSource.getByText(formula, {exact: true}).waitFor()

  await upstreamPaths.getByTestId('lineage-copy-path').first().click()
  await explanation.getByTestId('lineage-copy-status').getByText('上游路径已复制。', {exact: true}).waitFor()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), upstreamAmount)
  await downstreamPaths.getByTestId('lineage-copy-path').click()
  await explanation.getByTestId('lineage-copy-status').getByText('下游路径已复制。', {exact: true}).waitFor()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), downstreamAmount)
  await page.evaluate(() => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: {writeText: async () => { throw new DOMException('Clipboard access denied', 'NotAllowedError') }},
    })
  })
  await upstreamPaths.getByTestId('lineage-copy-path').first().click()
  await explanation.getByTestId('lineage-copy-error')
    .getByText('复制失败，请手动选择并复制路径。', {exact: true}).waitFor()
  assert.equal(await explanation.getByTestId('lineage-copy-status').count(), 0)
  assert.equal(await upstreamPaths.locator('.lineage-path-text').first().innerText(), upstreamAmount)

  const rowCountNodes = graph.getByRole('button', {name: 'row_count', exact: true})
  assert.equal(await rowCountNodes.count(), 2, 'expected DWS and ADS COUNT fields')
  await rowCountNodes.first().click()
  await explanation.getByRole('heading', {name: 'dws_sales.row_count', exact: true}).waitFor()
  const unresolvedSource = explanation.locator('.lineage-sources > li').filter({hasText: '未解析来源'})
  await unresolvedSource.getByText('COUNT 没有指向具体来源字段。', {exact: true}).waitFor()
  await unresolvedSource.getByText('count', {exact: true}).waitFor()
  assert.equal(await unresolvedSource.getByRole('button', {name: '在图中查看此来源'}).count(), 0)
  await upstreamPaths.getByText('没有可展开至上游起点的完整路径，请参考上方来源说明与下方关联。', {exact: true}).waitFor()
  assert.equal(await upstreamPaths.getByTestId('lineage-copy-path').count(), 0)
  assert.deepEqual(await downstreamPaths.locator('.lineage-path-text').allTextContents(), [
    'dws_sales.row_count → ads_sales.row_count',
  ])
  assert.equal(await explanation.getByTestId('lineage-copy-error').count(), 0)

  await sumNodes.first().click()
  await aggregateSource.getByRole('button', {name: '在图中查看此来源', exact: true}).click()
  await explanation.getByRole('heading', {name: 'dwd_sales.sales_amount', exact: true}).waitFor()
  assert.equal(await graph.locator('g.node[aria-pressed="true"]').getAttribute('aria-label'), 'sales_amount')
  assert.deepEqual(await upstreamPaths.locator('.lineage-path-text').allTextContents(), [
    'sales.sales_amount → ods_sales.sales_amount → dwd_sales.sales_amount',
  ])
  assert.deepEqual(await downstreamPaths.locator('.lineage-path-text').allTextContents(), [
    'dwd_sales.sales_amount → dws_sales.sum_sales_amount → ads_sales.sum_sales_amount',
  ])
  await sumNodes.last().click()
  await explanation.getByRole('heading', {name: 'ads_sales.sum_sales_amount', exact: true}).waitFor()
  await downstreamPaths.getByText('没有可展开至下游终点的完整路径，请参考下方关联。', {exact: true}).waitFor()
  assert.equal(await downstreamPaths.getByTestId('lineage-copy-path').count(), 0)

  const impactForm = lineage.locator('.column-impact-query')
  const impactSelectors = impactForm.locator('select')
  assert.equal(await impactSelectors.count(), 4, 'expected four field-impact selectors')
  const versionPromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === `/api/demo/v2/model-versions/${versionId}`
      && response.request().method() === 'GET',
  )
  await impactSelectors.nth(0).selectOption(versionId)
  const versionResponse = await versionPromise
  assert.equal(versionResponse.status(), 200, await versionResponse.text())
  assert.deepEqual(await versionResponse.json(), savedDetail)
  await impactSelectors.nth(1).selectOption('ods_sales')
  await impactSelectors.nth(2).selectOption('sales_amount')
  await impactSelectors.nth(3).selectOption('removed')
  const impactPromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/demo/v2/column-impact'
      && response.request().method() === 'POST',
  )
  await impactForm.getByRole('button', {name: '查询变更影响', exact: true}).click()
  const impactResponse = await impactPromise
  assert.equal(impactResponse.status(), 200, await impactResponse.text())
  assert.deepEqual(impactResponse.request().postDataJSON(), {
    version_id: versionId, table: 'ods_sales', field: 'sales_amount', change: 'removed',
  })
  const impact = await impactResponse.json()
  assert.equal(impact.status, 'impacts')
  const impactedPaths = {
    'dwd_sales.sales_amount': ['ods_sales.sales_amount', 'dwd_sales.sales_amount'],
    'dws_sales.sum_sales_amount': ['ods_sales.sales_amount', 'dwd_sales.sales_amount', 'dws_sales.sum_sales_amount'],
    'ads_sales.sum_sales_amount': ['ods_sales.sales_amount', 'dwd_sales.sales_amount', 'dws_sales.sum_sales_amount', 'ads_sales.sum_sales_amount'],
  }
  const impactResult = lineage.locator('.column-impact-result')
  await impactResult.getByRole('heading', {name: '发现下游影响', exact: true}).waitFor()
  for (const [location, path] of Object.entries(impactedPaths)) {
    const asset = impact.impacted_assets.find(item => item.location === location)
    assert.ok(asset, `missing impacted field ${location}`)
    assert.deepEqual(asset.path, path)
    const renderedAsset = impactResult.locator('.impact-model-group li').filter({
      has: page.getByText(location, {exact: true}),
    })
    await renderedAsset.getByText(path.join(' → '), {exact: true}).waitFor()
    if (location === 'dws_sales.sum_sales_amount') {
      assert.equal(asset.formula, formula)
      await renderedAsset.getByText(formula, {exact: true}).waitFor()
    }
  }
  assert.equal(await editor.inputValue(), reviewedBlueprint, 'field inspection changed the reviewed blueprint')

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

  const queryPreview = page.locator('section[aria-labelledby="model-query-preview-title"]')
  const querySelectors = queryPreview.locator('select')
  assert.equal(await querySelectors.count(), 3, 'expected three saved-query selectors')
  const savedVersionPromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === `/api/demo/v2/model-versions/${versionId}`
      && response.request().method() === 'GET',
  )
  await querySelectors.nth(0).selectOption(versionId)
  const selectedVersionResponse = await savedVersionPromise
  assert.equal(selectedVersionResponse.status(), 200, await selectedVersionResponse.text())
  await querySelectors.nth(1).selectOption('dws_sales')
  await queryPreview.getByRole('button', {name: '查看所选模型依赖', exact: true}).click()

  const savedPanel = page.getByTestId('saved-model-dependencies-panel')
  const savedDictionary = savedPanel.getByTestId('saved-model-field-dictionary')
  await savedDictionary.getByText(`版本 ${versionId}`, {exact: false}).waitFor()
  const savedField = savedDictionary.getByTestId('saved-model-dictionary-field').filter({
    has: page.getByRole('rowheader', {name: 'sum_sales_amount', exact: true}),
  })
  await savedField.getByRole('button', {
    name: 'dws_sales.sum_sales_amount 查看字段血缘', exact: true,
  }).click()
  await explanation.getByRole('heading', {name: 'dws_sales.sum_sales_amount', exact: true}).waitFor()
  assert.deepEqual(await upstreamPaths.locator('.lineage-path-text').allTextContents(), [
    upstreamAmount,
    upstreamGrouping,
  ])
  assert.deepEqual(await downstreamPaths.locator('.lineage-path-text').allTextContents(), [downstreamAmount])

  await page.waitForLoadState('networkidle')
  assert.deepEqual(await snapshotDirectory(dataDirectory), savedFiles, 'lineage inspection changed persisted model data')
  assert.deepEqual(await getJson('/api/demo/v2/model-versions'), savedVersions, 'lineage inspection created a version')
  assert.deepEqual(await getJson(`/api/demo/v2/model-versions/${versionId}`), savedDetail)
  assert.deepEqual(
    await Promise.all(fixture.csv_paths.map(async path => digest(await readFile(path)))),
    sourceDigests,
    'lineage inspection changed the source CSV files',
  )
  assert.equal(writeRequests.filter(request => request.path === '/api/demo/v2/compile').length, 1)
  assert.deepEqual(writeRequests.slice(readonlyRequestOffset).filter(request =>
    request.method !== 'POST'
      || ![fixture.dependencies_path, '/api/demo/v2/column-impact'].includes(request.path)), [],
  'lineage inspection issued a mutating request')
  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)
  assert.ok(dwd, 'dwd_sales dependency response missing')
  console.log('浏览器通过：真实 Studio 编译、已保存模型入口、字段完整路径与公式、来源导航、路径复制及失败提示、COUNT 未解析来源、已保存版本影响、模型依赖图与只读校验。')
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
