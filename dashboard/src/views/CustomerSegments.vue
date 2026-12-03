<template>
  <main class="segments-page">
    <p class="eyebrow">WAREHOUSE LAB / CUSTOMER RFM</p>
    <h1>Customer Segments</h1>
    <p class="intro">Upload an orders CSV, map its customer, order, date, and value columns, then inspect each customer’s recency, frequency, and net monetary value.</p>

    <section class="panel">
      <h2>1. Upload order history</h2>
      <p>Use one order per row. The mapped order value is summed as supplied; negative values reduce customer value as refunds. Rows after the analysis date are excluded.</p>
      <label class="file-picker">Choose orders CSV
        <input type="file" accept=".csv,text/csv" @change="loadFile">
      </label>
      <span v-if="fileName" class="file-meta">{{ fileName }} · {{ preview?.row_count || 0 }} rows</span>

      <div v-if="columns.length" class="mapping-grid">
        <label>Customer ID
          <select v-model="customerColumn" aria-label="Customer ID column"><option value="">Select customer ID</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Order ID
          <select v-model="orderColumn" aria-label="Order ID column"><option value="">Select order ID</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Order date
          <select v-model="dateColumn" aria-label="Order date column"><option value="">Select order date</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Order value
          <select v-model="valueColumn" aria-label="Order value column"><option value="">Select order value</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
      </div>

      <div v-if="columns.length" class="controls-grid">
        <label>Analysis date
          <input v-model="analysisDate" type="date" aria-label="Analysis date">
        </label>
        <label>Recent within (days)
          <input v-model.number="recencyDays" type="number" min="0" step="1" aria-label="Recent within days">
        </label>
        <label>Frequent at (orders)
          <input v-model.number="minFrequency" type="number" min="1" step="1" aria-label="Frequent at orders">
        </label>
        <label>High value at (mapped value units)
          <input v-model="minMonetaryValue" type="number" min="0" step="any" aria-label="High value threshold">
        </label>
      </div>
      <p class="hint">Frequency counts distinct order IDs. Monetary value sums the mapped order values, so use a net order value column when refunds are already included. Analysis date is inclusive.</p>
      <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">{{ busy ? 'Calculating…' : 'Calculate customer segments' }}</button>
      <p v-if="error" class="error" role="alert">{{ error }}</p>

      <div v-if="preview?.preview?.length" class="preview-wrap">
        <strong>CSV preview</strong>
        <div class="table-scroll"><table><thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in preview.preview" :key="index"><td v-for="column in columns" :key="column">{{ row[column] }}</td></tr></tbody>
        </table></div>
      </div>
    </section>

    <template v-if="result">
      <section class="summary-grid" aria-label="Analysis totals">
        <article><strong>{{ result.customer_count }}</strong><span>Distinct customers</span></article>
        <article><strong>{{ result.eligible_order_count }}</strong><span>Eligible distinct orders</span></article>
        <article><strong>{{ result.eligible_row_count }}</strong><span>Rows included · {{ result.excluded_future_row_count }} after analysis date excluded</span></article>
        <article><strong>{{ result.total_monetary_value }}</strong><span>Total net mapped value</span></article>
      </section>

      <section class="rules panel">
        <div><h2>How segments are assigned</h2><p>Segments are exclusive. Lapsed takes priority; the other groups include only recent customers. Counts therefore add up to all analyzed customers.</p></div>
        <ul>
          <li><strong>High value:</strong> recency ≤ {{ result.thresholds.recency_days }} days, frequency ≥ {{ result.thresholds.min_frequency }}, and monetary value ≥ {{ result.thresholds.min_monetary_value }}.</li>
          <li><strong>Frequent:</strong> recent and at the frequency threshold, below the high-value threshold.</li>
          <li><strong>Recent:</strong> within the recency window, below the frequency threshold.</li>
          <li><strong>Lapsed:</strong> last order more than {{ result.thresholds.recency_days }} days before the analysis date.</li>
        </ul>
        <p class="hint">Recency is the calendar-day difference between the analysis date and latest eligible order. Monetary value is the sum of mapped values through that date, including negative refund adjustments.</p>
      </section>

      <section class="segment-grid" aria-label="Customer segment counts and revenue contribution">
        <button v-for="segment in result.segments" :key="segment.name" class="segment-card" :class="{ selected: selectedSegment === segment.name }" :aria-pressed="selectedSegment === segment.name" @click="selectedSegment = segment.name">
          <span>{{ segment.name }}</span><strong>{{ segment.customer_count }}</strong><small>customers</small><span class="segment-revenue">{{ segment.revenue_contribution }} net value · {{ segment.revenue_share_pct }}%</span>
        </button>
      </section>

      <section class="panel customers-panel">
        <div class="section-heading">
          <div><h2>{{ selectedSegment }} customers</h2><p>As of {{ result.analysis_date }} · {{ filteredCustomers.length }} shown in this segment</p></div>
          <div class="actions">
            <label class="search-label">Search customer ID
              <input v-model.trim="search" type="search" placeholder="Search customer ID" aria-label="Search customer ID">
            </label>
            <button class="secondary" :disabled="exporting || !selectedCount" @click="downloadSelected">{{ exporting ? 'Preparing…' : `Download ${selectedSegment} CSV` }}</button>
          </div>
        </div>
        <div class="table-scroll"><table>
          <thead><tr><th>Customer ID</th><th>Last order</th><th>Recency (days)</th><th>Frequency (orders)</th><th>Monetary value</th></tr></thead>
          <tbody><tr v-for="customer in filteredCustomers" :key="customer.customer_id">
            <td>{{ customer.customer_id }}</td><td>{{ customer.last_order_date }}</td><td>{{ customer.recency_days }}</td><td>{{ customer.frequency }}</td><td>{{ customer.monetary_value }}</td>
          </tr><tr v-if="!filteredCustomers.length"><td colspan="5" class="empty">No customers match this segment and search.</td></tr></tbody>
        </table></div>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const MAX_BYTES = 4 * 1024 * 1024
const csvText = ref('')
const fileName = ref('')
const columns = ref([])
const preview = ref(null)
const customerColumn = ref('')
const orderColumn = ref('')
const dateColumn = ref('')
const valueColumn = ref('')
const analysisDate = ref(new Date().toISOString().slice(0, 10))
const recencyDays = ref(90)
const minFrequency = ref(3)
const minMonetaryValue = ref('500')
const result = ref(null)
const selectedSegment = ref('')
const search = ref('')
const busy = ref(false)
const exporting = ref(false)
const error = ref('')

const canAnalyze = computed(() => Boolean(csvText.value && customerColumn.value && orderColumn.value && dateColumn.value && valueColumn.value && analysisDate.value))
const filteredCustomers = computed(() => (result.value?.customers || []).filter(customer =>
  customer.segment === selectedSegment.value && customer.customer_id.toLowerCase().includes(search.value.toLowerCase())
))
const selectedCount = computed(() => (result.value?.customers || []).filter(customer => customer.segment === selectedSegment.value).length)

watch([customerColumn, orderColumn, dateColumn, valueColumn, analysisDate, recencyDays, minFrequency, minMonetaryValue], () => { result.value = null })

function chooseColumn(names, patterns) {
  return names.find(name => patterns.some(pattern => pattern.test(name))) || ''
}

async function loadFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  error.value = ''
  result.value = null
  csvText.value = ''
  fileName.value = ''
  columns.value = []
  preview.value = null
  if (file.size > MAX_BYTES) { error.value = 'CSV must be 4 MiB or smaller.'; return }
  try {
    csvText.value = (await file.text()).replace(/^\uFEFF/, '')
    fileName.value = file.name
    const response = await fetch('/api/demo/customer-segments/preview', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv_text: csvText.value }),
    })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not read this CSV.')
    preview.value = body
    columns.value = body.columns
    customerColumn.value = chooseColumn(columns.value, [/customer/i, /client/i, /buyer/i, /客户/])
    orderColumn.value = chooseColumn(columns.value, [/order.*id/i, /订单.*号/])
    dateColumn.value = chooseColumn(columns.value, [/order.*date/i, /ordered.*at/i, /purchase.*date/i, /日期/])
    valueColumn.value = chooseColumn(columns.value, [/order.*value/i, /amount/i, /revenue/i, /total/i, /value/i, /金额/])
  } catch (exception) {
    csvText.value = ''; fileName.value = ''; columns.value = []; preview.value = null
    error.value = exception.message || 'Could not read this CSV.'
  }
}

function analysisPayload() {
  return {
    csv_text: csvText.value,
    customer_column: customerColumn.value,
    order_column: orderColumn.value,
    date_column: dateColumn.value,
    value_column: valueColumn.value,
    analysis_date: analysisDate.value,
    recency_days: recencyDays.value,
    min_frequency: minFrequency.value,
    min_monetary_value: minMonetaryValue.value,
  }
}

async function analyze() {
  if (busy.value || !canAnalyze.value) return
  busy.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/customer-segments/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(analysisPayload()),
    })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not calculate customer segments.')
    result.value = body
    selectedSegment.value = ['High value', 'Frequent', 'Recent', 'Lapsed'].find(name => body.segments.find(segment => segment.name === name)?.customer_count > 0) || 'Lapsed'
    search.value = ''
  } catch (exception) {
    error.value = exception.message || 'Analysis failed.'
  } finally { busy.value = false }
}

async function downloadSelected() {
  if (exporting.value || !selectedCount.value) return
  exporting.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/customer-segments/export/csv', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...analysisPayload(), segment: selectedSegment.value }),
    })
    if (!response.ok) {
      const body = await response.json()
      throw new Error(body.detail || 'Could not export this segment.')
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `customer-segments-${selectedSegment.value.toLowerCase().replaceAll(' ', '-')}.csv`
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (exception) {
    error.value = exception.message || 'Export failed.'
  } finally { exporting.value = false }
}
</script>

<style scoped>
.segments-page{max-width:1240px;margin:38px auto;padding:0 24px 76px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:12px 0}
.intro,.panel>p,.hint,.rules p,.rules li,.section-heading p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:24px 0;background:var(--color-bg-elevated,#fff)}
.panel h2{margin:0 0 8px}.panel>p{margin:8px 0 16px}
.file-picker{display:inline-flex;gap:12px;align-items:center;border:1px solid #789096;border-radius:8px;padding:10px 14px;cursor:pointer;color:var(--color-accent,#087f8c);font-weight:650}
.file-picker input{max-width:250px;font-weight:400}.file-meta{margin-left:12px;color:#65767b;font-size:13px}
.mapping-grid,.controls-grid{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:14px;margin:20px 0}
label{display:grid;gap:6px;font-size:13px;font-weight:600}
select,input{padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit;min-width:0;font:inherit}
.hint{font-size:13px;margin:14px 0}.primary,.secondary{border:0;border-radius:8px;padding:11px 16px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer}.primary:disabled,.secondary:disabled{opacity:.5;cursor:default}
.secondary{background:transparent;border:1px solid #789096;color:var(--color-accent,#087f8c)}.error{color:#c33;margin:14px 0}
.preview-wrap{margin-top:22px}.table-scroll{overflow:auto;margin-top:12px;max-height:60vh}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:300px;overflow:hidden;text-overflow:ellipsis}.empty{text-align:center;color:#65767b;padding:24px}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:24px 0}.summary-grid article{border:1px solid #a6b4b8;border-radius:12px;padding:16px;background:var(--color-bg-elevated,#fff)}.summary-grid strong{display:block;font-size:24px;font-variant-numeric:tabular-nums}.summary-grid span{display:block;color:#65767b;font-size:12px;margin-top:6px}
.rules{display:grid;grid-template-columns:minmax(200px,.75fr) minmax(0,1.5fr);gap:6px 24px}.rules p{margin:0}.rules ul{margin:0;padding-left:20px}.rules li{margin-bottom:6px}.rules .hint{grid-column:1/-1;margin-top:8px}
.segment-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:20px 0}.segment-card{display:grid;justify-items:start;gap:4px;text-align:left;border:1px solid #a6b4b8;border-radius:12px;padding:16px;background:var(--color-bg-elevated,#fff);color:inherit;cursor:pointer}.segment-card.selected{border-color:var(--color-accent,#087f8c);box-shadow:0 0 0 2px color-mix(in srgb,var(--color-accent,#087f8c) 20%,transparent)}.segment-card>span:first-child{font-weight:650}.segment-card strong{font-size:28px}.segment-card small,.segment-revenue{color:#65767b}.segment-revenue{font-size:12px;margin-top:6px}
.customers-panel{margin-top:24px}.section-heading{display:flex;align-items:end;justify-content:space-between;gap:18px}.section-heading h2{margin:0 0 6px}.section-heading p{margin:0}.actions{display:flex;align-items:end;gap:10px;flex-wrap:wrap}.search-label{min-width:180px}
@media(max-width:900px){.mapping-grid,.controls-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.summary-grid,.segment-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.section-heading{align-items:start;flex-direction:column}.actions{width:100%}}
@media(max-width:560px){.segments-page{padding:0 15px 48px}.panel{padding:15px}.mapping-grid,.controls-grid,.summary-grid,.segment-grid,.rules{grid-template-columns:1fr}.rules .hint{grid-column:auto}.file-meta{display:block;margin:10px 0}.file-picker{align-items:start;flex-direction:column}.actions{align-items:stretch;flex-direction:column}}
</style>
