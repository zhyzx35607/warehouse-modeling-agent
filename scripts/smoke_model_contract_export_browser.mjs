import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, screenshotDirectory, beforeId, afterId] = process.argv.slice(2)
assert.ok(baseUrl && screenshotDirectory && beforeId && afterId, '用法：node scripts/smoke_model_contract_export_browser.mjs <看板地址> <截图目录> <变更前版本 ID> <变更后版本 ID>')
assert.notEqual(beforeId, afterId)

const browser = await chromium.launch({ headless: true })
const pageErrors = []
const consoleErrors = []
const failedResponses = []
const apiRequests = []

try {
  const context = await browser.newContext({
    acceptDownloads: true,
    viewport: { width: 1440, height: 1000 },
  })
  const page = await context.newPage()
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) failedResponses.push(`${response.status()} ${response.url()}`)
  })
  page.on('request', request => {
    const pathname = new URL(request.url()).pathname
    if (pathname.startsWith('/api/demo/v2/')) {
      apiRequests.push({ method: request.method(), path: pathname })
    }
  })

  const diffPanel = page.locator('section[aria-labelledby="model-diff-title"]')
  const versionsPromise = page.waitForResponse(response =>
    response.url().endsWith('/api/demo/v2/model-versions') && response.request().method() === 'GET',
  )
  await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
  const versionsResponse = await versionsPromise
  assert.equal(versionsResponse.status(), 200)
  const versions = await versionsResponse.json()
  assert.deepEqual(new Set(versions.versions.map(version => version.id)), new Set([beforeId, afterId]))

  const beforeSelect = page.getByLabel('变更前版本（左侧）')
  const afterSelect = page.getByLabel('变更后版本（右侧）')
  await beforeSelect.selectOption(beforeId)
  await afterSelect.selectOption(afterId)
  const compareButton = diffPanel.getByRole('button', { name: '比较模型版本' })
  assert.equal(await compareButton.isEnabled(), true)
  const diffResponsePromise = page.waitForResponse(response =>
    response.url().endsWith('/api/demo/v2/model-diff') && response.request().method() === 'POST',
  )
  await compareButton.click()
  const diffResponse = await diffResponsePromise
  assert.equal(diffResponse.status(), 200)
  assert.deepEqual(diffResponse.request().postDataJSON(), { left_id: beforeId, right_id: afterId })
  const report = await diffResponse.json()
  const contracts = report.diff.field_contracts
  assert.equal(contracts.length, 4, contracts)
  assert.deepEqual(contracts.map(row => row.field), ['amount', 'category', 'id', 'segment'])
  assert.deepEqual(contracts.find(row => row.field === 'amount').change_types, ['type', 'nullable'])
  assert.deepEqual(contracts.find(row => row.field === 'category').change_types, ['removed'])
  assert.deepEqual(contracts.find(row => row.field === 'id').change_types, ['source'])
  assert.deepEqual(contracts.find(row => row.field === 'segment').change_types, ['added'])

  const contractReport = page.getByTestId('field-contract-report')
  const filter = page.getByTestId('field-contract-filter')
  const table = page.getByTestId('field-contract-table')
  await table.waitFor({ state: 'visible' })

  async function visibleFields() {
    return table.locator('tbody tr').locator('td:nth-child(2)').allTextContents()
  }

  await filter.selectOption('all')
  assert.deepEqual(await visibleFields(), ['amount', 'category', 'id', 'segment'])
  assert.match(await contractReport.getByRole('status').textContent(), /4 \/ 4 项/)
  const amountCells = await table.locator('tbody tr').filter({ has: page.getByRole('cell', { name: 'amount', exact: true }) }).locator('td').allTextContents()
  assert.deepEqual(amountCells, ['ods_records', 'amount', '修改', '类型、可空性', 'INTEGER', '是', '{"source_table":"records"}', 'TEXT', '否', '{"source_table":"records"}'])

  const expectedFilters = new Map([
    ['added', ['segment']],
    ['removed', ['category']],
    ['type', ['amount']],
    ['nullability', ['amount']],
    ['source', ['id']],
  ])
  for (const [value, fields] of expectedFilters) {
    await filter.selectOption(value)
    assert.deepEqual(await visibleFields(), fields, `${value} filter`)
    assert.match(await contractReport.getByRole('status').textContent(), new RegExp(`${fields.length} \/ 4 项`))
  }

  const markdownPromise = page.waitForEvent('download')
  await page.getByTestId('field-contract-markdown-download').click()
  const markdownDownload = await markdownPromise
  assert.equal(markdownDownload.suggestedFilename(), `v${beforeId}-to-v${afterId}-字段契约差异报告.md`)
  const markdown = await readFile(await markdownDownload.path(), 'utf8')
  assert.match(markdown, /^# 字段契约差异报告/m)
  for (const field of ['amount', 'category', 'id', 'segment']) assert.ok(markdown.includes(field), field)
  assert.ok(markdown.includes('类型、可空性'))
  assert.ok(markdown.includes('source_column'))

  const csvPromise = page.waitForEvent('download')
  await page.getByTestId('field-contract-csv-download').click()
  const csvDownload = await csvPromise
  assert.equal(csvDownload.suggestedFilename(), `v${beforeId}-to-v${afterId}-字段契约差异报告.csv`)
  const csv = await readFile(await csvDownload.path(), 'utf8')
  assert.ok(csv.startsWith('"模型名称","变更前版本标签"'))
  for (const field of ['amount', 'category', 'id', 'segment']) assert.ok(csv.includes(`"${field}"`), field)
  assert.ok(csv.includes('"类型、可空性"'))
  assert.ok(csv.includes('"source_column"'))

  const screenshot = join(screenshotDirectory, 'model-contract-export.png')
  await contractReport.screenshot({ path: screenshot })
  console.log(`MODEL_CONTRACT_EXPORT_SCREENSHOT=${screenshot}`)
  assert.equal(apiRequests.filter(request => request.path === '/api/demo/v2/model-diff').length, 1, apiRequests)
  assert.equal(apiRequests.some(request => /\/(?:compile|execute|query-preview)(?:\/|$)/.test(request.path)), false, apiRequests)
  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `看板页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)
  console.log('字段契约浏览器校验通过：五种筛选与 Markdown/CSV 全量导出均符合预期。')
} finally {
  await browser.close()
}
