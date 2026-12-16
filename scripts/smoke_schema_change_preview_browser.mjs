import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {createRequire} from 'node:module'
import {join} from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const {chromium} = require('playwright')

const [baseUrl, screenshotDirectory, beforeId, afterId] = process.argv.slice(2)
assert.ok(
  baseUrl && screenshotDirectory && beforeId && afterId,
  'Usage: node scripts/smoke_schema_change_preview_browser.mjs <base-url> <screenshots-dir> <before-id> <after-id>',
)

const browser = await chromium.launch({headless: true})
let page
const pageErrors = []
const consoleErrors = []
const failedResponses = []

try {
  page = await browser.newPage({viewport: {width: 1440, height: 1000}})
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) failedResponses.push(`${response.status()} ${response.url()}`)
  })

  await page.goto(`${baseUrl}/studio`, {waitUntil: 'networkidle'})
  const beforeSelect = page.getByLabel('变更前版本（左侧）')
  const afterSelect = page.getByLabel('变更后版本（右侧）')
  await page.waitForFunction(ids => {
    const selects = [...document.querySelectorAll('.model-diff-controls select')]
    return selects.length === 2 && ids.every(id => selects[0].querySelector(`option[value="${id}"]`))
  }, [beforeId, afterId])

  const diffPanel = page.locator('section[aria-labelledby="model-diff-title"]')
  const compare = page.getByRole('button', {name: '比较模型版本'})
  const summary = diffPanel.locator('.diff-summary strong')
  const fieldGroup = diffPanel.locator('.diff-group').nth(1)
  const downloadLink = diffPanel.getByRole('link', {name: '下载 JSON 差异报告 ↗'})

  await beforeSelect.selectOption(beforeId)
  await afterSelect.selectOption(afterId)
  const compareResponsePromise = page.waitForResponse(response =>
    response.url().endsWith('/api/demo/v2/model-diff') && response.request().method() === 'POST',
  )
  await compare.click()
  const compareResponse = await compareResponsePromise
  assert.equal(compareResponse.status(), 200)
  assert.deepEqual(compareResponse.request().postDataJSON(), {left_id: beforeId, right_id: afterId})
  const report = await compareResponse.json()
  await summary.first().waitFor()
  assert.deepEqual(await summary.allTextContents(), [
    String(report.diff.summary.added),
    String(report.diff.summary.removed),
    String(report.diff.summary.modified),
    String(report.diff.summary.total),
  ])

  const added = report.diff.fields.find(item => item.table === 'ods_orders' && item.name === 'added_metric')
  const removed = report.diff.fields.find(item => item.table === 'ods_orders' && item.name === 'retired_amount')
  const modified = report.diff.fields.find(item => item.table === 'ods_orders' && item.name === 'amount')
  assert.equal(added?.change, 'added')
  assert.equal(removed?.change, 'removed')
  assert.equal(modified?.change, 'modified')
  assert.ok(modified.changed_properties.includes('type'))

  async function previewImpact(item, expected) {
    const changeLabel = {added: '新增', removed: '删除', modified: '修改'}[item.change]
    const identity = `${item.table}.${item.name}`
    const card = fieldGroup.getByRole('group', {name: `${changeLabel} · ${identity}`, exact: true})
    assert.equal(await card.count(), 1)
    const expectedSide = expected.change === 'added' ? 'after' : 'before'
    const sideLabel = expectedSide === 'after' ? '按变更后版本分析' : '按变更前版本分析'
    assert.equal(await card.locator('.diff-impact-preview .note').textContent(), sideLabel)
    const impactRequestPromise = page.waitForRequest(request =>
      request.url().endsWith('/api/demo/v2/column-impact') && request.method() === 'POST',
    )
    const impactResponsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/column-impact') && response.request().method() === 'POST',
    )
    await card.getByRole('button', {name: '预览下游影响'}).click()
    const [impactRequest, impactResponse] = await Promise.all([
      impactRequestPromise,
      impactResponsePromise,
    ])
    const expectedRequest = {
      version_id: expectedSide === 'after' ? afterId : beforeId,
      table: item.table,
      field: item.name,
      change: expected.change,
    }
    if (expected.change === 'type_incompatible') expectedRequest.new_type = item.after.type
    assert.deepEqual(impactRequest.postDataJSON(), expectedRequest)
    assert.equal(impactResponse.status(), 200)
    const impact = await impactResponse.json()
    assert.equal(impact.status, 'impacts', impact)
    const actualLocations = impact.impacted_assets.map(asset => asset.location).sort()
    assert.deepEqual(actualLocations, expected.locations)
    const result = card.locator('.diff-impact-result')
    await result.waitFor()
    for (const location of expected.locations) {
      assert.match(await result.innerText(), new RegExp(location.replaceAll('.', '\\.')))
    }
    return impact
  }

  await previewImpact(added, {
    change: 'added',
    locations: ['ads_orders.sum_added_metric', 'dwd_orders.added_metric', 'dws_orders.sum_added_metric'],
  })
  await previewImpact(removed, {
    change: 'removed',
    locations: ['ads_orders.sum_retired_amount', 'dwd_orders.retired_amount', 'dws_orders.sum_retired_amount'],
  })
  await previewImpact(modified, {
    change: 'type_incompatible',
    locations: ['ads_orders.sum_amount', 'dwd_orders.amount', 'dws_orders.sum_amount'],
  })

  const downloadPromise = page.waitForEvent('download')
  await downloadLink.click()
  const download = await downloadPromise
  assert.equal(download.suggestedFilename(), 'model-diff.json')
  assert.deepEqual(JSON.parse(await readFile(await download.path(), 'utf8')), report)

  const screenshot = join(screenshotDirectory, 'schema-change-preview.png')
  await diffPanel.screenshot({path: screenshot})
  console.log(`SCHEMA_CHANGE_PREVIEW_SCREENSHOT=${screenshot}`)
  assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join('; ')}`)
  assert.deepEqual(consoleErrors, [], `Console errors: ${consoleErrors.join('; ')}`)
  assert.deepEqual(failedResponses, [], `HTTP 5xx responses: ${failedResponses.join('; ')}`)
  console.log(`CHROMIUM_VERSION=${browser.version()}`)
  console.log('Schema change preview browser checks passed: diff, correct version-side impact, downstream assets, JSON download, and no browser/server errors.')
} catch (error) {
  if (page) {
    const failureScreenshot = join(screenshotDirectory, 'schema-change-preview-failure.png')
    await page.locator('section[aria-labelledby="model-diff-title"]').screenshot({path: failureScreenshot}).catch(() => {})
    console.error(`SCHEMA_CHANGE_PREVIEW_SCREENSHOT_FAILURE=${failureScreenshot}`)
  }
  throw error
} finally {
  await browser.close()
}
