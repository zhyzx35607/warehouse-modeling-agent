import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, versionId, failedModel, emptyModel] = process.argv.slice(2)
assert.ok(baseUrl && versionId && failedModel && emptyModel, '缺少看板地址、版本或模型参数')

const browser = await chromium.launch({ headless: true })
const pageErrors = []
const consoleErrors = []
const failedResponses = []

try {
  const page = await browser.newPage()
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) failedResponses.push(`${response.status()} ${response.url()}`)
  })

  await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
  const panel = page.getByTestId('saved-model-dependencies-panel')
  const versionSelect = panel.getByLabel('模型版本')
  await page.waitForFunction(id => [...document.querySelectorAll(
    '[data-testid="saved-model-dependencies-panel"] select option',
  )].some(option => option.value === id), versionId)
  await versionSelect.selectOption(versionId)

  async function selectModel(model) {
    const button = panel.getByLabel('已保存模型列表').getByRole('button', { name: model, exact: true })
    await button.waitFor()
    const responsePromise = page.waitForResponse(response => (
      response.url().endsWith(
        `/api/demo/v2/model-versions/${versionId}/models/${encodeURIComponent(model)}/test-results`,
      ) && response.request().method() === 'GET'
    ))
    await button.click()
    const response = await responsePromise
    assert.equal(response.status(), 200)
    return response.json()
  }

  const empty = await selectModel(emptyModel)
  assert.deepEqual(empty.test_results, [])
  await panel.getByTestId('saved-model-test-results-empty').getByText(
    '此模型暂无测试结果。', { exact: true },
  ).waitFor()

  const failed = await selectModel(failedModel)
  assert.equal(failed.test_results[0].status, 'failed')
  const result = panel.getByTestId('saved-model-test-results')
  await result.getByText(`名称：${failed.test_results[0].name}`, { exact: true }).waitFor()
  await result.getByText('状态：失败', { exact: true }).waitFor()
  await result.getByText(`失败说明：${failed.test_results[0].failure_reason}`, { exact: true }).waitFor()
  await result.getByText(`执行时间：${failed.test_results[0].executed_at}`, { exact: true }).waitFor()

  assert.deepEqual(pageErrors, [], `页面脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `HTTP 5xx：${failedResponses.join('；')}`)
  console.log('浏览器验证通过：已编码模型失败记录、模型空结果及页面无错误。')
} finally {
  await browser.close()
}
