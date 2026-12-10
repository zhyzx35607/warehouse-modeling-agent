import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrlArgument, csvPathArgument, outputDirectoryArgument] = process.argv.slice(2)
assert.ok(
  baseUrlArgument && csvPathArgument && outputDirectoryArgument,
  '用法：node scripts/smoke_column_split_merge_browser.mjs <看板地址> <CSV 文件> <临时目录>',
)

const baseUrl = baseUrlArgument.replace(/\/$/, '')
const csvPath = path.resolve(csvPathArgument)
const outputDirectory = path.resolve(outputDirectoryArgument)
const downloadDirectory = await mkdtemp(path.join(outputDirectory, 'browser-download-'))
let browser

try {
  browser = await chromium.launch({ headless: true, timeout: 30000 })
  const page = await browser.newPage({ acceptDownloads: true })
  const pageErrors = []
  const consoleErrors = []
  const failedRequests = []
  const badResponses = []
  page.setDefaultTimeout(15000)
  page.setDefaultNavigationTimeout(30000)
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
  page.on('requestfailed', request => failedRequests.push(`${request.method()} ${request.url()}: ${request.failure()?.errorText ?? 'failed'}`))
  page.on('response', response => { if (response.status() >= 400) badResponses.push(`${response.status()} ${response.url()}`) })

  const navigation = await page.goto(`${baseUrl}/join-datasets`)
  assert.equal(navigation?.status(), 200, '看板页面未能正常打开')
  await page.getByLabel('导入 CSV 数据表').setInputFiles(csvPath)

  const datasetSelector = page.locator('.quality-picker select')
  const previewTable = page.locator('.quality-panel .quality-table').last()
  try {
    await previewTable.getByRole('button', { name: '查看字段 规格 的数据画像' }).waitFor()
  } catch (error) {
    console.error('页面诊断：', JSON.stringify({
      url: page.url(),
      title: await page.title(),
      body: (await page.locator('body').innerText()).slice(0, 5000),
      pageErrors,
      consoleErrors,
      failedRequests,
      badResponses,
    }, null, 2))
    throw error
  }
  const datasetId = await datasetSelector.inputValue()
  assert.ok(datasetId, '上传 CSV 后没有自动选择数据表')

  const operations = page.locator('.column-operation-controls')
  await page.getByRole('button', { name: '查看字段 规格 的数据画像' }).click()
  const profile = page.locator('.column-profile')
  await profile.getByRole('heading', { name: '字段画像 · 规格' }).waitFor()

  await operations.getByLabel('字段操作').selectOption('split')
  await operations.getByLabel('来源字段').selectOption({ label: '规格' })
  await operations.getByLabel('分隔符').fill('，')
  await operations.getByLabel('拆分列数').fill('3')
  await operations.getByLabel('拆分列数').press('Tab')
  await operations.getByLabel('拆分结果字段 1').fill('材质')
  await operations.getByLabel('拆分结果字段 2').fill('尺码')
  await operations.getByLabel('拆分结果字段 3').fill('规格其他')
  await operations.getByRole('button', { name: '预览字段结果' }).click()

  const operationPreview = operations.locator('.column-operation-preview')
  await operationPreview.waitFor()
  assert.match(await operationPreview.locator('.operation-stats').innerText(), /2 行少于指定列数并已补空，1 行有多余内容并已保留在末列/)
  const splitPreview = await operationPreview.locator('table').nth(1).locator('tbody tr').evaluateAll(rows =>
    rows.map(row => [...row.cells].map(cell => cell.innerText.trim())),
  )
  assert.deepEqual(splitPreview, [
    ['1', '棉麻，M，蓝', '棉麻', 'M', '蓝', '林', '小雨', '上海', 'A1'],
    ['2', '羊毛，L', '羊毛', 'L', '', '林', '', '北京', 'A2'],
    ['3', '灯芯绒，均码，藏青，修身', '灯芯绒', '均码', '藏青，修身', '张', '三', '杭州', 'A3'],
    ['4', '', '', '', '', '李', '雷', '', 'A4'],
  ])

  await operationPreview.getByRole('button', { name: '确认并应用到数据表' }).click()
  await operations.getByRole('status').filter({ hasText: '字段操作已应用。当前数据表、图表、筛选和 CSV 下载将使用更新后的数据。' }).waitFor()
  await page.getByRole('button', { name: '查看字段 材质 的数据画像' }).waitFor()
  await profile.getByRole('button', { name: '在筛选中使用此字段' }).click()
  const queryField = page.locator('.query-condition select').first()
  await page.waitForFunction(() => document.querySelector('.query-condition select')?.value === '材质')
  assert.equal(await queryField.inputValue(), '材质', '新拆分字段没有进入现有筛选字段选择器')

  await page.getByRole('button', { name: '查看字段 姓 的数据画像' }).click()
  await profile.getByRole('heading', { name: '字段画像 · 姓' }).waitFor()
  await operations.getByLabel('字段操作').selectOption('merge')
  await operations.getByRole('checkbox', { name: '名', exact: true }).check()
  await operations.getByRole('checkbox', { name: '姓', exact: true }).check()
  const mergeOrder = operations.locator('.merge-column-order ol[aria-label="拼接字段顺序"] li span')
  assert.deepEqual(await mergeOrder.allTextContents(), ['名', '姓'])
  await operations.getByRole('button', { name: '将字段 名 下移' }).click()
  assert.deepEqual(await mergeOrder.allTextContents(), ['姓', '名'])
  await operations.getByLabel('连接文字').fill(' ')
  await operations.getByLabel('新字段名称').fill('姓名')
  assert.equal(await operations.getByLabel('跳过空字段').isChecked(), true)
  await operations.getByRole('button', { name: '预览字段结果' }).click()

  await operationPreview.waitFor()
  const mergePreview = await operationPreview.locator('table').nth(1).locator('tbody tr').evaluateAll(rows =>
    rows.map(row => [...row.cells].map(cell => cell.innerText.trim())),
  )
  assert.deepEqual(mergePreview, [
    ['1', '棉麻，M，蓝', '棉麻', 'M', '蓝', '林', '林 小雨', '小雨', '上海', 'A1'],
    ['2', '羊毛，L', '羊毛', 'L', '', '林', '林', '', '北京', 'A2'],
    ['3', '灯芯绒，均码，藏青，修身', '灯芯绒', '均码', '藏青，修身', '张', '张 三', '三', '杭州', 'A3'],
    ['4', '', '', '', '', '李', '李 雷', '雷', '', 'A4'],
  ])

  await operationPreview.getByRole('button', { name: '确认并应用到数据表' }).click()
  await operations.getByRole('status').filter({ hasText: '字段操作已应用。当前数据表、图表、筛选和 CSV 下载将使用更新后的数据。' }).waitFor()
  await page.getByRole('button', { name: '查看字段 姓名 的数据画像' }).waitFor()
  await page.getByRole('button', { name: '查看字段 姓名 的数据画像' }).click()
  await profile.getByRole('heading', { name: '字段画像 · 姓名' }).waitFor()
  await profile.getByRole('button', { name: '在筛选中使用此字段' }).click()
  await page.waitForFunction(() => document.querySelector('.query-condition select')?.value === '姓名')
  assert.equal(await queryField.inputValue(), '姓名', '新拼接字段没有进入现有筛选字段选择器')

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: '下载当前 CSV' }).click(),
  ])
  assert.equal(download.suggestedFilename(), '中文规格.csv')
  const downloadedPath = path.join(downloadDirectory, download.suggestedFilename())
  await download.saveAs(downloadedPath)
  const downloadedCsv = (await readFile(downloadedPath, 'utf8'))
    .replace(/^\uFEFF/, '')
    .replace(/\r\n/g, '\n')
    .trimEnd()
  assert.equal(
    downloadedCsv,
    [
      '规格,材质,尺码,规格其他,姓,姓名,名,城市,编号',
      '棉麻，M，蓝,棉麻,M,蓝,林,林 小雨,小雨,上海,A1',
      '羊毛，L,羊毛,L,,林,林,,北京,A2',
      '灯芯绒，均码，藏青，修身,灯芯绒,均码,藏青，修身,张,张 三,三,杭州,A3',
      ',,,,李,李 雷,雷,,A4',
    ].join('\n'),
  )
  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)

  console.log(`COLUMN_SPLIT_MERGE_DATASET_ID=${datasetId}`)
  console.log('浏览器实跑通过：上传含中文分隔符、不等长内容和空值的 CSV，拆列、拼接、筛选字段选择、应用和下载结果均正确。')
} finally {
  await browser?.close()
  await rm(downloadDirectory, { recursive: true, force: true })
}
