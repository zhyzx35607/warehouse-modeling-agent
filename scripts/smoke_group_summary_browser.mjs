import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, csvPath, downloadDirectory] = process.argv.slice(2)
assert.ok(baseUrl && csvPath && downloadDirectory,
  '用法：node scripts/smoke_group_summary_browser.mjs <看板地址> <CSV 文件> <下载目录>')
await mkdir(downloadDirectory, { recursive: true })

const source = await readFile(csvPath, 'utf8')
const expectedSourceRows = source.trim().split(/\r?\n/).length - 1
assert.equal(expectedSourceRows, 9, '示例 CSV 应包含 9 条销售明细')

const browser = await chromium.launch({ headless: true, timeout: 30000 })
try {
  const page = await browser.newPage({ acceptDownloads: true })
  page.setDefaultTimeout(15000)
  page.setDefaultNavigationTimeout(30000)
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))

  await page.goto(`${baseUrl}/join-datasets`)
  const uploadResponse = page.waitForResponse(response =>
    response.url().includes('/api/demo/join/datasets') && response.request().method() === 'POST' && response.ok(),
  )
  await page.getByLabel('导入 CSV 数据表').setInputFiles(csvPath)
  const upload = await (await uploadResponse).json()
  const datasetId = upload.dataset.id
  assert.equal(upload.dataset.row_count, expectedSourceRows)
  assert.equal(upload.dataset.name, path.basename(csvPath).replace(/\.csv$/i, '') + '.csv')

  await page.goto(`${baseUrl}/pivot-explorer`)
  const datasetSelector = page.locator('.dataset-grid label select').first()
  await datasetSelector.waitFor({ state: 'visible' })
  await datasetSelector.selectOption(datasetId)

  const panel = page.locator('section[aria-label="字段分组汇总"]')
  await panel.waitFor()
  const groupSelector = panel.getByLabel('分组字段')
  const statSelector = panel.getByLabel('统计字段')
  const aggregationSelector = panel.getByLabel('聚合方式')
  const resultSelector = panel.getByLabel('结果展示')
  const resultCount = panel.locator('.result-count')

  async function query({ group = '地区', stat = '销售额', aggregation }) {
    const responsePromise = page.waitForResponse(async response => {
      if (!response.url().includes('/api/demo/group-summary/query') || !response.ok()) return false
      let body
      try {
        body = response.request().postDataJSON()
      } catch {
        return false
      }
      return body?.dataset_id === datasetId && body.group_field === group && body.stat_field === stat && body.aggregation === aggregation
    })
    await groupSelector.selectOption(group)
    if (aggregation === 'count') {
      await aggregationSelector.selectOption('count')
    } else {
      await statSelector.selectOption(stat)
      await aggregationSelector.selectOption(aggregation)
    }
    const response = await responsePromise
    const result = await response.json()
    assert.equal(result.record_count, 9)
    assert.equal(result.group_count, 4)
    await page.waitForFunction(() => {
      const status = document.querySelector('.group-summary-panel .result-count')
      return status?.textContent.includes('4 个分组') && status.textContent.includes('9 条记录')
    })
    return result
  }

  const sum = await query({ aggregation: 'sum' })
  assert.deepEqual(sum.rows.map(row => [row.group_value, row.stat_value, row.record_count]), [
    ['华东', 300, 3], ['华南', 350, 2], [null, 120, 2], ['华北', 200, 2],
  ])
  assert.match(await panel.locator('.summary-table-scroll').innerText(), /（空）/)
  assert.match(await panel.locator('.summary-table-scroll').innerText(), /300/)

  const average = await query({ aggregation: 'avg' })
  assert.deepEqual(average.rows.map(row => row.stat_value), [100, 175, 60, 100])
  assert.match(await panel.locator('.summary-table-scroll').innerText(), /175/)

  const counts = await query({ aggregation: 'count', stat: null })
  assert.deepEqual(counts.rows.map(row => row.stat_value), [3, 2, 2, 2])

  await aggregationSelector.selectOption('sum')
  await statSelector.selectOption('渠道')
  await panel.getByText('所选统计字段不是数字', { exact: false }).waitFor()
  assert.equal(await panel.getByRole('button', { name: '刷新汇总' }).isDisabled(), true)

  const finalSum = await query({ aggregation: 'sum' })
  assert.deepEqual(finalSum.rows.map(row => row.stat_value), [300, 350, 120, 200])
  await resultSelector.selectOption('chart')
  const chart = panel.locator('.summary-chart')
  await chart.waitFor()
  assert.match(await chart.getAttribute('aria-label'), /地区.*柱状图/)
  assert.equal(await chart.locator('.summary-chart-bar').count(), 4)

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    panel.getByRole('button', { name: '下载 CSV' }).click(),
  ])
  assert.match(download.suggestedFilename(), /\.csv$/)
  const downloadPath = path.join(downloadDirectory, download.suggestedFilename())
  await download.saveAs(downloadPath)
  const downloadedCsv = (await readFile(downloadPath, 'utf8')).replace(/^\uFEFF/, '')
  const lines = downloadedCsv.trim().split(/\r?\n/)
  assert.deepEqual(lines[0].split(','), ['地区', '求和（销售额）', '记录数'])
  assert.deepEqual(lines.slice(1).map(line => line.split(',')), [
    ['华东', '300', '3'], ['华南', '350', '2'], ['', '120', '2'], ['华北', '200', '2'],
  ])
  assert.deepEqual(pageErrors, [], `看板发生脚本错误：${pageErrors.join('；')}`)
  console.log(`浏览器实跑通过：导入 ${expectedSourceRows} 条销售记录，核对数量、求和、平均值和空值分组，展示柱状图并下载汇总 CSV。数据表编号：${datasetId}`)
} finally {
  await browser.close()
}
