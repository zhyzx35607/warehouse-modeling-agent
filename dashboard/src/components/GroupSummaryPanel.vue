<template>
  <section class="group-summary-panel panel" aria-label="字段分组汇总">
    <div class="section-heading">
      <div>
        <h2>字段分组汇总</h2>
        <p>选择分组字段和统计字段，实时查看每组的数量或数值汇总。</p>
      </div>
      <span v-if="result" class="result-count" role="status">{{ resultRows.length }} 个分组 · {{ resultRecordCount }} 条记录</span>
    </div>

    <div class="summary-controls">
      <label>分组字段
        <select v-model="groupField" :disabled="busy === 'query'">
          <option value="">请选择分组字段</option>
          <option v-for="column in availableColumns" :key="column.name" :value="column.name">{{ column.name }}</option>
        </select>
      </label>
      <label>统计字段
        <select v-model="statField" :disabled="busy === 'query' || aggregation === 'count'">
          <option value="">{{ aggregation === 'count' ? '数量聚合无需统计字段' : '请选择统计字段' }}</option>
          <option v-for="column in availableColumns" :key="column.name" :value="column.name">{{ column.name }}{{ column.type ? ` · ${column.type}` : '' }}</option>
        </select>
      </label>
      <label>聚合方式
        <select v-model="aggregation" :disabled="busy === 'query'">
          <option value="count">数量</option>
          <option value="sum">求和</option>
          <option value="avg">平均值</option>
          <option value="max">最大值</option>
          <option value="min">最小值</option>
        </select>
      </label>
      <button class="primary summary-run" :disabled="busy === 'query' || !canQuery" @click="querySummary">
        {{ busy === 'query' ? '正在汇总…' : '刷新汇总' }}
      </button>
    </div>

    <p v-if="statField && requiresNumeric && !isNumericStat" class="summary-hint" role="status">所选统计字段不是数字，求和、平均值、最大值和最小值需要数字字段。</p>
    <p v-if="!availableColumns.length" class="summary-hint">这张数据表没有可用字段。</p>
    <p v-if="error" class="summary-error" role="alert">{{ error }}</p>

    <template v-if="result">
      <div class="summary-result-heading">
        <div>
          <strong>{{ groupField }}</strong><span> · </span><span>{{ aggregationLabel }}{{ aggregation === 'count' ? '' : ` ${statField}` }}</span>
        </div>
        <div class="summary-actions">
          <label>结果展示
            <select v-model="presentation">
              <option value="table">数据表</option>
              <option value="chart">柱状图</option>
            </select>
          </label>
          <button class="secondary" :disabled="busy === 'export' || !resultRows.length" @click="exportSummary">
            {{ busy === 'export' ? '正在下载…' : '下载 CSV' }}
          </button>
        </div>
      </div>

      <div v-if="presentation === 'table'" class="summary-table-scroll">
        <table>
          <thead>
            <tr><th>{{ groupField }}</th><th>{{ statisticHeading }}</th><th v-if="aggregation !== 'count'">记录数</th></tr>
          </thead>
          <tbody>
            <tr v-for="(row, index) in resultRows" :key="`${String(row.group)}-${index}`">
              <th scope="row">{{ groupLabel(row.group) }}</th>
              <td class="numeric-cell">{{ formatValue(row.value) }}</td>
              <td v-if="aggregation !== 'count'" class="numeric-cell">{{ formatValue(row.recordCount) }}</td>
            </tr>
            <tr v-if="!resultRows.length"><td :colspan="aggregation === 'count' ? 2 : 3" class="empty-state">没有符合条件的分组结果。</td></tr>
          </tbody>
        </table>
      </div>

      <div v-else class="summary-chart" role="img" :aria-label="`${groupField} 按 ${statisticHeading} 汇总的柱状图`">
        <div v-for="(row, index) in resultRows" :key="`${String(row.group)}-${index}`" class="summary-chart-row">
          <span class="summary-chart-label" :title="groupLabel(row.group)">{{ groupLabel(row.group) }}</span>
          <div class="summary-chart-track"><div class="summary-chart-bar" :style="{width: chartWidth(row.value)}"></div></div>
          <span class="summary-chart-value">{{ formatValue(row.value) }}</span>
        </div>
        <p v-if="!resultRows.length" class="empty-state">没有符合条件的分组结果。</p>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  datasetId: { type: [String, Number], default: '' },
  datasetName: { type: String, default: '' },
  columns: { type: Array, default: () => [] },
})

const groupField = ref('')
const statField = ref('')
const aggregation = ref('count')
const presentation = ref('table')
const result = ref(null)
const busy = ref('')
const error = ref('')
let queryTimer = null
let requestVersion = 0

const availableColumns = computed(() => props.columns.map(column => typeof column === 'string' ? {name: column} : column).filter(column => column?.name))
const numericColumns = computed(() => availableColumns.value.filter(column => column.numeric || /^(tinyint|smallint|mediumint|int|integer|bigint|float|double|decimal|numeric|real|number)(\b|\()/i.test(column.type || '')))
const isNumericStat = computed(() => numericColumns.value.some(column => column.name === statField.value))
const requiresNumeric = computed(() => aggregation.value !== 'count')
const canQuery = computed(() => Boolean(props.datasetId && groupField.value && (aggregation.value === 'count' || (statField.value && isNumericStat.value))))
const aggregationLabel = computed(() => ({count: '数量', sum: '求和', avg: '平均值', max: '最大值', min: '最小值'}[aggregation.value] || aggregation.value))
const statisticHeading = computed(() => aggregation.value === 'count' ? '记录数' : `${aggregationLabel.value}（${statField.value}）`)
const resultRows = computed(() => normalizeRows(result.value))
const resultRecordCount = computed(() => result.value?.record_count ?? result.value?.row_count ?? resultRows.value.reduce((total, row) => total + (Number(row.recordCount) || 0), 0))

watch(() => [props.datasetId, props.columns], resetForDataset, {immediate: true})
watch(() => [groupField.value, statField.value, aggregation.value], scheduleQuery)

onBeforeUnmount(() => {
  if (queryTimer) clearTimeout(queryTimer)
  requestVersion++
})

function resetForDataset() {
  if (queryTimer) clearTimeout(queryTimer)
  requestVersion++
  busy.value = ''
  result.value = null
  error.value = ''
  presentation.value = 'table'
  const first = availableColumns.value[0]?.name || ''
  groupField.value = availableColumns.value.find(column => !column.numeric)?.name || first
  statField.value = numericColumns.value[0]?.name || ''
  aggregation.value = numericColumns.value.length ? 'sum' : 'count'
  if (canQuery.value) scheduleQuery()
}

function scheduleQuery() {
  if (queryTimer) clearTimeout(queryTimer)
  requestVersion++
  busy.value = ''
  if (!canQuery.value) {
    result.value = null
    return
  }
  queryTimer = setTimeout(() => querySummary(), 280)
}

async function querySummary() {
  if (!canQuery.value) return
  const version = ++requestVersion
  busy.value = 'query'
  error.value = ''
  try {
    const body = await requestJson('/api/demo/group-summary/query', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({dataset_id: props.datasetId, group_field: groupField.value, stat_field: aggregation.value === 'count' ? null : statField.value, aggregation: aggregation.value}),
    })
    if (version === requestVersion) result.value = body
  } catch (exception) {
    if (version === requestVersion) {
      result.value = null
      error.value = exception.message
    }
  } finally {
    if (version === requestVersion) busy.value = ''
  }
}

async function requestJson(path, options) {
  const response = await fetch(path, options)
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new Error(body?.detail || body?.message || `请求失败（HTTP ${response.status}）`)
  return body || {}
}

function normalizeRows(response) {
  const rows = Array.isArray(response?.rows) ? response.rows : []
  const columns = Array.isArray(response?.columns) ? response.columns : []
  return rows.map(row => {
    if (Array.isArray(row)) {
      const values = Object.fromEntries(columns.map((column, index) => [String(column), row[index]]))
      return normalizeRow(values)
    }
    return normalizeRow(row || {})
  })
}

function normalizeRow(row) {
  const group = row.group_value ?? row.group ?? row[groupField.value] ?? row.label ?? row.dimension ?? row.category ?? row.value_group ?? null
  const value = row.stat_value ?? row.aggregate_value ?? row.aggregated_value ?? row.result ?? row.value ?? row[statField.value] ?? (aggregation.value === 'count' ? row.count : null)
  const recordCount = row.record_count ?? row.records ?? row.count ?? row.row_count ?? (aggregation.value === 'count' ? value : null)
  return {group, value, recordCount}
}

function groupLabel(value) {
  return value == null || value === '' ? '（空）' : String(value)
}

function formatValue(value) {
  if (value == null || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2}).format(number) : String(value)
}

function chartWidth(value) {
  const values = resultRows.value.map(row => Math.max(0, Number(row.value) || 0))
  const max = Math.max(...values, 0)
  return max ? `${Math.max(1, Math.max(0, Number(value) || 0) / max * 100)}%` : '0%'
}

async function exportSummary() {
  if (!result.value || busy.value === 'export') return
  busy.value = 'export'
  error.value = ''
  try {
    const response = await fetch('/api/demo/group-summary/export.csv', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({dataset_id: props.datasetId, group_field: groupField.value, stat_field: aggregation.value === 'count' ? null : statField.value, aggregation: aggregation.value}),
    })
    if (!response.ok) {
      const responseText = await response.text()
      let message = responseText
      try {
        const body = JSON.parse(responseText)
        message = body?.detail || body?.message || responseText
      } catch {
        // Keep the response text when the server did not return JSON.
      }
      throw new Error(message || `下载失败（HTTP ${response.status}）`)
    }
    downloadBlob(await response.blob(), `${safeFilename(props.datasetName || '分组汇总')}.csv`)
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

function safeFilename(value) {
  return String(value || 'group-summary').trim().replace(/[^\p{Letter}\p{Number}_-]+/gu, '_').replace(/^_+|_+$/g, '') || 'group-summary'
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.group-summary-panel{margin-top:16px}
.section-heading,.summary-result-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}
.section-heading h2{margin:0 0 5px}
.section-heading p{margin:0;color:var(--color-text-secondary,#546374);font-size:14px}
.result-count,.summary-hint{color:var(--color-text-secondary,#546374);font-size:13px}
.summary-controls{display:grid;grid-template-columns:repeat(3,minmax(150px,1fr)) auto;align-items:end;gap:14px;margin:20px 0 12px}
label{display:grid;gap:6px;font-size:13px;font-weight:600}
select{width:100%;box-sizing:border-box;padding:10px;border:1px solid var(--color-border,#b7c5c9);border-radius:8px;background:var(--color-bg,#fff);color:inherit;font:inherit;font-weight:400;min-width:0}
button{border:0;border-radius:8px;padding:10px 15px;background:var(--color-accent,#087f8c);color:#fff;font:inherit;font-weight:600;cursor:pointer;white-space:nowrap}
button:disabled{opacity:.5;cursor:default}
.primary{background:var(--color-accent,#087f8c);color:#fff}
.secondary{background:transparent;border:1px solid var(--color-border,#aab9bd);color:var(--color-accent,#087f8c)}
.summary-run{height:40px}
.summary-error{color:#c33;margin:10px 0}
.summary-result-heading{margin-top:20px;font-size:14px}
.summary-actions{display:flex;align-items:end;gap:10px}
.summary-actions label{min-width:120px}
.summary-table-scroll{overflow:auto;margin-top:15px}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid var(--color-border,#d2d9db);padding:10px 12px;text-align:right;white-space:nowrap}
thead th{background:var(--color-bg,#fff);color:var(--color-text-secondary,#546374);font-weight:600}
th:first-child,td:first-child{text-align:left}
tbody th{font-weight:550;text-align:left}
.numeric-cell{font-variant-numeric:tabular-nums}
.empty-state{text-align:center!important;color:var(--color-text-secondary,#64747a);padding:28px}
.summary-chart{display:grid;gap:13px;margin-top:20px}
.summary-chart-row{display:grid;grid-template-columns:minmax(100px,180px) minmax(120px,1fr) 100px;gap:12px;align-items:center}
.summary-chart-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px}
.summary-chart-track{height:15px;background:var(--color-bg,#edf1f2);border-radius:8px;overflow:hidden}
.summary-chart-bar{height:100%;border-radius:8px;background:var(--color-accent,#087f8c);min-width:2px}
.summary-chart-value{text-align:right;font-size:13px;font-variant-numeric:tabular-nums}
@media(max-width:850px){.summary-controls{grid-template-columns:repeat(2,minmax(140px,1fr))}.summary-run{justify-self:start}.summary-result-heading{align-items:flex-start;flex-direction:column}.summary-actions{width:100%;flex-wrap:wrap}.summary-actions label{flex:1}}
@media(max-width:560px){.summary-controls{grid-template-columns:1fr}.summary-run{width:100%}.summary-chart-row{grid-template-columns:90px minmax(50px,1fr) 74px;gap:8px}}
</style>
