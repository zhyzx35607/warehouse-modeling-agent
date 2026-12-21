import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'

const require = createRequire(new URL('../dashboard/package.json', import.meta.url))
const { chromium } = require('playwright')

const [baseUrl, screenshotDirectory, phase, ...phaseArguments] = process.argv.slice(2)
assert.ok(
  baseUrl && screenshotDirectory && ['empty', 'insufficient', 'single', 'compare'].includes(phase),
  '用法：node scripts/smoke_model_version_compare_browser.mjs <看板地址> <截图目录> <empty|insufficient|single|compare> [版本参数...]',
)
if (phase === 'empty') assert.equal(phaseArguments.length, 0)
if (phase === 'insufficient') assert.equal(phaseArguments.length, 1)
if (phase === 'single') assert.equal(phaseArguments.length, 1)
if (phase === 'compare') assert.equal(phaseArguments.length, 3)

const browser = await chromium.launch({ headless: true })
let page
const pageErrors = []
const consoleErrors = []
const failedResponses = []
const apiRequests = []
const forbiddenApiRequest = /\/api\/demo\/v2\/(?:compile|execute|query-preview)(?:\/|$)/
const normalizeSqlDiffLines = lines => new Set(lines.map(line => line.replace(/^[+-]\s*/, '')))

function assertSafeApiRequests() {
  assert.equal(
    apiRequests.some(request => forbiddenApiRequest.test(request.path)),
    false,
    `不得编译、执行或查询：${JSON.stringify(apiRequests)}`,
  )
}

try {
  const context = await browser.newContext({
    acceptDownloads: true,
    viewport: { width: 1440, height: 1000 },
  })
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: baseUrl })
  page = await context.newPage()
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
  if (phase === 'empty') {
    const versionsPromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/model-versions') && response.request().method() === 'GET',
    )
    await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
    const versionsResponse = await versionsPromise
    assert.equal(versionsResponse.status(), 200)
    assert.deepEqual(await versionsResponse.json(), { versions: [] })
    await diffPanel.getByText('暂无模型版本。编译模型后会自动记录一个版本。', { exact: true }).waitFor()
    assert.equal(await page.getByLabel('变更前版本（左侧）').isDisabled(), true)
    assert.equal(await page.getByLabel('变更后版本（右侧）').isDisabled(), true)
    assert.equal(await diffPanel.getByRole('button', { name: '比较模型版本' }).isDisabled(), true)
    const screenshot = join(screenshotDirectory, 'model-version-compare-empty.png')
    await diffPanel.screenshot({ path: screenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_EMPTY=${screenshot}`)
    assert.equal(apiRequests.some(request => request.path.includes('/model-diff')), false, apiRequests)
  } else if (phase === 'insufficient') {
    const [versionId] = phaseArguments
    const versionsPromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/model-versions') && response.request().method() === 'GET',
    )
    await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
    const versionsResponse = await versionsPromise
    assert.equal(versionsResponse.status(), 200)
    const versions = await versionsResponse.json()
    assert.deepEqual(versions.versions.map(version => version.id), [versionId])
    await diffPanel.getByText('目前只有一个已保存版本，请先保存另一版本再比较。', { exact: true }).waitFor()
    const beforeSelect = page.getByLabel('变更前版本（左侧）')
    const afterSelect = page.getByLabel('变更后版本（右侧）')
    assert.equal(await beforeSelect.isEnabled(), true)
    assert.equal(await afterSelect.isEnabled(), true)
    assert.equal(await diffPanel.getByRole('button', { name: '比较模型版本' }).isDisabled(), true)
    assert.equal(await diffPanel.getByRole('button', { name: '比较 SQL' }).isDisabled(), true)
    assert.equal(apiRequests.some(request => request.path.includes('/model-diff')), false, apiRequests)
    assert.equal(apiRequests.some(request => request.path.endsWith('/preview')), false, apiRequests)
    const screenshot = join(screenshotDirectory, 'model-version-compare-insufficient.png')
    await diffPanel.screenshot({ path: screenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_INSUFFICIENT=${screenshot}`)
  } else if (phase === 'single') {
    const [versionId] = phaseArguments
    const versionPath = `/api/demo/v2/model-versions/${versionId}`
    const versionResponsePromise = page.waitForResponse(response =>
      new URL(response.url()).pathname === versionPath && response.request().method() === 'GET',
    )
    await page.goto(
      `${baseUrl}/studio?version=${encodeURIComponent(versionId)}&model=ods_records`,
      { waitUntil: 'networkidle' },
    )
    const versionResponse = await versionResponsePromise
    assert.equal(versionResponse.status(), 200)
    const savedVersion = await versionResponse.json()
    const blueprint = savedVersion.blueprint || savedVersion.version?.blueprint
    assert.ok(blueprint && Array.isArray(blueprint.tables), '版本详情应包含已保存蓝图')
    const modelName = 'ods_records'
    assert.ok(blueprint.tables.some(table => table.name === modelName), `已保存蓝图应包含 ${modelName}`)

    const panel = page.getByTestId('saved-model-dependencies-panel')
    const versionSelector = panel.getByRole('combobox', { name: /^模型版本/ })
    await versionSelector.waitFor({ state: 'visible' })
    assert.equal(await versionSelector.inputValue(), versionId, 'URL 应选中唯一已保存版本')
    const modelButton = panel.getByTestId('saved-model-dependency-model')
      .and(panel.getByRole('button', { name: modelName, exact: true }))
    await modelButton.waitFor({ state: 'visible' })
    assert.equal(await modelButton.getAttribute('aria-pressed'), 'true', 'URL 应打开指定模型详情')

    const sqlPreview = panel.getByTestId('saved-model-sql-preview')
    await sqlPreview.waitFor({ state: 'visible' })
    await sqlPreview.getByText('尚未生成 SQL 预览。选择方言后点击“预览 SQL（不执行）”。', { exact: true }).waitFor()
    const previewButton = sqlPreview.getByRole('button', { name: '预览 SQL（不执行）' })
    const copyButton = sqlPreview.getByRole('button', { name: '复制 SQL' })
    assert.equal(await previewButton.isEnabled(), true)
    assert.equal(await copyButton.isDisabled(), true)

    const previewResponsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/preview') && response.request().method() === 'POST',
    )
    await previewButton.click()
    const previewResponse = await previewResponsePromise
    assert.equal(previewResponse.status(), 200)
    assert.deepEqual(previewResponse.request().postDataJSON(), {
      blueprint,
      model_name: modelName,
      dialect: 'sqlite',
    })
    const previewResult = await previewResponse.json()
    assert.deepEqual(Object.keys(previewResult).sort(), ['dialect', 'model_name', 'sql'])
    assert.equal(previewResult.dialect, 'sqlite')
    assert.equal(previewResult.model_name, modelName)
    assert.equal(typeof previewResult.sql, 'string')
    assert.ok(previewResult.sql.trim())
    assert.equal(await sqlPreview.locator('pre code').textContent(), previewResult.sql)
    assert.equal(await copyButton.isEnabled(), true)

    await copyButton.click()
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), previewResult.sql)
    assert.equal(await sqlPreview.getByRole('status').filter({ hasText: 'SQL 已复制。' }).textContent(), 'SQL 已复制。')

    const downloadPromise = page.waitForEvent('download')
    await sqlPreview.getByTestId('saved-model-sql-download').click()
    const download = await downloadPromise
    assert.equal(download.suggestedFilename(), `${modelName}-v${versionId}-sqlite.sql`)
    const sqlDownloadPath = join(screenshotDirectory, 'saved-model.sql')
    await download.saveAs(sqlDownloadPath)
    assert.equal(await readFile(sqlDownloadPath, 'utf8'), previewResult.sql)

    assert.equal(apiRequests.filter(request => request.method === 'POST' && request.path === '/api/demo/v2/preview').length, 1, apiRequests)
    assert.ok(apiRequests.some(request => request.method === 'GET' && request.path === versionPath), apiRequests)
    const screenshot = join(screenshotDirectory, 'model-version-compare-single-saved-model-sql.png')
    await sqlPreview.screenshot({ path: screenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_SINGLE_SAVED_MODEL_SQL=${screenshot}`)
    console.log('单版本浏览器校验通过：SQL 预览、复制与下载均匹配已保存模型。')
  } else {
    const [firstId, changedId, sortedId] = phaseArguments
    const versionsResponsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/demo/v2/model-versions') && response.request().method() === 'GET',
    )
    await page.goto(`${baseUrl}/studio`, { waitUntil: 'networkidle' })
    const beforeSelect = page.getByLabel('变更前版本（左侧）')
    const afterSelect = page.getByLabel('变更后版本（右侧）')
    await page.waitForFunction(ids => {
      const selects = [...document.querySelectorAll('.model-diff-controls select')]
      return selects.length === 2 && ids.every(id => selects[0].querySelector(`option[value="${id}"]`))
    }, [firstId, changedId, sortedId])

    const compare = page.getByRole('button', { name: '比较模型版本' })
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

    const versionsResponse = await versionsResponsePromise
    assert.equal(versionsResponse.status(), 200)
    const listedVersions = await versionsResponse.json()
    assert.deepEqual(new Set(listedVersions.versions.map(version => version.id)), new Set([firstId, changedId, sortedId]))
    const versionMetadata = new Map(listedVersions.versions.map(version => [version.id, version]))
    for (const selector of [beforeSelect, afterSelect]) {
      const options = await selector.locator('option').evaluateAll(elements =>
        elements.map(option => ({ value: option.value, label: option.textContent.trim() })),
      )
      for (const versionId of [firstId, changedId, sortedId]) {
        const version = versionMetadata.get(versionId)
        const option = options.find(item => item.value === versionId)
        assert.ok(option, `${versionId} 应在左右版本选择器中出现`)
        assert.ok(option.label.includes(versionId), `${versionId} 应可在选择器中辨认`)
        assert.ok(option.label.includes(`${version.table_count} 表 / ${version.field_count} 字段`), option.label)
        if (version.created_at) {
          const created = String(version.created_at).replace('T', ' ').replace('Z', ' UTC')
          assert.ok(option.label.includes(created), option.label)
        }
      }
    }

    const forward = await compareVersions(firstId, changedId)
    assert.equal(await beforeSelect.inputValue(), firstId, '左侧应为变更前版本')
    assert.equal(await afterSelect.inputValue(), changedId, '右侧应为变更后版本')
    await assertSummary([5, 6, 1, 12])
    await assertDefinitions(forward)
    await writeFile(join(screenshotDirectory, 'forward-api.json'), `${JSON.stringify(forward, null, 2)}\n`)
    await writeFile(join(screenshotDirectory, 'forward-page.txt'), await diffPanel.innerText())
    const removedTable = forward.diff.tables.find(item => item.name === 'dim_records')
    assert.deepEqual(removedTable.before.columns.map(column => column.name), ['id', 'amount', 'category'])
    const amountChange = forward.diff.fields.find(item => item.table === 'ods_records' && item.name === 'amount')
    assert.equal(amountChange.before.type, 'integer')
    assert.equal(amountChange.after.type, 'text')
    const renamedOldField = forward.diff.fields.find(item => item.table === 'ods_records' && item.name === 'category')
    const renamedNewField = forward.diff.fields.find(item => item.table === 'ods_records' && item.name === 'segment')
    assert.equal(renamedOldField.change, 'removed', '改名前字段必须按删除呈现')
    assert.deepEqual(renamedOldField.before, { name: 'category', type: 'text', max_length: 5 })
    assert.equal(renamedNewField.change, 'added', '改名后字段必须按新增呈现')
    assert.deepEqual(renamedNewField.after, {
      name: 'segment', type: 'text', max_length: 5, source_column: 'category',
    })
    const addedAuditFields = forward.diff.fields.filter(item => item.table === 'dim_records_audit')
    assert.deepEqual(
      new Set(addedAuditFields.map(item => item.name)),
      new Set(['id', 'amount', 'segment']),
      '新增审计模型的字段应完整进入差异报告',
    )
    for (const field of addedAuditFields) {
      assert.equal(field.change, 'added')
      assert.equal(field.after.type, field.name === 'id' ? 'integer' : 'text')
    }
    assert.deepEqual(forward.diff.relationships[0].before, {
      source_table: 'ods_records', source_columns: ['id'], target_table: 'dim_records', target_columns: ['id'],
    })
    const forwardScreenshot = join(screenshotDirectory, 'model-version-compare-forward.png')
    await diffPanel.screenshot({ path: forwardScreenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_FORWARD=${forwardScreenshot}`)

    const sqlModel = diffPanel.getByLabel('SQL 模型')
    await sqlModel.waitFor({ state: 'visible' })
    await sqlModel.selectOption('ods_records')
    const sqlCompare = diffPanel.getByRole('button', { name: '比较 SQL' })
    assert.equal(await sqlCompare.isEnabled(), true)
    const forwardSqlResponses = []
    const forwardSqlResponsePromise = page.waitForResponse(response => {
      if (!response.url().endsWith('/api/demo/v2/preview') || response.request().method() !== 'POST') return false
      forwardSqlResponses.push(response)
      return forwardSqlResponses.length === 2
    })
    await sqlCompare.click()
    await forwardSqlResponsePromise
    await diffPanel.getByRole('heading', { name: 'ods_records · SQLite SQL 差异' }).waitFor()
    const sqlLineDiff = diffPanel.locator('[aria-label="SQL 按行差异"]')
    await sqlLineDiff.waitFor()
    const forwardAddedLines = await sqlLineDiff.locator('.sql-diff-line-added').allTextContents()
    const forwardRemovedLines = await sqlLineDiff.locator('.sql-diff-line-removed').allTextContents()
    assert.ok(forwardAddedLines.length > 0, '正向 SQL 差异应包含新增行')
    assert.ok(forwardRemovedLines.length > 0, '正向 SQL 差异应包含删除行')
    assert.ok(forwardAddedLines.some(line => line.includes('TEXT')), forwardAddedLines)
    assert.ok(forwardRemovedLines.some(line => line.includes('INTEGER')), forwardRemovedLines)
    assert.ok(forwardAddedLines.some(line => line.includes('segment')), forwardAddedLines)
    assert.ok(forwardRemovedLines.some(line => line.includes('category')), forwardRemovedLines)
    const forwardSqlScreenshot = join(screenshotDirectory, 'model-version-compare-forward-sql.png')
    await diffPanel.screenshot({ path: forwardSqlScreenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_FORWARD_SQL=${forwardSqlScreenshot}`)

    const renamedFieldScreenshot = join(screenshotDirectory, 'model-version-compare-renamed-field.png')
    await groups.nth(1).screenshot({ path: renamedFieldScreenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_RENAMED_FIELD=${renamedFieldScreenshot}`)

    const downloadPromise = page.waitForEvent('download')
    await downloadLink.click()
    const download = await downloadPromise
    const downloadUrl = new URL(download.url())
    assert.equal(download.suggestedFilename(), 'model-diff.json')
    assert.equal(downloadUrl.origin, baseUrl)
    assert.equal(downloadUrl.pathname, `/api/demo/v2/model-diff/${encodeURIComponent(firstId)}/${encodeURIComponent(changedId)}.json`)
    const jsonDownloadPath = join(screenshotDirectory, 'model-diff.json')
    await download.saveAs(jsonDownloadPath)
    assert.deepEqual(JSON.parse(await readFile(jsonDownloadPath, 'utf8')), forward)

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
    assert.equal(await beforeSelect.inputValue(), changedId, '反向比较左侧应为变更版')
    assert.equal(await afterSelect.inputValue(), firstId, '反向比较右侧应为原版')
    await assertSummary([6, 5, 1, 12])
    await assertDefinitions(reverse)
    await writeFile(join(screenshotDirectory, 'reverse-api.json'), `${JSON.stringify(reverse, null, 2)}\n`)
    await writeFile(join(screenshotDirectory, 'reverse-page.txt'), await diffPanel.innerText())
    const reverseAmountChange = reverse.diff.fields.find(item => item.table === 'ods_records' && item.name === 'amount')
    assert.equal(reverseAmountChange.before.type, 'text')
    assert.equal(reverseAmountChange.after.type, 'integer')
    const reverseRenamedOldField = reverse.diff.fields.find(item => item.table === 'ods_records' && item.name === 'segment')
    const reverseRenamedNewField = reverse.diff.fields.find(item => item.table === 'ods_records' && item.name === 'category')
    assert.equal(reverseRenamedOldField.change, 'removed')
    assert.deepEqual(reverseRenamedOldField.before, {
      name: 'segment', type: 'text', max_length: 5, source_column: 'category',
    })
    assert.equal(reverseRenamedNewField.change, 'added')
    assert.deepEqual(reverseRenamedNewField.after, { name: 'category', type: 'text', max_length: 5 })
    const reverseScreenshot = join(screenshotDirectory, 'model-version-compare-reverse.png')
    await diffPanel.screenshot({ path: reverseScreenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_REVERSE=${reverseScreenshot}`)

    const reverseSqlResponses = []
    const reverseSqlResponsePromise = page.waitForResponse(response => {
      if (!response.url().endsWith('/api/demo/v2/preview') || response.request().method() !== 'POST') return false
      reverseSqlResponses.push(response)
      return reverseSqlResponses.length === 2
    })
    await sqlCompare.click()
    await reverseSqlResponsePromise
    assert.deepEqual(
      reverseSqlResponses.map(response => response.status()),
      [200, 200],
      '反向 SQL 比较必须成功生成两个版本的预览',
    )
    await sqlLineDiff.waitFor()
    const reverseAddedLines = await sqlLineDiff.locator('.sql-diff-line-added').allTextContents()
    const reverseRemovedLines = await sqlLineDiff.locator('.sql-diff-line-removed').allTextContents()
    assert.ok(reverseAddedLines.length > 0, '反向 SQL 差异应包含新增行')
    assert.ok(reverseRemovedLines.length > 0, '反向 SQL 差异应包含删除行')
    assert.deepEqual(normalizeSqlDiffLines(reverseAddedLines), normalizeSqlDiffLines(forwardRemovedLines))
    assert.deepEqual(normalizeSqlDiffLines(reverseRemovedLines), normalizeSqlDiffLines(forwardAddedLines))
    await writeFile(join(screenshotDirectory, 'sql-line-diff.json'), `${JSON.stringify({
      forward: { added: forwardAddedLines, removed: forwardRemovedLines },
      reverse: { added: reverseAddedLines, removed: reverseRemovedLines },
    }, null, 2)}\n`)

    const sortedOnly = await compareVersions(changedId, sortedId)
    await assertSummary([0, 0, 0, 0])
    assert.equal(await index.count(), 0, '零差异时不显示空定位索引')
    assert.equal(await groups.count(), 3)
    for (const group of await groups.all()) {
      assert.match(await group.innerText(), /没有差异。/)
      assert.equal(await group.locator('.diff-item').count(), 0)
    }
    await sqlCompare.click()
    await diffPanel.getByText('无 SQL 差异。', { exact: true }).waitFor()
    await diffPanel.getByText('两个版本无变化。', { exact: true }).waitFor()
    assert.equal(await diffPanel.locator('[aria-label="SQL 按行差异"]').count(), 0)
    await writeFile(join(screenshotDirectory, 'sorted-only-api.json'), `${JSON.stringify(sortedOnly, null, 2)}\n`)
    await writeFile(join(screenshotDirectory, 'sorted-only-page.txt'), await diffPanel.innerText())
    const sortedScreenshot = join(screenshotDirectory, 'model-version-compare-sorted-only.png')
    await diffPanel.screenshot({ path: sortedScreenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_SORTED_ONLY=${sortedScreenshot}`)

    await beforeSelect.selectOption(firstId)
    await afterSelect.selectOption(firstId)
    assert.equal(await beforeSelect.inputValue(), firstId)
    assert.equal(await afterSelect.inputValue(), firstId)
    assert.equal(await compare.isEnabled(), false)
    assert.equal(await diffPanel.getByRole('alert').textContent(), '左右版本必须不同。')
    assert.equal(await summary.count(), 0)
    assert.equal(await downloadLink.count(), 0)
    const sameVersionScreenshot = join(screenshotDirectory, 'model-version-compare-same-version.png')
    await diffPanel.screenshot({ path: sameVersionScreenshot })
    console.log(`MODEL_VERSION_COMPARE_SCREENSHOT_SAME_VERSION=${sameVersionScreenshot}`)

    assert.equal(apiRequests.filter(request => request.method === 'POST' && request.path === '/api/demo/v2/model-diff').length, 3, apiRequests)
  }

  assertSafeApiRequests()
  assert.deepEqual(pageErrors, [], `看板页面发生脚本错误：${pageErrors.join('；')}`)
  assert.deepEqual(consoleErrors, [], `看板页面发生 console.error：${consoleErrors.join('；')}`)
  assert.deepEqual(failedResponses, [], `看板请求发生 HTTP 5xx：${failedResponses.join('；')}`)
  await writeFile(join(screenshotDirectory, `verification-${phase}.json`), `${JSON.stringify({
    phase,
    versionIds: phaseArguments,
    chromium: browser.version(),
    apiRequests,
    pageErrors,
    consoleErrors,
    failedResponses,
    forbiddenApiRequests: apiRequests.filter(request => forbiddenApiRequest.test(request.path)),
    passed: true,
  }, null, 2)}\n`)
  console.log(`CHROMIUM_VERSION=${browser.version()}`)
  console.log(`MODEL_VERSION_COMPARE_API_REQUESTS_${phase.toUpperCase()}=${JSON.stringify(apiRequests)}`)
  console.log(`浏览器 ${phase} 阶段通过；编译/执行/查询请求、页面错误、console.error 和 HTTP 5xx 均为 0。`)
} catch (error) {
  if (page) {
    const failureScreenshot = join(screenshotDirectory, `model-version-compare-${phase}-failure.png`)
    try {
      await page.locator('section[aria-labelledby="model-diff-title"]').screenshot({ path: failureScreenshot })
      console.error(`MODEL_VERSION_COMPARE_SCREENSHOT_FAILURE=${failureScreenshot}`)
    } catch (screenshotError) {
      console.error(`模型版本比较失败截图无法保存：${screenshotError.message}`)
    }
  }
  throw error
} finally {
  await browser.close()
}
