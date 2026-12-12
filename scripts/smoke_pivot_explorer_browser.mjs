import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, csvPath, downloadDirectory] = process.argv.slice(2)
assert.ok(baseUrl && csvPath && downloadDirectory,
  '用法：node scripts/smoke_pivot_explorer_browser.mjs <看板地址> <CSV 文件> <下载目录>')
await mkdir(downloadDirectory, { recursive: true })

const browser = await chromium.launch({ headless: true, timeout: 30000 })
try {
  const page = await browser.newPage({ acceptDownloads: true })
  page.setDefaultTimeout(15000)
  page.setDefaultNavigationTimeout(30000)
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

  await page.goto(`${baseUrl}/join-datasets`)
  const uploadResponse = page.waitForResponse(response =>
    response.url().includes('/api/demo/join/datasets') &&
    response.request().method() === 'POST',
  )
  await page.getByLabel('导入 CSV 数据表').setInputFiles(csvPath)
  const upload = await (await uploadResponse).json()
  const datasetId = upload.dataset.id
  assert.equal(upload.dataset.row_count, 8, 'sales.csv 应包含 8 条记录')
  assert.equal(upload.dataset.name, path.basename(csvPath))

  await page.getByRole('link', { name: '生成透视表' }).click()
  await page.waitForURL(url => url.pathname === '/pivot-explorer' && url.searchParams.get('dataset_id') === datasetId)
  const panel = page.locator('section[aria-label="透视字段设置"]')
  await panel.waitFor()
  const rowSelector = panel.getByLabel('行字段')
  const columnSelector = panel.getByLabel('列字段')
  const measureSelector = panel.getByLabel('数值字段')
  const aggregationSelector = panel.getByLabel('汇总方式')
  await rowSelector.selectOption('Region')
  await columnSelector.selectOption('Month')
  await measureSelector.selectOption('Sales')
  await aggregationSelector.selectOption('sum')

  const queryResponse = page.waitForResponse(response => {
    if (!response.url().includes('/api/demo/pivot/query') || response.request().method() !== 'POST') return false
    const body = response.request().postDataJSON()
    return body.dataset_id === datasetId && body.row === 'Region' && body.column === 'Month' &&
      body.measure === 'Sales' && body.aggregation === 'sum'
  })
  await page.getByRole('button', { name: '运行透视' }).click()
  const result = await (await queryResponse).json()
  assert.deepEqual(result.columns, ['2025-01', '2025-02'])
  assert.deepEqual(result.rows.map(row => [row.row, row.values['2025-01'], row.values['2025-02'], row.total]), [
    ['North', 200, 240, 440], ['South', 180, 200, 380],
  ])
  assert.deepEqual(result.totals, { values: { '2025-01': 380, '2025-02': 440 }, total: 820 })
  assert.equal(result.grand_total, 820)

  const table = page.locator('.result-panel table')
  await table.waitFor()
  assert.deepEqual(await table.locator('tbody tr').allInnerTexts(), [
    'North\t200\t240\t440', 'South\t180\t200\t380',
  ])
  assert.equal((await table.locator('tfoot tr').innerText()).replace(/\s+/g, ' ').trim(), '总计 380 440 820')

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('.result-panel').getByRole('button', { name: '下载 CSV' }).click(),
  ])
  assert.match(download.suggestedFilename(), /\.csv$/)
  const downloadPath = path.join(downloadDirectory, download.suggestedFilename())
  await download.saveAs(downloadPath)
  const downloadedCsv = (await readFile(downloadPath, 'utf8')).replace(/^\uFEFF/, '')
  assert.deepEqual(downloadedCsv.trim().split(/\r?\n/).map(line => line.split(',')), [
    ['Region', '2025-01', '2025-02', 'Total'],
    ['North', '200', '240', '440'],
    ['South', '180', '200', '380'],
    ['Grand total', '380', '440', '820'],
  ])
  assert.deepEqual(pageErrors, [], `看板发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `看板发生控制台错误：${consoleErrors.join('；')}`)
  assert.deepEqual(serverErrors, [], `看板请求返回服务器错误：${serverErrors.join('；')}`)
} finally {
  await browser.close()
}

console.log('浏览器实跑通过：从数据预览导入 sales.csv，生成 Region × Month 销售额透视表并下载 CSV。')
