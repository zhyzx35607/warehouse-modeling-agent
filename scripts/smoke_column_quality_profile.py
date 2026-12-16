#!/usr/bin/env python3
"""Verify the offline-demo column quality profile through HTTP and Chromium."""
from __future__ import annotations

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const [appUrl, root] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
let browser
let page
const diagnostics = {requestFailures: [], pageErrors: [], consoleErrors: []}
try {
  console.log(`本地演示页面：${appUrl}/demo`)
  browser = await chromium.launch({headless: true})
  page = await browser.newPage()
  const httpErrors = []
  page.on('pageerror', error => diagnostics.pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') diagnostics.consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) httpErrors.push(`${response.status()} ${response.url()}`)
  })
  page.on('requestfailed', request => {
    diagnostics.requestFailures.push(`${request.url()}: ${request.failure()?.errorText}`)
  })
  await page.goto(`${appUrl}/demo`, {waitUntil: 'domcontentloaded', timeout: 120_000})
  await page.getByRole('heading', {name: '从源数据到可核验的数仓'}).waitFor({timeout: 120_000})

  const runPromise = page.waitForResponse(
    response => new URL(response.url()).pathname === '/api/demo/run',
    {timeout: 120_000},
  )
  await page.getByRole('button', {name: '运行离线演示', exact: true}).click()
  const runResponse = await runPromise
  assert.equal(runResponse.status(), 200)
  const report = await runResponse.json()
  assert.equal(report.status, 'passed')
  assert.ok(report.run_id)
  const modelCard = page.locator('.models article').filter({
    has: page.getByRole('heading', {name: 'dwd_order', exact: true}),
  })

  const qualityPath = `/api/demo/runs/${encodeURIComponent(report.run_id)}/tables/dwd_order/quality`
  const browserQualityPromise = page.waitForResponse(
    response => new URL(response.url()).pathname === qualityPath,
    {timeout: 60_000},
  )
  await modelCard.getByRole('button', {name: '查看数据与字段质量', exact: true}).click()
  const browserQualityResponse = await browserQualityPromise
  assert.equal(browserQualityResponse.status(), 200)
  const browserQuality = await browserQualityResponse.json()

  const directResponse = await fetch(`${appUrl}${qualityPath}`)
  assert.equal(directResponse.status, 200)
  const directQuality = await directResponse.json()
  assert.deepEqual(browserQuality, directQuality)
  assert.equal(directQuality.table, 'dwd_order')
  assert.equal(directQuality.total, report.row_counts.dwd_order)
  assert.ok(Array.isArray(directQuality.columns) && directQuality.columns.length > 0)

  const qualityPanel = page.locator('.quality-overview')
  await qualityPanel.getByText(`${directQuality.table} · ${directQuality.total} 行`, {exact: true}).waitFor()
  const renderedRows = await qualityPanel.locator('tbody tr').evaluateAll(rows =>
    rows.map(row => Array.from(row.cells, cell => cell.textContent.trim())))
  const expectedRows = directQuality.columns.map(column => {
    const nullRate = typeof column.null_rate === 'number' && Number.isFinite(column.null_rate)
      ? `${(column.null_rate * 100).toFixed(1)}%` : '—'
    const examples = Array.isArray(column.examples) && column.examples.length
      ? column.examples.map(value => value === null ? 'NULL'
        : typeof value === 'object' ? JSON.stringify(value) : String(value)).join(', ')
      : '—'
    return [column.name, String(column.null_count), nullRate, String(column.unique_count), examples]
  })
  assert.deepEqual(renderedRows, expectedRows)
  assert.deepEqual(diagnostics.pageErrors, [], `pageerror ${JSON.stringify(diagnostics.pageErrors)}`)
  assert.deepEqual(diagnostics.consoleErrors, [], `console.error ${JSON.stringify(diagnostics.consoleErrors)}`)
  assert.deepEqual(httpErrors, [], `HTTP 5xx ${JSON.stringify(httpErrors)}`)
  console.log(`PASS：真实 /demo 演示运行 ${report.run_id}；${directQuality.columns.length} 个 dwd_order 字段与质量 API 显示值一致。`)
} catch (error) {
  console.error('浏览器验证失败：', error)
  if (page) console.error('页面内容：', await page.locator('body').innerText().catch(() => '无法读取'))
  console.error('页面错误：', diagnostics.pageErrors)
  console.error('控制台错误：', diagnostics.consoleErrors)
  console.error('请求失败：', diagnostics.requestFailures)
  throw error
} finally {
  if (browser) await browser.close()
}
"""


def main() -> int:
    dependencies = [
        ROOT / "dashboard/node_modules/vite/package.json",
        ROOT / "dashboard/node_modules/@vitejs/plugin-vue/package.json",
        ROOT / "dashboard/node_modules/playwright/package.json",
    ]
    missing = [str(path.relative_to(ROOT)) for path in dependencies if not path.is_file()]
    if missing:
        raise RuntimeError(
            "缺少现有前端依赖：" + ", ".join(missing)
            + "。请按项目说明准备依赖后重试；此脚本不会安装依赖或浏览器。"
        )
    if shutil.which("node") is None:
        raise RuntimeError("未找到 Node.js；此脚本不会安装运行环境。")

    with tempfile.TemporaryDirectory(
        prefix="column-quality-profile-smoke-", dir=os.environ.get("TMPDIR") or None
    ) as temporary:
        temporary_root = Path(temporary)
        from warehouse_demo import server

        original_root = server.ROOT
        server.ROOT = temporary_root
        httpd = None
        worker = None
        try:
            environment = os.environ | {"TMPDIR": temporary}
            environment["NODE_OPTIONS"] = "--max-old-space-size=2048"
            dashboard_dist = ROOT / "dashboard" / "dist"
            if not (dashboard_dist / "index.html").is_file():
                subprocess.run(
                    ["npm", "run", "build"],
                    text=True,
                    cwd=ROOT / "dashboard",
                    env=environment,
                    check=True,
                    timeout=240,
                )

            class QuietHandler(server.Handler):
                def __init__(self, *args, **kwargs):
                    SimpleHTTPRequestHandler.__init__(
                        self, *args, directory=str(dashboard_dist), **kwargs
                    )

                def log_message(self, format, *args):
                    pass

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            app_url = f"http://127.0.0.1:{httpd.server_port}"
            subprocess.run(
                ["node", "--input-type=module", "-", app_url, str(ROOT)],
                input=BROWSER_SOURCE,
                text=True,
                cwd=ROOT / "dashboard",
                env=environment,
                check=True,
                timeout=240,
            )
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            if worker is not None:
                worker.join(timeout=5)
            server.ROOT = original_root
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.SubprocessError, RuntimeError) as error:
        print(f"FAIL：{error}", file=sys.stderr)
        raise SystemExit(1) from error
