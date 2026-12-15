import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl] = process.argv.slice(2)
assert.ok(baseUrl, '用法：node scripts/smoke_model_sql_preview_browser.mjs <看板地址>')

const blueprint = {
  tables: [
    {
      name: 'ods_orders',
      layer: 'ODS',
      source: 'orders.csv',
      columns: [{ name: 'order_id', type: 'integer' }],
    },
    {
      name: 'dwd_orders',
      layer: 'DWD',
      source: 'ods_orders',
      columns: [{ name: 'order_id', type: 'integer' }],
    },
    {
      name: 'ods_customers',
      layer: 'ODS',
      source: 'customers.csv',
      columns: [{ name: 'customer_id', type: 'integer' }],
    },
  ],
  relationships: [],
}
const expectedSql =
  'CREATE TABLE "dwd_orders" (\n' +
  '  "order_id" INTEGER\n' +
  ");\n\n" +
  'INSERT INTO "dwd_orders" ("order_id")\n' +
  'SELECT "order_id" AS "order_id"\n' +
  'FROM "ods_orders";\n'

const fixtureDirectory = await mkdtemp(join(tmpdir(), 'model-sql-preview-browser-'))
const ordersCsv = join(fixtureDirectory, 'orders.csv')
const customersCsv = join(fixtureDirectory, 'customers.csv')
await Promise.all([
  writeFile(ordersCsv, 'order_id\n1\n', 'utf8'),
  writeFile(customersCsv, 'customer_id\n10\n', 'utf8'),
])

const browser = await chromium.launch({ headless: true })
let page
const pageErrors = []
const consoleErrors = []
const failedResponses = []
const requests = []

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
    if (request.method() !== 'GET') requests.push(`${request.method()} ${new URL(request.url()).pathname}`)
  })

  await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
  await page.locator('section[aria-labelledby="import-title"] input[type="file"]')
    .setInputFiles([ordersCsv, customersCsv])
  await page.getByRole('button', { name: '探查源数据' }).click()
  const previewPanel = page.locator('section[aria-labelledby="model-preview-title"]')
  await previewPanel.waitFor()
  await page.locator('details.blueprint summary').click()
  await page.getByLabel('模型定义').fill(JSON.stringify(blueprint, null, 2))

  const modelSelect = previewPanel.getByLabel('模型')
  await modelSelect.selectOption('dwd_orders')
  await previewPanel.getByLabel('SQL 方言').selectOption('sqlite')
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
    model_name: 'dwd_orders',
    dialect: 'sqlite',
  })
  const result = await previewResponse.json()
  assert.deepEqual(result, { dialect: 'sqlite', model_name: 'dwd_orders', sql: expectedSql })
  assert.equal(await previewPanel.locator('pre code').textContent(), expectedSql)
  assert.equal(await previewPanel.getByRole('heading', { name: 'dwd_orders · SQLite' }).count(), 1)
  assert.equal(await previewPanel.getByRole('button', { name: '复制 SQL' }).isEnabled(), true)
  assert.equal(await previewPanel.getByRole('button', { name: '下载 SQL' }).isEnabled(), true)

  await previewPanel.getByRole('button', { name: '复制 SQL' }).click()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), expectedSql)
  assert.equal(await previewPanel.getByRole('status').textContent(), 'SQL 已复制。')

  const downloadPromise = page.waitForEvent('download')
  await previewPanel.getByRole('button', { name: '下载 SQL' }).click()
  const download = await downloadPromise
  assert.equal(download.suggestedFilename(), 'dwd_orders-sqlite.sql')
  assert.equal(await readFile(await download.path(), 'utf8'), expectedSql)

  assert.deepEqual(
    requests.filter(request => request.includes('/api/demo/v2/')),
    ['POST /api/demo/v2/profile', 'POST /api/demo/v2/preview'],
  )
  assert.deepEqual(pageErrors, [], `页面发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)
  console.log('浏览器实跑通过：选择模型、展示对应 SQL、复制和下载成功；预览未调用执行接口，页面错误、console.error 和 HTTP 5xx 均为 0。')
} finally {
  await browser.close()
  await rm(fixtureDirectory, { recursive: true, force: true })
}
