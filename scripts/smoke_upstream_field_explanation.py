#!/usr/bin/env python3
"""Validate field-level upstream explanations in the real Studio UI."""
from __future__ import annotations

import argparse
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MODEL_FIXTURE = ROOT / "docs" / "ci-recovery" / "retail" / "model-blueprint.json"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const [root, backendUrl, artifacts, screenshotDirectory] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
const { createServer } = await import('vite')
const browser = await chromium.launch({headless: true})
const vite = await createServer({
  root: join(root, 'dashboard'),
  logLevel: 'error',
  cacheDir: join(artifacts, 'vite-cache'),
  server: {
    host: '127.0.0.1',
    port: 0,
    proxy: {
      '/api': {target: backendUrl, changeOrigin: false},
      '/health': {target: backendUrl, changeOrigin: false},
    },
  },
})

try {
  await vite.listen()
  const baseUrl = `http://127.0.0.1:${vite.httpServer.address().port}`
  const context = await browser.newContext({viewport: {width: 1440, height: 1100}})
  const page = await context.newPage()
  const pageErrors = []
  const serverErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })

  await page.goto(`${baseUrl}/studio`)
  await page.getByRole('heading', {name: '数仓建模工作台'}).waitFor()

  const csvInput = page.locator('section[aria-labelledby="import-title"] input[type="file"]')
  await csvInput.setInputFiles(join(artifacts, 'orders.csv'))
  const profilePromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/demo/v2/profile')
  await page.getByRole('button', {name: '探查源数据', exact: true}).click()
  const profileResponse = await profilePromise
  assert.equal(profileResponse.status(), 200)
  const profiled = await profileResponse.json()
  const blueprint = profiled.blueprint
  const dws = blueprint.tables.find(table => table.name === 'dws_orders')
  assert.ok(dws, '探查结果中缺少 dws_orders')
  assert.ok(dws.columns.some(column => column.name === 'sum_revenue'))
  assert.ok(dws.columns.some(column => column.name === 'row_count'))

  await page.getByText('编辑蓝图 JSON', {exact: true}).click()
  const compilePromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/demo/v2/compile')
  await page.getByRole('button', {name: '编译并执行 SQLite', exact: true}).click()
  const compileResponse = await compilePromise
  assert.equal(compileResponse.status(), 200)
  const compiled = await compileResponse.json()
  assert.ok(compiled.lineage.some(edge =>
    edge.source === 'dwd_orders.revenue' && edge.target === 'dws_orders.sum_revenue'
      && edge.formula === 'SUM(revenue)'))
  assert.ok(compiled.unresolved_lineage.some(item =>
    item.target === 'dws_orders.row_count'
      && item.reason === 'count_has_no_field_reference'))

  const lineage = page.locator('section[aria-labelledby="lineage-title"]')
  const graph = lineage.locator('svg')
  const sumRevenueNodes = graph.getByRole('button', {name: 'sum_revenue', exact: true})
  assert.equal(await sumRevenueNodes.count(), 2, '应同时显示 DWS 与 ADS 的 sum_revenue 字段')
  await sumRevenueNodes.first().click()
  let explanation = lineage.locator('.impact').first()
  await explanation.getByRole('heading', {name: 'dws_orders.sum_revenue'}).waitFor()
  const dwdSource = explanation.locator('li').filter({hasText: 'dwd_orders'}).filter({hasText: 'revenue'})
  await dwdSource.getByText('SUM(revenue)', {exact: false}).waitFor()
  await explanation.screenshot({path: join(screenshotDirectory, 'sum-revenue-upstream.png')})

  await dwdSource.getByRole('button', {name: '在图中查看此来源'}).click()
  await explanation.getByRole('heading', {name: 'dwd_orders.revenue'}).waitFor()
  const selectedNode = graph.locator('g.node[aria-pressed="true"]')
  assert.equal(await selectedNode.getAttribute('aria-label'), 'revenue')
  await lineage.screenshot({path: join(screenshotDirectory, 'cross-model-dwd-source-selected.png')})

  const rowCountNodes = graph.getByRole('button', {name: 'row_count', exact: true})
  assert.equal(await rowCountNodes.count(), 2, '应同时显示 DWS 与 ADS 的 row_count 字段')
  await rowCountNodes.first().click()
  explanation = lineage.locator('.impact').first()
  await explanation.getByRole('heading', {name: 'dws_orders.row_count'}).waitFor()
  const unresolved = explanation.locator('li').filter({hasText: '未解析来源'})
  await unresolved.getByText('COUNT 没有指向具体来源字段。').waitFor()
  await unresolved.getByText('count', {exact: true}).waitFor()
  await explanation.screenshot({path: join(screenshotDirectory, 'row-count-unresolved.png')})

  const examplePromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/demo/v2/lineage')
  await lineage.getByRole('button', {name: '查看电商 ADS 指标示例'}).click()
  const exampleResponse = await examplePromise
  assert.equal(exampleResponse.status(), 200)
  const example = await exampleResponse.json()
  assert.ok(example.lineage.some(edge =>
    edge.target === 'ads_daily_sales.average_order_cents'
      && edge.source === 'dws_daily_region.paid_cents'
      && edge.formula.includes('SUM(paid_cents)')))

  const averageNode = graph.getByRole('button', {name: 'average_order_cents', exact: true})
  await averageNode.click()
  explanation = lineage.locator('.impact').first()
  await explanation.getByRole('heading', {name: 'ads_daily_sales.average_order_cents'}).waitFor()
  const averageText = await explanation.textContent()
  assert.ok(averageText.includes('dws_daily_region.paid_cents'))
  assert.ok(averageText.includes('dws_daily_region.order_count'))
  assert.ok(averageText.includes('ROUND(1.0 * SUM(paid_cents) / NULLIF(SUM(order_count), 0), 2) BY order_date'))
  await explanation.screenshot({path: join(screenshotDirectory, 'average-order-upstream.png')})

  const paidSource = explanation.locator('li').filter({hasText: 'dws_daily_region.paid_cents'})
  await paidSource.getByRole('button', {name: '在图中查看此来源'}).click()
  await explanation.getByRole('heading', {name: 'dws_daily_region.paid_cents'}).waitFor()
  assert.equal(await graph.locator('g.node[aria-pressed="true"]').getAttribute('aria-label'), 'paid_cents')
  await lineage.screenshot({path: join(screenshotDirectory, 'cross-model-dws-source-selected.png')})

  assert.deepEqual(pageErrors, [], '页面出现 JavaScript 异常')
  assert.deepEqual(serverErrors, [], '请求返回 5xx')
  console.log(`CHROMIUM_EXECUTABLE=${chromium.executablePath()}`)
  console.log('跨模型跳转通过：dws_orders.sum_revenue → dwd_orders.revenue；ads_daily_sales.average_order_cents → dws_daily_region.paid_cents。')
  console.log('Chromium 工作台通过：CSV 探查和编译、SUM 来源公式、COUNT 未解析说明、来源字段图中选中及 ADS 多来源公式。')
} finally {
  await vite.close()
  await browser.close()
}
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--screenshots-dir",
        type=Path,
        help="保存真实 Chromium 浏览器验收截图的目录",
    )
    arguments = parser.parse_args()
    screenshot_directory = (
        arguments.screenshots_dir.resolve()
        if arguments.screenshots_dir
        else Path(tempfile.mkdtemp(prefix="upstream-field-explanation-screenshots-"))
    )
    screenshot_directory.mkdir(parents=True, exist_ok=True)

    original_model_hash = sha256(MODEL_FIXTURE.read_bytes()).hexdigest()
    previous_data_directory = os.environ.get("WAREHOUSE_STUDIO_DATA")
    with tempfile.TemporaryDirectory(prefix="upstream-field-explanation-smoke-") as temporary:
        artifacts = Path(temporary)
        data_directory = artifacts / "studio-data"
        csv_path = artifacts / "orders.csv"
        csv_path.write_text(
            "order_id,region,revenue,order_date\n"
            "1,east,10.50,2026-01-01\n"
            "2,west,20.75,2026-01-02\n"
            "3,east,5.25,2026-01-03\n",
            encoding="utf-8",
        )
        original_hash = sha256(csv_path.read_bytes()).hexdigest()
        os.environ["WAREHOUSE_STUDIO_DATA"] = str(data_directory)

        from warehouse_demo import server

        class QuietHandler(server.Handler):
            def log_message(self, format, *args):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        backend_url = f"http://127.0.0.1:{httpd.server_port}"
        try:
            subprocess.run(
                [
                    "node", "--input-type=module", "-", str(ROOT), backend_url,
                    str(artifacts), str(screenshot_directory),
                ],
                input=BROWSER_SOURCE,
                text=True,
                cwd=ROOT / "dashboard",
                check=True,
                timeout=240,
            )
            unchanged_hash = sha256(csv_path.read_bytes()).hexdigest()
            assert unchanged_hash == original_hash, "浏览器流程修改了原始 CSV 源文件"
            unchanged_model_hash = sha256(MODEL_FIXTURE.read_bytes()).hexdigest()
            assert unchanged_model_hash == original_model_hash, "浏览器流程修改了仓库原始模型样例文件"
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)
            if previous_data_directory is None:
                os.environ.pop("WAREHOUSE_STUDIO_DATA", None)
            else:
                os.environ["WAREHOUSE_STUDIO_DATA"] = previous_data_directory

    expected_screenshots = (
        "sum-revenue-upstream.png",
        "cross-model-dwd-source-selected.png",
        "row-count-unresolved.png",
        "average-order-upstream.png",
        "cross-model-dws-source-selected.png",
    )
    for screenshot_name in expected_screenshots:
        screenshot_path = screenshot_directory / screenshot_name
        assert screenshot_path.is_file() and screenshot_path.stat().st_size > 0, screenshot_path
    print(f"SOURCE_CSV_SHA256={original_hash}")
    print("SOURCE_CSV_UNCHANGED=true")
    print(f"MODEL_FIXTURE_SHA256={original_model_hash}")
    print("MODEL_FIXTURE_UNCHANGED=true")
    print(f"SCREENSHOTS={screenshot_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
