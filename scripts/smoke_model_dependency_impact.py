#!/usr/bin/env python3
"""Exercise model dependency details through the real Studio UI."""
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
    if (new URL(response.url()).pathname === fixture.dependencies_path) {
      console.log(`依赖响应：${response.status()} ${response.request().postDataJSON()?.table}`)
    }
  })
  page.on('request', request => {
    if (new URL(request.url()).pathname === fixture.dependencies_path && request.method() === 'POST') {
      dependencyRequests.push(request.postDataJSON())
      console.log(`依赖请求：${request.postDataJSON()?.table}`)
    }
  })
  page.on('requestfailed', request => {
    if (new URL(request.url()).pathname === fixture.dependencies_path) {
      console.log(`依赖请求失败：${request.failure()?.errorText} ${request.url()}`)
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
  assert.ok(salesSource, '本地零售 CSV 未生成 ods_sales')
  blueprint.tables.push({...structuredClone(salesSource), name: fixture.isolated_table})
  await editor.fill(JSON.stringify(blueprint, null, 2))

  const compilePromise = page.waitForResponse(
    response => new URL(response.url()).pathname === '/api/demo/v2/compile',
  )
  await page.getByRole('button', {name: '编译并执行 SQLite', exact: true}).click()
  const compileResponse = await compilePromise
  assert.equal(compileResponse.status(), 200, await compileResponse.text())
  const compileResult = await compileResponse.json()
  const versionId = compileResult.model_version?.id
  assert.match(versionId || '', /^[0-9a-f]{32}$/, '编译结果应保存模型版本')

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
  }
  const queryPanel = page.locator('section[aria-labelledby="model-query-preview-title"]')
  const panel = page.getByTestId('saved-model-dependencies-panel')
  const panelVersion = panel.locator('select')
  const isVersionDetail = response => new URL(response.url()).pathname
    === `/api/demo/v2/model-versions/${versionId}`
  const isDependencyDetail = (response, name) => {
    const request = response.request()
    return new URL(response.url()).pathname === fixture.dependencies_path
      && request.method() === 'POST' && request.postDataJSON()?.table === name
  }

  const queryVersionDetailPromise = page.waitForResponse(isVersionDetail)
  await queryPanel.locator('select').nth(0).selectOption(versionId)
  const queryVersionDetail = await queryVersionDetailPromise
  assert.equal(queryVersionDetail.status(), 200, await queryVersionDetail.text())
  const queryModelSelector = queryPanel.locator('select').nth(1)
  await queryModelSelector.waitFor({state: 'visible'})
  await page.waitForFunction(() => {
    const selector = document.querySelectorAll('.model-query-preview select')[1]
    return selector && !selector.disabled && [...selector.options].some(option => option.value === 'dwd_sales')
  })
  await queryModelSelector.selectOption('dwd_sales')
  const savedVersionDetailPromise = page.waitForResponse(isVersionDetail)
  const openDependencyPromise = page.waitForResponse(response => isDependencyDetail(response, 'dwd_sales'))
  await queryPanel.getByRole('button', {name: '查看所选模型依赖'}).click()
  const savedVersionDetail = await savedVersionDetailPromise
  assert.equal(savedVersionDetail.status(), 200, await savedVersionDetail.text())
  const savedVersion = await savedVersionDetail.json()
  const openedDependency = await openDependencyPromise
  assert.equal(openedDependency.status(), 200, await openedDependency.text())
  assert.deepEqual(savedVersion.blueprint, blueprint, '依赖详情模型列表应读取已保存的模型蓝图')
  assert.equal(await panelVersion.inputValue(), versionId)

  const dwdModel = panel.getByTestId('saved-model-dependency-model').filter({hasText: 'dwd_sales'})
  await dwdModel.waitFor({state: 'visible'})
  const dwdDependencyPromise = page.waitForResponse(response => isDependencyDetail(response, 'dwd_sales'))
  await dwdModel.click()
  const dwdResponse = await dwdDependencyPromise
  assert.equal(dwdResponse.status(), 200, await dwdResponse.text())
  const dwd = await dwdResponse.json()
  assert.deepEqual(dependencyRequests.at(-1), {blueprint: savedVersion.blueprint, table: 'dwd_sales'})
  assert.equal(await panelVersion.inputValue(), versionId)
  assert.equal(await dwdModel.getAttribute('aria-pressed'), 'true')
  await panel.getByText(`版本 ${versionId} · dwd_sales · DWD · 来源：ods_sales`, {exact: true}).waitFor()
  await panel.getByTestId('saved-model-dependencies-upstream').getByText('ods_sales', {exact: true}).waitFor()
  await panel.getByTestId('saved-model-dependencies-downstream').getByText('dws_sales', {exact: true}).waitFor()
  await panel.getByTestId('saved-model-dependencies-downstream').getByText('ads_sales', {exact: true}).waitFor()
  assert.equal(await panel.getByTestId('saved-model-dependency-link').count(), 3)
  assert.equal(dwd.table.name, 'dwd_sales')
  for (const direction of ['upstream', 'downstream']) {
    assert.deepEqual(dwd[direction].map(item => [item.name, item.distance]), expected.dwd_sales[direction])
  }

  const relatedModel = panel.getByTestId('saved-model-dependencies-downstream')
    .getByRole('button', {name: 'dws_sales', exact: true})
  const dwsPromise = page.waitForResponse(response => isDependencyDetail(response, 'dws_sales'))
  console.log('点击下游模型 dws_sales')
  await relatedModel.click()
  const dwsResponse = await dwsPromise
  assert.equal(dwsResponse.status(), 200, await dwsResponse.text())
  const dws = await dwsResponse.json()
  assert.equal(await panelVersion.inputValue(), versionId)
  assert.equal(await panel.getByTestId('saved-model-dependency-model').filter({hasText: 'dws_sales'}).getAttribute('aria-pressed'), 'true')
  assert.deepEqual(dws, {
    table: {name: 'dws_sales', layer: 'DWS', source: 'dwd_sales'},
    upstream: [
      {name: 'dwd_sales', layer: 'DWD', source: 'ods_sales', distance: 1},
      {name: 'ods_sales', layer: 'ODS', source: 'sales', distance: 2},
    ],
    downstream: [{name: 'ads_sales', layer: 'ADS', source: 'dws_sales', distance: 1}],
  })
  assert.deepEqual(dependencyRequests.at(-1), {blueprint: savedVersion.blueprint, table: 'dws_sales'})
  await panel.getByText(`版本 ${versionId} · dws_sales · DWS · 来源：dwd_sales`, {exact: true}).waitFor()
  await panel.getByTestId('saved-model-dependencies-upstream').getByText('dwd_sales', {exact: true}).waitFor()
  await panel.getByTestId('saved-model-dependencies-downstream').getByText('ads_sales', {exact: true}).waitFor()

  const isolatedModel = panel.getByTestId('saved-model-dependency-model')
    .getByRole('button', {name: fixture.isolated_table, exact: true})
  const isolatedPromise = page.waitForResponse(response => isDependencyDetail(response, fixture.isolated_table))
  console.log('点击孤立模型 isolated_sales')
  await isolatedModel.click()
  const isolatedResponse = await isolatedPromise
  assert.equal(isolatedResponse.status(), 200, await isolatedResponse.text())
  const isolated = await isolatedResponse.json()
  assert.deepEqual(isolated, {
    table: {name: fixture.isolated_table, layer: 'ODS', source: 'sales'},
    upstream: [],
    downstream: [],
  })
  assert.deepEqual(dependencyRequests.at(-1), {blueprint: savedVersion.blueprint, table: fixture.isolated_table})
  assert.equal(await panelVersion.inputValue(), versionId)
  assert.equal(await panel.getByTestId('saved-model-dependency-model').filter({hasText: fixture.isolated_table}).getAttribute('aria-pressed'), 'true')
  await panel.getByTestId('saved-model-dependencies-empty').getByText(
    '此模型没有上游或下游模型依赖，是一个孤立模型。', {exact: true},
  ).waitFor({state: 'visible'})
  await panel.getByTestId('saved-model-dependencies-upstream').getByText('没有上游模型。', {exact: true}).waitFor()
  await panel.getByTestId('saved-model-dependencies-downstream').getByText('没有下游模型。', {exact: true}).waitFor()
  assert.equal(await panel.getByTestId('saved-model-dependency-link').count(), 0)
  await page.waitForLoadState('networkidle')
  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)
  console.log('浏览器通过：已保存模型列表打开详情、关联模型导航和孤立模型无依赖提示。')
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
        prefix="model-dependency-impact-smoke-", dir=os.environ.get("TMPDIR")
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
        server_log = (artifacts / "server.log").open("w", encoding="utf-8")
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
            stdout=server_log,
            stderr=subprocess.STDOUT,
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

            try:
                subprocess.run(
                    ["node", "--input-type=module", "-", base_url, str(ROOT), temporary],
                    input=BROWSER_SOURCE,
                    text=True,
                    cwd=ROOT / "dashboard",
                    env=environment,
                    check=True,
                    timeout=180,
                )
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                server_log.flush()
                log = (artifacts / "server.log").read_text(encoding="utf-8")
                if log:
                    print(f"Studio 服务日志：\n{log}", file=sys.stderr)
                raise
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            server_log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
