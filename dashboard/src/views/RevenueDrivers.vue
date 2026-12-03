<template>
  <section class="drivers-page">
    <p class="eyebrow">REVENUE DRIVERS</p>
    <h1>Explain a revenue change</h1>
    <p class="intro">Compare two periods and see each group’s arithmetic contribution to the total change. This is a breakdown of the observed amounts, not a causal explanation.</p>

    <section class="panel upload-panel">
      <h2>1. Upload revenue CSV</h2>
      <p>Choose a CSV containing an amount, a period, and a group such as region, product, or channel.</p>
      <label class="file-picker">
        <span>{{ fileName || 'Choose CSV file' }}</span>
        <input type="file" accept=".csv,text/csv" @change="loadFile">
      </label>
      <p v-if="csvText" class="file-meta">CSV preview is ready below.</p>
    </section>

    <section v-if="columns.length" class="panel mapping-panel">
      <h2>2. Map columns and periods</h2>
      <div class="mapping-grid">
        <label>Amount column
          <select v-model="amountColumn" aria-label="Amount column">
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
        <label>Period column
          <select v-model="periodColumn" aria-label="Period column" @change="loadPeriods">
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
        <label>Breakdown dimension
          <select v-model="dimensionColumn" aria-label="Breakdown dimension">
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
        <label>Baseline period
          <select v-model="baselinePeriod" aria-label="Baseline period" :disabled="!periodValues.length">
            <option v-for="period in periodValues" :key="period" :value="period">{{ period }}</option>
          </select>
        </label>
        <label>Current period
          <select v-model="currentPeriod" aria-label="Current period" :disabled="!periodValues.length">
            <option v-for="period in periodValues" :key="period" :value="period">{{ period }}</option>
          </select>
        </label>
      </div>
      <p v-if="periodValues.length < 2" class="hint">Select a period column with at least two distinct values to compare periods.</p>
      <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">{{ busy ? 'Calculating…' : 'Calculate contributions' }}</button>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <section v-if="previewRows.length" class="panel preview-panel">
      <h2>CSV preview</h2>
      <div class="table-scroll">
        <table>
          <thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead>
          <tbody>
            <tr v-for="(row, index) in previewRows" :key="index">
              <td v-for="column in columns" :key="column">{{ row[column] }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <template v-if="analysis">
      <section class="summary-grid" aria-label="Period totals">
        <article class="summary-card"><span>Baseline · {{ analysis.baseline_period }}</span><strong>{{ formatAmount(analysis.baseline_total) }}</strong></article>
        <article class="summary-card"><span>Current · {{ analysis.current_period }}</span><strong>{{ formatAmount(analysis.current_total) }}</strong></article>
        <article class="summary-card change-card"><span>Total change</span><strong>{{ signedAmount(analysis.total_change) }}</strong></article>
        <article class="summary-card"><span>Contribution reconciliation</span><strong>{{ formatAmount(analysis.reconciliation_delta) }}</strong><small>Expected 0</small></article>
      </section>

      <section class="panel result-panel">
        <div class="section-heading">
          <div>
            <h2>Contribution waterfall</h2>
            <p>{{ analysis.dimension_column }} contributions bridge {{ analysis.baseline_period }} to {{ analysis.current_period }}.</p>
          </div>
          <div class="exports">
            <button class="secondary" :disabled="exporting" @click="download('csv')">Download CSV</button>
            <button class="secondary" :disabled="exporting" @click="download('html')">Download HTML</button>
          </div>
        </div>
        <div class="waterfall-scroll" role="img" :aria-label="`Waterfall of contributions by ${analysis.dimension_column}`">
          <svg :viewBox="`0 0 ${chart.width} ${chart.height}`" :width="chart.width" :height="chart.height" xmlns="http://www.w3.org/2000/svg">
            <line class="zero-line" :x1="chart.left" :x2="chart.width - chart.right" :y1="chart.zeroY" :y2="chart.zeroY" />
            <g v-for="(bar, index) in chart.bars" :key="`${bar.label}-${index}`">
              <line v-if="index > 0" class="connector" :x1="bar.x - chart.gap" :x2="bar.x" :y1="bar.connectorY" :y2="bar.connectorY" />
              <rect :class="['bar', bar.kind]" :x="bar.x" :y="bar.y" :width="chart.barWidth" :height="bar.barHeight" rx="3">
                <title>{{ bar.label }}: {{ formatAmount(bar.value) }}</title>
              </rect>
              <text class="bar-value" :x="bar.x + chart.barWidth / 2" :y="bar.labelY" text-anchor="middle">{{ compactAmount(bar.value) }}</text>
              <text class="bar-name" :x="bar.x + chart.barWidth / 2" :y="chart.height - 20" text-anchor="middle">{{ truncate(bar.label) }}</text>
            </g>
          </svg>
        </div>
        <p class="chart-note">Bars show starting and ending totals, with each group’s signed contribution between them.</p>
      </section>

      <section class="panel table-panel">
        <h2>Ranked contributions</h2>
        <div class="table-scroll">
          <table>
            <thead><tr><th>Rank</th><th>{{ analysis.dimension_column }}</th><th>Baseline</th><th>Current</th><th>Contribution</th></tr></thead>
            <tbody>
              <tr v-for="(group, index) in analysis.groups" :key="group.dimension">
                <td>{{ index + 1 }}</td>
                <td>{{ group.dimension }}</td>
                <td>{{ formatAmount(group.baseline) }}</td>
                <td>{{ formatAmount(group.current) }}</td>
                <td :class="Number(group.contribution) < 0 ? 'negative' : 'positive'">{{ signedAmount(group.contribution) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const csvText = ref('')
const fileName = ref('')
const columns = ref([])
const previewRows = ref([])
const periodValues = ref([])
const amountColumn = ref('')
const periodColumn = ref('')
const dimensionColumn = ref('')
const baselinePeriod = ref('')
const currentPeriod = ref('')
const analysis = ref(null)
const busy = ref(false)
const exporting = ref(false)
const error = ref('')

const canAnalyze = computed(() => Boolean(
  csvText.value && amountColumn.value && periodColumn.value && dimensionColumn.value &&
  baselinePeriod.value && currentPeriod.value && baselinePeriod.value !== currentPeriod.value
))

const chart = computed(() => {
  const result = analysis.value
  if (!result) return { width: 760, height: 340, bars: [], left: 36, right: 24, zeroY: 250, barWidth: 48, gap: 24 }

  const entries = [
    { label: result.baseline_period, value: result.baseline_total, start: 0, end: Number(result.baseline_total), kind: 'total' },
  ]
  let running = Number(result.baseline_total)
  for (const group of result.groups) {
    const contribution = Number(group.contribution)
    entries.push({ label: group.dimension, value: group.contribution, start: running, end: running + contribution, kind: contribution < 0 ? 'decrease' : 'increase' })
    running += contribution
  }
  entries.push({ label: result.current_period, value: result.current_total, start: 0, end: Number(result.current_total), connector: running, kind: 'total' })

  const width = Math.max(760, entries.length * 104 + 72)
  const height = 340
  const left = 36
  const right = 24
  const top = 44
  const bottom = 264
  const values = entries.flatMap(item => [item.start, item.end]).concat(0)
  let min = Math.min(...values)
  let max = Math.max(...values)
  if (min === max) { min -= 1; max += 1 }
  const padding = (max - min) * 0.08
  min -= padding
  max += padding
  const y = value => bottom - ((value - min) / (max - min)) * (bottom - top)
  const barWidth = 48
  const gap = (width - left - right - entries.length * barWidth) / (entries.length - 1 || 1)
  const bars = entries.map((item, index) => {
    const x = left + index * (barWidth + gap)
    const yStart = y(item.start)
    const yEnd = y(item.end)
    const topY = Math.min(yStart, yEnd)
    return {
      ...item,
      x,
      y: topY,
      barHeight: Math.max(2, Math.abs(yEnd - yStart)),
      connectorY: y(item.connector ?? item.start),
      labelY: topY > top + 24 ? topY - 8 : Math.min(bottom - 8, Math.max(yStart, yEnd) + 18),
    }
  })
  return { width, height, bars, left, right, zeroY: y(0), barWidth, gap }
})

watch([amountColumn, periodColumn, dimensionColumn, baselinePeriod, currentPeriod], () => {
  analysis.value = null
})

async function requestPreview(period = '') {
  const payload = { csv: csvText.value }
  if (period) payload.period_column = period
  const result = await request('/api/demo/revenue-drivers/preview', payload)
  columns.value = result.columns || []
  previewRows.value = result.preview || []
  if (period) {
    periodValues.value = result.period_values || []
    if (!periodValues.value.includes(baselinePeriod.value)) baselinePeriod.value = periodValues.value[0] || ''
    if (!periodValues.value.includes(currentPeriod.value) || currentPeriod.value === baselinePeriod.value) {
      currentPeriod.value = periodValues.value.at(-1) || ''
    }
  }
}

async function loadFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  error.value = ''
  analysis.value = null
  if (file.size > 4 * 1024 * 1024) {
    error.value = 'CSV file must be 4 MiB or smaller.'
    return
  }
  try {
    csvText.value = await file.text()
    fileName.value = file.name
    const result = await request('/api/demo/revenue-drivers/preview', { csv: csvText.value })
    columns.value = result.columns || []
    previewRows.value = result.preview || []
    amountColumn.value = chooseColumn(columns.value, [/amount/i, /revenue/i, /sales/i])
    periodColumn.value = chooseColumn(columns.value, [/period/i, /date/i, /month/i, /quarter/i])
    dimensionColumn.value = chooseColumn(columns.value, [/region/i, /product/i, /channel/i])
    if (!dimensionColumn.value) dimensionColumn.value = columns.value.find(column => column !== amountColumn.value && column !== periodColumn.value) || ''
    await requestPreview(periodColumn.value)
  } catch (exception) {
    error.value = exception.message
    columns.value = []
    previewRows.value = []
    periodValues.value = []
  }
}

async function loadPeriods() {
  error.value = ''
  periodValues.value = []
  baselinePeriod.value = ''
  currentPeriod.value = ''
  if (!periodColumn.value || !csvText.value) return
  try {
    await requestPreview(periodColumn.value)
  } catch (exception) {
    error.value = exception.message
  }
}

async function analyze() {
  if (busy.value || !canAnalyze.value) return
  busy.value = true
  error.value = ''
  try {
    analysis.value = await request('/api/demo/revenue-drivers/analyze', analysisPayload())
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = false
  }
}

async function download(format) {
  if (exporting.value) return
  exporting.value = true
  error.value = ''
  try {
    const response = await fetch(`/api/demo/revenue-drivers/export/${format}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(analysisPayload()),
    })
    if (!response.ok) {
      const result = await response.json()
      throw new Error(result.detail || 'Export failed')
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `revenue-drivers-${dimensionColumn.value}.${format}`
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (exception) {
    error.value = exception.message
  } finally {
    exporting.value = false
  }
}

function analysisPayload() {
  return {
    csv: csvText.value,
    amount_column: amountColumn.value,
    period_column: periodColumn.value,
    dimension_column: dimensionColumn.value,
    baseline_period: baselinePeriod.value,
    current_period: currentPeriod.value,
  }
}

async function request(url, payload) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const result = await response.json()
  if (!response.ok) throw new Error(result.detail || 'Could not process this CSV.')
  return result
}

function chooseColumn(options, patterns) {
  return options.find(column => patterns.some(pattern => pattern.test(column))) || ''
}

function formatAmount(value) {
  const raw = String(value ?? '0')
  const [integer, fraction] = raw.split('.')
  const sign = integer.startsWith('-') ? '-' : ''
  const digits = sign ? integer.slice(1) : integer
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${sign}${grouped}${fraction ? `.${fraction}` : ''}`
}

function signedAmount(value) {
  const amount = String(value ?? '0')
  return Number(amount) > 0 ? `+${formatAmount(amount)}` : formatAmount(amount)
}

function compactAmount(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(number)
}

function truncate(value) {
  const label = String(value)
  return label.length > 13 ? `${label.slice(0, 12)}…` : label
}
</script>

<style scoped>
.drivers-page{max-width:1180px;margin:40px auto;padding:0 24px 80px;color:var(--color-text,#1c2730)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:14px 0}
h2{font-size:19px;margin:0 0 12px}
p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.intro{max-width:780px;margin-bottom:26px}
.panel,.summary-card{border:1px solid var(--color-border,#c7d1d5);border-radius:12px;background:var(--color-bg-elevated,#fff);padding:22px;margin:16px 0}
.upload-panel p,.result-panel p{margin:5px 0 15px}
.file-picker{display:inline-flex;align-items:center;gap:12px;padding:11px 15px;border:1px solid var(--color-accent,#087f8c);border-radius:8px;color:var(--color-accent,#087f8c);cursor:pointer}
.file-picker input{max-width:220px}
.file-meta,.hint,.chart-note{font-size:13px}
.mapping-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin:18px 0}
.mapping-grid label{display:grid;gap:7px;font-size:13px;font-weight:600}
select{width:100%;min-height:40px;padding:8px;border:1px solid var(--color-border,#aab8be);border-radius:7px;background:var(--color-bg-elevated,#fff);color:inherit}
button{border:0;border-radius:8px;padding:10px 15px;cursor:pointer;font:inherit}
button:disabled{opacity:.55;cursor:default}
.primary{background:var(--color-accent,#087f8c);color:#fff;margin-top:6px}
.secondary{background:transparent;color:var(--color-accent,#087f8c);border:1px solid var(--color-accent,#087f8c)}
.error{color:#b42318;background:#fff1ef;border-radius:8px;padding:12px}
.table-scroll{width:100%;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:10px;border-bottom:1px solid var(--color-border,#d5dee2);white-space:nowrap}
th{font-weight:650;color:var(--color-text-secondary,#546374)}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}
.summary-card{display:flex;flex-direction:column;gap:10px;margin:0;min-width:0}
.summary-card span,.summary-card small{color:var(--color-text-secondary,#546374);font-size:13px}
.summary-card strong{font-size:clamp(19px,2vw,27px);overflow-wrap:anywhere}
.change-card strong{color:var(--color-accent,#087f8c)}
.section-heading{display:flex;justify-content:space-between;align-items:flex-start;gap:16px}
.exports{display:flex;flex-wrap:wrap;gap:8px}
.waterfall-scroll{overflow:auto;padding:8px 0}
.waterfall-scroll svg{display:block;max-width:none}
.zero-line{stroke:#8b9aa1;stroke-width:1}
.connector{stroke:#89969b;stroke-width:1;stroke-dasharray:4 4}
.bar.total{fill:#537d91}.bar.increase{fill:#25a17b}.bar.decrease{fill:#d07862}
.bar-value{font-size:11px;fill:currentColor}
.bar-name{font-size:11px;fill:currentColor}
.chart-note{margin:2px 0 0}
.negative{color:#b54732}.positive{color:#187653}
@media(max-width:780px){.summary-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.drivers-page{padding:0 16px 48px}.section-heading{flex-direction:column}}
@media(max-width:440px){.summary-grid{grid-template-columns:1fr}.panel{padding:16px}.file-picker{display:flex;flex-direction:column;align-items:flex-start}}
</style>
