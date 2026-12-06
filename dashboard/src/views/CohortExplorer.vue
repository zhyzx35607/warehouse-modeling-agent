<template>
  <section class="cohort-page">
    <p class="eyebrow">WAREHOUSE LAB / CUSTOMER RETENTION</p>
    <h1>Retention Cohorts</h1>
    <p class="intro">Upload customer activity to see whether customers return in later weeks or months. Map each customer’s signup date and activity date; each customer counts at most once in each period.</p>

    <section class="upload-panel" aria-label="Choose and map activity CSV">
      <div class="dataset-picker">
        <label>Saved CSV dataset
          <select v-model="selectedDatasetId"><option value="">Choose a saved dataset</option><option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} rows</option></select>
        </label>
        <button class="secondary" :disabled="!selectedDatasetId || datasetBusy" @click="loadSavedDataset">{{ datasetBusy ? 'Loading…' : 'Load saved dataset' }}</button>
        <span class="hint">Upload a CSV to the saved dataset list from <router-link to="/join-datasets">Join datasets</router-link>.</span>
      </div>
      <label class="file-label">Or choose a CSV file
        <input type="file" accept=".csv,text/csv" @change="loadFile($event.target.files?.[0])">
      </label>
      <span v-if="fileName" class="file-name">{{ fileName }} · {{ previewRows.length }} preview rows</span>
      <p class="hint">UTF-8 CSV, up to 4 MiB. Map the customer ID, signup date, and activity date columns below.</p>

      <div v-if="columns.length" class="mapping-grid">
        <label>Customer identifier column
          <select v-model="userColumn"><option value="">Choose customer identifier</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Signup date column
          <select v-model="signupColumn"><option value="">Choose signup date</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Activity timestamp column
          <select v-model="timestampColumn"><option value="">Choose timestamp</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Period
          <select v-model="period"><option value="week">Week (Monday start)</option><option value="month">Month</option></select>
        </label>
        <label>Timezone
          <select v-model="timezoneName"><option v-for="zone in timezones" :key="zone.value" :value="zone.value">{{ zone.label }}</option></select>
        </label>
        <button :disabled="busy || !csvText || !userColumn || !signupColumn || !timestampColumn" @click="analyze">{{ busy ? 'Calculating…' : 'Analyze retention' }}</button>
      </div>
      <p class="hint">Signup and activity timestamps with offsets are converted to the selected timezone before periods are assigned. Timestamps without offsets are read in that timezone.</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>

      <div v-if="columns.length" class="preview-wrap">
        <strong>CSV preview</strong><span>First {{ previewRows.length }} rows</span>
        <div class="table-wrap"><table><thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row,index) in previewRows" :key="index"><td v-for="(cell,columnIndex) in row" :key="columnIndex">{{ cell }}</td></tr></tbody>
        </table></div>
      </div>
    </section>

    <section v-if="result" class="results" aria-live="polite">
      <div class="summary">
        <article><strong>{{ formatNumber(result.user_count) }}</strong><span>Unique customers</span></article>
        <article><strong>{{ cohortRows.length }}</strong><span>Signup cohorts</span></article>
        <article class="cutoff"><strong>{{ result.cutoff }}</strong><span>Observation cutoff</span></article>
      </div>
      <div class="result-heading">
        <div><h2>{{ period === 'week' ? 'Weekly' : 'Monthly' }} retention</h2><p>Cohorts use each customer’s signup period. Click an observed cell to inspect its contributing customers and source rows.</p></div>
        <div class="actions">
          <label>Display
            <select v-model="metric"><option value="count">Retained customers</option><option value="percentage">Retention percentage</option></select>
          </label>
          <button class="secondary" @click="downloadMatrix">Download counts &amp; percentages CSV</button>
          <button class="secondary" @click="downloadSummary">Download calculation summary</button>
        </div>
      </div>
      <p class="hint">Timezone: {{ result.timezone_name }}. The latest activity timestamp sets the observation cutoff. The cutoff period is partial; later periods are not observed and are left blank in the CSV, while an observed period with no activity is a zero.</p>
      <div v-if="datePreview.length" class="date-preview">
        <strong>Interpreted date preview</strong><span>First {{ datePreview.length }} rows in {{ result.timezone_name }}</span>
        <div class="table-wrap"><table><thead><tr><th>CSV row</th><th>Customer</th><th>Signup date</th><th>Interpreted signup</th><th>Signup period</th><th>Activity timestamp</th><th>Interpreted activity</th><th>{{ period === 'week' ? 'Activity week' : 'Activity month' }}</th></tr></thead>
          <tbody><tr v-for="item in datePreview" :key="item.row_number"><td>{{ item.row_number }}</td><td>{{ item.user_id }}</td><td>{{ item.original_signup_timestamp }}</td><td>{{ item.interpreted_signup_timestamp }}</td><td>{{ item.cohort_period }}</td><td>{{ item.original_timestamp }}</td><td>{{ item.interpreted_timestamp }}</td><td>{{ item.period }}</td></tr></tbody>
        </table></div>
      </div>
      <div class="table-wrap heatmap-wrap">
        <table class="heatmap"><thead><tr><th class="cohort-col">Signup period</th><th>Cohort size</th><th v-for="age in ages" :key="age">{{ ageLabel(age) }}</th></tr></thead>
          <tbody><tr v-for="cohort in cohortRows" :key="cohort.period">
            <th class="cohort-col">{{ cohort.period }}</th><td>{{ formatNumber(cohort.size) }}</td>
            <td v-for="age in ages" :key="age" :class="['heat-cell', { 'not-observed': !cell(cohort.period, age)?.observed }]">
              <button v-if="cell(cohort.period, age)?.observed" type="button" :style="heatStyle(cell(cohort.period, age))" :aria-label="cellLabel(cell(cohort.period, age))" @click="inspectCell(cell(cohort.period, age))">{{ cellText(cell(cohort.period, age)) }}<small v-if="cell(cohort.period, age)?.period_status === 'incomplete'">Partial</small></button>
              <span v-else class="future-cell">Not observed</span>
            </td>
          </tr></tbody>
        </table>
      </div>
      <p class="footnote">Counts are distinct customers active in each relative period. Percentages use signup cohort size as the denominator. Repeated activity in one period counts once; values in the cutoff period are partial through the latest activity timestamp.</p>

      <section v-if="selectedCell" class="cell-detail" aria-label="Selected cohort cell details">
        <div class="detail-heading"><div><h3>{{ selectedCell.cohort_period }} · {{ ageLabel(selectedCell.age_period) }}</h3><p>{{ selectedCell.activity_period }} · {{ formatNumber(selectedCell.retained_users) }} of {{ formatNumber(selectedCell.cohort_size) }} customers active{{ selectedCell.period_status === 'incomplete' ? ' · partial period' : '' }}</p></div><button class="secondary" @click="selectedCell = null">Close details</button></div>
        <div class="detail-columns">
          <div><h4>Contributing customers ({{ selectedUsers.length }})</h4><ul v-if="selectedUsers.length"><li v-for="(user,index) in selectedUsers" :key="`${user}-${index}`">{{ user }}</li></ul><p v-else class="hint">No customers contributed in this period.</p></div>
          <div v-if="selectedSourceRowDetails.length" class="source-rows"><h4>Contributing source rows ({{ selectedSourceRowDetails.length }})</h4><div class="table-wrap"><table><thead><tr><th>CSV row</th><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead><tbody><tr v-for="detail in selectedSourceRowDetails" :key="detail.row_number"><td>{{ detail.row_number }}</td><td v-for="column in columns" :key="column">{{ detail.values?.[column] ?? '' }}</td></tr></tbody></table></div></div>
          <div v-else><h4>Source CSV rows ({{ selectedSourceRows.length }})</h4><ul v-if="selectedSourceRows.length"><li v-for="(row,index) in selectedSourceRows" :key="`${row}-${index}`">{{ sourceRowLabel(row) }}</li></ul><p v-else class="hint">No source row references were returned.</p></div>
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
const previewRows = ref([])
const userColumn = ref('')
const signupColumn = ref('')
const timestampColumn = ref('')
const period = ref('week')
const timezoneName = ref('UTC')
const timezones = [
  { value: 'UTC', label: 'UTC' },
  { value: 'America/Los_Angeles', label: 'America/Los_Angeles' },
  { value: 'America/New_York', label: 'America/New_York' },
  { value: 'Europe/London', label: 'Europe/London' },
  { value: 'Europe/Berlin', label: 'Europe/Berlin' },
  { value: 'Asia/Kolkata', label: 'Asia/Kolkata' },
  { value: 'Asia/Shanghai', label: 'Asia/Shanghai' },
  { value: 'Asia/Tokyo', label: 'Asia/Tokyo' },
  { value: 'Australia/Sydney', label: 'Australia/Sydney' },
]
const result = ref(null)
const selectedCell = ref(null)
const busy = ref(false)
const error = ref('')
const metric = ref('count')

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
  if (quoted) throw new Error('CSV has an unclosed quoted field.')
  row.push(field)
  if (row.some(value => value !== '')) rows.push(row)
  return rows
}

function guessColumn(patterns) {
  return columns.value.find(name => patterns.some(pattern => pattern.test(name))) || ''
}

async function loadDatasets() {
  try {
    const response = await fetch('/api/demo/join/datasets')
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not load saved datasets.')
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
      throw new Error(body?.detail || 'Could not load the saved CSV dataset.')
    }
    loadCsv(await response.text(), dataset?.name || 'activity.csv')
  } catch (exception) {
    error.value = exception.message || 'Could not load the saved CSV dataset.'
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
  if (file.size > MAX_BYTES) { error.value = 'CSV must be 4 MiB or smaller.'; return }
  try {
    loadCsv((await file.text()).replace(/^\uFEFF/, ''), file.name)
  } catch (exception) {
    clearCsv()
    error.value = exception.message || 'Could not read CSV.'
  }
}

function loadCsv(text, sourceName) {
  result.value = null
  selectedCell.value = null
  error.value = ''
  clearCsv()
  if (new TextEncoder().encode(text).length > MAX_BYTES) throw new Error('CSV must be 4 MiB or smaller.')
  const parsed = parseCsv(text)
  if (parsed.length < 2 || parsed[0].length < 2 || parsed[0].some(value => !value.trim())) throw new Error('CSV needs a non-empty header and at least one data row.')
  if (parsed.slice(1).some(row => row.length !== parsed[0].length)) throw new Error('A CSV record has a different number of columns than the header.')
  csvText.value = text
  fileName.value = sourceName
  columns.value = parsed[0].map(value => value.trim())
  previewRows.value = parsed.slice(1, 9)
  userColumn.value = guessColumn([/user/i, /customer/i, /member/i, /account/i])
  signupColumn.value = guessColumn([/signup/i, /sign.?up/i, /registration/i, /registered/i, /join.*date/i])
  timestampColumn.value = guessColumn([/activity.*(at|date|time)/i, /event.*(at|date|time)/i, /timestamp/i, /created.*(at|date|time)/i, /date/i, /time/i])
}

function clearCsv() {
  csvText.value = ''
  fileName.value = ''
  columns.value = []
  previewRows.value = []
  userColumn.value = ''
  signupColumn.value = ''
  timestampColumn.value = ''
}

watch([userColumn, signupColumn, timestampColumn, period, timezoneName], () => { result.value = null; selectedCell.value = null })

async function analyze() {
  if (busy.value || !csvText.value || !userColumn.value || !signupColumn.value || !timestampColumn.value) return
  busy.value = true
  error.value = ''
  selectedCell.value = null
  try {
    const response = await fetch('/api/demo/retention-cohorts/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv_text: csvText.value, user_column: userColumn.value, signup_column: signupColumn.value, timestamp_column: timestampColumn.value, period: period.value, timezone_name: timezoneName.value, source_name: fileName.value.split(/[\\/]/).pop() || 'activity.csv' }),
    })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not calculate retention cohorts.')
    result.value = body
    metric.value = 'count'
  } catch (exception) {
    error.value = exception.message || 'Analysis failed.'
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
const maxValue = computed(() => Math.max(1, ...(result.value?.rows || []).filter(row => row.observed).map(row => metric.value === 'percentage' ? Number(row.retention_rate) || 0 : Number(row.retained_users) || 0)))

function cell(cohortPeriod, age) { return rowLookup.value.get(`${cohortPeriod}:${age}`) }
function ageLabel(age) { return `${period.value === 'week' ? 'W' : 'M'}${age}` }
function formatNumber(value) { return new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(Number(value) || 0) }
function metricValue(row) { return metric.value === 'percentage' ? Number(row.retention_rate) || 0 : Number(row.retained_users) || 0 }
function cellText(row) {
  const value = metricValue(row)
  return metric.value === 'percentage' ? `${(value * 100).toFixed(1)}%` : formatNumber(value)
}
function cellLabel(row) { return `${row.cohort_period}, ${ageLabel(row.age_period)}, ${cellText(row)}${row.period_status === 'incomplete' ? ', partial period' : ''}; click to inspect customers and source rows` }
function heatStyle(row) {
  const strength = Math.min(1, Math.max(0, metricValue(row) / maxValue.value))
  return { backgroundColor: `rgba(8, 127, 140, ${0.08 + strength * 0.48})` }
}
function inspectCell(row) { selectedCell.value = row }
function sourceRowLabel(row) {
  if (row && typeof row === 'object') return `CSV row ${row.row_number ?? row.row ?? JSON.stringify(row)}`
  return `CSV row ${row}`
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
  if (result.value?.matrix_csv) downloadFile(result.value.matrix_csv, 'text/csv;charset=utf-8', 'retention-matrix.csv')
}
function downloadSummary() {
  if (result.value?.summary_text) downloadFile(`${result.value.summary_text}\n`, 'text/plain;charset=utf-8', 'retention-summary.txt')
}
</script>

<style scoped>
.cohort-page{max-width:1180px;margin:40px auto;padding:0 24px 80px;color:var(--color-text,#18252d)}.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:16px 0}.intro,.hint,.footnote{line-height:1.7;color:var(--color-text-secondary,#546374)}.upload-panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:28px 0}.dataset-picker{display:flex;align-items:end;gap:14px;flex-wrap:wrap;margin-bottom:18px}.dataset-picker label{display:grid;gap:6px;min-width:min(360px,100%)}.dataset-picker .hint{margin:0}.dataset-picker a{color:var(--color-accent,#087f8c)}.file-label{display:inline-flex;align-items:center;gap:14px;font-weight:650}.file-label input{max-width:100%;font-weight:400}.file-name{margin-left:12px;color:var(--color-accent,#087f8c)}.mapping-grid{display:grid;grid-template-columns:repeat(5,minmax(125px,1fr)) auto;gap:14px;align-items:end;margin:20px 0}.mapping-grid label,.actions label{display:grid;gap:6px;font-size:13px}select,input{padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit;min-width:0}button{border:0;border-radius:8px;padding:11px 16px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer}button:disabled{opacity:.5;cursor:default}.preview-wrap,.date-preview{margin-top:24px}.preview-wrap>span,.date-preview>span{margin-left:12px;color:#65767b;font-size:13px}.table-wrap{overflow:auto;margin-top:12px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:280px;overflow:hidden;text-overflow:ellipsis}.error{color:#c33;margin:14px 0}.summary{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:28px 0}.summary article{border:1px solid #a6b4b8;border-radius:12px;padding:18px}.summary strong{display:block;font-size:25px}.summary span{color:#65767b}.summary .cutoff strong{font-size:18px;overflow-wrap:anywhere}.result-heading{display:flex;justify-content:space-between;align-items:end;gap:20px}.result-heading h2{margin:8px 0}.result-heading p{margin:8px 0;color:#65767b}.actions{display:flex;gap:10px;align-items:end;flex-wrap:wrap}.secondary{background:transparent;border:1px solid #789096;color:var(--color-accent,#087f8c)}.heatmap-wrap{max-height:70vh}.heatmap th,.heatmap td{text-align:center}.heatmap thead th{position:sticky;top:0;background:var(--color-bg,#fff);z-index:2}.heatmap .cohort-col{position:sticky;left:0;text-align:left;background:var(--color-bg,#fff);z-index:1}.heatmap thead .cohort-col{z-index:3}.heat-cell{min-width:105px}.heat-cell button{min-width:72px;padding:8px 10px;color:#18252d;font-variant-numeric:tabular-nums}.heat-cell button small{display:block;font-size:10px;font-weight:400}.future-cell{display:block;padding:8px 2px;color:#68757a;background:repeating-linear-gradient(135deg,#f1f4f5,#f1f4f5 5px,#e7ecee 5px,#e7ecee 10px);font-size:11px}.cell-detail{border:1px solid #a6b4b8;border-radius:12px;padding:18px;margin-top:22px}.detail-heading{display:flex;justify-content:space-between;align-items:start;gap:12px}.detail-heading h3{margin:0 0 6px}.detail-heading p{margin:0;color:#65767b}.detail-columns{display:grid;grid-template-columns:minmax(180px,1fr) minmax(0,2fr);gap:24px}.detail-columns h4{margin-bottom:8px}.detail-columns ul{margin:0;padding-left:20px;max-height:220px;overflow:auto}.detail-columns li{overflow-wrap:anywhere;padding:2px 0}.footnote{font-size:13px;margin-top:14px}@media(max-width:850px){.mapping-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.result-heading{align-items:start;flex-direction:column}.actions{width:100%}}@media(max-width:560px){.cohort-page{padding:0 15px 48px}.upload-panel{padding:15px}.mapping-grid,.summary,.detail-columns{grid-template-columns:1fr}.summary{gap:8px}.summary article{padding:13px}}
</style>
