import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, csvPath] = process.argv.slice(2)
assert.ok(baseUrl && csvPath, '用法：node scripts/smoke_column_profile_browser.mjs <看板地址> <CSV 文件>')
const temporaryRoot = process.env.TMPDIR || tmpdir()
const downloadDirectory = await mkdtemp(join(temporaryRoot, 'column-profile-download-'))

const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage()
  const pageErrors = []
  const consoleErrors = []
  const failedResponses = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) failedResponses.push(`${response.status()} ${response.url()}`)
  })

  await page.goto(`${baseUrl}/join-datasets`)
  await page.getByLabel('导入 CSV 数据表').setInputFiles(csvPath)
  await page.locator('.quality-picker select').waitFor()
  await page.locator('.quality-table table thead').getByRole('button', {name: '查看字段 amount 的数据画像'}).waitFor()

  const datasetId = await page.locator('.quality-picker select').evaluate(select => select.value)
  assert.ok(datasetId, '上传 CSV 后没有自动选择数据表')

  const overview = page.locator('.column-profile-overview')
  const overviewRows = overview.locator('tbody tr')
  assert.equal(await overviewRows.count(), 4)
  assert.match(await overview.innerText(), /amount[\s\S]*数值[\s\S]*1[\s\S]*16\.7%[\s\S]*8\.5 至 32/)
  assert.match(await overview.innerText(), /organic（3 次）/)

  const search = overview.getByLabel('搜索字段')
  await search.fill('comment')
  assert.equal(await overviewRows.count(), 1)
  assert.match(await overviewRows.first().innerText(), /comment/)
  await search.fill('')

  await overview.getByLabel('字段类型').selectOption('numeric')
  assert.equal(await overviewRows.count(), 1)
  assert.match(await overviewRows.first().innerText(), /amount/)
  await overview.getByLabel('字段类型').selectOption('all')

  await overview.getByLabel('仅看有空值').check()
  assert.equal(await overviewRows.count(), 2)
  assert.match(await overview.innerText(), /amount/)
  assert.match(await overview.innerText(), /comment/)
  await overview.getByLabel('仅看有空值').uncheck()

  await overview.getByRole('button', {name: '定位字段 comment 并查看画像'}).click()
  await page.getByRole('heading', {name: '字段画像 · comment'}).waitFor()
  await page.waitForFunction(() => document.activeElement?.id === 'quality-column-comment')

  const csvDownloadPromise = page.waitForEvent('download')
  await overview.getByRole('link', {name: '下载 CSV'}).click()
  const csvDownload = await csvDownloadPromise
  const csvPathname = join(downloadDirectory, csvDownload.suggestedFilename())
  await csvDownload.saveAs(csvPathname)
  const csvReport = await readFile(csvPathname, 'utf8')
  for (const column of ['amount', 'channel', 'event_date', 'comment']) assert.ok(csvReport.includes(column))
  assert.match(csvReport, /16\.7%/)
  assert.match(csvReport, /organic（3 次，50\.0%）/)
  assert.match(csvReport, /8\.5,32,18\.4/)

  const markdownDownloadPromise = page.waitForEvent('download')
  await overview.getByRole('link', {name: '下载 Markdown'}).click()
  const markdownDownload = await markdownDownloadPromise
  const markdownPath = join(downloadDirectory, markdownDownload.suggestedFilename())
  await markdownDownload.saveAs(markdownPath)
  const markdownReport = await readFile(markdownPath, 'utf8')
  assert.match(markdownReport, /# 字段概览：profile_sample\.csv/)
  for (const column of ['amount', 'channel', 'event_date', 'comment']) assert.ok(markdownReport.includes(`| ${column} |`))
  assert.match(markdownReport, /organic（3 次，50\.0%）/)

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
  assert.deepEqual(consoleErrors, [], `看板页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)

  console.log(`COLUMN_PROFILE_DATASET_ID=${datasetId}`)
  console.log('浏览器实跑通过：真实 CSV 导入、字段搜索/类型/空值筛选、定位原始列、下载并核对 CSV/Markdown 报告，以及逐字段画像和筛选/图表联动。')
} finally {
  await browser.close()
  await rm(downloadDirectory, {recursive: true, force: true})
}
