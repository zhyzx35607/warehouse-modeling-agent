<template>
  <section class="chart-panel" aria-label="数据表图表">
    <div class="chart-heading">
      <div>
        <h2>数据表图表</h2>
        <p>按分类汇总整张数据表的数值，类别顺序与原表首次出现顺序一致。</p>
      </div>
    </div>

    <div v-if="datasetId && metadataReady && availableColumns.length && numericColumns.length" class="chart-controls">
      <label>分类字段
        <select v-model="categoryField" @change="clearChart">
          <option v-for="column in availableColumns" :key="column.name" :value="column.name">{{ column.name }}</option>
        </select>
      </label>
      <label>数值字段
        <select v-model="valueField" @change="clearChart">
          <option v-for="column in numericColumns" :key="column.name" :value="column.name">{{ column.name }}{{ column.type ? ` · ${column.type}` : '' }}</option>
        </select>
      </label>
      <label>图表类型
        <select v-model="chartType">
          <option value="bar">柱状图</option>
          <option value="line">折线图</option>
        </select>
      </label>
      <div class="chart-actions">
        <button class="primary" :disabled="busy || !canGenerate" @click="generateChart">{{ busy ? '正在生成…' : '生成图表' }}</button>
        <button class="secondary" :disabled="!chartData || busy" @click="downloadPng">下载 PNG</button>
      </div>
    </div>
    <p v-else-if="datasetId && !metadataReady" class="chart-hint" role="status">正在读取字段类型…</p>
    <p v-else-if="datasetId && !availableColumns.length" class="chart-hint">这张数据表没有可用字段，暂时无法生成图表。</p>
    <p v-else-if="datasetId" class="chart-hint">未检测到可绘制的数值字段，无法生成图表。请检查导入的字段类型；文本和日期字段不能作为数值字段。</p>
    <p v-else class="chart-hint">请先选择或保存一张数据表。</p>

    <p v-if="error" class="chart-error" role="alert">{{ error }}</p>
    <div v-if="chartData" class="chart-result">
      <p class="chart-summary">{{ chartData.category_field }} × {{ chartData.value_field }} · {{ chartData.categories.length }} 个分类</p>
      <div class="chart-scroll">
        <canvas ref="canvas" :width="canvasWidth" :height="canvasHeight" role="img" :aria-label="`${chartType === 'bar' ? '柱状图' : '折线图'}：${chartData.value_field} 按 ${chartData.category_field} 汇总`"></canvas>
      </div>
      <details class="chart-data" open>
        <summary>查看汇总数据（{{ chartData.categories.length }} 行）</summary>
        <div class="chart-table-scroll">
          <table>
            <thead><tr><th>{{ chartData.category_field }}</th><th>{{ chartData.value_field }} 合计</th></tr></thead>
            <tbody>
              <tr v-for="(category, index) in chartData.categories" :key="`${category}-${index}`">
                <th scope="row">{{ category }}</th>
                <td>{{ formatNumber(chartData.values[index]) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  datasetId: { type: [String, Number], default: '' },
  datasetName: { type: String, default: '' },
  columns: { type: Array, default: () => [] },
  focusRequest: { type: Object, default: () => ({field: '', kind: '', version: 0}) },
})

const canvas = ref(null)
const columnMetadata = ref([])
const categoryField = ref('')
const valueField = ref('')
const chartType = ref('bar')
const chartData = ref(null)
const busy = ref(false)
const error = ref('')
const metadataReady = ref(false)
const appliedFocusVersion = ref(0)
let requestVersion = 0

const availableColumns = computed(() => props.columns.map(column => typeof column === 'string'
  ? columnMetadata.value.find(item => item.name === column) || {name: column}
  : column).filter(column => column?.name))
const numericColumns = computed(() => availableColumns.value.filter(column => column.numeric || /^(tinyint|smallint|mediumint|int|integer|bigint|float|double|decimal|numeric|real|number)(\b|\()/i.test(column.type || '')))
const canGenerate = computed(() => Boolean(props.datasetId && categoryField.value && valueField.value && numericColumns.value.some(column => column.name === valueField.value)))
const canvasWidth = computed(() => Math.max(900, Math.min(2400, (chartData.value?.categories.length || 0) * 76)))
const canvasHeight = 520

watch(() => [props.datasetId, props.columns], async () => {
  const version = ++requestVersion
  metadataReady.value = false
  chartData.value = null
  busy.value = false
  error.value = ''
  columnMetadata.value = props.columns.filter(column => typeof column === 'object' && column?.name)
  if (props.datasetId && props.columns.some(column => typeof column === 'string')) {
    try {
      const response = await fetch(`/api/demo/pivot/datasets/${encodeURIComponent(props.datasetId)}/columns`)
      const body = await response.json().catch(() => null)
      if (!response.ok) throw new Error(body?.detail || `读取字段失败（HTTP ${response.status}）`)
      if (version === requestVersion) columnMetadata.value = body?.columns || []
    } catch (exception) {
      if (version === requestVersion) error.value = exception.message
    }
  }
  if (version === requestVersion) {
    categoryField.value = availableColumns.value.find(column => !numericColumns.value.some(item => item.name === column.name))?.name || availableColumns.value[0]?.name || ''
    valueField.value = numericColumns.value[0]?.name || ''
    metadataReady.value = true
  }
}, { immediate: true })

watch(() => [props.focusRequest?.version, metadataReady.value], ([version, ready]) => {
  const request = props.focusRequest
  if (!ready || !request?.field || version <= appliedFocusVersion.value) return
  const focusedColumn = availableColumns.value.find(column => column.name === request.field)
  if (!focusedColumn) return

  const isNumeric = numericColumns.value.some(column => column.name === request.field)
  if (isNumeric) {
    valueField.value = request.field
    if (categoryField.value === request.field) {
      categoryField.value = availableColumns.value.find(column => column.name !== request.field && !numericColumns.value.some(item => item.name === column.name))?.name
        || availableColumns.value.find(column => column.name !== request.field)?.name
        || request.field
    }
  } else {
    categoryField.value = request.field
  }
  chartData.value = null
  error.value = ''
  appliedFocusVersion.value = version
}, { immediate: true })

watch([chartData, chartType], async () => {
  if (!chartData.value) return
  await nextTick()
  drawChart()
})

onBeforeUnmount(() => { requestVersion++ })

function clearChart() {
  requestVersion++
  busy.value = false
  chartData.value = null
  error.value = ''
}

async function generateChart() {
  if (!canGenerate.value || busy.value) return
  const version = ++requestVersion
  busy.value = true
  error.value = ''
  chartData.value = null
  try {
    const query = new URLSearchParams({category: categoryField.value, value: valueField.value})
    const response = await fetch(`/api/demo/data-chart/${encodeURIComponent(props.datasetId)}?${query}`)
    const body = await response.json().catch(() => null)
    if (!response.ok) throw new Error(body?.detail || `生成图表失败（HTTP ${response.status}）`)
    if (!Array.isArray(body?.categories) || !Array.isArray(body?.values) || body.categories.length !== body.values.length) {
      throw new Error('图表数据格式无效。')
    }
    if (version === requestVersion) chartData.value = {...body, categories: body.categories.map(String), values: body.values.map(Number)}
  } catch (exception) {
    if (version === requestVersion) error.value = exception.message
  } finally {
    if (version === requestVersion) busy.value = false
  }
}

function drawChart() {
  const element = canvas.value
  const data = chartData.value
  if (!element || !data) return
  const context = element.getContext('2d')
  if (!context) return

  const width = element.width
  const height = element.height
  const margin = {top: 66, right: 32, bottom: 152, left: 82}
  const plotWidth = width - margin.left - margin.right
  const plotHeight = height - margin.top - margin.bottom
  const values = data.values.map(value => Number.isFinite(value) ? value : 0)
  const min = Math.min(0, ...values)
  let max = Math.max(0, ...values)
  if (min === 0 && max === 0) max = 1
  const spread = max - min
  const y = value => margin.top + (max - value) / spread * plotHeight
  const baseline = y(0)

  context.clearRect(0, 0, width, height)
  context.fillStyle = '#ffffff'
  context.fillRect(0, 0, width, height)
  context.font = '16px "Noto Sans CJK SC", "Microsoft YaHei", sans-serif'
  context.fillStyle = '#18252d'
  context.textAlign = 'left'
  context.fillText(`${data.value_field} 按 ${data.category_field} 汇总`, margin.left, 34)

  context.font = '12px "Noto Sans CJK SC", "Microsoft YaHei", sans-serif'
  context.strokeStyle = '#e2e8ea'
  context.fillStyle = '#546374'
  context.textAlign = 'right'
  for (let tick = 0; tick <= 4; tick++) {
    const value = max - spread * tick / 4
    const yPosition = margin.top + plotHeight * tick / 4
    context.beginPath()
    context.moveTo(margin.left, yPosition)
    context.lineTo(width - margin.right, yPosition)
    context.stroke()
    context.fillText(new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2}).format(value), margin.left - 12, yPosition + 4)
  }
  context.strokeStyle = '#839297'
  context.beginPath()
  context.moveTo(margin.left, baseline)
  context.lineTo(width - margin.right, baseline)
  context.stroke()

  const slot = plotWidth / Math.max(values.length, 1)
  const x = index => margin.left + slot * (index + 0.5)
  context.fillStyle = '#087f8c'
  context.strokeStyle = '#087f8c'
  if (chartType.value === 'bar') {
    const barWidth = Math.min(48, slot * 0.68)
    values.forEach((value, index) => {
      const valueY = y(value)
      context.fillRect(x(index) - barWidth / 2, Math.min(valueY, baseline), barWidth, Math.max(1, Math.abs(baseline - valueY)))
    })
  } else {
    context.lineWidth = 3
    context.beginPath()
    values.forEach((value, index) => index ? context.lineTo(x(index), y(value)) : context.moveTo(x(index), y(value)))
    context.stroke()
    values.forEach((value, index) => {
      context.beginPath()
      context.arc(x(index), y(value), 4.5, 0, Math.PI * 2)
      context.fill()
    })
  }

  context.font = '12px "Noto Sans CJK SC", "Microsoft YaHei", sans-serif'
  context.fillStyle = '#34434a'
  context.textAlign = 'right'
  data.categories.forEach((category, index) => {
    context.save()
    context.translate(x(index), height - margin.bottom + 14)
    context.rotate(-Math.PI / 4)
    context.fillText(category, 0, 0)
    context.restore()
  })
}

function formatNumber(value) {
  return new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 6}).format(value)
}

function downloadPng() {
  const data = chartData.value
  const element = canvas.value
  if (!data || !element) return
  drawChart()
  const filename = `${safeFilename(props.datasetName || '数据表')}_${safeFilename(data.category_field)}_${safeFilename(data.value_field)}.png`
  element.toBlob(blob => {
    if (!blob) {
      error.value = '无法生成 PNG 图片。'
      return
    }
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }, 'image/png')
}

function safeFilename(value) {
  return String(value || '图表').trim().replace(/[^\p{L}\p{N}_-]+/gu, '_').replace(/^_+|_+$/g, '') || '图表'
}
</script>

<style scoped>
.chart-panel{border:1px solid var(--color-border,#c7d1d5);border-radius:12px;background:var(--color-bg-elevated,#fff);padding:22px;margin:16px 0;color:var(--color-text,#18252d)}
.chart-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}.chart-heading h2{margin:0 0 5px}.chart-heading p,.chart-hint,.chart-summary{margin:0;color:var(--color-text-secondary,#546374);font-size:14px;line-height:1.7}
.chart-controls{display:grid;grid-template-columns:repeat(3,minmax(150px,1fr)) auto;align-items:end;gap:12px;margin-top:20px}
label{display:grid;gap:6px;font-size:13px;font-weight:600}select{width:100%;box-sizing:border-box;padding:10px;border:1px solid var(--color-border,#b7c5c9);border-radius:8px;background:var(--color-bg,#fff);color:inherit;font:inherit;font-weight:400;min-width:0}
button{border:0;border-radius:8px;padding:10px 15px;background:var(--color-accent,#087f8c);color:#fff;font:inherit;font-weight:600;cursor:pointer;white-space:nowrap}button:disabled{opacity:.5;cursor:default}.primary{background:var(--color-accent,#087f8c);color:#fff}.secondary{background:transparent;border:1px solid var(--color-border,#aab9bd);color:var(--color-accent,#087f8c)}
.chart-actions{display:flex;gap:8px}.chart-result{margin-top:22px}.chart-summary{margin-bottom:8px}.chart-scroll{overflow-x:auto;border:1px solid var(--color-border,#e0e5e6);border-radius:8px}canvas{display:block;max-width:none}.chart-data{margin-top:14px}.chart-data summary{cursor:pointer;color:var(--color-accent,#087f8c);font-size:14px;font-weight:600}.chart-table-scroll{max-height:300px;overflow:auto;margin-top:10px;border:1px solid var(--color-border,#e0e5e6);border-radius:8px}.chart-data table{width:100%;border-collapse:collapse;font-size:13px}.chart-data th,.chart-data td{padding:8px 12px;text-align:left;border-bottom:1px solid var(--color-border,#e6ebed)}.chart-data td{text-align:right;font-variant-numeric:tabular-nums}.chart-hint{margin-top:16px}.chart-error{color:#c33;margin:14px 0}
@media(max-width:900px){.chart-controls{grid-template-columns:repeat(2,minmax(140px,1fr))}.chart-actions{grid-column:1/-1}}@media(max-width:560px){.chart-panel{padding:16px}.chart-heading{align-items:flex-start;flex-direction:column}.chart-controls{grid-template-columns:1fr}.chart-actions{grid-column:auto;flex-wrap:wrap}}
</style>
