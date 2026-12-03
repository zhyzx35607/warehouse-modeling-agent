<template>
  <section class="planner-page">
    <p class="eyebrow">WAREHOUSE LAB / INVENTORY PLANNER</p>
    <h1>Build a reorder worksheet</h1>
    <p class="intro">Combine sales history with current stock to see which SKUs may run short. Review the assumptions, adjust supplier lead times and pack sizes, then edit quantities before downloading a worksheet.</p>

    <section class="panel upload-panel">
      <h2>1. Upload sales and stock CSVs</h2>
      <div class="file-grid">
        <label class="file-card">
          <strong>Sales history</strong>
          <span>{{ sales.fileName || 'Choose a sales CSV' }}</span>
          <input type="file" accept=".csv,text/csv" @change="loadFile($event, 'sales')">
          <small v-if="sales.columns.length">{{ sales.columns.length }} columns · {{ sales.preview.length }} preview rows</small>
        </label>
        <label class="file-card">
          <strong>Current stock</strong>
          <span>{{ stock.fileName || 'Choose a stock CSV' }}</span>
          <input type="file" accept=".csv,text/csv" @change="loadFile($event, 'stock')">
          <small v-if="stock.columns.length">{{ stock.columns.length }} columns · {{ stock.preview.length }} preview rows</small>
        </label>
      </div>
      <p class="hint">Use one sales row per SKU and date, with units sold as a positive quantity. Stock should have one row per SKU. Both files together may be up to 4 MiB.</p>
    </section>

    <section v-if="sales.columns.length && stock.columns.length" class="panel mapping-panel">
      <h2>2. Map columns and set target cover</h2>
      <div class="mapping-grid">
        <label>Sales SKU
          <select v-model="mapping.sales_sku"><option value="">Select a column</option><option v-for="column in sales.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Sales date
          <select v-model="mapping.sales_date"><option value="">Select a column</option><option v-for="column in sales.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Units sold
          <select v-model="mapping.sales_quantity"><option value="">Select a column</option><option v-for="column in sales.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Stock SKU
          <select v-model="mapping.stock_sku"><option value="">Select a column</option><option v-for="column in stock.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>On hand
          <select v-model="mapping.stock_on_hand"><option value="">Select a column</option><option v-for="column in stock.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>On order <span class="optional">optional</span>
          <select v-model="mapping.stock_on_order"><option value="">No on-order column</option><option v-for="column in stock.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Supplier <span class="optional">optional</span>
          <select v-model="mapping.stock_supplier"><option value="">No supplier column</option><option v-for="column in stock.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Lead time in days <span class="optional">optional</span>
          <select v-model="mapping.stock_lead_time"><option value="">Use default</option><option v-for="column in stock.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label>Pack size <span class="optional">optional</span>
          <select v-model="mapping.stock_pack_size"><option value="">Use 1 unit</option><option v-for="column in stock.columns" :key="column" :value="column">{{ column }}</option></select>
        </label>
        <label class="cover-field">Target cover after arrival
          <span class="input-with-unit"><input v-model.number="targetCoverDays" type="number" min="0" step="1"><span>days</span></span>
        </label>
      </div>
      <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">{{ busy ? 'Calculating…' : analysis ? 'Recalculate worksheet' : 'Calculate reorder suggestions' }}</button>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <section v-if="analysis" class="results">
      <div class="assumptions panel">
        <strong>How to read this worksheet</strong>
        <p>Daily sales use the average units sold across observed calendar days from {{ analysis.period?.start || 'the first sales date' }} to {{ analysis.period?.end || 'the last sales date' }}. Target stock covers supplier lead time plus {{ targetCoverDays }} additional days. Stock already on order is subtracted before pack-size rounding.</p>
        <ul v-if="analysis.assumptions?.length"><li v-for="(assumption, index) in analysis.assumptions" :key="index">{{ assumption }}</li></ul>
        <p class="draft-note">This is an editable planning worksheet. Downloading it does not submit an order or contact a supplier.</p>
      </div>

      <div class="summary-grid">
        <article class="summary-card"><span>SKUs</span><strong>{{ viewRows.length }}</strong></article>
        <article class="summary-card"><span>Suggested to reorder</span><strong>{{ reorderCount }}</strong></article>
        <article class="summary-card"><span>Needs sales-history review</span><strong>{{ missingHistoryCount }}</strong></article>
        <article class="summary-card"><span>Worksheet units</span><strong>{{ formatNumber(worksheetUnits) }}</strong></article>
      </div>

      <section v-for="group in supplierGroups" :key="group.key" class="panel supplier-panel">
        <div class="supplier-heading">
          <div>
            <p class="supplier-label">SUPPLIER</p>
            <h2>{{ group.name }}</h2>
            <p>{{ group.rows.length }} SKU{{ group.rows.length === 1 ? '' : 's' }}</p>
          </div>
          <label class="lead-time-control">Supplier lead time
            <span class="input-with-unit"><input type="number" min="0" step="1" :value="groupLeadTime(group)" @change="setSupplierLeadTime(group, $event)"><span>days</span></span>
          </label>
        </div>
        <div class="table-scroll">
          <table>
            <thead><tr>
              <th>SKU / calculation</th><th>History</th><th>Daily sales</th><th>Stock</th><th>On order</th><th>Days cover</th><th>Pack size</th><th>Suggested</th><th>Worksheet qty</th>
            </tr></thead>
            <tbody>
              <tr v-for="row in group.rows" :key="row.sku">
                <td class="sku-cell">
                  <strong>{{ row.sku }}</strong>
                  <details class="breakdown">
                    <summary>Calculation breakdown</summary>
                    <p v-if="row.breakdown && typeof row.breakdown === 'string'">{{ row.breakdown }}</p>
                    <dl v-else-if="row.breakdown && !Array.isArray(row.breakdown)">
                      <template v-for="([key, value]) in breakdownEntries(row.breakdown)" :key="key"><dt>{{ humanize(key) }}</dt><dd>{{ displayValue(value) }}</dd></template>
                    </dl>
                    <p v-else-if="Array.isArray(row.breakdown)">{{ row.breakdown.join(' · ') }}</p>
                    <p v-if="isNoHistory(row)">No usable sales dates or quantities were found, so the daily rate and suggested quantity are unknown.</p>
                    <p v-else>Current worksheet: {{ formatNumber(row.daily_sales) }} units/day × ({{ formatNumber(row.lead_time_days) }} lead-time days + {{ formatNumber(targetCoverDays) }} target-cover days) = {{ formatNumber(row.target_stock) }} target units; subtract {{ formatNumber(row.on_hand) }} on hand and {{ formatNumber(row.on_order) }} on order, then round up {{ formatNumber(row.net_need) }} needed units to a pack of {{ formatNumber(row.pack_size) }}.</p>
                    <p v-if="isNoHistory(row)" class="history-callout">{{ row.history_reason || 'A missing or unusable history is not treated as zero demand.' }}</p>
                  </details>
                </td>
                <td><span :class="['history-badge', historyClass(row)]">{{ historyLabel(row) }}</span></td>
                <td>{{ isNoHistory(row) ? '—' : `${formatNumber(row.daily_sales)} / day` }}</td>
                <td>{{ formatNumber(row.on_hand) }}</td>
                <td>{{ formatNumber(row.on_order) }}</td>
                <td>{{ row.days_cover == null ? '—' : `${formatNumber(row.days_cover)} days` }}</td>
                <td><input class="small-input" type="number" min="1" step="1" :value="row.pack_size" :aria-label="`Pack size for ${row.sku}`" @change="setPackSize(row, $event)"></td>
                <td>{{ row.suggested_quantity == null ? 'Review' : formatNumber(row.suggested_quantity) }}</td>
                <td><input class="quantity-input" type="number" min="0" step="1" :value="worksheetQuantity(row) ?? ''" :aria-label="`Worksheet quantity for ${row.sku}`" :placeholder="row.suggested_quantity == null ? 'Enter qty' : ''" @change="setQuantityOverride(row, $event)"><small v-if="hasOverride(row)" class="override-label">Manual override</small></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <div class="export-bar">
        <p>Review each quantity before you use this draft worksheet.</p>
        <button class="primary" :disabled="!viewRows.length" @click="downloadWorksheet">Download reorder worksheet CSV</button>
      </div>
    </section>
  </section>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'

const MAX_BYTES = 4 * 1024 * 1024
const sales = reactive({ fileName: '', csv: '', columns: [], preview: [] })
const stock = reactive({ fileName: '', csv: '', columns: [], preview: [] })
const mapping = reactive({ sales_sku: '', sales_date: '', sales_quantity: '', stock_sku: '', stock_on_hand: '', stock_on_order: '', stock_supplier: '', stock_lead_time: '', stock_pack_size: '' })
const targetCoverDays = ref(14)
const analysis = ref(null)
const busy = ref(false)
const error = ref('')
const editedSupplierLeadTimes = reactive(Object.create(null))
const editedPackSizes = reactive(Object.create(null))
const quantityOverrides = reactive(Object.create(null))
let requestVersion = 0

const canAnalyze = computed(() => Boolean(
  sales.csv && stock.csv && mapping.sales_sku && mapping.sales_date && mapping.sales_quantity &&
  mapping.stock_sku && mapping.stock_on_hand && Number.isFinite(Number(targetCoverDays.value)) && Number(targetCoverDays.value) >= 0
))

const viewRows = computed(() => (analysis.value?.rows || []).map(source => {
  const row = { ...source }
  const supplierKey = supplierIdentity(row.supplier)
  if (Object.hasOwn(editedSupplierLeadTimes, supplierKey)) row.lead_time_days = editedSupplierLeadTimes[supplierKey]
  if (Object.hasOwn(editedPackSizes, String(row.sku))) row.pack_size = editedPackSizes[String(row.sku)]
  if (!isNoHistory(row)) {
    const daily = Number(row.daily_sales) || 0
    const lead = Math.max(0, Number(row.lead_time_days) || 0)
    const cover = Math.max(0, Number(targetCoverDays.value) || 0)
    const pack = Math.max(1, Number(row.pack_size) || 1)
    const target = daily * (lead + cover)
    const need = Math.max(0, target - (Number(row.on_hand) || 0) - (Number(row.on_order) || 0))
    row.target_stock = target
    row.net_need = need
    row.suggested_quantity = need === 0 ? 0 : Math.ceil(need / pack) * pack
    row.days_cover = daily > 0 ? ((Number(row.on_hand) || 0) + (Number(row.on_order) || 0)) / daily : null
    row.breakdown = {
      ...(source.breakdown && typeof source.breakdown === 'object' && !Array.isArray(source.breakdown) ? source.breakdown : {}),
      daily_sales: row.daily_sales,
      lead_time_days: row.lead_time_days,
      target_cover_days: cover,
      coverage_days: lead + cover,
      target_stock: target,
      on_hand: row.on_hand,
      on_order: row.on_order,
      net_need: need,
      pack_size: pack,
      suggested_quantity: row.suggested_quantity,
    }
  }
  return row
}))

const supplierGroups = computed(() => {
  const groups = new Map()
  for (const row of viewRows.value) {
    const key = supplierIdentity(row.supplier)
    if (!groups.has(key)) groups.set(key, { key, name: row.supplier || 'Unassigned supplier', rows: [] })
    groups.get(key).rows.push(row)
  }
  return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name))
})
const reorderCount = computed(() => viewRows.value.filter(row => Number(worksheetQuantity(row)) > 0).length)
const missingHistoryCount = computed(() => viewRows.value.filter(row => row.history_status === 'no_history').length)
const worksheetUnits = computed(() => viewRows.value.reduce((total, row) => total + (Number(worksheetQuantity(row)) || 0), 0))

async function loadFile(event, kind) {
  const file = event.target.files?.[0]
  if (!file) return
  error.value = ''
  const target = kind === 'sales' ? sales : stock
  if (file.size > MAX_BYTES || file.size + (kind === 'sales' ? stock.csv.length : sales.csv.length) > MAX_BYTES) {
    error.value = 'The two CSV files together must be 4 MiB or smaller.'
    event.target.value = ''
    return
  }
  try {
    const text = (await file.text()).replace(/^\uFEFF/, '')
    const parsed = parseCsv(text)
    if (parsed.length < 2 || !parsed[0].length || parsed[0].some(value => !value.trim())) throw new Error('CSV must have a non-empty header and at least one data row.')
    if (parsed.slice(1).some(row => row.length !== parsed[0].length)) throw new Error('CSV rows must have the same number of fields as the header.')
    clearEdits()
    analysis.value = null
    target.fileName = file.name
    target.csv = text
    target.columns = parsed[0].map(value => value.trim())
    target.preview = parsed.slice(1, 5)
    if (kind === 'sales') {
      mapping.sales_sku = guess(target.columns, [/^sku$/i, /product.*id/i, /item.*id/i])
      mapping.sales_date = guess(target.columns, [/date/i, /day/i, /period/i])
      mapping.sales_quantity = guess(target.columns, [/quantity/i, /units/i, /qty/i, /sold/i])
    } else {
      mapping.stock_sku = guess(target.columns, [/^sku$/i, /product.*id/i, /item.*id/i])
      mapping.stock_on_hand = guess(target.columns, [/on.?hand/i, /available/i, /^stock$/i, /inventory/i, /quantity/i])
      mapping.stock_on_order = guess(target.columns, [/on.?order/i, /ordered/i, /incoming/i])
      mapping.stock_supplier = guess(target.columns, [/supplier/i, /vendor/i])
      mapping.stock_lead_time = guess(target.columns, [/lead.?time/i])
      mapping.stock_pack_size = guess(target.columns, [/pack/i, /case.?size/i, /multiple/i])
    }
  } catch (exception) {
    error.value = exception.message || 'Could not read this CSV.'
  }
}

async function analyze() {
  if (busy.value || !canAnalyze.value) return
  busy.value = true
  error.value = ''
  try {
    await requestPlan()
  } catch (exception) {
    error.value = exception.message || 'Could not calculate reorder suggestions.'
  } finally {
    busy.value = false
  }
}

async function requestPlan() {
  const version = ++requestVersion
  const result = await postJson('/api/demo/inventory-planner/analyze', analysisPayload())
  if (version !== requestVersion) return
  analysis.value = result
}

function analysisPayload() {
  const supplierSettings = {}
  for (const [supplier, leadTime] of Object.entries(editedSupplierLeadTimes)) supplierSettings[supplier === '__unassigned__' ? '' : supplier] = { lead_time_days: Number(leadTime) }
  const skuSettings = {}
  for (const [sku, packSize] of Object.entries(editedPackSizes)) skuSettings[sku] = { pack_size: Number(packSize) }
  return {
    sales_csv: sales.csv,
    stock_csv: stock.csv,
    mapping: { ...mapping },
    target_cover_days: Number(targetCoverDays.value),
    supplier_settings: supplierSettings,
    sku_settings: skuSettings,
  }
}

function groupLeadTime(group) {
  if (Object.hasOwn(editedSupplierLeadTimes, group.key)) return editedSupplierLeadTimes[group.key]
  return group.rows[0]?.lead_time_days ?? 7
}

async function setSupplierLeadTime(group, event) {
  const value = Number(event.target.value)
  if (!Number.isFinite(value) || value < 0) { event.target.value = groupLeadTime(group); return }
  editedSupplierLeadTimes[group.key] = value
  await recalculateEditedPlan()
}

async function setPackSize(row, event) {
  const value = Number(event.target.value)
  if (!Number.isInteger(value) || value < 1) { event.target.value = row.pack_size; return }
  editedPackSizes[String(row.sku)] = value
  await recalculateEditedPlan()
}

async function recalculateEditedPlan() {
  error.value = ''
  try {
    await requestPlan()
  } catch (exception) {
    error.value = exception.message || 'Could not recalculate after the setting changed.'
  }
}

function setQuantityOverride(row, event) {
  const raw = event.target.value
  const key = String(row.sku)
  if (raw === '') { delete quantityOverrides[key]; return }
  const value = Number(raw)
  if (!Number.isInteger(value) || value < 0) { event.target.value = worksheetQuantity(row) ?? ''; return }
  quantityOverrides[key] = value
}

function clearEdits() {
  for (const values of [editedSupplierLeadTimes, editedPackSizes, quantityOverrides]) {
    for (const key of Object.keys(values)) delete values[key]
  }
}

function hasOverride(row) { return Object.hasOwn(quantityOverrides, String(row.sku)) }
function worksheetQuantity(row) { return hasOverride(row) ? quantityOverrides[String(row.sku)] : row.suggested_quantity }

function downloadWorksheet() {
  const columns = [
    ['Worksheet status', () => 'Draft — review before ordering'],
    ['SKU', row => row.sku], ['Supplier', row => row.supplier || ''],
    ['Sales history status', row => historyLabel(row)], ['Units sold', row => row.units_sold], ['Sales days', row => row.sales_days],
    ['Observed daily sales', row => row.daily_sales], ['On hand', row => row.on_hand], ['On order', row => row.on_order],
    ['Days of cover', row => row.days_cover], ['Lead time days', row => row.lead_time_days],
    ['Target cover days', () => targetCoverDays.value], ['Pack size', row => row.pack_size],
    ['Target stock', row => row.target_stock], ['Net need', row => row.net_need],
    ['Suggested quantity', row => row.suggested_quantity], ['Manual override', row => hasOverride(row) ? 'Yes' : 'No'],
    ['Worksheet quantity', row => worksheetQuantity(row)],
  ]
  const csv = '\uFEFF' + [columns.map(([name]) => csvCell(name)).join(','), ...viewRows.value.map(row => columns.map(([, value]) => csvCell(value(row))).join(','))].join('\r\n')
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'reorder-worksheet-draft.csv'
  anchor.click()
  URL.revokeObjectURL(url)
}

function csvCell(value) {
  const text = value == null ? '' : String(value)
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
}

function parseCsv(text) {
  const records = []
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
      if (row.some(value => value !== '')) records.push(row)
      row = []
      if (char === '\r' && text[i + 1] === '\n') i++
    } else field += char
  }
  if (quoted) throw new Error('CSV contains an unclosed quote.')
  row.push(field)
  if (row.some(value => value !== '')) records.push(row)
  return records
}

function guess(columns, patterns) { return columns.find(column => patterns.some(pattern => pattern.test(column))) || '' }
function supplierIdentity(value) { return value == null || value === '' ? '__unassigned__' : String(value) }
function isNoHistory(row) {
  const status = String(row.history_status || '').toLowerCase()
  return status.includes('no_history') || status.includes('missing') || status.includes('unusable') || status.includes('absent') || status.includes('no_sales_history')
}
function historyLabel(row) {
  const status = String(row.history_status || '').toLowerCase()
  if (isNoHistory(row)) return 'No usable history'
  if (status.includes('zero') || (Number(row.units_sold) === 0 && Number(row.sales_days) > 0)) return 'Observed · zero demand'
  return 'Observed sales'
}
function historyClass(row) { return historyLabel(row) === 'No usable history' ? 'missing' : historyLabel(row).includes('zero demand') ? 'zero' : 'observed' }
function formatNumber(value) {
  if (value == null || value === '') return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(number)
}
function breakdownEntries(value) { return Object.entries(value).filter(([, entry]) => entry == null || ['string', 'number', 'boolean'].includes(typeof entry)) }
function humanize(value) { return String(value).replaceAll('_', ' ').replace(/\b\w/g, letter => letter.toUpperCase()) }
function displayValue(value) { return typeof value === 'number' ? formatNumber(value) : String(value ?? '—') }

async function postJson(url, payload) {
  const response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
  const result = await response.json()
  if (!response.ok) throw new Error(result.detail || 'Could not process these inventory CSVs.')
  return result
}
</script>

<style scoped>
.planner-page{max-width:1320px;margin:40px auto;padding:0 24px 80px;color:var(--color-text,#1c2730)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:14px 0}
h2{font-size:19px;margin:0 0 12px}
p{line-height:1.6;color:var(--color-text-secondary,#546374)}
.intro{max-width:840px;margin-bottom:26px}
.panel,.summary-card{border:1px solid var(--color-border,#c7d1d5);border-radius:12px;background:var(--color-bg-elevated,#fff);padding:22px;margin:16px 0}
.file-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.file-card{display:grid;gap:8px;padding:16px;border:1px dashed var(--color-border,#aab8be);border-radius:9px;color:var(--color-text,#1c2730)}
.file-card span{color:var(--color-accent,#087f8c)}
.file-card input{font:inherit}
.file-card small,.hint,.optional{color:var(--color-text-secondary,#546374);font-size:12px}
.hint{margin:14px 0 0}
.mapping-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:18px 0}
.mapping-grid label,.lead-time-control{display:grid;gap:7px;font-size:13px;font-weight:600}
select,.small-input,.quantity-input,.input-with-unit input{width:100%;min-height:39px;padding:8px;border:1px solid var(--color-border,#aab8be);border-radius:7px;background:var(--color-bg-elevated,#fff);color:inherit;font:inherit}
.optional{font-weight:400}
.cover-field{max-width:240px}
.input-with-unit{display:flex;align-items:center;gap:8px}
.input-with-unit span{font-size:12px;color:var(--color-text-secondary,#546374)}
.primary{border:0;border-radius:8px;padding:11px 16px;background:var(--color-accent,#087f8c);color:white;font:inherit;cursor:pointer}
.primary:disabled{opacity:.55;cursor:default}
.error{color:#b42318;background:#fff1ef;border-radius:8px;padding:12px}
.assumptions{border-left:4px solid var(--color-accent,#087f8c)}
.assumptions>strong{font-size:15px}
.assumptions p{margin:8px 0}
.assumptions ul{padding-left:21px;color:var(--color-text-secondary,#546374);font-size:13px;line-height:1.6}
.draft-note{font-size:13px;font-weight:600;color:var(--color-accent,#087f8c)!important}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}
.summary-card{display:flex;flex-direction:column;gap:8px;margin:0}.summary-card span{font-size:13px;color:var(--color-text-secondary,#546374)}.summary-card strong{font-size:26px;font-variant-numeric:tabular-nums}
.supplier-panel{padding:18px 0 0;overflow:hidden}
.supplier-heading{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:0 20px 14px}
.supplier-heading h2{margin:3px 0}.supplier-heading p{margin:0;font-size:13px}.supplier-label{font-size:10px;letter-spacing:.16em!important}
.lead-time-control{min-width:180px}
.table-scroll{width:100%;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:10px;border-top:1px solid var(--color-border,#d5dee2);vertical-align:top;white-space:nowrap}
th{font-weight:650;color:var(--color-text-secondary,#546374);font-size:12px}
.sku-cell{min-width:210px;white-space:normal}.sku-cell>strong{font-size:14px}
.breakdown{margin-top:7px;font-size:12px;color:var(--color-text-secondary,#546374)}.breakdown summary{cursor:pointer;color:var(--color-accent,#087f8c)}.breakdown dl{display:grid;grid-template-columns:max-content auto;gap:3px 10px;margin:8px 0}.breakdown dt{font-weight:600}.breakdown dd{margin:0;overflow-wrap:anywhere}.breakdown p{font-size:12px;margin:8px 0}.history-callout{font-weight:600;color:#996000!important}
.history-badge{display:inline-block;padding:4px 7px;border-radius:99px;font-size:11px}.history-badge.observed{background:#e8f5ef;color:#187653}.history-badge.zero{background:#eef2f4;color:#53636b}.history-badge.missing{background:#fff0d8;color:#875500}
.small-input{width:84px;min-height:34px}.quantity-input{width:100px;min-height:34px}.override-label{display:block;margin-top:4px;color:#875500;font-size:10px}
.export-bar{display:flex;justify-content:space-between;align-items:center;gap:16px;margin:18px 0}.export-bar p{margin:0;font-size:13px}
@media(max-width:820px){.summary-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.supplier-heading{align-items:flex-start;flex-direction:column}.lead-time-control{min-width:220px}}
@media(max-width:560px){.planner-page{padding:0 15px 48px}.panel{padding:16px}.file-grid,.summary-grid{grid-template-columns:1fr}.supplier-panel{padding:16px 0 0}.supplier-heading{padding:0 16px 14px}.export-bar{align-items:stretch;flex-direction:column}.export-bar .primary{width:100%}}
</style>
