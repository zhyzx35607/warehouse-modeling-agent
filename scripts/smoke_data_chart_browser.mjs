import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, datasetId, downloadDirectory] = process.argv.slice(2)
assert.ok(baseUrl && datasetId && downloadDirectory, '用法：node scripts/smoke_data_chart_browser.mjs <看板地址> <数据表编号> <下载目录>')
await mkdir(downloadDirectory, { recursive: true })

const browser = await chromium.launch({ headless: true, timeout: 30000 })
try {
  const page = await browser.newPage({ acceptDownloads: true })
  page.setDefaultTimeout(15000)
  page.setDefaultNavigationTimeout(30000)
  page.on('pageerror', error => console.error(`页面脚本错误：${error.message}`))
  page.on('console', message => {
    if (message.type() === 'error') console.error(`页面控制台错误：${message.text()}`)
  })
  const navigation = await page.goto(`${baseUrl}/pivot-explorer`)
  const datasetSelector = page.locator('.dataset-grid label select').first()
  try {
    await datasetSelector.waitFor({ state: 'visible', timeout: 10000 })
  } catch (error) {
    const body = (await page.locator('body').innerText()).slice(0, 300)
    throw new Error(`数据表选择器未加载（HTTP ${navigation?.status()}）：${body}`, { cause: error })
  }
  await datasetSelector.selectOption(datasetId)
  const chartPanel = page.locator('section[aria-label="数据表图表"]')
  const categorySelector = chartPanel.getByLabel('分类字段')
  const valueSelector = chartPanel.getByLabel('数值字段')
  await categorySelector.waitFor()
  assert.deepEqual(
    await categorySelector.locator('option').evaluateAll(options => options.map(option => option.value)),
    ['Month', 'Region', 'Channel', 'Sales'],
  )
  assert.deepEqual(
    await valueSelector.locator('option').evaluateAll(options => options.map(option => option.value)),
    ['Sales'],
  )

  const charts = [
    { category: 'Region', type: 'bar', categories: ['North', 'South'], values: [440, 380] },
    { category: 'Month', type: 'line', categories: ['2025-01', '2025-02'], values: [380, 440] },
  ]

  for (const chart of charts) {
    await categorySelector.selectOption(chart.category)
    await valueSelector.selectOption('Sales')
    await chartPanel.getByLabel('图表类型').selectOption(chart.type)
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
    assert.deepEqual(
      await chartPanel.locator('.chart-data tbody tr').evaluateAll(rows =>
        rows.map(row => [...row.querySelectorAll('th, td')].map(cell => cell.innerText.trim())),
      ),
      chart.categories.map((category, index) => [category, String(chart.values[index])]),
    )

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
