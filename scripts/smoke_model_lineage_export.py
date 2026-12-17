#!/usr/bin/env python3
"""真实 HTTP 与 Chromium 验证模型 Mermaid 导出，所有临时数据均放入 TMPDIR。"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
EXPORT_PATH = "/api/demo/v2/model-lineage-export"
SOURCE_EDGES = {
    ("customers", "ods_customers"), ("ods_customers", "dim_customers"),
    ("products", "ods_products"), ("ods_products", "dim_products"),
    ("sales", "ods_sales"), ("ods_sales", "dwd_sales"),
    ("dwd_sales", "dws_sales"), ("dws_sales", "ads_sales"),
}
FOREIGN_KEY = {
    "source_table": "dwd_sales", "source_columns": ["product_id"],
    "target_table": "dim_products", "target_columns": ["product_id"],
}
BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { basename, join } from 'node:path'

const [baseUrl, root, artifacts] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
const fixture = JSON.parse(await readFile(join(artifacts, 'fixture.json'), 'utf8'))
const browser = await chromium.launch({headless: true, downloadsPath: artifacts})
try {
  const context = await browser.newContext({
    baseURL: baseUrl, acceptDownloads: true,
    permissions: ['clipboard-read', 'clipboard-write'],
  })
  const page = await context.newPage()
  const pageErrors = [], consoleErrors = [], serverErrors = [], exportRequests = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })
  page.on('request', request => {
    if (new URL(request.url()).pathname === fixture.export_path) exportRequests.push(request.postDataJSON())
  })
  const snapshot = async compiled => {
    const values = []
    for (const path of ['/api/demo/v2/model-versions',
      `/api/demo/v2/model-versions/${compiled.model_version.id}`, compiled.download]) {
      const response = await context.request.get(path)
      assert.equal(response.status(), 200, path)
      values.push(path === compiled.download
        ? createHash('sha256').update(await response.body()).digest('hex')
        : await response.json())
    }
    return values
  }
  async function studioResponse(path, action) {
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === path),
      action(),
    ])
    assert.equal(response.status(), 200, `${path}: ${await response.text()}`)
    return response.json()
  }
  let downloadIndex = 0
  async function checkCopyAndDownload(scope, prefix, expected, filename) {
    await scope.getByTestId(`${prefix}-copy`).click()
    await scope.getByTestId(`${prefix}-status`).filter({hasText: 'Mermaid 源码已复制。'}).waitFor()
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), expected, '真实剪贴板源码')
    const downloadPromise = page.waitForEvent('download')
    await scope.getByTestId(`${prefix}-download`).click()
    const download = await downloadPromise
    if (filename) assert.equal(download.suggestedFilename(), filename)
    else assert.match(download.suggestedFilename(), /\.mmd$/)
    const downloadedPath = join(artifacts, `${++downloadIndex}-${basename(download.suggestedFilename())}`)
    await download.saveAs(downloadedPath)
    assert.equal(await readFile(downloadedPath, 'utf8'), expected, '下载的 .mmd 源码')
    assert.equal(await scope.getByTestId(`${prefix}-source`).textContent(), expected, '导出不得改变源码')
  }
  const mapNode = (scope, name) => scope.getByTestId('model-dependency-map-node')
    .and(scope.getByRole('button', {name, exact: true}))
  async function checkDependency(scope, selected, expectedNodes, expectedEdges) {
    await scope.getByText(new RegExp(`(?:^| · )${selected} · (?:ODS|DWD|DWS|ADS) · 来源：`)).waitFor()
    const source = scope.getByTestId('model-dependency-mermaid-source')
    await source.waitFor({state: 'attached'})
    const text = await source.textContent()
    assert.ok(text.startsWith('flowchart LR\n'), '依赖导出必须使用 LR 方向')
    const declarations = [...text.matchAll(/^\s+([A-Za-z_][\w]*)\["([^"]*)"\]$/gm)]
    const nodes = new Map(declarations.map(([, id, label]) => [id, label.split(' · ')[0]]))
    assert.equal(nodes.size, declarations.length, 'Mermaid 节点 ID 不重复')
    assert.equal(new Set(nodes.values()).size, nodes.size, '模型及来源节点去重')
    assert.deepEqual([...nodes.values()].sort(), [...expectedNodes].sort(), 'Mermaid 节点集合')
    assert.equal(declarations.filter(([, , label]) => label === `${selected} · 当前模型`).length, 1)
    const edges = [...text.matchAll(/^\s+([A-Za-z_][\w]*) (-->|-\.->) ([A-Za-z_][\w]*)$/gm)]
      .map(([, sourceId, arrow, targetId]) => [nodes.get(sourceId), arrow, nodes.get(targetId)])
    assert.deepEqual(edges.sort(), [...expectedEdges].sort(), 'Mermaid 边必须从读取来源指向下游模型')
    const svg = scope.getByTestId('model-dependency-mermaid-preview').locator('svg')
    await svg.waitFor({state: 'visible'})
    assert.ok((await svg.boundingBox()).height > 0, '依赖图 SVG 应可见')
    const svgText = await svg.textContent()
    for (const name of expectedNodes) assert.ok(svgText.includes(name), `依赖 SVG 缺少 ${name}`)
    assert.equal(await svg.locator('.flowchart-link').count(), expectedEdges.length, 'SVG 连线数')
    return text
  }
  await page.goto('/studio')
  await page.getByRole('heading', {name: '数仓建模工作台'}).waitFor()
  const panel = page.getByTestId('model-lineage-panel')
  await panel.waitFor()
  await panel.getByTestId('model-lineage-empty').waitFor({state: 'visible'})
  assert.equal(await panel.locator('svg').count(), 0)
  assert.equal(await panel.getByTestId('model-lineage-copy').isEnabled(), false)
  assert.equal(await panel.getByTestId('model-lineage-download').isEnabled(), false)

  await page.locator('section[aria-labelledby="import-title"] input[type="file"]').setInputFiles(fixture.csv_paths)
  const profilePromise = page.waitForResponse(response => new URL(response.url()).pathname === '/api/demo/v2/profile')
  await page.getByRole('button', {name: '探查源数据', exact: true}).click()
  const profiled = await profilePromise
  assert.equal(profiled.status(), 200)
  await page.getByText('编辑蓝图 JSON', {exact: true}).click()
  const editor = page.getByLabel('模型定义', {exact: true})
  const blueprint = (await profiled.json()).blueprint
  assert.deepEqual(JSON.parse(await editor.inputValue()), blueprint)
  blueprint.relationships.push(fixture.foreign_key)
  const originalText = JSON.stringify(blueprint, null, 2)
  await editor.fill(originalText)

  const compilePromise = page.waitForResponse(response => new URL(response.url()).pathname === '/api/demo/v2/compile')
  const exportPromise = page.waitForResponse(response => new URL(response.url()).pathname === fixture.export_path)
  await page.getByRole('button', {name: '编译并执行 SQLite', exact: true}).click()
  const compileResponse = await compilePromise
  assert.equal(compileResponse.status(), 200)
  const compiled = await compileResponse.json()
  const exportResponse = await exportPromise
  assert.equal(exportResponse.status(), 200)
  assert.deepEqual(await exportResponse.json(), fixture.retail_export)
  assert.deepEqual(exportRequests, [{blueprint}])
  const svg = panel.getByTestId('model-lineage-preview').locator('svg')
  await svg.waitFor({state: 'visible'})
  assert.ok((await svg.boundingBox()).height > 0)
  const svgText = await svg.textContent()
  for (const name of fixture.table_names) assert.ok(svgText.includes(name), `图中缺少表 ${name}`)
  for (const name of fixture.column_names) assert.ok(svgText.includes(name), `图中缺少字段 ${name}`)
  assert.equal(await svg.locator('.flowchart-link').count(), fixture.retail_export.relationship_count)
  const renderedRelationshipLabels = (await svg.locator('.edgeLabel').allTextContents())
    .map(label => label.replace(/\s+/g, ' ').trim().replace(/\s*→\s*/g, ' → '))
    .filter(Boolean)
  assert.deepEqual(renderedRelationshipLabels, ['关联 product_id → product_id'])
  const source = panel.getByTestId('model-lineage-source')
  assert.equal(await source.textContent(), fixture.retail_export.mermaid)
  assert.equal(await editor.inputValue(), originalText)
  const before = await snapshot(compiled)
  assert.deepEqual(before[1].blueprint, blueprint)

  await checkCopyAndDownload(panel, 'model-lineage', fixture.retail_export.mermaid)
  assert.equal(await source.textContent(), fixture.retail_export.mermaid)
  assert.equal(await editor.inputValue(), originalText)
  assert.deepEqual(await snapshot(compiled), before)

  const currentPanel = page.getByTestId('model-dependencies-panel')
  const currentSelector = currentPanel.getByRole('combobox', {name: /^模型/})
  await currentSelector.selectOption('dwd_sales')
  const salesNodes = ['sales', 'ods_sales', 'dwd_sales', 'dws_sales', 'ads_sales']
  const downstreamEdges = [['dwd_sales', '-->', 'dws_sales'], ['dws_sales', '-->', 'ads_sales']]
  const salesEdges = [['sales', '-->', 'ods_sales'], ['ods_sales', '-->', 'dwd_sales'], ...downstreamEdges]
  const currentSource = await checkDependency(currentPanel, 'dwd_sales', salesNodes, salesEdges)
  await checkCopyAndDownload(currentPanel, 'model-dependency-mermaid', currentSource, 'dwd_sales-dependencies.mmd')
  assert.equal(await editor.inputValue(), originalText, '当前依赖导出不得修改蓝图')
  assert.deepEqual(await snapshot(compiled), before, '当前依赖导出不得修改已保存模型及数据库')

  const preview = page.locator('section[aria-labelledby="model-preview-title"]')
  await preview.getByRole('combobox', {name: /^模型/}).selectOption('dwd_sales')
  const currentSql = await studioResponse('/api/demo/v2/preview', () =>
    preview.getByRole('button', {name: '预览 SQL（不执行）', exact: true}).click(),
  )
  assert.equal(await preview.locator('pre code').textContent(), currentSql.sql.dwd_sales ?? currentSql.sql)

  const savedBlueprint = structuredClone(blueprint)
  savedBlueprint.tables.push({...structuredClone(blueprint.tables.find(table => table.name === 'ods_sales')), name: 'isolated_sales'})
  await editor.fill(JSON.stringify(savedBlueprint, null, 2))
  const savedCompiled = await studioResponse('/api/demo/v2/compile', () =>
    page.getByRole('button', {name: '编译并执行 SQLite', exact: true}).click(),
  )
  const versionId = savedCompiled.model_version.id
  const savedBefore = await snapshot(savedCompiled)
  const savedPanel = page.getByTestId('saved-model-dependencies-panel')
  const versionSelector = savedPanel.getByRole('combobox', {name: /^模型版本/})
  await versionSelector.selectOption(versionId)
  const savedModel = name => savedPanel.getByTestId('saved-model-dependency-model')
    .and(savedPanel.getByRole('button', {name, exact: true}))
  await savedModel('dwd_sales').click()
  const savedSource = await checkDependency(savedPanel, 'dwd_sales', salesNodes, salesEdges)
  assert.equal(savedSource, currentSource, '相同模型的当前/已保存 Mermaid 应一致')
  await checkCopyAndDownload(savedPanel, 'model-dependency-mermaid', savedSource, 'dwd_sales-dependencies.mmd')

  const draft = structuredClone(savedBlueprint)
  draft.tables.find(table => table.name === 'isolated_sales').name = 'draft_sales'
  draft.tables.find(table => table.name === 'dwd_sales').source = 'draft_sales'
  await studioResponse('/api/demo/v2/model-dependencies', () => editor.fill(JSON.stringify(draft, null, 2)))
  await checkDependency(currentPanel, 'dwd_sales', ['sales', 'draft_sales', 'dwd_sales', 'dws_sales', 'ads_sales'], [
    ['sales', '-->', 'draft_sales'], ['draft_sales', '-->', 'dwd_sales'], ...downstreamEdges,
  ])
  assert.equal(await savedPanel.getByTestId('model-dependency-mermaid-source').textContent(), savedSource, '已保存详情不得使用当前草稿')
  assert.equal(await savedModel('draft_sales').count(), 0, '当前草稿模型不得污染已保存模型列表')

  const savedSqlPanel = savedPanel.getByTestId('saved-model-sql-preview')
  const savedSql = await studioResponse('/api/demo/v2/preview', () =>
    savedSqlPanel.getByRole('button', {name: '预览 SQL（不执行）', exact: true}).click(),
  )
  const savedSqlText = savedSql.sql.dwd_sales ?? savedSql.sql
  assert.equal(await savedSqlPanel.locator('pre code').textContent(), savedSqlText)
  assert.ok(savedSqlText.includes('ods_sales'), '已保存 SQL 应使用已保存来源')
  assert.ok(!savedSqlText.includes('draft_sales'), '已保存 SQL 不得使用当前草稿来源')
  await savedSqlPanel.getByRole('button', {name: '复制 SQL', exact: true}).click()
  await savedSqlPanel.getByText('SQL 已复制。', {exact: true}).waitFor()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), savedSqlText)

  await savedPanel.getByTestId('saved-model-dependencies-downstream')
    .getByRole('button', {name: 'dws_sales', exact: true}).click()
  await checkDependency(savedPanel, 'dws_sales', salesNodes, salesEdges)
  assert.equal(await savedSqlPanel.locator('pre code').count(), 0, '模型跳转应清除旧 SQL')
  await mapNode(savedPanel, 'ads_sales').click()
  await checkDependency(savedPanel, 'ads_sales', salesNodes, salesEdges)
  assert.equal(await versionSelector.inputValue(), versionId, '图节点跳转保留已保存版本')

  const query = page.locator('section[aria-labelledby="model-query-preview-title"]')
  await query.getByRole('combobox', {name: /^模型版本/}).selectOption(versionId)
  await query.getByRole('combobox', {name: '模型', exact: true}).selectOption('dwd_sales')
  await query.getByRole('button', {name: '查看所选模型依赖', exact: true}).click()
  await checkDependency(savedPanel, 'dwd_sales', salesNodes, salesEdges)
  assert.equal(await savedModel('dwd_sales').getAttribute('aria-pressed'), 'true', '查询入口跳转所选模型')

  await savedModel('isolated_sales').click()
  const savedIsolated = await checkDependency(savedPanel, 'isolated_sales', ['sales', 'isolated_sales'], [
    ['sales', '-->', 'isolated_sales'],
  ])
  await savedPanel.getByTestId('model-dependency-mermaid-isolated').waitFor()
  assert.equal(await savedPanel.getByTestId('model-dependency-mermaid-unresolved').count(), 0, 'ODS 外部来源不是缺失模型')
  await checkCopyAndDownload(savedPanel, 'model-dependency-mermaid', savedIsolated, 'isolated_sales-dependencies.mmd')

  await currentSelector.selectOption('ods_sales')
  const isolated = await checkDependency(currentPanel, 'ods_sales', ['sales', 'ods_sales'], [['sales', '-->', 'ods_sales']])
  await currentPanel.getByTestId('model-dependency-mermaid-isolated').waitFor()
  await checkCopyAndDownload(currentPanel, 'model-dependency-mermaid', isolated, 'ods_sales-dependencies.mmd')
  await currentSelector.selectOption('dwd_sales')
  await mapNode(currentPanel, 'dws_sales').click()
  await checkDependency(currentPanel, 'dws_sales', ['sales', 'draft_sales', 'dwd_sales', 'dws_sales', 'ads_sales'], [
    ['sales', '-->', 'draft_sales'], ['draft_sales', '-->', 'dwd_sales'], ...downstreamEdges,
  ])

  await currentSelector.selectOption('dwd_sales')
  const cycleBlueprint = structuredClone(draft)
  cycleBlueprint.tables.find(table => table.name === 'dwd_sales').source = 'dws_sales'
  await studioResponse('/api/demo/v2/model-dependencies', () => editor.fill(JSON.stringify(cycleBlueprint, null, 2)))
  const cycleSource = await checkDependency(currentPanel, 'dwd_sales', ['dwd_sales', 'dws_sales', 'ads_sales'], [
    ['dws_sales', '-->', 'dwd_sales'], ...downstreamEdges,
  ])
  await currentPanel.getByTestId('model-dependency-mermaid-cycles').filter({hasText: '循环依赖'}).waitFor()
  assert.match(cycleSource, /linkStyle .*stroke:/, '循环边应在 Mermaid 源码中高亮')
  assert.equal(await currentPanel.getByTestId('model-dependency-mermaid-isolated').count(), 0)
  await checkCopyAndDownload(currentPanel, 'model-dependency-mermaid', cycleSource, 'dwd_sales-dependencies.mmd')

  const selfBlueprint = structuredClone(draft)
  selfBlueprint.tables.find(table => table.name === 'dwd_sales').source = 'dwd_sales'
  await studioResponse('/api/demo/v2/model-dependencies', () => editor.fill(JSON.stringify(selfBlueprint, null, 2)))
  await checkDependency(currentPanel, 'dwd_sales', ['dwd_sales', 'dws_sales', 'ads_sales'], [
    ['dwd_sales', '-->', 'dwd_sales'], ...downstreamEdges,
  ])
  await currentPanel.getByTestId('model-dependency-mermaid-cycles').waitFor()
  assert.equal(await currentPanel.getByTestId('model-dependency-mermaid-isolated').count(), 0, '自引用不是孤立模型')

  const missingBlueprint = structuredClone(draft)
  missingBlueprint.tables.find(table => table.name === 'dwd_sales').source = 'missing_ods_sales'
  const missingText = JSON.stringify(missingBlueprint, null, 2)
  await studioResponse('/api/demo/v2/model-dependencies', () => editor.fill(missingText))
  const missingSource = await checkDependency(currentPanel, 'dwd_sales', ['missing_ods_sales', 'dwd_sales', 'dws_sales', 'ads_sales'], [
    ['missing_ods_sales', '-.->', 'dwd_sales'], ...downstreamEdges,
  ])
  await currentPanel.getByTestId('model-dependency-mermaid-unresolved').filter({hasText: 'missing_ods_sales'}).waitFor()
  assert.equal(await currentPanel.getByTestId('model-dependency-mermaid-cycles').count(), 0, '切换蓝图应清除旧循环提示')
  assert.equal(await currentPanel.getByTestId('model-dependency-mermaid-isolated').count(), 0, '缺失引用不是孤立模型')
  await checkCopyAndDownload(currentPanel, 'model-dependency-mermaid', missingSource, 'dwd_sales-dependencies.mmd')
  assert.equal(await editor.inputValue(), missingText, '异常依赖导出不得修改当前蓝图')
  assert.deepEqual(await snapshot(savedCompiled), savedBefore, '依赖图、导出、跳转及 SQL 预览均只读')
  assert.equal(await currentPanel.getByRole('alert').count(), 0)
  assert.equal(await savedPanel.getByRole('alert').count(), 0)

  await page.locator('section[aria-labelledby="import-title"] select').selectOption('sqlite')
  await panel.getByTestId('model-lineage-empty').waitFor({state: 'visible'})
  assert.equal(await panel.getByTestId('model-lineage-copy').isEnabled(), false)
  assert.equal(await panel.getByTestId('model-lineage-download').isEnabled(), false)
  await page.waitForLoadState('networkidle')
  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)
  console.log('浏览器通过：真实 Studio 上传/编译、完整血缘与当前/已保存依赖 Mermaid、方向、SVG、剪贴板、下载、孤立/循环/自引用/缺失、SQL/跳转回归及只读验证；pageerror、console.error、HTTP 5xx 均为零。')
} finally {
  await browser.close()
}
"""


def assert_retail_export(result: dict, blueprint: dict) -> None:
    text = result["mermaid"]
    assert text.startswith("flowchart LR\n"), text
    model_labels = dict(re.findall(r'^  (n\d+)\["([^"]*)"\]$', text, re.MULTILINE))
    models = {node_id: label.split("<br/>")[0] for node_id, label in model_labels.items()}
    sources = dict(re.findall(r'^  (n\d+)\[\("([^"]*)"\)\]$', text, re.MULTILINE))
    assert set(models.values()) == {table["name"] for table in blueprint["tables"]}, models
    assert set(model_labels.values()) == {
        "<br/>".join([table["name"], *sorted(column["name"] for column in table["columns"])])
        for table in blueprint["tables"]
    }, model_labels
    assert set(sources.values()) == {"customers", "products", "sales"}, sources
    nodes = models | sources
    assert result["table_count"] == len(nodes) == 11
    assert result["relationship_count"] == len(result["relationships"]) == 9
    actual_sources = set()
    foreign_keys = []
    for edge in result["relationships"]:
        assert nodes[edge["source_id"]] == edge["source_table"]
        assert nodes[edge["target_id"]] == edge["target_table"]
        prefix = f'  {edge["source_id"]}'
        if edge["kind"] == "source":
            actual_sources.add((edge["source_table"], edge["target_table"]))
            assert f'{prefix} --> {edge["target_id"]}\n' in text
        else:
            assert edge["kind"] == "foreign_key"
            foreign_keys.append({key: edge[key] for key in FOREIGN_KEY})
            assert f'{prefix} -.->|"关联 product_id → product_id"| {edge["target_id"]}\n' in text
    assert actual_sources == SOURCE_EDGES, actual_sources
    assert foreign_keys == [FOREIGN_KEY], foreign_keys


def main() -> int:
    if not (ROOT / "dashboard/dist/index.html").is_file():
        raise RuntimeError("缺少看板构建文件，请先执行 cd dashboard && npm ci --ignore-scripts --include=optional && npm run build，再回到仓库根目录重试。")
    with tempfile.TemporaryDirectory(prefix="model-lineage-export-smoke-", dir=os.environ.get("TMPDIR")) as temporary:
        artifacts = Path(temporary)
        data = artifacts / "studio-data"
        environment = os.environ | {
            "TMPDIR": temporary,
            "WAREHOUSE_STUDIO_DATA": str(data),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        server_log = artifacts / "server.log"
        with socket.socket() as port_probe:
            port_probe.bind(("127.0.0.1", 0))
            port = port_probe.getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        with server_log.open("w", encoding="utf-8") as log:
            server = subprocess.Popen(
                [sys.executable, "-m", "warehouse_demo", "--serve", "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("官方 CLI 看板服务意外退出")
                    try:
                        with urlopen(f"{base}/health", timeout=1) as response:
                            if json.load(response).get("status") == "ok":
                                break
                    except (URLError, TimeoutError, json.JSONDecodeError):
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("官方 CLI 看板服务未能启动")

                def call(path, payload=None):
                    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
                    request = Request(base + path, data=body, headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=60) as response:
                        assert response.status == 200, (path, response.status)
                        return response.read()

                def post(path, payload):
                    return json.loads(call(path, payload))

                csv_paths = sorted((ROOT / "examples/retail").glob("*.csv"))
                tables = {path.stem: path.read_text(encoding="utf-8") for path in csv_paths}
                assert set(tables) == {"customers", "products", "sales"}, tables.keys()
                blueprint = post("/api/demo/v2/profile", {"tables": tables})["blueprint"]
                blueprint["relationships"].append(FOREIGN_KEY.copy())
                original = json.dumps(blueprint, ensure_ascii=False, sort_keys=True)
                compiled = post("/api/demo/v2/compile", {"tables": tables, "blueprint": blueprint})
                version_path = "/api/demo/v2/model-versions/" + compiled["model_version"]["id"]
                version_before = call(version_path)
                database_before = call(compiled["download"])
                files_before = {str(path.relative_to(data)): sha256(path.read_bytes()).hexdigest()
                                for path in data.rglob("*") if path.is_file()}
                exported = post(EXPORT_PATH, {"blueprint": blueprint})
                assert_retail_export(exported, blueprint)
                assert post(EXPORT_PATH, {"blueprint": blueprint}) == exported
                empty = {"tables": [{
                    "name": "isolated_sales", "layer": "ADS",
                    "columns": [{"name": "quantity"}, {"name": "product_id"}],
                }], "relationships": []}
                empty_export = post(EXPORT_PATH, {"blueprint": empty})
                assert empty_export == {
                    "mermaid": 'flowchart LR\n  n0["isolated_sales<br/>product_id<br/>quantity"]\n',
                    "table_count": 1, "relationship_count": 0, "relationships": [],
                }, empty_export
                assert json.dumps(blueprint, ensure_ascii=False, sort_keys=True) == original
                assert call(version_path) == version_before
                assert call(compiled["download"]) == database_before
                assert {str(path.relative_to(data)): sha256(path.read_bytes()).hexdigest()
                        for path in data.rglob("*") if path.is_file()} == files_before
                fixture = {
                    "csv_paths": [str(path) for path in csv_paths], "foreign_key": FOREIGN_KEY,
                    "export_path": EXPORT_PATH, "retail_export": exported,
                    "table_names": sorted({name for pair in SOURCE_EDGES for name in pair}),
                    "column_names": sorted({column["name"] for table in blueprint["tables"] for column in table["columns"]}),
                }
                (artifacts / "fixture.json").write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
                subprocess.run(
                    ["node", "--input-type=module", "-", base, str(ROOT), temporary],
                    input=BROWSER_SOURCE, text=True, cwd=ROOT / "dashboard", env=environment, check=True, timeout=300,
                )
            except Exception:
                log.flush()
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
    print("PASS：官方 CLI 真实 Studio Mermaid 冒烟，完整血缘、当前/已保存依赖、方向、SVG、复制/下载、异常依赖、SQL/跳转回归及只读验证通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
