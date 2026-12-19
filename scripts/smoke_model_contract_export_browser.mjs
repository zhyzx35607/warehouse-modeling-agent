import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

function parseCsv(text) {
  const records = []
  let record = []
  let cell = ''
  let quoted = false

  for (let index = 0; index < text.length; index++) {
    const character = text[index]
    if (quoted) {
      if (character === '"' && text[index + 1] === '"') {
        cell += '"'
        index++
      } else if (character === '"') {
        quoted = false
      } else {
        cell += character
      }
    } else if (character === '"') {
      quoted = true
    } else if (character === ',') {
      record.push(cell)
      cell = ''
    } else if (character === '\n') {
      record.push(cell.replace(/\r$/, ''))
      records.push(record)
      record = []
      cell = ''
    } else {
      cell += character
    }
  }

  assert.equal(quoted, false, 'CSV 引号必须成对')
  if (cell || record.length) {
    record.push(cell)
    records.push(record)
  }
  return records
}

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
  page.setDefaultTimeout(15000)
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
  const versionsPromise = page.waitForResponse(
    response => response.url().endsWith('/api/demo/v2/model-versions')
      && response.request().method() === 'GET',
    { timeout: 15000 },
  )
  await page.goto(`${baseUrl}/studio`, { waitUntil: 'domcontentloaded', timeout: 15000 })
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
  const [csvHeaders, ...csvRecords] = parseCsv(csv)
  assert.deepEqual(csvHeaders, [
    '模型名称', '变更前版本标签', '变更前版本ID', '变更后版本标签', '变更后版本ID',
    '模型/表', '字段', '变更', '变更内容', '变更前类型', '变更前可空', '变更前来源',
    '变更后类型', '变更后可空', '变更后来源',
  ])
  const csvRows = Object.fromEntries(csvRecords.map(values => [
    values[6],
    Object.fromEntries(csvHeaders.map((header, index) => [header, values[index]])),
  ]))
  assert.deepEqual(Object.keys(csvRows).sort(), ['amount', 'category', 'id', 'segment'])
  for (const row of Object.values(csvRows)) {
    assert.equal(row['模型名称'], 'ods_records')
    assert.equal(row['模型/表'], 'ods_records')
    assert.equal(row['变更前版本ID'], String(beforeId))
    assert.equal(row['变更后版本ID'], String(afterId))
  }
  assert.deepEqual([
    csvRows.amount['变更'], csvRows.amount['变更内容'],
    csvRows.amount['变更前类型'], csvRows.amount['变更后类型'],
    csvRows.amount['变更前可空'], csvRows.amount['变更后可空'],
  ], ['修改', '类型、可空性', 'INTEGER', 'TEXT', '是', '否'])
  assert.deepEqual([
    csvRows.category['变更'], csvRows.category['变更内容'],
    csvRows.category['变更前类型'], csvRows.category['变更后类型'],
  ], ['删除', '删除', 'TEXT', '—'])
  assert.deepEqual([
    csvRows.segment['变更'], csvRows.segment['变更内容'],
    csvRows.segment['变更前类型'], csvRows.segment['变更后类型'],
  ], ['新增', '新增', '—', 'TEXT'])
  assert.deepEqual([
    csvRows.id['变更'], csvRows.id['变更内容'],
    csvRows.id['变更前来源'], csvRows.id['变更后来源'],
  ], ['修改', '来源', '{"source_table":"records"}', '{"source_table":"records","source_column":"id"}'])

  console.log(`MODEL_CONTRACT_DIFF_FIELDS=${contracts.map(row => `${row.field}:${row.change_types.join('+')}`).join(',')}`)
  console.log(`MODEL_CONTRACT_CSV_FIELDS=${Object.keys(csvRows).sort().join(',')}`)
  console.log('MODEL_CONTRACT_CSV_ASSERTIONS=amount:INTEGER→TEXT/是→否;category:删除;id:来源;segment:新增')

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
