<template>
  <section class="cohort-page">
    <p class="eyebrow">WAREHOUSE LAB / CUSTOMER RETENTION</p>
    <h1>客户留存 Cohort Explorer</h1>
    <p class="intro">上传订单 CSV，映射客户、订单日期和金额字段，查看每个首购月份的月度回访情况。分析在本地通过 DuckDB 执行。</p>

    <section class="upload-panel">
      <label class="file-label">订单 CSV
        <input type="file" accept=".csv,text/csv" @change="loadFile($event.target.files?.[0])">
      </label>
      <span v-if="fileName" class="file-name">{{ fileName }} · {{ previewRows.length }} 行预览</span>
      <p class="hint">支持 UTF-8 CSV，最多 4 MiB。可更改下面的字段映射后重新分析。</p>

      <div v-if="columns.length" class="mapping-grid">
        <label>客户列
          <select v-model="customerColumn"><option value="">选择客户标识</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>订单日期列
          <select v-model="dateColumn"><option value="">选择订单日期</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>订单金额列
          <select v-model="valueColumn"><option value="">不计算收入</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <button :disabled="busy || !csvText || !customerColumn || !dateColumn" @click="analyze">{{ busy ? '正在分析…' : '分析客户留存' }}</button>
      </div>
      <p v-if="error" class="error" role="alert">{{ error }}</p>

      <div v-if="columns.length" class="preview-wrap">
        <strong>CSV 预览</strong><span>显示前 {{ previewRows.length }} 条数据</span>
        <div class="table-wrap"><table><thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row,index) in previewRows" :key="index"><td v-for="(cell,columnIndex) in row" :key="columnIndex">{{ cell }}</td></tr></tbody>
        </table></div>
      </div>
    </section>

    <section v-if="result" class="results">
      <div class="summary">
        <article><strong>{{ result.customer_count }}</strong><span>唯一客户</span></article>
        <article><strong>{{ result.cohort_months.length }}</strong><span>首购月份</span></article>
        <article><strong>{{ result.latest_month }}</strong><span>最新观测月份 · 尚未完整</span></article>
      </div>
      <div class="result-heading">
        <div><h2>月度客户留存</h2><p>每位客户每月最多计数一次。M0 是首购月份；带 * 的单元格为未完整观测期。</p></div>
        <div class="actions">
          <label>显示指标
            <select v-model="metric"><option value="customers">回访客户数</option><option value="retention">留存率</option><option value="revenue" :disabled="!valueColumn">复购收入</option></select>
          </label>
          <button class="secondary" @click="download('csv')">下载 Cohort CSV</button>
          <button class="secondary" @click="download('sql')">下载 SQL</button>
        </div>
      </div>
      <p v-if="metric==='revenue'" class="hint">复购收入跳过每位客户的首次购买月；金额沿用 CSV 值的单位。</p>
      <div class="table-wrap heatmap-wrap">
        <table class="heatmap"><thead><tr><th class="cohort-col">首购月份</th><th>首购客户数</th><th>观测状态</th><th v-for="age in ages" :key="age">M{{ age }}</th></tr></thead>
          <tbody><tr v-for="cohort in cohortRows" :key="cohort.month">
            <th class="cohort-col">{{ cohort.month }}</th><td>{{ cohort.size }}</td><td><span :class="cohort.complete ? 'complete' : 'incomplete'">{{ cohort.complete ? '已完整观测' : '观测未完整' }}</span></td>
            <td v-for="age in ages" :key="age" :class="['heat-cell', { 'period-incomplete': cell(cohort.month, age)?.period_complete === false }]" :style="heatStyle(cohort.month, age)" :title="cellTitle(cohort.month, age)">{{ cellText(cohort.month, age) }}</td>
          </tr></tbody>
        </table>
      </div>
      <p class="footnote">每个格子对应一个 cohort 在相对月份的活动；最新日历月会标注为未完整。首购 cohort 的 M0 是基准客户数，复购收入从 M1 开始累计。</p>
    </section>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const MAX_BYTES = 4 * 1024 * 1024
const fileName = ref('')
const csvText = ref('')
const columns = ref([])
const previewRows = ref([])
const customerColumn = ref('')
const dateColumn = ref('')
const valueColumn = ref('')
const result = ref(null)
const busy = ref(false)
const error = ref('')
const metric = ref('customers')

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
  if (quoted) throw new Error('CSV 包含未闭合的引号。')
  row.push(field)
  if (row.some(value => value !== '')) rows.push(row)
  return rows
}

function guessColumn(patterns) {
  return columns.value.find(name => patterns.some(pattern => pattern.test(name))) || ''
}

async function loadFile(file) {
  result.value = null
  error.value = ''
  if (!file) return
  if (file.size > MAX_BYTES) { error.value = 'CSV 不能超过 4 MiB。'; return }
  try {
    const text = (await file.text()).replace(/^\uFEFF/, '')
    const parsed = parseCsv(text)
    if (parsed.length < 2 || parsed[0].length < 2 || parsed[0].some(value => !value.trim())) throw new Error('CSV 需要包含非空表头和至少一行数据。')
    if (parsed.slice(1).some(row => row.length !== parsed[0].length)) throw new Error('CSV 中存在列数与表头不一致的记录。')
    csvText.value = text
    fileName.value = file.name
    columns.value = parsed[0].map(value => value.trim())
    previewRows.value = parsed.slice(1, 9)
    customerColumn.value = guessColumn([/customer/i, /user/i, /member/i, /客户/])
    dateColumn.value = guessColumn([/order.*date/i, /ordered.*at/i, /purchase.*date/i, /created.*at/i, /日期/, /时间/])
    valueColumn.value = guessColumn([/amount/i, /revenue/i, /total/i, /value/i, /price/i, /金额/])
  } catch (exception) {
    csvText.value = ''; fileName.value = ''; columns.value = []; previewRows.value = []
    error.value = exception.message || '无法读取 CSV。'
  }
}

watch([customerColumn, dateColumn, valueColumn], () => { result.value = null })

async function analyze() {
  if (busy.value || !csvText.value) return
  busy.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/cohorts/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv_text: csvText.value, customer_column: customerColumn.value, date_column: dateColumn.value, value_column: valueColumn.value || null, source_name: fileName.value.split(/[\\/]/).pop() || 'orders.csv' }),
    })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || '无法计算 cohort 留存。')
    result.value = body
    metric.value = valueColumn.value ? 'customers' : 'retention'
  } catch (exception) {
    error.value = exception.message || '分析失败。'
  } finally { busy.value = false }
}

const cohortRows = computed(() => {
  if (!result.value) return []
  const grouped = new Map()
  for (const row of result.value.rows) {
    if (!grouped.has(row.cohort_month)) grouped.set(row.cohort_month, [])
    grouped.get(row.cohort_month).push(row)
  }
  return [...grouped].sort(([a], [b]) => a.localeCompare(b)).map(([month, rows]) => ({
    month, size: rows[0]?.cohort_size ?? 0, complete: rows.every(row => row.cohort_complete), rows,
  }))
})
const ages = computed(() => {
  const maxAge = Math.max(-1, ...(result.value?.rows || []).map(row => row.age_month))
  return Array.from({ length: maxAge + 1 }, (_, index) => index)
})
const rowLookup = computed(() => new Map((result.value?.rows || []).map(row => [`${row.cohort_month}:${row.age_month}`, row])))
const maxValue = computed(() => Math.max(1, ...(result.value?.rows || []).map(row => metric.value === 'revenue' ? Number(row.repeat_revenue) || 0 : metric.value === 'retention' ? Number(row.retention_rate) || 0 : Number(row.returning_customers) || 0)))

function cell(month, age) { return rowLookup.value.get(`${month}:${age}`) }
function metricValue(row) {
  if (!row) return 0
  if (metric.value === 'revenue') return Number(row.repeat_revenue) || 0
  if (metric.value === 'retention') return Number(row.retention_rate) || 0
  return Number(row.returning_customers) || 0
}
function cellText(month, age) {
  const row = cell(month, age)
  if (!row) return '—'
  const value = metricValue(row)
  const formatted = metric.value === 'retention' ? `${(value * 100).toFixed(1)}%` : new Intl.NumberFormat(undefined, { maximumFractionDigits: metric.value === 'revenue' ? 2 : 0 }).format(value)
  return `${formatted}${row.period_complete ? '' : '*'}`
}
function heatStyle(month, age) {
  const row = cell(month, age)
  if (!row) return {}
  const baseline = metric.value === 'retention' ? 1 : maxValue.value
  const strength = Math.min(1, Math.max(0, metricValue(row) / baseline))
  return { backgroundColor: `rgba(8, 127, 140, ${0.08 + strength * 0.48})` }
}
function cellTitle(month, age) {
  const row = cell(month, age)
  if (!row) return `${month} · M${age} · 尚无观测结果`
  return `${row.activity_month} · M${age} · ${row.period_complete ? '完整月份' : '未完整观测期'}`
}

function download(kind) {
  const content = kind === 'csv' ? result.value.csv : result.value.sql
  const blob = new Blob([content], { type: kind === 'csv' ? 'text/csv;charset=utf-8' : 'text/sql;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = kind === 'csv' ? 'cohort-table.csv' : 'cohort-analysis.sql'
  anchor.click()
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.cohort-page{max-width:1180px;margin:40px auto;padding:0 24px 80px;color:var(--color-text,#18252d)}.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:16px 0}.intro,.hint,.footnote{line-height:1.7;color:var(--color-text-secondary,#546374)}.upload-panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:28px 0}.file-label{display:inline-flex;align-items:center;gap:14px;font-weight:650}.file-label input{max-width:100%;font-weight:400}.file-name{margin-left:12px;color:var(--color-accent,#087f8c)}.mapping-grid{display:grid;grid-template-columns:repeat(3,minmax(140px,1fr)) auto;gap:14px;align-items:end;margin:20px 0}.mapping-grid label,.actions label{display:grid;gap:6px;font-size:13px}select,input{padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit;min-width:0}button{border:0;border-radius:8px;padding:11px 16px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer}button:disabled{opacity:.5;cursor:default}.preview-wrap{margin-top:24px}.preview-wrap>span{margin-left:12px;color:#65767b;font-size:13px}.table-wrap{overflow:auto;margin-top:12px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:280px;overflow:hidden;text-overflow:ellipsis}.error{color:#c33;margin:14px 0}.summary{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:28px 0}.summary article{border:1px solid #a6b4b8;border-radius:12px;padding:18px}.summary strong{display:block;font-size:25px}.summary span{color:#65767b}.result-heading{display:flex;justify-content:space-between;align-items:end;gap:20px}.result-heading h2{margin:8px 0}.result-heading p{margin:8px 0;color:#65767b}.actions{display:flex;gap:10px;align-items:end;flex-wrap:wrap}.secondary{background:transparent;border:1px solid #789096;color:var(--color-accent,#087f8c)}.heatmap-wrap{max-height:70vh}.heatmap th,.heatmap td{text-align:center}.heatmap thead th{position:sticky;top:0;background:var(--color-bg,#fff);z-index:2}.heatmap .cohort-col{position:sticky;left:0;text-align:left;background:var(--color-bg,#fff);z-index:1}.heatmap thead .cohort-col{z-index:3}.heat-cell{min-width:72px;font-variant-numeric:tabular-nums}.period-incomplete{outline:1px dashed #b46600;outline-offset:-3px}.complete{color:#168451}.incomplete{color:#ad6900}.footnote{font-size:13px;margin-top:14px}@media(max-width:850px){.mapping-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.result-heading{align-items:start;flex-direction:column}.actions{width:100%}}@media(max-width:560px){.cohort-page{padding:0 15px 48px}.upload-panel{padding:15px}.mapping-grid,.summary{grid-template-columns:1fr}.summary{gap:8px}.summary article{padding:13px}}
</style>
