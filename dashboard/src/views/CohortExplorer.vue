<template>
  <section class="cohort-page">
    <p class="eyebrow">数据分析 / 用户留存</p>
    <h1>用户留存队列</h1>
    <p class="intro">导入用户事件明细，指定用户标识、事件时间和事件类型，再选择新增用户事件与回访事件，即可比较不同批次用户后续回访情况。</p>

    <section class="upload-panel" aria-label="导入并配置事件数据">
      <div class="dataset-picker">
        <label>已导入的 CSV 数据
          <select v-model="selectedDatasetId"><option value="">选择已保存的数据集</option><option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} 行</option></select>
        </label>
        <button class="secondary" :disabled="!selectedDatasetId || datasetBusy" @click="loadSavedDataset">{{ datasetBusy ? '正在读取…' : '读取数据集' }}</button>
        <span class="hint">也可以先到 <router-link to="/join-datasets">CSV 数据导入</router-link> 保存数据集。</span>
      </div>
      <label class="file-label">选择事件 CSV 文件
        <input type="file" accept=".csv,text/csv" @change="loadFile($event.target.files?.[0])">
      </label>
      <span v-if="fileName" class="file-name">{{ fileName }} · {{ previewRows.length }} 行预览</span>
      <p class="hint">支持 UTF-8 CSV，文件最大 4 MiB。每行应包含用户标识、事件时间和事件类型。</p>

      <div v-if="columns.length" class="mapping-grid">
        <label>用户标识字段
          <select v-model="userColumn"><option value="">选择用户标识</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>事件时间字段
          <select v-model="timestampColumn"><option value="">选择事件时间</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>事件类型字段
          <select v-model="eventColumn"><option value="">选择事件类型</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>新增用户事件
          <select v-model="newUserEvent" :disabled="!eventOptions.length"><option value="">选择新增事件</option><option v-for="event in eventOptions" :key="event" :value="event" :disabled="event === returnEvent">{{ event }}</option></select>
        </label>
        <label>回访事件
          <select v-model="returnEvent" :disabled="!eventOptions.length"><option value="">选择回访事件</option><option v-for="event in eventOptions" :key="event" :value="event" :disabled="event === newUserEvent">{{ event }}</option></select>
        </label>
        <label>队列粒度
          <select v-model="period"><option value="day">按日</option><option value="week">按周（周一开始）</option></select>
        </label>
        <label>时区
          <select v-model="timezoneName"><option v-for="zone in timezones" :key="zone.value" :value="zone.value">{{ zone.label }}</option></select>
        </label>
        <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">{{ busy ? '正在计算…' : '生成留存队列' }}</button>
      </div>
      <p v-if="columns.length && eventOptions.length < 2" class="hint">至少需要两种不同的事件类型，分别作为新增用户事件和回访事件。</p>
      <p class="hint">每位用户以最早一次新增事件进入队列；回访人数按用户去重。含时区偏移的时间会先换算到所选时区。</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>

      <div v-if="columns.length" class="preview-wrap">
        <strong>事件数据预览</strong><span>显示前 {{ previewRows.length }} 行</span>
        <div class="table-wrap"><table><thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row,index) in previewRows" :key="index"><td v-for="(cell,columnIndex) in row" :key="columnIndex">{{ cell }}</td></tr></tbody>
        </table></div>
      </div>
    </section>

    <section v-if="result" class="results" aria-live="polite">
      <div class="summary">
        <article><strong>{{ formatNumber(result.user_count) }}</strong><span>新增用户总数</span></article>
        <article><strong>{{ cohortRows.length }}</strong><span>新增用户批次</span></article>
        <article class="cutoff"><strong>{{ result.cutoff }}</strong><span>数据观察截止时间</span></article>
      </div>
      <div class="result-heading">
        <div><h2>{{ period === 'day' ? '日留存队列' : '周留存队列' }}</h2><p>新增事件：{{ result.new_user_event || newUserEvent }}；回访事件：{{ result.return_event || returnEvent }}。每格同时显示回访人数、留存率和队列分母。</p></div>
        <div class="actions">
          <button class="secondary" @click="downloadMatrix">下载人数与留存率 CSV</button>
          <button class="secondary" @click="downloadSummary">下载计算说明</button>
          <button v-if="result.sql" class="secondary" @click="downloadSql">下载计算 SQL</button>
        </div>
      </div>
      <p class="hint">时区：{{ result.timezone_name }}。观察截止期可能尚未结束，会标记为“进行中”；未来观察期标记为“尚未到期”，不会按 0% 计算。</p>

      <div v-if="datePreview.length" class="date-preview">
        <strong>时间解释预览</strong><span>按 {{ result.timezone_name }} 解释的前 {{ datePreview.length }} 条事件</span>
        <div class="table-wrap"><table><thead><tr><th>CSV 行</th><th>用户</th><th>事件类型</th><th>原始时间</th><th>换算时间</th><th>所属日期</th></tr></thead>
          <tbody><tr v-for="item in datePreview" :key="item.row_number"><td>{{ item.row_number }}</td><td>{{ item.user_id }}</td><td>{{ item.event_type ?? item.event ?? '' }}</td><td>{{ item.original_timestamp }}</td><td>{{ item.interpreted_timestamp }}</td><td>{{ item.period }}</td></tr></tbody>
        </table></div>
      </div>
      <div class="table-wrap heatmap-wrap">
        <table class="heatmap"><thead><tr><th class="cohort-col">新增批次</th><th>队列人数（分母）</th><th v-for="age in ages" :key="age">{{ ageLabel(age) }}</th></tr></thead>
          <tbody><tr v-for="cohort in cohortRows" :key="cohort.period">
            <th class="cohort-col">{{ cohort.period }}</th><td>{{ formatNumber(cohort.size) }}</td>
            <td v-for="age in ages" :key="age" :class="['heat-cell', { 'not-observed': !cell(cohort.period, age)?.observed }]">
              <button v-if="cell(cohort.period, age)?.observed" type="button" :style="heatStyle(cell(cohort.period, age))" :aria-label="cellLabel(cell(cohort.period, age))" @click="inspectCell(cell(cohort.period, age))">
                <strong>{{ formatNumber(cell(cohort.period, age).retained_users) }} / {{ formatNumber(cell(cohort.period, age).cohort_size) }} 人</strong>
                <span>{{ percent(cell(cohort.period, age).retention_rate) }}</span>
                <small v-if="cell(cohort.period, age)?.period_status === 'incomplete'">进行中</small>
              </button>
              <span v-else class="future-cell">尚未到期</span>
            </td>
          </tr></tbody>
        </table>
      </div>
      <p class="footnote">队列分母为该批次发生过新增事件的去重用户数；回访人数为对应观察期内发生回访事件的去重用户数。重复事件只计一次。点击已观察单元格可查看参与计算的用户和 CSV 行。</p>

      <details v-if="result.sql" class="sql-panel">
        <summary>查看本次计算 SQL</summary>
        <pre><code>{{ result.sql }}</code></pre>
      </details>

      <section v-if="selectedCell" class="cell-detail" aria-label="所选留存单元格明细">
        <div class="detail-heading"><div><h3>{{ selectedCell.cohort_period }} · {{ ageLabel(selectedCell.age_period) }}</h3><p>{{ selectedCell.activity_period }} · {{ formatNumber(selectedCell.retained_users) }} / {{ formatNumber(selectedCell.cohort_size) }} 人，留存率 {{ percent(selectedCell.retention_rate) }}{{ selectedCell.period_status === 'incomplete' ? ' · 本期进行中' : '' }}</p></div><button class="secondary" @click="selectedCell = null">关闭明细</button></div>
        <div class="detail-columns">
          <div><h4>回访用户（{{ selectedUsers.length }}）</h4><ul v-if="selectedUsers.length"><li v-for="(user,index) in selectedUsers" :key="`${user}-${index}`">{{ user }}</li></ul><p v-else class="hint">本期没有用户发生回访事件。</p></div>
          <div v-if="selectedSourceRowDetails.length" class="source-rows"><h4>来源 CSV 行（{{ selectedSourceRowDetails.length }}）</h4><div class="table-wrap"><table><thead><tr><th>CSV 行</th><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead><tbody><tr v-for="detail in selectedSourceRowDetails" :key="detail.row_number"><td>{{ detail.row_number }}</td><td v-for="column in columns" :key="column">{{ detail.values?.[column] ?? '' }}</td></tr></tbody></table></div></div>
          <div v-else><h4>来源 CSV 行（{{ selectedSourceRows.length }}）</h4><ul v-if="selectedSourceRows.length"><li v-for="(row,index) in selectedSourceRows" :key="`${row}-${index}`">{{ sourceRowLabel(row) }}</li></ul><p v-else class="hint">没有返回来源行号。</p></div>
        </div>
      </section>
    </section>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'

const MAX_BYTES = 4 * 1024 * 1024
const fileName = ref('')
const csvText = ref('')
const datasets = ref([])
const selectedDatasetId = ref('')
const datasetBusy = ref(false)
const columns = ref([])
const allRows = ref([])
const previewRows = ref([])
const userColumn = ref('')
const timestampColumn = ref('')
const eventColumn = ref('')
const newUserEvent = ref('')
const returnEvent = ref('')
const period = ref('day')
const timezoneName = ref('UTC')
const timezones = [
  { value: 'UTC', label: 'UTC' },
  { value: 'America/Los_Angeles', label: '美国／洛杉矶' },
  { value: 'America/New_York', label: '美国／纽约' },
  { value: 'Europe/London', label: '英国／伦敦' },
  { value: 'Europe/Berlin', label: '德国／柏林' },
  { value: 'Asia/Kolkata', label: '印度／加尔各答' },
  { value: 'Asia/Shanghai', label: '中国／上海' },
  { value: 'Asia/Tokyo', label: '日本／东京' },
  { value: 'Australia/Sydney', label: '澳大利亚／悉尼' },
]
const result = ref(null)
const selectedCell = ref(null)
const busy = ref(false)
const error = ref('')

const eventOptions = computed(() => {
  const index = columns.value.indexOf(eventColumn.value)
  if (index < 0) return []
  return [...new Set(allRows.value.map(row => row[index]?.trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b))
})
const canAnalyze = computed(() => Boolean(csvText.value && userColumn.value && timestampColumn.value && eventColumn.value && newUserEvent.value && returnEvent.value && newUserEvent.value !== returnEvent.value))

onMounted(loadDatasets)

function parseCsv(text) {
  const rows = []
  let row = [], field = '', quoted = false
  for (let i = 0; i < text.length; i++) {
    const char = text[i]
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') { field += '"'; i++ }
      else if (char === '"') quoted = false
      else field += char
    } else if (char === '"' && field === '') quoted = true
    else if (char === ',') { row.push(field); field = '' }
    else if (char === '\n' || char === '\r') {
      row.push(field); field = ''
      if (row.some(value => value !== '')) rows.push(row)
      row = []
      if (char === '\r' && text[i + 1] === '\n') i++
    } else field += char
  }
  if (quoted) throw new Error('CSV 中有未闭合的引号。')
  row.push(field)
  if (row.some(value => value !== '')) rows.push(row)
  return rows
}

function guessColumn(patterns, exclude = []) {
  return columns.value.find(name => !exclude.includes(name) && patterns.some(pattern => pattern.test(name))) || ''
}

function suggestEvent(values, patterns, exclude = '') {
  return values.find(value => value !== exclude && patterns.some(pattern => pattern.test(value))) || values.find(value => value !== exclude) || ''
}

async function loadDatasets() {
  try {
    const response = await fetch('/api/demo/join/datasets')
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || '无法读取已保存的数据集。')
    datasets.value = body.datasets || []
  } catch {
    datasets.value = []
  }
}

async function loadSavedDataset() {
  if (!selectedDatasetId.value || datasetBusy.value) return
  datasetBusy.value = true
  error.value = ''
  try {
    const dataset = datasets.value.find(item => item.id === selectedDatasetId.value)
    const response = await fetch(`/api/demo/join/datasets/${encodeURIComponent(selectedDatasetId.value)}/csv`)
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      throw new Error(body?.detail || '无法读取已保存的 CSV 数据。')
    }
    loadCsv(await response.text(), dataset?.name || '事件.csv')
  } catch (exception) {
    error.value = exception.message || '无法读取已保存的 CSV 数据。'
  } finally {
    datasetBusy.value = false
  }
}

async function loadFile(file) {
  if (!file) return
  error.value = ''
  selectedDatasetId.value = ''
  clearCsv()
  result.value = null
  if (file.size > MAX_BYTES) { error.value = 'CSV 文件不能超过 4 MiB。'; return }
  try {
    loadCsv((await file.text()).replace(/^\uFEFF/, ''), file.name)
  } catch (exception) {
    clearCsv()
    error.value = exception.message || '无法读取 CSV 文件。'
  }
}

function loadCsv(text, sourceName) {
  result.value = null
  selectedCell.value = null
  error.value = ''
  clearCsv()
  if (new TextEncoder().encode(text).length > MAX_BYTES) throw new Error('CSV 文件不能超过 4 MiB。')
  const parsed = parseCsv(text)
  if (parsed.length < 2 || parsed[0].length < 2 || parsed[0].some(value => !value.trim())) throw new Error('CSV 需要非空表头和至少一条数据。')
  if (parsed.slice(1).some(row => row.length !== parsed[0].length)) throw new Error('CSV 中有记录的字段数与表头不一致。')
  csvText.value = text
  fileName.value = sourceName
  columns.value = parsed[0].map(value => value.trim())
  allRows.value = parsed.slice(1)
  previewRows.value = allRows.value.slice(0, 8)
  userColumn.value = guessColumn([/user/i, /customer/i, /member/i, /account/i])
  timestampColumn.value = guessColumn([/event.*(at|date|time)/i, /timestamp/i, /created.*(at|date|time)/i, /date/i, /time/i], [userColumn.value])
  eventColumn.value = guessColumn([/event.*(type|name)?/i, /type/i, /action/i], [userColumn.value, timestampColumn.value])
  const values = valuesFor(eventColumn.value)
  newUserEvent.value = suggestEvent(values, [/sign.?up/i, /register/i, /install/i, /first.?open/i, /activate/i])
  returnEvent.value = suggestEvent(values, [/login/i, /open/i, /active/i, /session/i, /visit/i], newUserEvent.value)
}

function valuesFor(column) {
  const index = columns.value.indexOf(column)
  return index < 0 ? [] : [...new Set(allRows.value.map(row => row[index]?.trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b))
}

function clearCsv() {
  csvText.value = ''
  fileName.value = ''
  columns.value = []
  allRows.value = []
  previewRows.value = []
  userColumn.value = ''
  timestampColumn.value = ''
  eventColumn.value = ''
  newUserEvent.value = ''
  returnEvent.value = ''
}

watch(eventColumn, () => {
  const values = valuesFor(eventColumn.value)
  newUserEvent.value = suggestEvent(values, [/sign.?up/i, /register/i, /install/i, /first.?open/i, /activate/i])
  returnEvent.value = suggestEvent(values, [/login/i, /open/i, /active/i, /session/i, /visit/i], newUserEvent.value)
})
watch([userColumn, timestampColumn, eventColumn, newUserEvent, returnEvent, period, timezoneName], () => { result.value = null; selectedCell.value = null })

async function analyze() {
  if (busy.value || !canAnalyze.value) return
  busy.value = true
  error.value = ''
  selectedCell.value = null
  try {
    const response = await fetch('/api/demo/retention-cohorts/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv_text: csvText.value, user_column: userColumn.value, timestamp_column: timestampColumn.value, event_column: eventColumn.value, new_user_event: newUserEvent.value, return_event: returnEvent.value, period: period.value, timezone_name: timezoneName.value, source_name: fileName.value.split(/[\\/]/).pop() || '事件.csv' }),
    })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || '留存队列计算失败。')
    result.value = body
  } catch (exception) {
    error.value = exception.message || '留存队列计算失败。'
  } finally { busy.value = false }
}

const cohortRows = computed(() => {
  if (!result.value) return []
  const grouped = new Map()
  for (const row of result.value.rows || []) {
    if (!grouped.has(row.cohort_period)) grouped.set(row.cohort_period, [])
    grouped.get(row.cohort_period).push(row)
  }
  return [...grouped].sort(([a], [b]) => a.localeCompare(b)).map(([cohortPeriod, rows]) => ({ period: cohortPeriod, size: rows[0]?.cohort_size ?? 0 }))
})
const ages = computed(() => {
  const maxAge = Math.max(-1, ...(result.value?.rows || []).map(row => Number(row.age_period)))
  return Array.from({ length: maxAge + 1 }, (_, index) => index)
})
const rowLookup = computed(() => new Map((result.value?.rows || []).map(row => [`${row.cohort_period}:${row.age_period}`, row])))
const selectedUsers = computed(() => Array.isArray(selectedCell.value?.users) ? selectedCell.value.users : [])
const selectedSourceRows = computed(() => Array.isArray(selectedCell.value?.source_rows) ? selectedCell.value.source_rows : [])
const selectedSourceRowDetails = computed(() => Array.isArray(selectedCell.value?.source_row_details) ? selectedCell.value.source_row_details : [])
const datePreview = computed(() => Array.isArray(result.value?.date_preview) ? result.value.date_preview : [])
const maxRate = computed(() => Math.max(0.01, ...(result.value?.rows || []).filter(row => row.observed).map(row => Number(row.retention_rate) || 0)))

function cell(cohortPeriod, age) { return rowLookup.value.get(`${cohortPeriod}:${age}`) }
function ageLabel(age) { return period.value === 'day' ? `第 ${age} 天` : `第 ${age} 周` }
function formatNumber(value) { return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 }).format(Number(value) || 0) }
function percent(value) { return value == null ? '—' : `${(Number(value) * 100).toFixed(1)}%` }
function cellLabel(row) { return `${row.cohort_period}，${ageLabel(row.age_period)}，${formatNumber(row.retained_users)} / ${formatNumber(row.cohort_size)} 人，留存率 ${percent(row.retention_rate)}${row.period_status === 'incomplete' ? '，观察期进行中' : ''}；点击查看明细` }
function heatStyle(row) {
  const strength = Math.min(1, Math.max(0, (Number(row.retention_rate) || 0) / maxRate.value))
  return { backgroundColor: `rgba(8, 127, 140, ${0.08 + strength * 0.48})` }
}
function inspectCell(row) { selectedCell.value = row }
function sourceRowLabel(row) {
  if (row && typeof row === 'object') return `CSV 第 ${row.row_number ?? row.row ?? JSON.stringify(row)} 行`
  return `CSV 第 ${row} 行`
}

function downloadFile(content, type, name) {
  const blob = new Blob([content], { type })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
function downloadMatrix() {
  if (result.value?.matrix_csv) downloadFile(`\uFEFF${result.value.matrix_csv}`, 'text/csv;charset=utf-8', '用户留存队列.csv')
}
function downloadSummary() {
  if (result.value?.summary_text) downloadFile(`${result.value.summary_text}\n`, 'text/plain;charset=utf-8', '留存计算说明.txt')
}
function downloadSql() {
  if (result.value?.sql) downloadFile(`${result.value.sql}\n`, 'text/plain;charset=utf-8', '留存计算.sql')
}
</script>

<style scoped>
.cohort-page{max-width:1180px;margin:40px auto;padding:0 24px 80px;color:var(--color-text,#18252d)}.eyebrow{font-size:12px;letter-spacing:.12em;color:var(--color-accent,#087f8c)}h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:16px 0}.intro,.hint,.footnote{line-height:1.7;color:var(--color-text-secondary,#546374)}.upload-panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:28px 0}.dataset-picker{display:flex;align-items:end;gap:14px;flex-wrap:wrap;margin-bottom:18px}.dataset-picker label{display:grid;gap:6px;min-width:min(360px,100%)}.dataset-picker .hint{margin:0}.dataset-picker a{color:var(--color-accent,#087f8c)}.file-label{display:inline-flex;align-items:center;gap:14px;font-weight:650}.file-label input{max-width:100%;font-weight:400}.file-name{margin-left:12px;color:var(--color-accent,#087f8c)}.mapping-grid{display:grid;grid-template-columns:repeat(4,minmax(145px,1fr));gap:14px;align-items:end;margin:20px 0}.mapping-grid label,.actions label{display:grid;gap:6px;font-size:13px}select,input{padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit;min-width:0}button{border:0;border-radius:8px;padding:11px 16px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer}button:disabled{opacity:.5;cursor:default}.preview-wrap,.date-preview{margin-top:24px}.preview-wrap>span,.date-preview>span{margin-left:12px;color:#65767b;font-size:13px}.table-wrap{overflow:auto;margin-top:12px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:280px;overflow:hidden;text-overflow:ellipsis}.error{color:#c33;margin:14px 0}.summary{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:28px 0}.summary article{border:1px solid #a6b4b8;border-radius:12px;padding:18px}.summary strong{display:block;font-size:25px}.summary span{color:#65767b}.summary .cutoff strong{font-size:18px;overflow-wrap:anywhere}.result-heading{display:flex;justify-content:space-between;align-items:end;gap:20px}.result-heading h2{margin:8px 0}.result-heading p{margin:8px 0;color:#65767b}.actions{display:flex;gap:10px;align-items:end;flex-wrap:wrap}.secondary{background:transparent;border:1px solid #789096;color:var(--color-accent,#087f8c)}.heatmap-wrap{max-height:70vh}.heatmap th,.heatmap td{text-align:center}.heatmap thead th{position:sticky;top:0;background:var(--color-bg,#fff);z-index:2}.heatmap .cohort-col{position:sticky;left:0;text-align:left;background:var(--color-bg,#fff);z-index:1}.heatmap thead .cohort-col{z-index:3}.heat-cell{min-width:112px}.heat-cell button{display:grid;gap:3px;min-width:94px;padding:8px 10px;color:#18252d;font-variant-numeric:tabular-nums}.heat-cell button span{font-size:12px}.heat-cell button small{font-size:10px;font-weight:400}.future-cell{display:block;padding:8px 2px;color:#68757a;background:repeating-linear-gradient(135deg,#f1f4f5,#f1f4f5 5px,#e7ecee 5px,#e7ecee 10px);font-size:11px}.sql-panel{border:1px solid #a6b4b8;border-radius:12px;margin-top:20px;padding:14px 18px}.sql-panel summary{cursor:pointer;font-weight:650;color:var(--color-accent,#087f8c)}.sql-panel pre{overflow:auto;padding:14px;background:#f3f6f7;border-radius:8px;font-size:12px;line-height:1.5}.cell-detail{border:1px solid #a6b4b8;border-radius:12px;padding:18px;margin-top:22px}.detail-heading{display:flex;justify-content:space-between;align-items:start;gap:12px}.detail-heading h3{margin:0 0 6px}.detail-heading p{margin:0;color:#65767b}.detail-columns{display:grid;grid-template-columns:minmax(180px,1fr) minmax(0,2fr);gap:24px}.detail-columns h4{margin-bottom:8px}.detail-columns ul{margin:0;padding-left:20px;max-height:220px;overflow:auto}.detail-columns li{overflow-wrap:anywhere;padding:2px 0}.footnote{font-size:13px;margin-top:14px}@media(max-width:850px){.mapping-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.result-heading{align-items:start;flex-direction:column}.actions{width:100%}}@media(max-width:560px){.cohort-page{padding:0 15px 48px}.upload-panel{padding:15px}.mapping-grid,.summary,.detail-columns{grid-template-columns:1fr}.summary{gap:8px}.summary article{padding:13px}}
</style>
