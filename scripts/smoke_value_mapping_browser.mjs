import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrlArgument, csvPathArgument] = process.argv.slice(2)
assert.ok(
  baseUrlArgument && csvPathArgument,
  '用法：node scripts/smoke_value_mapping_browser.mjs <看板地址> <CSV 文件>',
)

const baseUrl = baseUrlArgument.replace(/\/$/, '')
const csvPath = path.resolve(csvPathArgument)
const repositoryDirectory = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const downloadDirectory = await mkdtemp(path.join(repositoryDirectory, '.tmp-value-mapping-browser-'))
let browser

try {
  browser = await chromium.launch({ headless: true, timeout: 30000 })
  const page = await browser.newPage({ acceptDownloads: true })
  const pageErrors = []
  page.setDefaultTimeout(15000)
  page.setDefaultNavigationTimeout(30000)
  page.on('pageerror', error => pageErrors.push(error.message))

  const navigation = await page.goto(`${baseUrl}/join-datasets`)
  assert.equal(navigation?.status(), 200, '看板页面未能正常打开')
  await page.getByLabel('导入 CSV 数据表').setInputFiles(csvPath)

  const qualitySelector = page.locator('.quality-picker select')
  await page.locator('.quality-table table thead')
    .getByRole('button', { name: '查看字段 region 的数据画像' })
    .waitFor()
  const datasetId = await qualitySelector.inputValue()
  assert.ok(datasetId, '上传 CSV 后没有自动选择数据表')

  await page.getByRole('button', { name: '查看字段 region 的数据画像' }).click()
  const profile = page.locator('.column-profile')
  await profile.getByRole('heading', { name: '字段画像 · region' }).waitFor()

  await page.getByRole('checkbox', { name: '选择原值 北京市' }).check()
  await page.getByRole('checkbox', { name: '选择原值 Beijing' }).check()
  await page.getByLabel('统一后的值').fill('北京')
  await page.getByRole('button', { name: '预览修改结果' }).click()

  const mappingPreview = page.locator('.mapping-preview')
  await mappingPreview.waitFor()
  assert.match(await mappingPreview.innerText(), /受影响行数：3/)
  assert.deepEqual(
    await mappingPreview.locator('tbody tr').evaluateAll(rows =>
      rows.map(row => [...row.cells].map(cell => cell.innerText.trim())),
    ),
    [
      ['2', '北京市', '北京'],
      ['3', 'Beijing', '北京'],
      ['5', 'Beijing', '北京'],
    ],
  )

  await page.getByRole('button', { name: '确认并应用' }).click()
  await page.getByText(
    '已统一字段取值。当前数据表、图表、筛选和下载将使用更新后的数据。',
    { exact: true },
  ).waitFor()

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: '下载当前 CSV' }).click(),
  ])
  assert.equal(download.suggestedFilename(), 'regions.csv')
  const downloadedPath = path.join(downloadDirectory, download.suggestedFilename())
  await download.saveAs(downloadedPath)

  const downloadedCsv = (await readFile(downloadedPath, 'utf8'))
    .replace(/^\uFEFF/, '')
    .replace(/\r\n/g, '\n')
    .trimEnd()
  assert.equal(
    downloadedCsv,
    [
      'order_id,region,amount',
      'R001,北京,120',
      'R002,北京,80',
      'R003,北京,50',
      'R004,上海,90',
      'R005,北京,30',
    ].join('\n'),
  )
  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)

  console.log(`VALUE_MAPPING_DATASET_ID=${datasetId}`)
  console.log('浏览器实跑通过：上传 CSV、预览并应用取值统一，下载文件内容正确。')
} finally {
  await browser?.close()
  await rm(downloadDirectory, { recursive: true, force: true })
}
