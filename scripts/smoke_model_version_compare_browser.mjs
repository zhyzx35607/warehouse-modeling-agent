import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, screenshotDirectory, firstId, changedId, sortedId] = process.argv.slice(2)
assert.ok(
  baseUrl && screenshotDirectory && firstId && changedId && sortedId,
  '用法：node scripts/smoke_model_version_compare_browser.mjs <看板地址> <截图目录> <初始版本> <变更版本> <排序版本>',
)

const browser = await chromium.launch({ headless: true })
let page
const pageErrors = []
const consoleErrors = []
const failedResponses = []

try {
  page = await browser.newPage()
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) failedResponses.push(`${response.status()} ${response.url()}`)
  })

  await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
  const beforeSelect = page.getByLabel('变更前版本（左侧）')
  const afterSelect = page.getByLabel('变更后版本（右侧）')
  await page.waitForFunction(ids => {
    const selects = [...document.querySelectorAll('.model-diff-controls select')]
    return selects.length === 2 && ids.every(id => selects[0].querySelector(`option[value="${id}"]`))
  }, [firstId, changedId, sortedId])

  const compare = page.getByRole('button', { name: '比较模型版本' })
  const diffPanel = page.locator('section[aria-labelledby="model-diff-title"]')
  const summary = diffPanel.locator('.diff-summary strong')
  const groups = diffPanel.locator('.diff-group')

  async function compareVersions(leftId, rightId) {
    await beforeSelect.selectOption(leftId)
    await afterSelect.selectOption(rightId)
    assert.equal(await compare.isEnabled(), true, '选择两个不同版本后比较按钮应可用')
    const responsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/model-diff') && response.request().method() === 'POST',
    )
    await compare.click()
    const response = await responsePromise
    assert.equal(response.status(), 200)
    await summary.first().waitFor()
    await page.waitForFunction(() => !document.querySelector('.model-diff-controls button')?.textContent?.includes('正在比较'))
  }

  async function assertSummary(values) {
    assert.deepEqual(await summary.allTextContents(), values.map(String))
  }

  await compareVersions(firstId, changedId)
  await assertSummary([4, 4, 1, 9])
  const tableGroup = groups.nth(0)
  const fieldGroup = groups.nth(1)
  const addedTable = tableGroup.locator('.diff-item').filter({ hasText: 'dim_records_audit' })
  const removedTable = tableGroup.locator('.diff-item').filter({ hasText: 'dim_records' })
  assert.match(await addedTable.innerText(), /新增/)
  assert.match(await removedTable.innerText(), /删除/)
  const amountChange = fieldGroup.locator('.diff-item').filter({ hasText: 'ods_records.amount' })
  assert.match(await amountChange.innerText(), /修改/)
  assert.match(await amountChange.innerText(), /变更字段：type/)
  assert.match(await amountChange.locator('.diff-values > div').nth(0).innerText(), /"type": "integer"/)
  assert.match(await amountChange.locator('.diff-values > div').nth(1).innerText(), /"type": "text"/)
  const forwardScreenshot = join(screenshotDirectory, 'model-version-compare-forward.png')
  await diffPanel.screenshot({ path: forwardScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_FORWARD=${forwardScreenshot}`)

  await compareVersions(changedId, firstId)
  await assertSummary([4, 4, 1, 9])
  assert.match(await tableGroup.locator('.diff-item').filter({ hasText: 'dim_records_audit' }).innerText(), /删除/)
  assert.match(await tableGroup.locator('.diff-item').filter({ hasText: 'dim_records' }).innerText(), /新增/)
  const reverseAmountChange = fieldGroup.locator('.diff-item').filter({ hasText: 'ods_records.amount' })
  assert.match(await reverseAmountChange.locator('.diff-values > div').nth(0).innerText(), /"type": "text"/)
  assert.match(await reverseAmountChange.locator('.diff-values > div').nth(1).innerText(), /"type": "integer"/)
  const reverseScreenshot = join(screenshotDirectory, 'model-version-compare-reverse.png')
  await diffPanel.screenshot({ path: reverseScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_REVERSE=${reverseScreenshot}`)

  await compareVersions(changedId, sortedId)
  await assertSummary([0, 0, 0, 0])
  assert.equal(await groups.count(), 3)
  for (const group of await groups.all()) {
    assert.match(await group.innerText(), /没有差异。/)
    assert.equal(await group.locator('.diff-item').count(), 0)
  }
  const sortedScreenshot = join(screenshotDirectory, 'model-version-compare-sorted-only.png')
  await diffPanel.screenshot({ path: sortedScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_SORTED_ONLY=${sortedScreenshot}`)

  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `看板页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)
  console.log('浏览器比较校验通过：新增/删除模型、amount 类型修改、反向值和排序不敏感结果均显示正确。')
} catch (error) {
  if (page) {
    const failureScreenshot = join(screenshotDirectory, 'model-version-compare-failure.png')
    await page.locator('section[aria-labelledby="model-diff-title"]').screenshot({ path: failureScreenshot }).catch(() => {})
    console.error(`MODEL_VERSION_COMPARE_SCREENSHOT_FAILURE=${failureScreenshot}`)
  }
  throw error
} finally {
  await browser.close()
}
