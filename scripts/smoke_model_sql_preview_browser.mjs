import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')
const root = dirname(dirname(fileURLToPath(import.meta.url)))

const [baseUrl] = process.argv.slice(2)
assert.ok(baseUrl, '用法：node scripts/smoke_model_sql_preview_browser.mjs <看板地址>')

const retailDirectory = join(root, 'examples', 'retail')
const csvPaths = ['customers.csv', 'products.csv', 'sales.csv']
  .map(name => join(retailDirectory, name))
const blueprint = JSON.parse(await readFile(
  join(root, 'docs', 'ci-recovery', 'retail', 'model-blueprint.json'),
  'utf8',
))
const selectedModel = 'ads_sales'
const expectedSql =
  'CREATE TABLE "ads_sales" (\n' +
  '  "sold_at" TEXT,\n' +
  '  "sum_quantity" INTEGER,\n' +
  '  "sum_unit_price" DECIMAL(5,2),\n' +
  '  "sum_sales_amount" DECIMAL(5,2),\n' +
  '  "row_count" INTEGER\n' +
  ");\n\n" +
  'INSERT INTO "ads_sales" ("sold_at", "sum_quantity", "sum_unit_price", "sum_sales_amount", "row_count")\n' +
  'SELECT "sold_at" AS "sold_at", "sum_quantity" AS "sum_quantity", "sum_unit_price" AS "sum_unit_price", "sum_sales_amount" AS "sum_sales_amount", "row_count" AS "row_count"\n' +
  'FROM "dws_sales";\n'

const browser = await chromium.launch({ headless: true })
let page
const pageErrors = []
const consoleErrors = []
const failedResponses = []
const apiRequests = []

try {
  const context = await browser.newContext({ acceptDownloads: true })
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: baseUrl })
  page = await context.newPage()
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) failedResponses.push(`${response.status()} ${response.url()}`)
  })
  page.on('request', request => {
    const pathname = new URL(request.url()).pathname
    if (pathname.startsWith('/api/demo/v2/')) apiRequests.push(`${request.method()} ${pathname}`)
  })

  await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
  const previewPanel = page.locator('section[aria-labelledby="model-preview-title"]')
  await previewPanel.getByRole('heading', { name: '单模型 SQL 预览' }).waitFor()
  const emptyMessage = '当前没有可预览的蓝图。请先导入并探查数据。'
  await previewPanel.getByText(emptyMessage, { exact: true }).waitFor()
  assert.equal(await previewPanel.getByLabel('模型').isDisabled(), true)
  assert.equal(await previewPanel.getByRole('button', { name: '预览 SQL（不执行）' }).isDisabled(), true)
  console.log(`初始空态：${emptyMessage}（模型与预览按钮均禁用）`)

  await page.locator('section[aria-labelledby="import-title"] input[type="file"]')
    .setInputFiles(csvPaths)
  await page.getByRole('button', { name: '探查源数据' }).click()
  await page.locator('details.blueprint summary').click()
  await page.getByLabel('模型定义').fill(JSON.stringify(blueprint, null, 2))

  const modelSelect = previewPanel.getByLabel('模型')
  await modelSelect.locator(`option[value="${selectedModel}"]`).waitFor({ state: 'attached' })
  assert.equal(await previewPanel.getByLabel('蓝图来源').inputValue(), 'current')
  const modelNames = await modelSelect.locator('option').allTextContents()
  assert.deepEqual(modelNames, blueprint.tables.map(table => table.name))
  await modelSelect.selectOption(selectedModel)
  await previewPanel.getByLabel('SQL 方言').selectOption('sqlite')
  console.log(`模型入口：单模型 SQL 预览 → 当前审核中的蓝图 → ${selectedModel} → SQLite；可选模型：${modelNames.join('、')}`)
  assert.equal(await previewPanel.getByRole('button', { name: '复制 SQL' }).isDisabled(), true)
  assert.equal(await previewPanel.getByRole('button', { name: '下载 SQL' }).isDisabled(), true)

  const previewResponsePromise = page.waitForResponse(response =>
    response.url().endsWith('/api/demo/v2/preview') && response.request().method() === 'POST',
  )
  await previewPanel.getByRole('button', { name: '预览 SQL（不执行）' }).click()
  const previewResponse = await previewResponsePromise
  assert.equal(previewResponse.status(), 200)
  const posted = previewResponse.request().postDataJSON()
  assert.deepEqual(posted, {
    blueprint,
    model_name: selectedModel,
    dialect: 'sqlite',
  })
  const result = await previewResponse.json()
  assert.deepEqual(result, { dialect: 'sqlite', model_name: selectedModel, sql: expectedSql })
  const displayedSql = await previewPanel.locator('pre code').textContent()
  assert.equal(displayedSql, expectedSql)
  assert.equal(await previewPanel.getByRole('heading', { name: 'ads_sales · SQLite' }).count(), 1)
  assert.equal(await previewPanel.getByRole('button', { name: '复制 SQL' }).isEnabled(), true)
  assert.equal(await previewPanel.getByRole('button', { name: '下载 SQL' }).isEnabled(), true)

  await previewPanel.getByRole('button', { name: '复制 SQL' }).click()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), expectedSql)
  assert.equal(await previewPanel.getByRole('status').textContent(), 'SQL 已复制。')

  const downloadPromise = page.waitForEvent('download')
  await previewPanel.getByRole('button', { name: '下载 SQL' }).click()
  const download = await downloadPromise
  assert.equal(download.suggestedFilename(), 'ads_sales-sqlite.sql')
  assert.equal(await readFile(await download.path(), 'utf8'), expectedSql)

  assert.deepEqual(apiRequests, [
    'GET /api/demo/v2/model-versions',
    'POST /api/demo/v2/profile',
    'POST /api/demo/v2/model-dependencies',
    'POST /api/demo/v2/model-dependencies',
    'POST /api/demo/v2/preview',
  ])
  assert.equal(apiRequests.some(request => /\/(compile|execute)(\/|$)/.test(request)), false, apiRequests)
  assert.deepEqual(pageErrors, [], `页面发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)
  console.log(`页面 SQL 实际输出（SQLite / ${selectedModel}）：\n${displayedSql}`)
  console.log(`实际 API 请求：${apiRequests.join('；')}`)
  console.log('浏览器实跑通过：选择模型、展示对应 SQL、复制和下载成功；预览未调用执行接口，页面错误、console.error 和 HTTP 5xx 均为 0。')
} finally {
  await browser.close()
}
