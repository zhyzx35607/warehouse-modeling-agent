#!/usr/bin/env python3
"""Exercise the current and saved model dependency maps through the Studio UI."""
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
BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const [baseURL, ...csvPaths] = process.argv.slice(2)
const browser = await chromium.launch({headless: true})
try {
  const page = await browser.newPage({baseURL})
  const pageErrors = []
  const consoleErrors = []
  const serverErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })

  async function studioResponse(path, action) {
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === path),
      action(),
    ])
    if (!response.ok()) throw new Error(`${response.status()} ${path}\n${await response.text()}`)
    return response.json()
  }

  await page.goto('/studio')
  await page.getByRole('heading', {name: '数仓建模工作台'}).waitFor()
  await page.locator('section[aria-labelledby="import-title"] input[type="file"]').setInputFiles(csvPaths)
  const { blueprint } = await studioResponse('/api/demo/v2/profile', () =>
    page.getByRole('button', {name: '探查源数据', exact: true}).click(),
  )

  await page.getByText('编辑蓝图 JSON', {exact: true}).click()
  const editor = page.getByLabel('模型定义', {exact: true})
  const salesSource = blueprint.tables.find(table => table.name === 'ods_sales')
  assert.ok(salesSource, '零售蓝图应包含 ods_sales')
  blueprint.tables.push({...structuredClone(salesSource), name: 'isolated_sales'})
  await editor.fill(JSON.stringify(blueprint, null, 2))

  const compiled = await studioResponse('/api/demo/v2/compile', () =>
    page.getByRole('button', {name: '编译并执行 SQLite', exact: true}).click(),
  )
  const versionId = compiled.model_version?.id
  assert.match(versionId || '', /^[0-9a-f]{32}$/, '编译应生成已保存版本')

  const draft = structuredClone(blueprint)
  draft.tables.find(table => table.name === 'isolated_sales').name = 'draft_sales'
  draft.tables.find(table => table.name === 'dwd_sales').source = 'draft_sales'
  await editor.fill(JSON.stringify(draft, null, 2))

  const downstreamModels = ['dwd_sales', 'dws_sales', 'ads_sales']
  const downstreamEdges = [
    ['dwd_sales', 'dws_sales'],
    ['dws_sales', 'ads_sales'],
  ]
  const mapNode = (map, name) => map.getByTestId('model-dependency-map-node')
    .and(map.getByRole('button', {name, exact: true}))

  async function checkMap(map, selected, expectedNodes, expectedEdges) {
    await map.waitFor({state: 'visible'})
    const nodes = map.getByTestId('model-dependency-map-node')
    for (const name of expectedNodes) await mapNode(map, name).waitFor({state: 'visible'})
    assert.equal(await nodes.count(), expectedNodes.length, '模型依赖图节点数')
    assert.equal(await nodes.and(map.locator('[aria-current="true"]')).count(), 1, '当前节点数')
    assert.equal(await mapNode(map, selected).getAttribute('aria-current'), 'true')
    const edges = await map.getByTestId('model-dependency-map-edge').evaluateAll(elements =>
      elements.map(element => [element.getAttribute('data-source'), element.getAttribute('data-target')]),
    )
    assert.deepEqual(edges.sort(), [...expectedEdges].sort(), '模型依赖图方向与边')
  }

  const versionPath = `/api/demo/v2/model-versions/${versionId}`
  const currentPanel = page.getByTestId('model-dependencies-panel')
  const currentSelector = currentPanel.getByRole('combobox', {name: /^模型/})
  await currentSelector.selectOption('draft_sales')
  await currentPanel.getByText('draft_sales · ODS · 来源：sales', {exact: true}).waitFor()

  const preview = page.locator('section[aria-labelledby="model-preview-title"]')
  await studioResponse(versionPath, () =>
    preview.getByRole('combobox', {name: /^蓝图来源/}).selectOption(`saved:${versionId}`),
  )
  const previewModel = preview.getByRole('combobox', {name: /^模型/})
  await previewModel.locator('option[value="isolated_sales"]').waitFor({state: 'attached'})
  assert.equal(await currentSelector.inputValue(), 'draft_sales', '当前依赖选择应保留草稿模型')
  assert.equal(await currentSelector.locator('option[value="isolated_sales"]').count(), 0)

  const currentMap = currentPanel.getByTestId('model-dependency-map')
  await mapNode(currentMap, 'dwd_sales').click()
  await currentPanel.getByText('dwd_sales · DWD · 来源：draft_sales', {exact: true}).waitFor()
  assert.equal(await currentSelector.inputValue(), 'dwd_sales')
  await checkMap(currentMap, 'dwd_sales', ['draft_sales', ...downstreamModels], [
    ['draft_sales', 'dwd_sales'],
    ...downstreamEdges,
  ])

  await currentSelector.selectOption('ods_sales')
  const currentEmpty = currentPanel.getByTestId('model-dependencies-empty')
  await currentEmpty.waitFor({state: 'visible'})
  assert.equal((await currentEmpty.textContent()).trim(), '此模型没有上游或下游模型依赖，是一个孤立模型。')
  await checkMap(currentMap, 'ods_sales', ['ods_sales'], [])

  const panel = page.getByTestId('saved-model-dependencies-panel')
  const versionSelector = panel.getByRole('combobox', {name: /^模型版本/})
  const saved = await studioResponse(versionPath, () => versionSelector.selectOption(versionId))
  assert.deepEqual(saved.blueprint, blueprint, '应打开编译时保存的蓝图')

  const savedModel = name => panel.getByTestId('saved-model-dependency-model')
    .and(panel.getByRole('button', {name, exact: true}))
  const savedMap = panel.getByTestId('model-dependency-map')
  const salesModels = ['ods_sales', ...downstreamModels]
  const salesEdges = [['ods_sales', 'dwd_sales'], ...downstreamEdges]

  async function checkSavedMap(selected, expectedNodes, expectedEdges) {
    await checkMap(savedMap, selected, expectedNodes, expectedEdges)
    assert.equal(await versionSelector.inputValue(), versionId)
    assert.equal(await savedModel(selected).getAttribute('aria-pressed'), 'true')
  }

  await savedModel('dwd_sales').click()
  await panel.getByText(`版本 ${versionId} · dwd_sales · DWD · 来源：ods_sales`, {exact: true}).waitFor()
  await checkSavedMap('dwd_sales', salesModels, salesEdges)

  await mapNode(savedMap, 'dws_sales').click()
  await panel.getByText(`版本 ${versionId} · dws_sales · DWS · 来源：dwd_sales`, {exact: true}).waitFor()
  await checkSavedMap('dws_sales', salesModels, salesEdges)

  await savedModel('isolated_sales').click()
  const empty = panel.getByTestId('saved-model-dependencies-empty')
  await empty.waitFor({state: 'visible'})
  assert.equal((await empty.textContent()).trim(), '此模型没有上游或下游模型依赖，是一个孤立模型。')
  await checkSavedMap('isolated_sales', ['isolated_sales'], [])

  await page.waitForLoadState('networkidle')
  assert.equal(await currentPanel.getByRole('alert').count(), 0, '当前模型依赖详情应正常加载')
  assert.equal(await panel.getByRole('alert').count(), 0, '已保存模型依赖详情应正常加载')
  assert.deepEqual(pageErrors, [], '页面运行异常')
  assert.deepEqual(consoleErrors, [], '控制台错误')
  assert.deepEqual(serverErrors, [], 'HTTP 5xx 响应')
  console.log('浏览器冒烟通过。当前蓝图及已保存版本的依赖边、图节点切换和孤立模型均已验证。')
} finally {
  await browser.close()
}
"""


def main() -> int:
    dashboard = ROOT / "dashboard"
    if not (dashboard / "dist/index.html").is_file():
        raise RuntimeError("缺少看板构建文件。请先在 dashboard 中运行 npm run build。")
    csv_paths = sorted((ROOT / "examples/retail").glob("*.csv"))
    assert len(csv_paths) == 3, csv_paths

    with tempfile.TemporaryDirectory(prefix="model-dependency-map-smoke-") as temporary:
        artifacts = Path(temporary)
        environment = os.environ.copy()
        environment["TMPDIR"] = temporary
        environment["WAREHOUSE_STUDIO_DATA"] = str(artifacts / "studio-data")
        server_log = artifacts / "server.log"

        with socket.socket() as port_probe:
            port_probe.bind(("127.0.0.1", 0))
            port = port_probe.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"

        with server_log.open("w", encoding="utf-8") as log:
            server = subprocess.Popen(
                [sys.executable, "-m", "warehouse_demo", "--serve", "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT,
                env=environment,
                stdout=log,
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
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("看板服务未能启动")

                subprocess.run(
                    ["node", "--input-type=module", "-", base_url, *map(str, csv_paths)],
                    input=BROWSER_SOURCE,
                    text=True,
                    cwd=dashboard,
                    env=environment,
                    check=True,
                    timeout=180,
                )
            except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                print(server_log.read_text(encoding="utf-8"), file=sys.stderr)
                raise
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
