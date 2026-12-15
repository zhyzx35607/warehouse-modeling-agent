#!/usr/bin/env python3
"""真实 HTTP 与 Chromium 验证模型 Mermaid 导出，所有临时数据均放入 TMPDIR。"""
from __future__ import annotations

from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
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
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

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

  await panel.getByTestId('model-lineage-copy').click()
  await panel.getByTestId('model-lineage-status').filter({hasText: 'Mermaid 源码已复制。'}).waitFor()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), fixture.retail_export.mermaid)
  const downloadPromise = page.waitForEvent('download')
  await panel.getByTestId('model-lineage-download').click()
  const download = await downloadPromise
  assert.match(download.suggestedFilename(), /\.mmd$/)
  const downloadedPath = join(artifacts, basename(download.suggestedFilename()))
  await download.saveAs(downloadedPath)
  assert.equal(await readFile(downloadedPath, 'utf8'), fixture.retail_export.mermaid)
  assert.equal(await source.textContent(), fixture.retail_export.mermaid)
  assert.equal(await editor.inputValue(), originalText)
  assert.deepEqual(await snapshot(compiled), before)

  await page.locator('section[aria-labelledby="import-title"] select').selectOption('sqlite')
  await svg.waitFor({state: 'detached'})
  await panel.getByTestId('model-lineage-empty').waitFor({state: 'visible'})
  assert.equal(await panel.getByTestId('model-lineage-copy').isEnabled(), false)
  assert.equal(await panel.getByTestId('model-lineage-download').isEnabled(), false)
  await page.waitForLoadState('networkidle')

  console.log('真实工作台通过：CSV 上传、编译、SVG、复制和下载；继续验证孤表。')
  const { createServer } = await import('vite')
  const harnessConfig = {
    root: join(root, 'dashboard'), logLevel: 'error',
    cacheDir: join(artifacts, 'vite-cache'),
    plugins: [{
      name: 'model-lineage-empty-smoke', enforce: 'pre',
      load(id) {
        if (id !== join(root, 'dashboard/src/main.js')) return
        return `import {createApp, h} from 'vue'
          import ModelLineagePanel from '/src/components/ModelLineagePanel.vue'
          createApp({render: () => h(ModelLineagePanel, {
            blueprint: ${JSON.stringify(fixture.empty_blueprint)}
          })}).mount('#app')`
      },
    }],
  }
  const harness = await createServer({
    ...harnessConfig,
    server: {host: '127.0.0.1', port: 0, proxy: {'/api': {target: baseUrl, changeOrigin: false}}},
  })
  try {
    await harness.listen()
    console.log('孤表验证：真实组件开发服务器已启动。')
    const emptyPage = await context.newPage()
    emptyPage.on('pageerror', error => pageErrors.push(error.message))
    emptyPage.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
    emptyPage.on('response', response => {
      if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
    })
    const emptyResponse = emptyPage.waitForResponse(response => new URL(response.url()).pathname === fixture.export_path, {timeout: 5000}).catch(error => null)
    emptyPage.on('request', request => console.log('REQ', request.method(), request.url(), request.postData() || ''))
    emptyPage.on('response', response => console.log('RESP', response.status(), response.url()))
    await emptyPage.goto(`http://127.0.0.1:${harness.httpServer.address().port}`)
    const response = await emptyResponse
    console.log('DEBUG URL', emptyPage.url(), 'TITLE', await emptyPage.title())
    console.log('DEBUG CONTENT', (await emptyPage.content()).slice(0, 2000))
    console.log('DEBUG PAGEERRORS', JSON.stringify(pageErrors), 'CONSOLE', JSON.stringify(consoleErrors))
    if (!response) throw new Error('no export response')
    console.log('孤表验证：收到导出响应。')
    assert.equal(response.status(), 200, await response.text())
    assert.deepEqual(await response.json(), fixture.empty_export)
    const emptyPanel = emptyPage.getByTestId('model-lineage-panel')
    await emptyPanel.getByTestId('model-lineage-empty').filter({hasText: '当前模型暂无关系'}).waitFor()
    const emptySvg = emptyPanel.getByTestId('model-lineage-preview').locator('svg')
    await emptySvg.waitFor({state: 'visible'})
    console.log('孤表验证：SVG 已绘制。')
    assert.ok((await emptySvg.boundingBox()).height > 0)
    const emptySvgText = await emptySvg.textContent()
    assert.ok(emptySvgText.includes('isolated_sales'))
    for (const column of fixture.empty_column_names) {
      assert.ok(emptySvgText.includes(column), `孤表图中缺少字段 ${column}`)
    }
    assert.equal(await emptySvg.locator('.node').count(), 1)
    assert.equal(await emptySvg.locator('.flowchart-link').count(), 0)
    assert.equal(await emptyPanel.getByTestId('model-lineage-source').textContent(), fixture.empty_export.mermaid)
    assert.equal(await emptyPanel.getByTestId('model-lineage-copy').isEnabled(), true)
    assert.equal(await emptyPanel.getByTestId('model-lineage-download').isEnabled(), true)
    await emptyPanel.getByTestId('model-lineage-copy').click()
    await emptyPanel.getByTestId('model-lineage-status').filter({hasText: 'Mermaid 源码已复制。'}).waitFor()
    assert.equal(await emptyPage.evaluate(() => navigator.clipboard.readText()), fixture.empty_export.mermaid)
    const emptyDownloadPromise = emptyPage.waitForEvent('download')
    await emptyPanel.getByTestId('model-lineage-download').click()
    const emptyDownload = await emptyDownloadPromise
    assert.match(emptyDownload.suggestedFilename(), /\.mmd$/)
    const emptyDownloadedPath = join(artifacts, `isolated-${basename(emptyDownload.suggestedFilename())}`)
    await emptyDownload.saveAs(emptyDownloadedPath)
    assert.equal(await readFile(emptyDownloadedPath, 'utf8'), fixture.empty_export.mermaid)
    await emptyPage.close()
    console.log('孤表验证：复制和下载通过。')
  } finally {
    await harness.close()
  }
  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)
  console.log('浏览器通过：真实 CSV 上传、探查和编译，表与字段 SVG、剪贴板、.mmd、模型一致性、首次/重置空态及孤表零关系导出。')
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
    previous_data = os.environ.get("WAREHOUSE_STUDIO_DATA")
    try:
        with tempfile.TemporaryDirectory(prefix="model-lineage-export-smoke-", dir=os.environ.get("TMPDIR")) as temporary:
            artifacts = Path(temporary)
            data = artifacts / "studio-data"
            os.environ["WAREHOUSE_STUDIO_DATA"] = str(data)
            from warehouse_demo import server

            class QuietHandler(server.Handler):
                def log_message(self, format, *args):
                    pass

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{httpd.server_port}"
            try:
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
                    "empty_blueprint": empty, "empty_export": empty_export,
                    "table_names": sorted({name for pair in SOURCE_EDGES for name in pair}),
                    "column_names": sorted({column["name"] for table in blueprint["tables"] for column in table["columns"]}),
                    "empty_column_names": sorted(column["name"] for column in empty["tables"][0]["columns"]),
                }
                (artifacts / "fixture.json").write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
                environment = os.environ | {"TMPDIR": temporary}
                subprocess.run(
                    ["node", "--input-type=module", "-", base, str(ROOT), temporary],
                    input=BROWSER_SOURCE, text=True, cwd=ROOT / "dashboard", env=environment, check=True, timeout=180,
                )
            finally:
                httpd.shutdown()
                httpd.server_close()
                worker.join(timeout=5)
    finally:
        if previous_data is None:
            os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
        else:
            os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data
    print("PASS：模型 Mermaid 真实 HTTP 与浏览器导出，11 张表、8 条读取边、1 条外键、孤表零关系及模型只读验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
