import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, csvPath] = process.argv.slice(2)
assert.ok(baseUrl && csvPath, '用法：node scripts/smoke_column_profile_browser.mjs <看板地址> <CSV 文件>')

const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage()
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))

  await page.goto(`${baseUrl}/join-datasets`)
  await page.getByLabel('导入 CSV 数据表').setInputFiles(csvPath)
  await page.locator('.quality-picker select').waitFor()
  await page.locator('.quality-table table thead').getByRole('button', {name: '查看字段 amount 的数据画像'}).waitFor()

  const datasetId = await page.locator('.quality-picker select').evaluate(select => select.value)
  assert.ok(datasetId, '上传 CSV 后没有自动选择数据表')

  const profile = page.locator('.column-profile')
  const openProfile = async (column) => {
    await page.getByRole('button', {name: `查看字段 ${column} 的数据画像`}).click()
    await profile.getByRole('heading', {name: `字段画像 · ${column}`}).waitFor()
    await profile.locator('.profile-summary').waitFor()
    return profile.innerText()
  }

  const amountProfile = await openProfile('amount')
  assert.match(amountProfile, /非空率\s+83\.3%/)
  assert.match(amountProfile, /唯一值\s+5/)
  assert.match(amountProfile, /最小值\s+8\.5/)
  assert.match(amountProfile, /最大值\s+32/)
  assert.match(amountProfile, /平均值\s+18\.4/)

  const channelProfile = await openProfile('channel')
  assert.match(channelProfile, /基于 6 行/)
  assert.match(channelProfile, /organic/)
  assert.match(channelProfile, /3 次/)

  const dateProfile = await openProfile('event_date')
  assert.match(dateProfile, /日期字段/)
  assert.match(dateProfile, /2026-01-01/)
  assert.match(dateProfile, /2026-01-06/)

  const commentProfile = await openProfile('comment')
  assert.match(commentProfile, /文本字段/)
  assert.match(commentProfile, /常见文本长度/)
  assert.match(commentProfile, /5 字符/)
  assert.match(commentProfile, /11 字符/)
  assert.match(commentProfile, /1 个空值/)

  await page.getByRole('button', {name: '在筛选中使用此字段'}).click()
  const condition = page.locator('.query-condition')
  await condition.waitFor()
  assert.equal(await condition.locator('select').nth(0).inputValue(), 'comment')

  await openProfile('channel')
  await page.getByRole('button', {name: '在筛选中使用此字段'}).click()
  assert.equal(await condition.locator('select').nth(0).inputValue(), 'channel')
  assert.equal(await condition.locator('input').inputValue(), 'organic')
  await page.getByRole('button', {name: '保存为新方案'}).click()
  const applyButton = page.getByRole('button', {name: '应用方案'})
  await applyButton.waitFor({state: 'visible'})
  await page.waitForFunction(() => !document.querySelector('.query-presets .actions button.primary')?.disabled)
  await applyButton.click()
  await page.getByRole('heading', {name: /筛选结果 · 3 行/}).waitFor()
  assert.equal(await page.locator('.filtered-table tbody tr').count(), 3)

  await openProfile('event_date')
  await page.getByRole('button', {name: '在图表中使用此字段'}).click()
  const chart = page.locator('section[aria-label="数据表图表"]')
  const categorySelector = chart.getByLabel('分类字段')
  const valueSelector = chart.getByLabel('数值字段')
  await page.waitForFunction(() => {
    const panel = document.querySelector('section[aria-label="数据表图表"]')
    return [...panel.querySelectorAll('label')]
      .find(label => label.textContent.includes('分类字段'))
      ?.querySelector('select')?.value === 'event_date'
  })
  assert.equal(await categorySelector.inputValue(), 'event_date')
  assert.equal(await valueSelector.inputValue(), 'amount')
  const chartResponse = page.waitForResponse(response =>
    response.url().includes('/api/demo/data-chart/') && response.ok(),
  )
  await chart.getByRole('button', {name: '生成图表'}).click()
  const chartData = await (await chartResponse).json()
  assert.equal(chartData.category_field, 'event_date')
  assert.equal(chartData.value_field, 'amount')
  assert.equal(chartData.categories.length, 5)
  assert.equal(chartData.values.reduce((sum, value) => sum + value, 0), 92)

  await openProfile('amount')
  await page.getByRole('button', {name: '在图表中使用此字段'}).click()
  await page.waitForFunction(() => {
    const panel = document.querySelector('section[aria-label="数据表图表"]')
    return [...panel.querySelectorAll('label')]
      .find(label => label.textContent.includes('数值字段'))
      ?.querySelector('select')?.value === 'amount'
  })
  assert.equal(await valueSelector.inputValue(), 'amount')
  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)

  console.log(`COLUMN_PROFILE_DATASET_ID=${datasetId}`)
  console.log('浏览器实跑通过：上传真实 CSV，逐字段核对数值、分类、日期和含空值文本画像，应用筛选并由画像预填图表字段。')
} finally {
  await browser.close()
}
