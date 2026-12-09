<template>
  <main class="join-page">
    <p class="eyebrow">仓库实验室 / 数据准备</p>
    <h1>关联数据表</h1>
    <p class="intro">导入订单表和客户表，选择一个或多个关联字段，检查匹配结果后下载完整 CSV 或可执行 SQL。</p>

    <section class="panel">
      <div class="section-heading">
        <div><h2>业务数据表</h2><p>上传 CSV，或载入订单示例；载入后会自动选择 tenant_id + customer_id 复合键。</p></div>
        <button class="secondary" :disabled="busy" @click="loadExamples">载入订单与客户示例</button>
      </div>
      <label class="file-picker">选择 CSV 文件
        <input type="file" accept=".csv,text/csv" multiple @change="uploadFiles" aria-label="导入 CSV 数据表">
      </label>
      <p v-if="uploading" class="hint" role="status">正在导入 {{ uploading }}…</p>
      <p v-if="datasets.length" class="hint">已有 {{ datasets.length }} 张数据表。</p>
    </section>

    <section class="panel">
      <h2>关联设置</h2>
      <div class="selection-grid">
        <label>左表
          <select v-model="leftId" @change="resetPreview">
            <option value="">选择数据表</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} 行</option>
          </select>
        </label>
        <label>右表
          <select v-model="rightId" @change="resetPreview">
            <option value="">选择数据表</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} 行</option>
          </select>
        </label>
        <label>关联方式
          <select v-model="joinType" @change="resetPreview"><option value="left">左连接</option><option value="inner">内连接</option></select>
        </label>
      </div>

      <div v-if="leftDataset && rightDataset" class="key-section">
        <div class="section-heading"><div><h3>关联字段</h3><p>每行是一组等值条件；全部字段都相同时才匹配。字段旁显示两侧样例值。</p></div><button class="text-button" :disabled="!canAddKey" @click="addKeyPair">添加字段</button></div>
        <div v-for="(pair, index) in keyPairs" :key="index" class="key-row">
          <label>左表字段
            <select v-model="pair.left" @change="resetPreview"><option value="">选择字段</option><option v-for="column in leftDataset.columns" :key="column" :value="column">{{ fieldLabel(leftId, column) }}</option></select>
          </label>
          <span class="equals">等于</span>
          <label>右表字段
            <select v-model="pair.right" @change="resetPreview"><option value="">选择字段</option><option v-for="column in rightDataset.columns" :key="column" :value="column">{{ fieldLabel(rightId, column) }}</option></select>
          </label>
          <button v-if="keyPairs.length > 1" class="remove-button" :aria-label="`删除第 ${index + 1} 组关联字段`" @click="removeKeyPair(index)">删除</button>
        </div>
      </div>

      <div v-if="leftDataset && rightDataset" class="output-fields">
        <div class="section-heading"><div><h3>输出字段</h3><p>默认保留两侧全部字段，可取消不需要的列；同名字段会自动加上左右表后缀。</p></div><button class="text-button" @click="selectAllFields">全选</button></div>
        <div class="field-columns">
          <fieldset><legend>左表 · {{ leftDataset.name }}</legend><label v-for="column in leftDataset.columns" :key="`left:${column}`" class="field-option"><input v-model="selectedOutputFields" type="checkbox" :value="fieldId('left', column)" @change="resetPreview"><span>{{ fieldLabel(leftId, column) }}</span></label></fieldset>
          <fieldset><legend>右表 · {{ rightDataset.name }}</legend><label v-for="column in rightDataset.columns" :key="`right:${column}`" class="field-option"><input v-model="selectedOutputFields" type="checkbox" :value="fieldId('right', column)" @change="resetPreview"><span>{{ fieldLabel(rightId, column) }}</span></label></fieldset>
        </div>
        <p class="hint">已选择 {{ selectedOutputFields.length }} 个输出字段。</p>
      </div>

      <details v-if="leftDataset && rightDataset" class="suffix-controls">
        <summary>同名字段后缀</summary>
        <div class="selection-grid">
          <label>左表后缀<input v-model="suffixes.left" @input="resetPreview" maxlength="20"></label>
          <label>右表后缀<input v-model="suffixes.right" @input="resetPreview" maxlength="20"></label>
        </div>
        <p class="hint">仅当两张表都包含同名字段时，才会添加后缀。</p>
      </details>

      <button class="primary" :disabled="busy || !canPreview || !selectedOutputFields.length" @click="previewJoin">{{ busy === 'preview' ? '正在计算预览…' : '预览关联结果' }}</button>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="preview">
      <section class="summary-grid" aria-label="关联数量统计">
        <article><span>输入行数</span><strong>{{ leftDataset.row_count }} + {{ rightDataset.row_count }}</strong><small>{{ leftDataset.name }} / {{ rightDataset.name }}</small></article>
        <article><span>匹配行数</span><strong>{{ preview.stats.matched_left_rows }} / {{ preview.stats.matched_right_rows }}</strong><small>{{ leftDataset.name }} / {{ rightDataset.name }}</small></article>
        <article><span>未匹配行数</span><strong>{{ preview.stats.unmatched_left_rows }} / {{ preview.stats.unmatched_right_rows }}</strong><small>{{ leftDataset.name }} / {{ rightDataset.name }}</small></article>
        <article><span>输出行数</span><strong>{{ preview.stats.output_row_count }}</strong><small>{{ preview.stats.left_duplicate_key_groups + preview.stats.right_duplicate_key_groups }} 组重复键</small></article>
      </section>

      <section class="panel unmatched-panel">
        <h2>未匹配数据</h2>
        <p>左连接会保留左表未匹配行；右表未匹配行不会进入左连接结果。示例显示原 CSV 行号和字段值。</p>
        <div class="example-columns">
          <div><h3>左表 · {{ preview.stats.unmatched_left_rows }} 行未匹配</h3><pre>{{ formatRows(preview.unmatched_left_examples || []) || '左表没有未匹配行。' }}</pre></div>
          <div><h3>右表 · {{ preview.stats.unmatched_right_rows }} 行未匹配</h3><pre>{{ formatRows(preview.unmatched_right_examples || []) || '右表没有未匹配行。' }}</pre></div>
        </div>
      </section>

      <section class="panel expansion-panel">
        <h2>重复键展开</h2>
        <p>{{ preview.stats.expanded_left_rows }} 行左表数据匹配到多行右表数据；重复匹配额外产生 {{ preview.stats.extra_output_rows_from_duplicates }} 行结果，共有 {{ preview.stats.many_to_many_key_groups }} 组多对多关联键。</p>
        <p class="hint">关联字段为空的记录视为未匹配：左表 {{ preview.stats.missing_left_key_rows }} 行，右表 {{ preview.stats.missing_right_key_rows }} 行。</p>
        <div v-if="preview.expansion_examples.length" class="expansion-list">
          <article v-for="(example, index) in preview.expansion_examples" :key="index" class="expansion-example">
            <h3>关联键：{{ keyLabel(example.key) }}</h3>
            <div class="example-columns">
              <div><h4>左表源行 · {{ example.left_count }}</h4><pre>{{ formatRows(example.left_rows) }}</pre></div>
              <div><h4>右表源行 · {{ example.right_count }}</h4><pre>{{ formatRows(example.right_rows) }}</pre></div>
            </div>
            <p>该关联键展开为 {{ example.output_row_count }} 行结果。</p>
            <details><summary>查看展开后的关联行</summary><pre class="joined-example-rows">{{ formatRows(example.joined_rows) }}</pre></details>
          </article>
        </div>
        <p v-else class="hint">当前关联字段没有产生一对多展开。</p>
      </section>

      <section class="panel preview-panel">
        <div class="section-heading"><div><h2>关联结果预览</h2><p>当前显示 {{ previewRows.length }} 行，共 {{ preview.stats.output_row_count }} 行；重复键对应的每组匹配都会展开为独立结果行。</p></div></div>
        <div class="table-scroll"><table>
          <thead><tr><th v-for="column in preview.columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in previewRows" :key="index"><td v-for="column in preview.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
        </table></div>
      </section>

      <section class="panel export-panel">
        <h2>导出结果</h2>
        <p>CSV 将包含全部 {{ preview.stats.output_row_count }} 行。可在这里实际执行生成的 SQL 并查看结果；也可下载 SQL 到 SQLite 使用。数据表名使用已导入 CSV 文件名（不含 .csv）。</p>
        <details><summary>查看可执行 SQL</summary><pre class="executed-sql">{{ preview.sql }}</pre></details>
        <label class="export-name">输出数据表名称<input v-model.trim="saveName" maxlength="100" placeholder="orders_customers_joined"></label>
        <div class="actions">
          <button class="secondary" :disabled="busy" @click="downloadCsv">{{ busy === 'csv' ? '正在生成 CSV…' : '下载完整合并 CSV' }}</button>
          <button class="secondary" :disabled="busy" @click="executeSql">{{ busy === 'execute' ? '正在执行 SQL…' : '执行 SQL 并查看结果' }}</button>
          <button class="primary" :disabled="busy" @click="downloadSql">{{ busy === 'sql' ? '正在生成 SQL…' : '下载可执行 SQL' }}</button>
          <button class="secondary" :disabled="busy || !saveName" @click="saveJoin">{{ busy === 'save' ? '正在保存…' : '保存到数据表' }}</button>
        </div>
        <p v-if="exportMessage" class="hint" role="status">{{ exportMessage }}</p>
      </section>

      <section v-if="execution" class="panel execution-panel">
        <div class="section-heading">
          <div><h2>SQL 实际执行结果</h2><p>已使用已导入 CSV 数据在服务端执行生成的 SQL。</p></div>
          <strong role="status">{{ execution.stats.output_row_count }} 行</strong>
        </div>
        <p v-if="execution.truncated" class="hint">下表显示前 {{ execution.rows.length }} 行；完整 {{ execution.stats.output_row_count }} 行可下载为 CSV。</p>
        <div class="table-scroll"><table>
          <thead><tr><th v-for="column in execution.columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in execution.rows" :key="index"><td v-for="column in execution.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
        </table></div>
        <details><summary>查看已执行 SQL</summary><pre class="executed-sql">{{ execution.sql }}</pre></details>
      </section>

      <section v-if="savedDataset" class="panel save-panel">
        <h2>已生成合并数据表</h2>
        <div v-if="savedDataset" class="saved-result" role="status">
          <p><strong>{{ savedDataset.name }}</strong> · {{ savedDataset.row_count }} 行 · {{ savedDataset.columns.length }} 列</p>
          <div class="actions">
            <a class="button secondary" :href="`/api/demo/join/datasets/${encodeURIComponent(savedDataset.id)}/csv`" :download="`${savedDataset.name}.csv`">下载合并 CSV</a>
            <button class="primary" @click="openModeling">在建模工作台中打开</button>
          </div>
        </div>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const datasets = ref([])
const leftId = ref('')
const rightId = ref('')
const joinType = ref('left')
const keyPairs = ref([{left: '', right: ''}])
const suffixes = reactive({left: '_left', right: '_right'})
const preview = ref(null)
const execution = ref(null)
const savedDataset = ref(null)
const saveName = ref('')
const busy = ref('')
const uploading = ref('')
const error = ref('')
const selectedOutputFields = ref([])
const exportMessage = ref('')
let resultVersion = 0

const leftDataset = computed(() => datasets.value.find(dataset => dataset.id === leftId.value))
const rightDataset = computed(() => datasets.value.find(dataset => dataset.id === rightId.value))
const previewRows = computed(() => preview.value?.preview_rows ?? preview.value?.rows ?? [])
const canAddKey = computed(() => keyPairs.value.every(pair => pair.left && pair.right))
const canPreview = computed(() => Boolean(
  leftDataset.value && rightDataset.value && leftId.value !== rightId.value &&
  keyPairs.value.length && keyPairs.value.every(pair => pair.left && pair.right) &&
  new Set(keyPairs.value.map(pair => pair.left)).size === keyPairs.value.length &&
  new Set(keyPairs.value.map(pair => pair.right)).size === keyPairs.value.length
))

watch(() => [route.query.left_id, route.query.right_id], async () => {
  await loadDatasets()
  const requestedLeft = typeof route.query.left_id === 'string' ? route.query.left_id : ''
  const requestedRight = typeof route.query.right_id === 'string' ? route.query.right_id : ''
  leftId.value = datasets.value.some(dataset => dataset.id === requestedLeft) ? requestedLeft : ''
  rightId.value = datasets.value.some(dataset => dataset.id === requestedRight) ? requestedRight : ''
}, {immediate: true})

watch([leftId, rightId], () => {
  keyPairs.value = [{
    left: leftDataset.value?.columns.find(column => rightDataset.value?.columns.includes(column)) || '',
    right: leftDataset.value?.columns.find(column => rightDataset.value?.columns.includes(column)) || '',
  }]
  saveName.value = leftDataset.value && rightDataset.value
    ? `${safeName(leftDataset.value.name)}_${safeName(rightDataset.value.name)}_joined`
    : ''
  selectedOutputFields.value = leftDataset.value && rightDataset.value
    ? [...leftDataset.value.columns.map(column => fieldId('left', column)), ...rightDataset.value.columns.map(column => fieldId('right', column))]
    : []
  resetPreview()
})

watch(joinType, resetPreview)

function safeName(value) {
  return value.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'dataset'
}

async function requestJson(path, options) {
  const response = await fetch(path, options)
  const result = await response.json().catch(() => null)
  if (!response.ok) throw new Error(result?.detail || `请求失败（HTTP ${response.status}）`)
  return result
}

function fieldId(side, column) {
  return `${side}::${column}`
}

function fieldLabel(datasetId, column) {
  const dataset = datasets.value.find(item => item.id === datasetId)
  const examples = (dataset?.sample_rows || []).map(row => row?.[column]).filter(value => value != null && String(value).trim() !== '')
  const sampleText = [...new Set(examples.map(value => String(value)))].slice(0, 3).join('、')
  return sampleText ? `${column}（示例：${sampleText}）` : column
}

function selectAllFields() {
  if (!leftDataset.value || !rightDataset.value) return
  selectedOutputFields.value = [
    ...leftDataset.value.columns.map(column => fieldId('left', column)),
    ...rightDataset.value.columns.map(column => fieldId('right', column)),
  ]
  resetPreview()
}

function outputColumns() {
  return selectedOutputFields.value.map(value => {
    const separator = value.indexOf('::')
    return {side: value.slice(0, separator), column: value.slice(separator + 2)}
  })
}

async function loadDatasets() {
  try {
    const result = await requestJson('/api/demo/join/datasets')
    datasets.value = result.datasets || []
  } catch (exception) {
    error.value = exception.message
  }
}

async function loadExamples() {
  error.value = ''
  busy.value = 'examples'
  try {
    const result = await requestJson('/api/demo/join/examples')
    await loadDatasets()
    leftId.value = result.customers.id
    rightId.value = result.orders.id
    await nextTick()
    keyPairs.value = [
      {left: 'tenant_id', right: 'tenant_id'},
      {left: 'customer_id', right: 'customer_id'},
    ]
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function uploadFiles(event) {
  const selected = [...event.target.files]
  event.target.value = ''
  if (!selected.length) return
  error.value = ''
  busy.value = 'upload'
  try {
    for (const file of selected) {
      if (!file.name.toLowerCase().endsWith('.csv')) throw new Error('只能导入 CSV 文件。')
      const csvText = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer())
      uploading.value = file.name
      await requestJson('/api/demo/join/datasets', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: file.name.replace(/\.csv$/i, ''), csv_text: csvText}),
      })
    }
    await loadDatasets()
  } catch (exception) {
    error.value = exception.message || 'CSV 文件导入失败。'
  } finally {
    busy.value = ''
    uploading.value = ''
  }
}

function resetPreview() {
  resultVersion++
  preview.value = null
  execution.value = null
  savedDataset.value = null
  error.value = ''
}

function addKeyPair() {
  keyPairs.value.push({left: '', right: ''})
  resetPreview()
}

function removeKeyPair(index) {
  keyPairs.value.splice(index, 1)
  resetPreview()
}

function requestPayload() {
  return {
    left_dataset_id: leftId.value,
    right_dataset_id: rightId.value,
    key_pairs: keyPairs.value.map(pair => ({...pair})),
    join_type: joinType.value,
    suffixes: {...suffixes},
    output_columns: outputColumns(),
  }
}

async function previewJoin() {
  if (!canPreview.value || busy.value) return
  const version = ++resultVersion
  busy.value = 'preview'
  error.value = ''
  exportMessage.value = ''
  savedDataset.value = null
  try {
    const result = await requestJson('/api/demo/join/preview', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestPayload()),
    })
    if (version === resultVersion) preview.value = result
  } catch (exception) {
    if (version === resultVersion) error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function executeSql() {
  if (!preview.value || busy.value) return
  const version = ++resultVersion
  const body = JSON.stringify(requestPayload())
  busy.value = 'execute'
  error.value = ''
  execution.value = null
  try {
    const result = await requestJson('/api/demo/join/execute', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body,
    })
    if (version === resultVersion) execution.value = result
  } catch (exception) {
    if (version === resultVersion) error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function saveJoin() {
  if (!preview.value || !saveName.value || busy.value) return
  busy.value = 'save'
  error.value = ''
  try {
    const result = await requestJson('/api/demo/join/save', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...requestPayload(), name: saveName.value}),
    })
    savedDataset.value = result.dataset
    await loadDatasets()
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function downloadFile(path, filename, mode) {
  if (!preview.value || busy.value) return
  busy.value = mode
  error.value = ''
  exportMessage.value = ''
  try {
    const response = await fetch(path, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestPayload()),
    })
    if (!response.ok) {
      const result = await response.json().catch(() => null)
      throw new Error(result?.detail || `导出失败（HTTP ${response.status}）`)
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    exportMessage.value = mode === 'csv' ? '合并 CSV 已开始下载。' : 'SQL 已开始下载，可复制到 SQLite 查询入口执行。'
  } catch (exception) {
    error.value = exception.message || '导出失败。'
  } finally {
    busy.value = ''
  }
}

function downloadCsv() {
  return downloadFile('/api/demo/join/export/csv', 'join-result.csv', 'csv')
}

function downloadSql() {
  return downloadFile('/api/demo/join/export/sql', 'join-result.sql', 'sql')
}

function openModeling() {
  if (savedDataset.value) router.push({path: '/studio', query: {dataset_id: savedDataset.value.id}})
}

function formatRows(rows) {
  return rows.map(source => {
    const rowNumber = source.row_number ?? [source.left_row_number, source.right_row_number].filter(value => value != null).join('/')
    const label = rowNumber ? `CSV 第 ${rowNumber} 行` : '关联结果行'
    return `${label}: ${JSON.stringify(source.values ?? source.row ?? source)}`
  }).join('\n')
}

function keyLabel(value) {
  return typeof value === 'object' ? Object.values(value).join(' · ') : String(value)
}
</script>

<style scoped>
.join-page{max-width:1240px;margin:40px auto;padding:0 24px 72px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:14px 0}
h2{font-size:21px;margin:0 0 12px}h3{font-size:16px;margin:10px 0}
.intro,.hint,.section-heading p,.preview-panel p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:22px 0}
.section-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}.section-heading p{margin:5px 0 12px}
.file-picker,.selection-grid label,.key-row label,.save-controls label{display:grid;gap:7px;font-size:13px;font-weight:600}
.file-picker{display:inline-grid;margin-top:14px}
.selection-grid{display:grid;grid-template-columns:repeat(3,minmax(160px,1fr));gap:14px;margin:18px 0}
select,input{min-width:0;padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit}
button,.button{padding:10px 15px;border:1px solid transparent;border-radius:8px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer;text-decoration:none;font:inherit;font-size:13px}
button:disabled{opacity:.5;cursor:default}.secondary{background:transparent;border-color:#789096;color:var(--color-text,#283848)}
.text-button{background:transparent;color:var(--color-accent,#087f8c);padding:4px}.key-section{margin:22px 0}.key-row{display:grid;grid-template-columns:minmax(160px,1fr) auto minmax(160px,1fr) auto;gap:12px;align-items:end;margin:12px 0}.equals{padding-bottom:10px;color:#65767b}
.remove-button{background:transparent;color:#a43b35;border-color:#c78e89}.suffix-controls{margin:18px 0}.suffix-controls summary{cursor:pointer;color:var(--color-accent,#087f8c);margin-bottom:8px}
.primary{background:var(--color-accent,#087f8c);color:#fff}.error{color:#b42318;margin:16px 0}.hint{font-size:13px}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:20px 0}.summary-grid article{border:1px solid #a6b4b8;border-radius:12px;padding:16px}.summary-grid span,.summary-grid small{display:block;color:#65767b;font-size:13px}.summary-grid strong{display:block;font-size:26px;margin:6px 0;font-variant-numeric:tabular-nums}
.expansion-example{border-top:1px solid #ccd4d6;padding:12px 0}.example-columns{display:grid;grid-template-columns:1fr 1fr;gap:14px}.example-columns h4{font-size:13px;margin:4px 0}.example-columns pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px;margin:0;font-size:12px}
.unmatched-panel .example-columns h3{font-size:14px}.unmatched-panel .example-columns pre,.joined-example-rows{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px;margin:0;font-size:12px}
.table-scroll{overflow:auto;margin-top:12px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:280px;overflow:hidden;text-overflow:ellipsis}
.executed-sql{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px}
.save-controls,.actions{display:flex;align-items:end;gap:12px;flex-wrap:wrap}.save-controls label{min-width:min(360px,100%);flex:1}.saved-result{margin-top:20px;padding-top:14px;border-top:1px solid #ccd4d6}.saved-result p{color:#546374}.actions{align-items:center}
@media(max-width:760px){.join-page{padding:0 15px 48px}.panel{padding:15px}.section-heading{align-items:flex-start;flex-direction:column}.selection-grid,.summary-grid,.example-columns{grid-template-columns:1fr 1fr}.key-row{grid-template-columns:1fr 1fr}.equals{display:none}}
@media(max-width:520px){.selection-grid,.summary-grid,.example-columns,.key-row{grid-template-columns:1fr}.file-picker input{max-width:100%}}
</style>
