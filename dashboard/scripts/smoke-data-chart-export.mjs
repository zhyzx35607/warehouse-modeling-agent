import { strict as assert } from 'node:assert'
import { chromium } from 'playwright'

const [baseUrl, datasetId, outputPath] = process.argv.slice(2)
assert(baseUrl && datasetId && outputPath, '用法：node smoke-data-chart-export.mjs <base-url> <dataset-id> <png-path>')

const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(8000)
  page.setDefaultNavigationTimeout(30000)
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))

  await page.goto(`${baseUrl}/pivot-explorer`, { waitUntil: 'domcontentloaded' })
  const datasetSelect = page.locator('section[aria-label="数据表选择"] select').first()
  await datasetSelect.waitFor({ state: 'visible' })
  await datasetSelect.selectOption(String(datasetId))

  const chartPanel = page.locator('section[aria-label="数据表图表"]')
  await chartPanel.waitFor({ state: 'visible' })
  await chartPanel.getByLabel('分类字段').selectOption('Region')
  await chartPanel.getByLabel('数值字段').selectOption('Sales')
  await chartPanel.getByRole('button', { name: '生成图表' }).click()

  const summary = chartPanel.locator('.chart-summary')
  await summary.waitFor({ state: 'visible' })
  assert.equal(await summary.textContent(), 'Region × Sales · 2 个分类')

  await page.waitForFunction(() => {
    const canvas = document.querySelector('section[aria-label="数据表图表"] canvas')
    const context = canvas?.getContext('2d')
    if (!canvas || !context) return false
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data
    let chartPixels = 0
    for (let index = 0; index < pixels.length; index += 4) {
      if (pixels[index] <= 30 && pixels[index + 1] >= 70 && pixels[index + 1] <= 170
        && pixels[index + 2] >= 100 && pixels[index + 2] <= 170 && pixels[index + 3] > 0) {
        chartPixels += 1
      }
    }
    return chartPixels > 100
  }, null, { timeout: 10000 })

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    chartPanel.getByRole('button', { name: '下载 PNG' }).click(),
  ])
  assert.equal(download.suggestedFilename(), 'sales_csv_Region_Sales.png')
  await download.saveAs(outputPath)
  assert.deepEqual(pageErrors, [], `页面出现运行错误：${pageErrors.join('; ')}`)
  console.log('浏览器通过真实页面生成 Region/Sales 图表，画布包含绘图像素，并成功下载 PNG。')
} finally {
  await browser.close()
}
