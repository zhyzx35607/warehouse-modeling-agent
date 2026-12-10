import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, datasetId, downloadDirectory] = process.argv.slice(2)
assert.ok(baseUrl && datasetId && downloadDirectory, '用法：node scripts/smoke_data_chart_browser.mjs <看板地址> <数据表编号> <下载目录>')
await mkdir(downloadDirectory, { recursive: true })

const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage({ acceptDownloads: true })
  await page.goto(`${baseUrl}/pivot-explorer`)
  await page.getByLabel('数据表', { exact: true }).selectOption(datasetId)
  await page.getByLabel('分类字段').waitFor()

  const charts = [
    { category: 'Region', type: 'bar', categories: ['North', 'South'], values: [440, 380] },
    { category: 'Month', type: 'line', categories: ['2025-01', '2025-02'], values: [380, 440] },
  ]

  for (const chart of charts) {
    await page.getByLabel('分类字段').selectOption(chart.category)
    await page.getByLabel('数值字段').selectOption('Sales')
    await page.getByLabel('图表类型').selectOption(chart.type)
    const responsePromise = page.waitForResponse(response =>
      response.url().includes(`/api/demo/data-chart/${encodeURIComponent(datasetId)}?`) && response.ok(),
    )
    await page.getByRole('button', { name: '生成图表' }).click()
    const response = await responsePromise
    const data = await response.json()
    assert.equal(data.category_field, chart.category)
    assert.equal(data.value_field, 'Sales')
    assert.deepEqual(data.categories, chart.categories)
    assert.deepEqual(data.values, chart.values)

    const canvas = page.locator('canvas[role="img"]')
    await canvas.waitFor()
    assert.equal(await canvas.getAttribute('aria-label'), `${chart.type === 'bar' ? '柱状图' : '折线图'}：Sales 按 ${chart.category} 汇总`)
    assert.equal(await page.locator('.chart-summary').innerText(), `${chart.category} × Sales · 2 个分类`)

    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', { name: '下载 PNG' }).click(),
    ])
    const expectedFilename = `sales_csv_${chart.category}_Sales.png`
    assert.equal(download.suggestedFilename(), expectedFilename)
    await download.saveAs(path.join(downloadDirectory, expectedFilename))
  }
} finally {
  await browser.close()
}

console.log('浏览器已从数据表页面分别生成并下载 Region/Sales 柱状图和 Month/Sales 折线图。')
