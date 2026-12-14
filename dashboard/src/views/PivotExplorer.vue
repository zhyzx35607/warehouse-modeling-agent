<template>
  <main class="pivot-page">
    <p class="eyebrow">数据仓库 / 数据探索</p>
    <h1>数据透视与图表</h1>
    <p class="intro">选择已导入的数据表，快速绘制图表，或按字段汇总数据并下载结果。</p>

    <section class="panel setup-panel" aria-label="数据表选择">
      <div class="section-heading">
        <div>
          <h2>选择数据表</h2>
          <p>选择已保存的数据表；可先在“关联预览”页面上传 CSV。</p>
        </div>
        <button class="secondary" :disabled="!!busy" @click="loadDatasets(true)">刷新数据表</button>
      </div>
      <div class="control-grid dataset-grid">
        <label>数据表
          <select v-model="datasetId" @change="selectDataset">
            <option value="">请选择数据表</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">
              {{ dataset.name }}<template v-if="dataset.row_count != null"> · {{ dataset.row_count }} rows</template>
            </option>
          </select>
        </label>
        <label>已保存的透视视图
          <select v-model="selectedViewId" :disabled="!views.length || !!busy" @change="loadSelectedView">
            <option value="">请选择已保存的视图</option>
            <option v-for="view in views" :key="view.id" :value="view.id">{{ view.name }}</option>
          </select>
        </label>
      </div>
      <p v-if="selectedDataset" class="hint">{{ selectedDataset.row_count ?? '—' }} 行数据 · {{ columns.length }} 个字段</p>
    </section>

    <DataChartPanel v-if="datasetId && columns.length" :dataset-id="datasetId" :dataset-name="selectedDataset?.name || '数据表'" :columns="columns" />

    <GroupSummaryPanel v-if="datasetId && columns.length" :dataset-id="datasetId" :dataset-name="selectedDataset?.name || '数据表'" :columns="columns" />

    <section v-if="datasetId && columns.length" class="panel setup-panel" aria-label="透视字段设置">
      <div class="section-heading">
        <div><h2>构建数据透视表</h2><p>选择行字段、可选列字段和数值字段。</p></div>
      </div>
      <div class="control-grid">
        <label>行字段
          <select v-model="definition.row" @change="clearResult">
            <option value="">请选择行字段</option>
            <option v-for="column in columns" :key="column.name" :value="column.name">{{ column.name }}</option>
          </select>
        </label>
        <label>列字段
          <select v-model="definition.column" @change="clearResult">
            <option value="">不按列分组</option>
            <option v-for="column in columns" :key="column.name" :value="column.name" :disabled="column.name === definition.row">{{ column.name }}</option>
          </select>
        </label>
        <label>数值字段
          <select v-model="definition.measure" @change="clearResult" :disabled="!numericColumns.length">
            <option value="">{{ numericColumns.length ? '请选择数值字段' : '未检测到数值字段' }}</option>
            <option v-for="column in numericColumns" :key="column.name" :value="column.name">{{ column.name }}{{ column.type ? ` · ${column.type}` : '' }}</option>
          </select>
        </label>
        <label>汇总方式
          <select v-model="definition.aggregation" @change="clearResult">
            <option value="sum">求和</option>
            <option value="avg">平均值</option>
            <option value="count">计数</option>
          </select>
        </label>
      </div>

      <div class="filter-heading">
        <h3>筛选条件</h3>
        <button class="text-button" :disabled="!!busy" @click="addFilter">添加筛选</button>
      </div>
      <div v-for="(filter, index) in definition.filters" :key="index" class="filter-row">
        <label>字段
          <select v-model="filter.column" @change="clearResult">
            <option value="">请选择字段</option>
            <option v-for="column in columns" :key="column.name" :value="column.name">{{ column.name }}</option>
          </select>
        </label>
        <label>条件
          <select v-model="filter.operator" @change="clearResult">
            <option value="eq">等于</option>
            <option value="neq">不等于</option>
            <option value="contains">包含</option>
            <option value="gt">大于</option>
            <option value="gte">大于等于</option>
            <option value="lt">小于</option>
            <option value="lte">小于等于</option>
          </select>
        </label>
        <label class="filter-value">筛选值
          <input v-model="filter.value" type="text" placeholder="请输入筛选值" @input="clearResult">
        </label>
        <button class="remove-button" :disabled="!!busy" :aria-label="`删除筛选条件 ${index + 1}`" @click="removeFilter(index)">删除</button>
      </div>

      <div class="run-row">
        <button class="primary" :disabled="!!busy || !canRun" @click="runPivot">{{ busy === 'query' ? '正在计算…' : '运行透视' }}</button>
        <span v-if="!numericColumns.length" class="hint">求和与平均值需要数值字段。</span>
      </div>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="loading" class="hint" role="status">正在加载数据表…</p>

    <template v-if="result">
      <section class="panel result-panel">
        <div class="result-heading">
          <div>
            <h2>{{ selectedDataset?.name || '透视结果' }}</h2>
            <p>{{ aggregationLabel }}{{ definition.measure || '记录数' }}，按 {{ definition.row }} 分组<template v-if="definition.column">，再按 {{ definition.column }} 细分</template></p>
          </div>
          <div class="view-controls">
            <label>结果展示
              <select v-model="presentation">
                <option value="table">数据表</option>
                <option value="chart">条形图</option>
              </select>
            </label>
            <button class="secondary" :disabled="!!busy" @click="exportResult">下载 CSV</button>
          </div>
        </div>

        <div v-if="presentation === 'table'" class="table-scroll">
          <table>
            <thead>
              <tr>
                <th><button class="sort-button" @click="sortBy('row')">{{ definition.row }}{{ sortIndicator('row') }}</button></th>
                <th v-for="column in resultColumns" :key="column"><button class="sort-button" @click="sortBy(column)">{{ categoryLabel(column) }}{{ sortIndicator(column) }}</button></th>
                <th><button class="sort-button" @click="sortBy('total')">总计{{ sortIndicator('total') }}</button></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in sortedRows" :key="`${rowLabel(row)}-${index}`">
                <th scope="row">{{ categoryLabel(rowLabel(row)) }}</th>
                <td v-for="column in resultColumns" :key="column">{{ formatValue(rowValue(row, column)) }}</td>
                <td class="numeric-cell">{{ formatValue(rowTotal(row)) }}</td>
              </tr>
              <tr v-if="!sortedRows.length"><td :colspan="resultColumns.length + 2" class="empty-state">没有符合筛选条件的数据；本次 SQL 仍可在下方查看和下载。</td></tr>
            </tbody>
            <tfoot v-if="sortedRows.length">
              <tr>
                <th scope="row">总计</th>
                <td v-for="column in resultColumns" :key="column">{{ formatValue(totalValue(column)) }}</td>
                <td class="numeric-cell">{{ formatValue(grandTotal) }}</td>
              </tr>
            </tfoot>
          </table>
        </div>

        <div v-else class="chart-list" role="img" :aria-label="`${definition.measure} 按 ${definition.row} 汇总的条形图`">
          <div v-for="(row, index) in sortedRows" :key="`${rowLabel(row)}-${index}`" class="chart-row">
            <span class="chart-label" :title="categoryLabel(rowLabel(row))">{{ categoryLabel(rowLabel(row)) }}</span>
            <div class="chart-track"><div class="chart-bar" :style="{width: chartWidth(rowTotal(row))}"></div></div>
            <span class="chart-value">{{ formatValue(rowTotal(row)) }}</span>
          </div>
          <p v-if="!sortedRows.length" class="empty-state">没有符合筛选条件的数据；本次 SQL 仍可在下方查看和下载。</p>
          <div v-if="sortedRows.length" class="chart-total"><span>总计</span><strong>{{ formatValue(grandTotal) }}</strong></div>
        </div>
      </section>

      <section class="panel sql-panel" aria-label="本次查询 SQL">
        <div class="section-heading">
          <div><h2>本次查询 SQL</h2><p>以下 SQL 来自本次透视查询结果，不会在页面中重新拼接。</p></div>
          <div class="sql-actions">
            <button class="secondary" :disabled="!hasSql" @click="copySql">复制 SQL</button>
            <button class="secondary" :disabled="!hasSql" @click="downloadSql">下载 SQL</button>
          </div>
        </div>
        <p v-if="sqlCopyStatus" class="hint sql-copy-status" role="status">{{ sqlCopyStatus }}</p>
        <pre v-if="hasSql" class="sql-code"><code>{{ resultSql }}</code></pre>
        <p v-else class="empty-state sql-empty">接口未返回本次查询的 SQL，暂不可查看或下载。</p>
      </section>

      <section class="panel save-panel">
        <div class="section-heading"><div><h2>保存透视视图</h2><p>之后可使用同一数据表重新打开这组设置。</p></div></div>
        <div class="save-row">
          <label>视图名称<input v-model.trim="viewName" maxlength="100" placeholder="按地区和月份汇总销售额"></label>
          <button class="primary" :disabled="!!busy || !viewName" @click="saveView">{{ busy === 'save' ? '正在保存…' : savedViewId ? '保存修改' : '保存视图' }}</button>
          <span v-if="savedViewId" class="saved-label" role="status">已保存</span>
        </div>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DataChartPanel from '../components/DataChartPanel.vue'
import GroupSummaryPanel from '../components/GroupSummaryPanel.vue'

const route = useRoute()
const router = useRouter()
const datasets = ref([])
const datasetId = ref('')
const columns = ref([])
const views = ref([])
const selectedViewId = ref('')
const savedViewId = ref('')
const viewName = ref('')
const result = ref(null)
const busy = ref('')
const loading = ref(false)
const error = ref('')
const sqlCopyStatus = ref('')
const presentation = ref('table')
const sortKey = ref('row')
const sortDirection = ref(1)
let queryRevision = 0
const definition = reactive({ row: '', column: '', measure: '', aggregation: 'sum', filters: [] })

const selectedDataset = computed(() => datasets.value.find(dataset => dataset.id === datasetId.value))
const numericColumns = computed(() => columns.value.filter(column => column.numeric || /^(tinyint|smallint|mediumint|int|integer|bigint|float|double|decimal|numeric|real|number)(\b|\()/i.test(column.type || '')))
const canRun = computed(() => Boolean(
  datasetId.value && definition.row && (definition.aggregation === 'count' || definition.measure) &&
  definition.filters.every(filter => filter.column && filter.value !== '')
))
const resultColumns = computed(() => (result.value?.columns || []).map(value => String(value)))
const resultSql = computed(() => typeof result.value?.sql === 'string' ? result.value.sql : '')
const hasSql = computed(() => resultSql.value.trim().length > 0)
const sortedRows = computed(() => {
  const rows = [...(result.value?.rows || [])]
  return rows.sort((left, right) => compareValues(sortValue(left, sortKey.value), sortValue(right, sortKey.value)) * sortDirection.value)
})
const grandTotal = computed(() => result.value?.totals?.total ?? result.value?.grand_total ?? sortedRows.value.reduce((sum, row) => sum + (Number(rowTotal(row)) || 0), 0))
const aggregationLabel = computed(() => ({sum: '合计', avg: '平均', count: '计数'}[definition.aggregation] || definition.aggregation))

onMounted(async () => {
  await loadDatasets()
  const requestedDataset = typeof route.query.dataset_id === 'string' ? route.query.dataset_id : ''
  const requestedView = typeof route.query.view_id === 'string' ? route.query.view_id : ''
  if (requestedView) {
    selectedViewId.value = requestedView
    await loadSelectedView()
  } else if (requestedDataset) {
    datasetId.value = requestedDataset
    await selectDataset()
  }
})

watch(() => route.query.view_id, async viewId => {
  if (typeof viewId === 'string' && viewId && viewId !== selectedViewId.value) {
    selectedViewId.value = viewId
    await loadSelectedView()
  }
})

function clearResult() {
  queryRevision += 1
  result.value = null
  savedViewId.value = ''
  error.value = ''
  sqlCopyStatus.value = ''
}

async function requestJson(path, options) {
  const response = await fetch(path, options)
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new Error(body?.detail || `Request failed (HTTP ${response.status})`)
  return body
}

async function loadDatasets(refresh = false) {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const response = await requestJson('/api/demo/pivot/datasets')
    datasets.value = response.datasets || []
    if (refresh) await loadViews()
  } catch (exception) {
    error.value = exception.message
  } finally {
    loading.value = false
  }
}

async function selectDataset() {
  const id = datasetId.value
  queryRevision += 1
  columns.value = []
  views.value = []
  selectedViewId.value = ''
  savedViewId.value = ''
  result.value = null
  error.value = ''
  if (!id) return
  try {
    const response = await requestJson(`/api/demo/pivot/datasets/${encodeURIComponent(id)}/columns`)
    if (datasetId.value !== id) return
    columns.value = response.columns || []
    if (!Array.isArray(selectedDataset.value?.columns) || !selectedDataset.value.columns.length) {
      datasets.value = datasets.value.map(dataset => dataset.id === id ? {...dataset, columns: columns.value} : dataset)
    }
    const numeric = numericColumns.value
    definition.row = columns.value.find(column => /region|category|product/i.test(column.name))?.name || columns.value[0]?.name || ''
    definition.column = columns.value.find(column => /month|date|period/i.test(column.name) && column.name !== definition.row)?.name || ''
    definition.measure = numeric.find(column => /sales|amount|revenue|price/i.test(column.name))?.name || numeric[0]?.name || ''
    definition.aggregation = 'sum'
    definition.filters = []
    viewName.value = `${selectedDataset.value?.name || '数据表'} 透视`
    await loadViews()
  } catch (exception) {
    if (datasetId.value === id) error.value = exception.message
  }
}

async function loadViews() {
  if (!datasetId.value) return
  try {
    const response = await requestJson(`/api/demo/pivot/views?dataset_id=${encodeURIComponent(datasetId.value)}`)
    views.value = response.views || []
  } catch (exception) {
    error.value = exception.message
  }
}

function addFilter() {
  definition.filters.push({column: '', operator: 'eq', value: ''})
  clearResult()
}

function removeFilter(index) {
  definition.filters.splice(index, 1)
  clearResult()
}

function payloadDefinition() {
  return {
    row: definition.row,
    column: definition.column || null,
    measure: definition.measure || null,
    aggregation: definition.aggregation,
    filters: definition.filters.map(filter => ({...filter})),
    presentation: presentation.value,
  }
}

async function runPivot() {
  if (!canRun.value || busy.value) return
  const requestRevision = ++queryRevision
  busy.value = 'query'
  error.value = ''
  savedViewId.value = ''
  result.value = null
  try {
    const response = await requestJson('/api/demo/pivot/query', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({dataset_id: datasetId.value, ...payloadDefinition()}),
    })
    if (requestRevision === queryRevision) {
      result.value = response
      sortKey.value = 'row'
      sortDirection.value = 1
    }
  } catch (exception) {
    if (requestRevision === queryRevision) {
      error.value = exception.message
      result.value = null
    }
  } finally {
    busy.value = ''
  }
}

async function saveView() {
  if (!result.value || !viewName.value || busy.value) return
  busy.value = 'save'
  error.value = ''
  try {
    const response = await requestJson('/api/demo/pivot/views', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({id: savedViewId.value || undefined, dataset_id: datasetId.value, name: viewName.value, definition: payloadDefinition()}),
    })
    const view = response.view || response
    savedViewId.value = view.id
    selectedViewId.value = view.id
    await loadViews()
    if (view.id) router.replace({query: {...route.query, dataset_id: datasetId.value, view_id: view.id}})
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function loadSelectedView() {
  if (!selectedViewId.value) return
  const requestRevision = ++queryRevision
  busy.value = 'load'
  error.value = ''
  result.value = null
  try {
    const view = await requestJson(`/api/demo/pivot/views/${encodeURIComponent(selectedViewId.value)}`)
    const saved = view.view || view
    datasetId.value = saved.dataset_id
    if (!columns.value.length || selectedDataset.value?.id !== datasetId.value) {
      const response = await requestJson(`/api/demo/pivot/datasets/${encodeURIComponent(datasetId.value)}/columns`)
      columns.value = response.columns || []
    }
    const values = saved.definition || {}
    definition.row = values.row || ''
    definition.column = values.column || ''
    definition.measure = values.measure || ''
    definition.aggregation = values.aggregation || 'sum'
    definition.filters = (values.filters || []).map(filter => ({...filter}))
    presentation.value = values.presentation || 'table'
    viewName.value = saved.name || ''
    savedViewId.value = saved.id
    const response = await requestJson('/api/demo/pivot/query', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({dataset_id: datasetId.value, ...payloadDefinition()}),
    })
    if (requestRevision === queryRevision) result.value = response
    await loadViews()
  } catch (exception) {
    if (requestRevision === queryRevision) {
      error.value = exception.message
      result.value = null
    }
  } finally {
    busy.value = ''
  }
}

async function exportResult() {
  if (!result.value || busy.value) return
  error.value = ''
  try {
    if (savedViewId.value) {
      const response = await fetch(`/api/demo/pivot/views/${encodeURIComponent(savedViewId.value)}/export.csv`)
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        throw new Error(body?.detail || `Export failed (HTTP ${response.status})`)
      }
      downloadBlob(await response.blob(), `${safeFilename(viewName.value)}.csv`)
      return
    }
    const headings = [definition.row, ...resultColumns.value, 'Total']
    const rows = sortedRows.value.map(row => [rowLabel(row), ...resultColumns.value.map(column => rowValue(row, column) ?? ''), rowTotal(row)])
    rows.push(['Grand total', ...resultColumns.value.map(totalValue), grandTotal.value])
    const csv = [headings, ...rows].map(row => row.map(escapeCsv).join(',')).join('\r\n')
    downloadBlob(new Blob(['\uFEFF', csv], {type: 'text/csv;charset=utf-8'}), `${safeFilename(selectedDataset.value?.name || 'pivot')}.csv`)
  } catch (exception) {
    error.value = exception.message
  }
}

function downloadSql() {
  if (!hasSql.value) return
  const filename = safeFilename(viewName.value || selectedDataset.value?.name || 'pivot')
  downloadBlob(new Blob([resultSql.value], {type: 'text/sql;charset=utf-8'}), `${filename}.sql`)
}

async function copySql() {
  if (!hasSql.value) return
  sqlCopyStatus.value = ''
  try {
    await navigator.clipboard.writeText(resultSql.value)
    sqlCopyStatus.value = 'SQL 已复制到剪贴板。'
  } catch {
    sqlCopyStatus.value = '复制失败，请手动选中并复制 SQL。'
  }
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function safeFilename(value) {
  return String(value || 'pivot').trim().replace(/[^a-z0-9_-]+/gi, '_').replace(/^_+|_+$/g, '') || 'pivot'
}

function escapeCsv(value) {
  const text = value == null ? '' : String(value)
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
}

function rowLabel(row) {
  return row.row ?? row.label ?? row.dimension ?? row.category ?? ''
}

function categoryLabel(value) {
  return value == null || value === '' ? '(Missing)' : String(value)
}

function rowValue(row, column) {
  return row.values?.[column] ?? row.cells?.[column] ?? row[column] ?? null
}

function rowTotal(row) {
  return row.total ?? row.row_total ?? Object.values(row.values || row.cells || {}).reduce((sum, value) => sum + (Number(value) || 0), 0)
}

function totalValue(column) {
  const totals = result.value?.totals
  return totals?.values?.[column] ?? totals?.[column] ?? null
}

function sortValue(row, key) {
  if (key === 'row') return rowLabel(row)
  if (key === 'total') return rowTotal(row)
  return rowValue(row, key)
}

function compareValues(left, right) {
  const numberLeft = Number(left)
  const numberRight = Number(right)
  if (left !== '' && right !== '' && Number.isFinite(numberLeft) && Number.isFinite(numberRight)) return numberLeft - numberRight
  return String(left ?? '').localeCompare(String(right ?? ''), undefined, {numeric: true, sensitivity: 'base'})
}

function sortBy(key) {
  if (sortKey.value === key) sortDirection.value *= -1
  else { sortKey.value = key; sortDirection.value = 1 }
}

function sortIndicator(key) {
  return sortKey.value === key ? (sortDirection.value === 1 ? ' ↑' : ' ↓') : ''
}

function formatValue(value) {
  if (value == null || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? new Intl.NumberFormat(undefined, {maximumFractionDigits: 2}).format(number) : String(value)
}

function chartWidth(value) {
  const values = sortedRows.value.map(row => Math.max(0, Number(rowTotal(row)) || 0))
  const max = Math.max(...values, 0)
  return max ? `${Math.max(1, (Math.max(0, Number(value) || 0) / max) * 100)}%` : '0%'
}
</script>

<style scoped>
.pivot-page{max-width:1180px;margin:40px auto;padding:0 24px 80px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:16px 0}
.intro,.hint{line-height:1.7;color:var(--color-text-secondary,#546374)}
.panel{border:1px solid var(--color-border,#c7d1d5);border-radius:12px;background:var(--color-bg-elevated,#fff);padding:22px;margin:16px 0}
.section-heading,.result-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}
.section-heading h2,.result-heading h2{margin:0 0 5px}
.section-heading p,.result-heading p{margin:0;color:var(--color-text-secondary,#546374);font-size:14px}
.control-grid{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:14px;margin:20px 0}
.dataset-grid{grid-template-columns:repeat(2,minmax(220px,1fr))}
label{display:grid;gap:6px;font-size:13px;font-weight:600}
select,input{width:100%;box-sizing:border-box;padding:10px;border:1px solid var(--color-border,#b7c5c9);border-radius:8px;background:var(--color-bg,#fff);color:inherit;font:inherit;font-weight:400;min-width:0}
button{border:0;border-radius:8px;padding:10px 15px;background:var(--color-accent,#087f8c);color:#fff;font:inherit;font-weight:600;cursor:pointer;white-space:nowrap}
button:disabled{opacity:.5;cursor:default}
.primary{background:var(--color-accent,#087f8c);color:#fff}
.secondary{background:transparent;border:1px solid var(--color-border,#aab9bd);color:var(--color-accent,#087f8c)}
.text-button{padding:6px 8px;background:transparent;color:var(--color-accent,#087f8c)}
.filter-heading{display:flex;justify-content:space-between;align-items:center;margin:8px 0}
.filter-heading h3{font-size:15px;margin:0}
.filter-row{display:grid;grid-template-columns:minmax(140px,1fr) minmax(140px,1fr) minmax(140px,1.5fr) auto;align-items:end;gap:12px;margin:10px 0}
.remove-button{background:transparent;color:#ad3540;border:1px solid #dcaeb1;padding:9px 12px}
.run-row{display:flex;align-items:center;gap:14px;margin-top:18px}
.run-row .hint{margin:0;font-size:13px}
.hint{margin:10px 0 0;font-size:13px}
.error{color:#c33;margin:14px 0}
.view-controls{display:flex;align-items:end;gap:10px}
.view-controls label{min-width:140px}
.table-scroll{overflow:auto;margin-top:20px}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid var(--color-border,#d2d9db);padding:10px 12px;text-align:right;white-space:nowrap}
thead th{background:var(--color-bg,#fff);color:var(--color-text-secondary,#546374);font-weight:600}
th:first-child,td:first-child{text-align:left}
tbody th{font-weight:550;text-align:left}
td.numeric-cell,tfoot td{font-variant-numeric:tabular-nums}
tfoot th,tfoot td{border-top:2px solid var(--color-border,#aab9bd);font-weight:700}
.sort-button{background:transparent;color:inherit;padding:0;font-weight:inherit}
.empty-state{text-align:center!important;color:var(--color-text-secondary,#64747a);padding:28px}
.sql-panel .section-heading{align-items:center}
.sql-actions{display:flex;gap:8px;flex-wrap:wrap}
.sql-copy-status{margin:14px 0 0}
.sql-code{max-height:420px;overflow:auto;margin:18px 0 0;padding:16px;border-radius:8px;background:var(--color-bg,#f3f6f7);color:var(--color-text,#18252d);font:13px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre}
.sql-empty{margin:18px 0 0}
.chart-list{display:grid;gap:13px;margin-top:24px}
.chart-row{display:grid;grid-template-columns:minmax(100px,180px) minmax(120px,1fr) 100px;gap:12px;align-items:center}
.chart-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px}
.chart-track{height:15px;background:var(--color-bg,#edf1f2);border-radius:8px;overflow:hidden}
.chart-bar{height:100%;border-radius:8px;background:var(--color-accent,#087f8c);min-width:2px}
.chart-value{text-align:right;font-size:13px;font-variant-numeric:tabular-nums}
.chart-total{display:flex;justify-content:space-between;border-top:2px solid var(--color-border,#aab9bd);padding-top:12px;margin-top:8px;font-size:14px}
.save-panel{margin-top:16px}
.save-row{display:grid;grid-template-columns:minmax(220px,1fr) auto auto;align-items:end;gap:12px;margin-top:15px;max-width:760px}
.saved-label{color:var(--color-accent,#087f8c);font-size:13px;padding:10px 0}
@media(max-width:850px){.control-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.result-heading{align-items:flex-start;flex-direction:column}.view-controls{width:100%;flex-wrap:wrap}.view-controls label{flex:1}}
@media(max-width:560px){.pivot-page{padding:0 15px 48px}.panel{padding:16px}.section-heading{align-items:flex-start;flex-direction:column}.dataset-grid,.control-grid,.filter-row,.save-row{grid-template-columns:1fr}.filter-row{border-top:1px solid var(--color-border,#d2d9db);padding-top:12px}.remove-button{justify-self:start}.chart-row{grid-template-columns:90px minmax(50px,1fr) 74px;gap:8px}.run-row{align-items:flex-start;flex-direction:column}}
</style>
