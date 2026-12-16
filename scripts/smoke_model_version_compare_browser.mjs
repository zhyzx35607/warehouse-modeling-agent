import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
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
  page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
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
  const index = diffPanel.getByRole('navigation', { name: '差异项定位' })
  const downloadLink = diffPanel.getByRole('link', { name: '下载 JSON 差异报告 ↗' })

  async function compareVersions(leftId, rightId) {
    await beforeSelect.selectOption(leftId)
    await afterSelect.selectOption(rightId)
    assert.equal(await summary.count(), 0, '切换版本后不得保留旧摘要')
    assert.equal(await index.count(), 0, '切换版本后不得保留旧定位索引')
    assert.equal(await downloadLink.count(), 0, '切换版本后不得下载旧结果')
    assert.equal(await compare.isEnabled(), true, '选择两个不同版本后比较按钮应可用')
    const responsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/model-diff') && response.request().method() === 'POST',
    )
    await compare.click()
    const response = await responsePromise
    assert.equal(response.status(), 200)
    assert.deepEqual(response.request().postDataJSON(), { left_id: leftId, right_id: rightId })
    await summary.first().waitFor()
    await page.waitForFunction(() => !document.querySelector('.model-diff-controls button')?.textContent?.includes('正在比较'))
    return response.json()
  }

  async function assertSummary(values) {
    assert.deepEqual(await summary.allTextContents(), values.map(String))
  }

  async function assertDefinitions(report) {
    assert.equal(await groups.count(), 3)
    assert.equal(await index.getByRole('link').count(), report.diff.summary.total)
    for (const [sectionIndex, section] of ['tables', 'fields', 'relationships'].entries()) {
      const items = report.diff[section]
      const group = groups.nth(sectionIndex)
      assert.equal(await group.locator('.diff-item').count(), items.length)
      for (const [itemIndex, item] of items.entries()) {
        const identity = item.table ? `${item.table}.${item.name}` : item.name
          || `${item.source_table}(${item.source_columns.join(', ')}) → ${item.target_table}(${item.target_columns.join(', ')})`
        const change = { added: '新增', removed: '删除', modified: '修改' }[item.change]
        const card = group.getByRole('group', { name: `${change} · ${identity}`, exact: true })
        assert.equal(await card.count(), 1, `应精确定位 ${identity}，不能与名称前缀相同的表混淆`)
        assert.equal(await card.locator('.diff-item-heading strong').textContent(), identity)
        assert.equal(await card.locator('.change-badge').textContent(), change)
        const cardId = `model-diff-${section}-${itemIndex}`
        assert.equal(await card.getAttribute('id'), cardId)
        assert.equal(await index.getByRole('link', { name: `${change} · ${identity}`, exact: true }).getAttribute('href'), `#${cardId}`)
        const expected = item.change === 'added' ? [item.after]
          : item.change === 'removed' ? [item.before] : [item.before, item.after]
        const actual = await card.locator('.diff-values pre').allTextContents()
        assert.deepEqual(actual.map(value => JSON.parse(value)), expected, `${identity} 的完整定义必须与实际 API 相等`)
        const labels = item.change === 'added' ? ['变更后']
          : item.change === 'removed' ? ['旧版定义'] : ['变更前', '变更后']
        assert.deepEqual(await card.locator('.diff-value-label').allTextContents(), labels)
        if (item.changed_properties?.length) {
          assert.equal(await card.locator(':scope > .diff-item-heading + p.note').textContent(), `变更字段：${item.changed_properties.join('、')}`)
        }
      }
    }
  }

  async function locate(name, keyboard = false) {
    const originalUrl = page.url()
    const link = index.getByRole('link', { name, exact: true })
    const targetId = (await link.getAttribute('href')).slice(1)
    if (keyboard) {
      await link.focus()
      await link.press('Enter')
    } else {
      await link.click()
    }
    await page.waitForFunction(id => {
      const target = document.getElementById(id)
      if (document.activeElement !== target) return false
      const bounds = target.getBoundingClientRect()
      return bounds.top >= 0 && bounds.bottom <= window.innerHeight
        && bounds.left >= 0 && bounds.right <= window.innerWidth
    }, targetId)
    assert.equal(page.url(), originalUrl, '定位不应改变路由')
  }

  const forward = await compareVersions(firstId, changedId)
  await assertSummary([3, 6, 1, 10])
  await assertDefinitions(forward)
  const removedTable = forward.diff.tables.find(item => item.name === 'dim_records')
  assert.deepEqual(removedTable.before.columns.map(column => column.name), ['id', 'amount', 'category'])
  const amountChange = forward.diff.fields.find(item => item.table === 'ods_records' && item.name === 'amount')
  assert.equal(amountChange.before.type, 'integer')
  assert.equal(amountChange.after.type, 'text')
  assert.equal(forward.diff.fields.find(item => item.table === 'ods_records' && item.name === 'category').change, 'removed')
  assert.deepEqual(forward.diff.relationships[0].before, {
    source_table: 'ods_records', source_columns: ['id'], target_table: 'dim_records', target_columns: ['id'],
  })
  const forwardScreenshot = join(screenshotDirectory, 'model-version-compare-forward.png')
  await diffPanel.screenshot({ path: forwardScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_FORWARD=${forwardScreenshot}`)

  const downloadPromise = page.waitForEvent('download')
  await downloadLink.click()
  const download = await downloadPromise
  assert.equal(download.suggestedFilename(), 'model-diff.json')
  assert.deepEqual(JSON.parse(await readFile(await download.path(), 'utf8')), forward)

  await locate('删除 · dim_records')
  await locate('删除 · ods_records.category', true)
  await locate('删除 · ods_records(id) → dim_records(id)')
  const locatedScreenshot = join(screenshotDirectory, 'model-version-compare-located-removed-relationship.png')
  await page.screenshot({ path: locatedScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_LOCATED_REMOVED_RELATIONSHIP=${locatedScreenshot}`)
  await page.setViewportSize({ width: 390, height: 844 })
  await locate('删除 · ods_records.category', true)
  await page.setViewportSize({ width: 1440, height: 1000 })

  const reverse = await compareVersions(changedId, firstId)
  await assertSummary([6, 3, 1, 10])
  await assertDefinitions(reverse)
  const reverseAmountChange = reverse.diff.fields.find(item => item.table === 'ods_records' && item.name === 'amount')
  assert.equal(reverseAmountChange.before.type, 'text')
  assert.equal(reverseAmountChange.after.type, 'integer')
  const reverseScreenshot = join(screenshotDirectory, 'model-version-compare-reverse.png')
  await diffPanel.screenshot({ path: reverseScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_REVERSE=${reverseScreenshot}`)

  await compareVersions(changedId, sortedId)
  await assertSummary([0, 0, 0, 0])
  assert.equal(await index.count(), 0, '零差异时不显示空定位索引')
  assert.equal(await groups.count(), 3)
  for (const group of await groups.all()) {
    assert.match(await group.innerText(), /没有差异。/)
    assert.equal(await group.locator('.diff-item').count(), 0)
  }
  const sortedScreenshot = join(screenshotDirectory, 'model-version-compare-sorted-only.png')
  await diffPanel.screenshot({ path: sortedScreenshot })
  console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_SORTED_ONLY=${sortedScreenshot}`)

  await beforeSelect.selectOption(firstId)
  await afterSelect.selectOption(firstId)
  assert.equal(await compare.isEnabled(), false)
  assert.equal(await diffPanel.getByRole('alert').textContent(), '左右版本必须不同。')
  assert.equal(await summary.count(), 0)
  assert.equal(await downloadLink.count(), 0)

  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `看板页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)
  console.log(`CHROMIUM_VERSION=${browser.version()}`)
  console.log('浏览器比较校验通过：表/字段/无名关系定位、完整旧版定义、真实 JSON 下载、正反向值、排序零差异、移动视口及同版本保护均正确；页面错误、console.error 和 HTTP 5xx 均为 0。')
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
