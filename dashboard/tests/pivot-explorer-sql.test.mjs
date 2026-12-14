import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'

const source = readFileSync(new URL('../src/views/PivotExplorer.vue', import.meta.url), 'utf8')
const template = source.slice(source.indexOf('<template>') + '<template>'.length, source.indexOf('<script setup>'))
const script = source.split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')

function buttonAction(label) {
  const button = [...template.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)]
    .find(([, , content]) => content.includes(label))
  assert.ok(button, `页面应提供“${label}”按钮`)
  const expression = button[1].match(/@click="([^"]+)"/)?.[1]
  const action = expression?.match(/^([\w$]+)(?:\(\))?$/)?.[1]
  assert.ok(action, `“${label}”按钮应绑定直接操作`)
  return action
}

function setup(includeActions = false) {
  const requests = []
  const copied = []
  const downloads = []
  let downloadedBlob
  const actions = includeActions
    ? ['复制 SQL', '下载 SQL'].map(buttonAction)
    : []
  const context = vm.createContext({
    ref: value => ({value}),
    reactive: value => value,
    computed: getter => ({get value() { return getter() }}),
    onMounted() {},
    watch() {},
    useRoute: () => ({query: {}}),
    useRouter: () => ({}),
    fetch: async (url, options = {}) => {
      requests.push({url, options})
      return {ok: true, json: async () => ({sql: 'SELECT region, SUM(sales) FROM orders GROUP BY region', columns: [], rows: []})}
    },
    navigator: {clipboard: {writeText: async value => copied.push(value)}},
    document: {
      body: {append() {}},
      createElement: () => ({
        click() { downloads.push({href: this.href, filename: this.download}) },
        remove() {},
      }),
    },
    URL: {
      createObjectURL: blob => { downloadedBlob = blob; return 'blob:sql' },
      revokeObjectURL() {},
    },
    window: {setTimeout() {}},
    Blob,
  })
  vm.runInContext(`${script}\nglobalThis.subject = {
    datasetId, definition, result, resultSql, hasSql, sortedRows, runPivot,
    ${actions.map(action => `${action},`).join('\n    ')}
  }`, context)
  return {...context.subject, actions, requests, copied, downloads, get downloadedBlob() { return downloadedBlob }}
}

async function runEmptyPivot() {
  const ui = setup()
  ui.datasetId.value = 'dataset-1'
  ui.definition.row = 'region'
  ui.definition.measure = 'sales'
  await ui.runPivot()
  return ui
}

test('displays the SQL returned by a pivot query', async () => {
  const ui = await runEmptyPivot()

  assert.match(template, /section[^>]*aria-label="本次查询 SQL"[\s\S]*?<code>\{\{\s*resultSql\s*\}\}<\/code>/)
  assert.equal(ui.requests[0].url, '/api/demo/pivot/query')
  assert.equal(ui.resultSql.value, 'SELECT region, SUM(sales) FROM orders GROUP BY region')
  assert.equal(ui.hasSql.value, true)
})

test('provides working copy and download SQL actions', async () => {
  const ui = setup(true)
  ui.datasetId.value = 'dataset-1'
  ui.definition.row = 'region'
  ui.definition.measure = 'sales'
  await ui.runPivot()

  await ui[ui.actions[0]]()
  ui[ui.actions[1]]()

  assert.deepEqual(ui.copied, ['SELECT region, SUM(sales) FROM orders GROUP BY region'])
  assert.equal(ui.downloads.length, 1)
  assert.match(ui.downloads[0].filename, /\.sql$/)
  assert.equal(await ui.downloadedBlob.text(), 'SELECT region, SUM(sales) FROM orders GROUP BY region')
})

test('explains an empty result while retaining the SQL preview', async () => {
  const ui = await runEmptyPivot()

  assert.equal(ui.sortedRows.value.length, 0)
  assert.match(template, /没有符合筛选条件的数据[；。][^<]*SQL[^<]*查看和下载/)
  assert.match(template, /v-if="hasSql"[^>]*class="sql-code"/)
})
