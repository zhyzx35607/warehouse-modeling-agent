<template>
  <main class="rfm-page">
    <header class="page-heading">
      <div>
        <p class="eyebrow">客户经营分析 / RFM</p>
        <h1>识别高价值与流失风险客户</h1>
        <p class="intro">导入订单明细，按最近购买、购买频次和消费金额划分客户，并下载可跟进名单。</p>
      </div>
      <span v-if="result" class="as-of">统计日期 {{ result.analysis_date }}</span>
    </header>

    <section class="panel source-panel">
      <div class="panel-title">
        <div>
          <h2>导入订单 CSV</h2>
          <p>支持 UTF-8 CSV，最大 4 MiB。请使用每行一条商品明细的订单文件。</p>
        </div>
      </div>
      <label class="file-picker">
        <span class="upload-icon" aria-hidden="true">↑</span>
        <span>
          <strong>{{ fileName || '选择订单文件' }}</strong>
          <small>{{ fileName ? `${preview?.row_count || 0} 条明细行` : '点击选择本地 CSV 文件' }}</small>
        </span>
        <input type="file" accept=".csv,text/csv" @change="loadFile">
      </label>

      <div v-if="columns.length" class="setup-grid">
        <div class="mapping-block">
          <div class="subheading"><span>字段映射</span><small>选择订单明细中的对应列</small></div>
          <div class="mapping-grid">
            <label>
              客户标识
              <select v-model="customerColumn" aria-label="客户标识列">
                <option value="">请选择客户列</option>
                <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
              </select>
            </label>
            <label>
              订单编号
              <select v-model="orderColumn" aria-label="订单编号列">
                <option value="">请选择订单列</option>
                <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
              </select>
            </label>
            <label>
              订单日期
              <select v-model="dateColumn" aria-label="订单日期列">
                <option value="">请选择日期列</option>
                <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
              </select>
            </label>
            <label>
              明细金额
              <select v-model="valueColumn" aria-label="明细金额列">
                <option value="">请选择金额列</option>
                <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
              </select>
            </label>
          </div>
          <div class="preview-block" v-if="preview?.preview?.length">
            <div class="subheading">
              <span>原始明细预览</span>
              <small>前 {{ preview.preview.length }} 行，共 {{ preview.row_count }} 行</small>
            </div>
            <div class="table-scroll raw-table">
              <table>
                <thead>
                  <tr><th v-for="column in columns" :key="column">{{ column }}</th></tr>
                </thead>
                <tbody>
                  <tr v-for="(row, index) in preview.preview" :key="index">
                    <td v-for="column in columns" :key="column">{{ row[column] }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <aside class="order-method">
          <div class="subheading">
            <span>订单口径</span>
            <small>同一订单的商品行会合并</small>
          </div>
          <div class="method-row">
            <span class="method-mark">Σ</span>
            <p>
              <strong>订单次数按订单编号去重</strong><br>
              先按客户和订单编号汇总明细金额，再计算客户购买频次。同一订单的多行商品只计 1 次购买。
            </p>
          </div>
          <div class="method-row">
            <span class="method-mark">¥</span>
            <p>
              <strong>金额按明细列直接求和</strong><br>
              保留正负号，不做币种换算，退款金额可抵减消费。请映射每行商品的成交金额，不要映射重复出现的订单总额。
            </p>
          </div>
          <div class="method-row">
            <span class="method-mark">日</span>
            <p>
              <strong>日期取订单日期字段</strong><br>
              时间戳取其中的日期部分计算自然日间隔。统计日期当天计入，晚于统计日期的明细排除。同一订单日期不一致时会停止计算。
            </p>
          </div>
        </aside>
      </div>

      <div v-if="columns.length" class="rules-bar">
        <div class="subheading"><span>统计日期与分组规则</span><small>调整后重新计算</small></div>
        <div class="controls-grid">
          <label>统计日期
            <input v-model="analysisDate" type="date" aria-label="统计日期">
          </label>
          <label>近期购买范围（自然日）
            <span class="input-unit">
              <input v-model.number="recencyDays" type="number" min="0" step="1" aria-label="近期购买天数">
              <em>天</em>
            </span>
          </label>
          <label>高频购买门槛（订单数）
            <span class="input-unit">
              <input v-model.number="minFrequency" type="number" min="1" step="1" aria-label="高频购买订单数">
              <em>单</em>
            </span>
          </label>
          <label>高价值消费门槛
            <span class="input-unit">
              <input v-model="minMonetaryValue" type="number" min="0" step="any" aria-label="高价值金额门槛">
              <em>金额单位</em>
            </span>
          </label>
        </div>
        <p class="rule-summary">
          高价值：{{ recencyDays }} 天内购买、累计 {{ minFrequency }} 单及以上、累计消费不低于 {{ minMonetaryValue || 0 }}；
          流失风险：超过 {{ recencyDays }} 天未购买。规则优先级为流失风险、高价值、高频、近期。
        </p>
        <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">
          {{ busy ? '正在计算…' : result ? '应用规则并重新计算' : '计算客户分组' }}
          <span aria-hidden="true">→</span>
        </button>
      </div>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
    </section>

    <template v-if="result">
      <section class="summary-grid" aria-label="统计概览">
        <article class="summary-card">
          <span>分析客户</span><strong>{{ result.customer_count }}</strong><small>个去重客户</small>
        </article>
        <article class="summary-card">
          <span>有效订单</span><strong>{{ result.eligible_order_count }}</strong><small>由明细按订单编号汇总</small>
        </article>
        <article class="summary-card">
          <span>参与计算明细</span>
          <strong>{{ result.eligible_row_count }}<small class="muted-inline"> / {{ result.source_row_count }}</small></strong>
          <small>统计日期后排除 {{ result.excluded_future_row_count }} 行</small>
        </article>
        <article class="summary-card total-card">
          <span>客户累计消费</span><strong>{{ result.total_monetary_value }}</strong><small>按映射金额列汇总</small>
        </article>
      </section>

      <section v-if="result.order_preview?.length" class="panel order-preview-panel">
        <div class="section-heading">
          <div>
            <h2>订单汇总预览</h2>
            <p>按客户与订单编号聚合后的前 {{ result.order_preview.length }} 笔订单，核对明细行数与订单金额。</p>
          </div>
          <span class="count-chip">{{ result.eligible_order_count }} 笔有效订单</span>
        </div>
        <div class="table-scroll">
          <table>
            <thead>
              <tr><th>客户</th><th>订单编号</th><th>订单日期</th><th>商品明细行</th><th>汇总金额</th></tr>
            </thead>
            <tbody>
              <tr v-for="(order, index) in result.order_preview" :key="`${order.order_id}-${index}`">
                <td>{{ order.customer_id }}</td>
                <td>{{ order.order_id }}</td>
                <td>{{ order.order_date }}</td>
                <td>{{ order.line_count }}</td>
                <td>{{ order.monetary_value }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="groups-section">
        <div class="section-heading group-heading">
          <div><p class="eyebrow">客户分组</p><h2>{{ result.analysis_date }} 客户概览</h2></div>
          <span class="group-total">{{ result.customer_count }} 位客户</span>
        </div>
        <div class="group-grid">
          <button
            v-for="group in result.segments"
            :key="group.name"
            class="group-card"
            :class="[`group-${groupKey(group.name)}`, { selected: selectedSegment === group.name }]"
            :aria-pressed="selectedSegment === group.name"
            @click="selectedSegment = group.name"
          >
            <span class="group-top"><span class="group-dot"></span>{{ labelForSegment(group.name) }}</span>
            <strong>{{ group.customer_count }}<small>人</small></strong>
            <span class="group-rule">{{ groupDescription(group.name) }}</span>
            <span class="group-spend">
              消费 {{ group.revenue_contribution }} <small>· {{ group.revenue_share_pct }}% 总消费</small>
            </span>
          </button>
        </div>
      </section>

      <section class="panel customer-panel">
        <div class="section-heading customer-heading">
          <div>
            <p class="eyebrow">客户明细</p>
            <h2>{{ labelForSegment(selectedSegment) }}客户 <span>{{ filteredCustomers.length }}</span></h2>
            <p>R 为最近购买天数，F 为去重订单数，M 为累计明细金额。</p>
          </div>
          <div class="actions">
            <label class="search-field">
              <span class="sr-only">搜索客户标识</span>
              <span aria-hidden="true">⌕</span>
              <input v-model.trim="search" type="search" placeholder="搜索客户标识">
            </label>
            <button class="secondary" :disabled="exporting || !selectedCount" @click="downloadSelected">
              <span aria-hidden="true">↓</span>
              {{ exporting ? '准备名单…' : `下载${labelForSegment(selectedSegment)}名单` }}
            </button>
          </div>
        </div>
        <div class="table-scroll">
          <table class="customer-table">
            <thead>
              <tr><th>客户标识</th><th>最近购买日期</th><th>R · 最近购买天数</th><th>F · 订单次数</th><th>M · 累计消费</th></tr>
            </thead>
            <tbody>
              <tr v-for="customer in filteredCustomers" :key="customer.customer_id">
                <td><span class="customer-mark">{{ firstCharacter(customer.customer_id) }}</span>{{ customer.customer_id }}</td>
                <td>{{ customer.last_order_date }}</td>
                <td>
                  <span :class="['recency-pill', { risk: customer.recency_days > result.thresholds.recency_days }]">
                    {{ customer.recency_days }} 天
                  </span>
                </td>
                <td>{{ customer.frequency }}</td>
                <td class="money-cell">{{ customer.monetary_value }}</td>
              </tr>
              <tr v-if="!filteredCustomers.length">
                <td colspan="5" class="empty-state">这个分组中没有匹配的客户。</td>
              </tr>
            </tbody>
          </table>
        </div>
        <footer class="table-foot">下载文件会附上统计日期、分组阈值和金额处理口径。</footer>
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
const analysisDate = ref(localDate())
const recencyDays = ref(90)
const minFrequency = ref(3)
const minMonetaryValue = ref('500')
const result = ref(null)
const selectedSegment = ref('')
const search = ref('')
const busy = ref(false)
const exporting = ref(false)
const error = ref('')

const canAnalyze = computed(() => Boolean(
  csvText.value && customerColumn.value && orderColumn.value && dateColumn.value &&
  valueColumn.value && analysisDate.value
))
const filteredCustomers = computed(() => (result.value?.customers || []).filter(customer => {
  const matchesGroup = customer.segment === selectedSegment.value
  const matchesSearch = String(customer.customer_id).toLowerCase().includes(search.value.toLowerCase())
  return matchesGroup && matchesSearch
}))
const selectedCount = computed(() => (result.value?.customers || []).filter(customer =>
  customer.segment === selectedSegment.value
).length)

watch(
  [customerColumn, orderColumn, dateColumn, valueColumn, analysisDate, recencyDays, minFrequency, minMonetaryValue],
  () => { result.value = null },
)

function localDate() {
  const now = new Date()
  const offset = now.getTimezoneOffset() * 60000
  return new Date(now.getTime() - offset).toISOString().slice(0, 10)
}

function chooseColumn(names, patterns) {
  for (const pattern of patterns) {
    const matchingColumn = names.find(name => pattern.test(name))
    if (matchingColumn) return matchingColumn
  }
  return ''
}

async function postJson(path, payload) {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail || '请求未能完成，请检查 CSV 和字段映射。')
  return body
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
  if (file.size > MAX_BYTES) {
    error.value = 'CSV 文件不能超过 4 MiB。'
    event.target.value = ''
    return
  }
  try {
    csvText.value = (await file.text()).replace(/^\uFEFF/, '')
    event.target.value = ''
    const body = await postJson('/api/demo/customer-rfm/preview', { csv_text: csvText.value })
    fileName.value = file.name
    preview.value = body
    columns.value = body.columns
    customerColumn.value = chooseColumn(columns.value, [/customer/i, /client/i, /buyer/i, /客户/])
    orderColumn.value = chooseColumn(columns.value, [/order.*id/i, /订单.*号/])
    dateColumn.value = chooseColumn(columns.value, [/order.*date/i, /ordered.*at/i, /purchase.*date/i, /日期/])
    valueColumn.value = chooseColumn(columns.value, [
      /line.*amount/i, /item.*total/i, /amount/i, /revenue/i, /total/i, /value/i, /金额/,
    ])
  } catch (exception) {
    csvText.value = ''
    fileName.value = ''
    columns.value = []
    preview.value = null
    error.value = exception.message || '无法读取这个 CSV 文件。'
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
    const body = await postJson('/api/demo/customer-rfm/analyze', analysisPayload())
    result.value = body
    selectedSegment.value = body.segments.find(group => group.customer_count > 0)?.name || body.segments[0]?.name || ''
    search.value = ''
  } catch (exception) {
    error.value = exception.message || '计算客户分组失败。'
  } finally {
    busy.value = false
  }
}

function labelForSegment(name) {
  return ({
    'High value': '高价值',
    Frequent: '高频',
    Recent: '近期',
    Lapsed: '流失风险',
    '高价值': '高价值',
    '高频': '高频',
    '近期': '近期',
    '流失': '流失风险',
    '流失风险': '流失风险',
  })[name] || name || '客户'
}

function groupKey(name) {
  return ({
    'High value': 'value',
    Frequent: 'frequent',
    Recent: 'recent',
    Lapsed: 'lapsed',
    '高价值': 'value',
    '高频': 'frequent',
    '近期': 'recent',
    '流失': 'lapsed',
    '流失风险': 'lapsed',
  })[name] || 'recent'
}

function groupDescription(name) {
  const key = groupKey(name)
  return ({
    value: '近期有购买 · 频次与金额均达标',
    frequent: '近期有购买 · 频次达标',
    recent: '近期有购买 · 频次未达标',
    lapsed: '超过近期购买窗口',
  })[key]
}

function firstCharacter(value) {
  return String(value).trim().charAt(0).toUpperCase() || '客'
}

async function downloadSelected() {
  if (exporting.value || !selectedCount.value) return
  exporting.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/customer-rfm/export/csv', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...analysisPayload(), segment: selectedSegment.value }),
    })
    if (!response.ok) {
      const body = await response.json()
      throw new Error(body.detail || '无法导出当前客户名单。')
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `客户RFM-${labelForSegment(selectedSegment.value)}-${analysisDate.value}.csv`
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (exception) {
    error.value = exception.message || '导出失败。'
  } finally {
    exporting.value = false
  }
}
</script>

<style scoped>

.rfm-page {
  --ink: #193535;
  --muted: #6f8582;
  --line: #dce7e3;
  --paper: #fff;
  --wash: #f4f8f5;
  --teal: #146b60;
  max-width: 1320px;
  margin: 44px auto 88px;
  padding: 0 32px;
  color: var(--ink);
}
.page-heading {
  display: flex;
  align-items: end;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 28px;
}
.eyebrow {
  margin: 0 0 9px;
  color: var(--teal);
  font-size: 11px;
  font-weight: 750;
  letter-spacing: .16em;
  text-transform: uppercase;
}
.page-heading h1 {
  margin: 0;
  font-family: 'DM Sans',sans-serif;
  font-size: clamp(30px,4vw,48px);
  font-weight: 650;
  letter-spacing: -.045em;
  line-height: 1.1;
}
.intro {
  margin: 12px 0 0;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.6;
}
.as-of {
  flex: none;
  padding: 9px 13px;
  border: 1px solid var(--line);
  border-radius: 99px;
  color: var(--teal);
  font-size: 12px;
  font-weight: 650;
  background: var(--paper);
}
.panel {
  border: 1px solid var(--line);
  border-radius: 17px;
  background: var(--paper);
  box-shadow: 0 9px 28px rgba(34,73,62,.045);
}
.source-panel {
  padding: 25px;
}
.panel-title {
  display: flex;
  align-items: center;
  gap: 13px;
  margin-bottom: 22px;
}
.panel-title h2,.section-heading h2 {
  margin: 0;
  font-size: 17px;
  letter-spacing: -.02em;
}
.panel-title p,.section-heading p {
  margin: 5px 0 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
}
.file-picker {
  display: flex;
  align-items: center;
  gap: 14px;
  width: fit-content;
  min-width: 265px;
  padding: 12px 18px;
  border: 1px dashed #a8c5bd;
  border-radius: 12px;
  background: #f8fbf9;
  cursor: pointer;
}
.file-picker input {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0,0,0,0);
  white-space: nowrap;
}
.upload-icon {
  display: grid;
  place-items: center;
  width: 35px;
  height: 35px;
  border-radius: 10px;
  background: #e4f1ec;
  color: var(--teal);
  font-size: 22px;
}
.file-picker strong,.file-picker small {
  display: block;
}
.file-picker strong {
  font-size: 13px;
}
.file-picker small {
  margin-top: 4px;
  color: var(--muted);
  font-size: 11px;
}
.setup-grid {
  display: grid;
  grid-template-columns: minmax(0,1.55fr) minmax(290px,.85fr);
  gap: 25px;
  margin-top: 25px;
  padding-top: 23px;
  border-top: 1px solid var(--line);
}
.subheading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 13px;
}
.subheading>span {
  font-size: 13px;
  font-weight: 750;
}
.subheading small {
  color: var(--muted);
  font-size: 11px;
}
.mapping-grid,.controls-grid {
  display: grid;
  grid-template-columns: repeat(2,minmax(0,1fr));
  gap: 13px;
}
.mapping-grid label,.controls-grid label {
  display: grid;
  gap: 7px;
  font-size: 11px;
  font-weight: 650;
  color: #45615d;
}
.mapping-grid select,.controls-grid input {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 40px;
  padding: 0 11px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fbfcfb;
  color: var(--ink);
  font: inherit;
  font-size: 12px;
  outline: none;
}
.mapping-grid select:focus,.controls-grid input:focus,.search-field:focus-within {
  border-color: #6da69a;
  box-shadow: 0 0 0 3px rgba(20,107,96,.09);
}
.order-method {
  padding: 18px 19px;
  border-radius: 12px;
  background: var(--wash);
}
.method-row {
  display: grid;
  grid-template-columns: 25px 1fr;
  gap: 10px;
  margin: 14px 0 0;
}
.method-mark {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 8px;
  background: #dfede7;
  color: var(--teal);
  font-family: 'DM Sans',sans-serif;
  font-size: 12px;
  font-weight: 800;
}
.method-row p {
  margin: 0;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.65;
}
.method-row strong {
  color: var(--ink);
  font-size: 11px;
}
.preview-block {
  margin-top: 22px;
}
.table-scroll {
  overflow: auto;
}
.raw-table {
  max-height: 250px;
  border: 1px solid #e7eeeb;
  border-radius: 9px;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
}
th {
  position: sticky;
  top: 0;
  background: #f6f9f7;
  color: #69807b;
  font-size: 10px;
  font-weight: 700;
  z-index: 1;
}
td,th {
  padding: 10px 12px;
  border-bottom: 1px solid #edf1ef;
  text-align: left;
  white-space: nowrap;
}
td {
  color: #36514c;
}
.rules-bar {
  margin-top: 25px;
  padding-top: 22px;
  border-top: 1px solid var(--line);
}
.rules-bar .subheading {
  margin-bottom: 14px;
}
.controls-grid {
  grid-template-columns: repeat(4,minmax(0,1fr));
}
.input-unit {
  position: relative;
}
.input-unit input {
  padding-right: 53px;
}
.input-unit em {
  position: absolute;
  top: 50%;
  right: 10px;
  transform: translateY(-50%);
  font-style: normal;
  color: #8ca09b;
  font-size: 10px;
  pointer-events: none;
}
.rule-summary {
  margin: 14px 0 16px;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.6;
}
.primary,.secondary {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  border: 0;
  border-radius: 9px;
  padding: 11px 16px;
  background: var(--teal);
  color: white;
  font: inherit;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  transition: background .16s,transform .16s;
}
.primary:hover:not(:disabled),.secondary:hover:not(:disabled) {
  background: #0d554c;
  transform: translateY(-1px);
}
.primary:disabled,.secondary:disabled {
  opacity: .5;
  cursor: default;
}
.primary span {
  font-size: 16px;
}
.error {
  margin: 16px 0 0;
  color: #bd4a3e;
  font-size: 12px;
}
.summary-grid {
  display: grid;
  grid-template-columns: repeat(4,minmax(0,1fr));
  gap: 13px;
  margin: 17px 0;
}
.summary-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  min-height: 102px;
  padding: 17px 19px;
  border: 1px solid var(--line);
  border-radius: 13px;
  background: white;
}
.summary-card>span {
  color: var(--muted);
  font-size: 11px;
}
.summary-card strong {
  margin-top: 11px;
  font-size: 27px;
  font-variant-numeric: tabular-nums;
  letter-spacing: -.04em;
}
.summary-card small {
  margin-top: 5px;
  color: #91a19d;
  font-size: 10px;
}
.summary-card .muted-inline {
  display: inline;
  margin: 0;
  color: #91a19d;
  font-size: 15px;
  font-weight: 500;
}
.total-card {
  background: #edf5f1;
  border-color: #e2eee8;
}
.order-preview-panel {
  padding: 21px 24px;
  margin: 17px 0;
}
.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
}
.count-chip {
  padding: 7px 10px;
  border-radius: 99px;
  background: #eef5f1;
  color: var(--teal);
  font-size: 10px;
  font-weight: 700;
}
.order-preview-panel .table-scroll {
  margin-top: 15px;
}
.groups-section {
  margin: 29px 0 20px;
}
.group-heading {
  margin-bottom: 14px;
}
.group-heading h2,.customer-heading h2 {
  font-size: 21px;
  letter-spacing: -.03em;
}
.group-total {
  color: var(--muted);
  font-size: 11px;
}
.group-grid {
  display: grid;
  grid-template-columns: repeat(4,minmax(0,1fr));
  gap: 12px;
}
.group-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0;
  min-height: 165px;
  padding: 17px 18px;
  border: 1px solid var(--line);
  border-radius: 13px;
  background: white;
  color: var(--ink);
  text-align: left;
  cursor: pointer;
  transition: transform .17s,border-color .17s,box-shadow .17s;
}
.group-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 10px 24px rgba(34,73,62,.08);
}
.group-card.selected {
  border-color: #76a99e;
  box-shadow: 0 0 0 2px rgba(20,107,96,.10);
}
.group-top {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #53706a;
  font-size: 11px;
  font-weight: 700;
}
.group-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #91aaa4;
}
.group-value .group-dot {
  background: #157460;
}
.group-frequent .group-dot {
  background: #3e8a71;
}
.group-recent .group-dot {
  background: #74a58f;
}
.group-lapsed .group-dot {
  background: #bd8973;
}
.group-card>strong {
  margin-top: 14px;
  font-size: 30px;
  letter-spacing: -.04em;
}
.group-card>strong small {
  margin-left: 4px;
  color: var(--muted);
  font-size: 11px;
  font-weight: 500;
}
.group-rule {
  margin-top: 6px;
  color: #81918d;
  font-size: 10px;
}
.group-spend {
  margin-top: auto;
  padding-top: 13px;
  color: #4e6b64;
  font-size: 10px;
  font-weight: 650;
}
.group-spend small {
  color: #91a19d;
  font-weight: 500;
}
.customer-panel {
  padding: 22px 24px;
}
.customer-heading {
  align-items: flex-end;
}
.customer-heading h2 span {
  margin-left: 7px;
  color: #9aaba6;
  font-size: 13px;
  font-weight: 500;
}
.customer-heading .eyebrow {
  margin-bottom: 6px;
}
.actions {
  display: flex;
  align-items: center;
  gap: 9px;
}
.search-field {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 190px;
  height: 38px;
  box-sizing: border-box;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: #87a099;
}
.search-field>span {
  font-size: 18px;
}
.search-field input {
  width: 100%;
  min-width: 0;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--ink);
  font: inherit;
  font-size: 11px;
}
.search-field input::placeholder {
  color: #98a9a5;
}
.secondary {
  height: 38px;
  padding: 0 13px;
  background: #fff;
  border: 1px solid #a9c3bb;
  color: var(--teal);
  white-space: nowrap;
}
.secondary:hover:not(:disabled) {
  color: white;
}
.secondary span {
  font-size: 16px;
}
.customer-table {
  margin-top: 16px;
}
.customer-table th {
  padding-top: 11px;
  padding-bottom: 11px;
}
.customer-table td {
  height: 42px;
  font-size: 11px;
}
.customer-table tbody tr:hover {
  background: #f9fbfa;
}
.customer-table td:first-child {
  font-weight: 650;
}
.customer-mark {
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  margin-right: 9px;
  border-radius: 8px;
  background: #e9f2ee;
  color: var(--teal);
  font-size: 10px;
}
.recency-pill {
  display: inline-block;
  padding: 5px 8px;
  border-radius: 99px;
  background: #eef5f1;
  color: #47756a;
  font-size: 10px;
  font-weight: 650;
}
.recency-pill.risk {
  background: #f8efeb;
  color: #a7644b;
}
.money-cell {
  font-variant-numeric: tabular-nums;
}
.empty-state {
  text-align: center;
  padding: 30px;
  color: var(--muted);
}
.table-foot {
  margin-top: 14px;
  color: #91a19d;
  font-size: 10px;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0,0,0,0);
  white-space: nowrap;
  border: 0;
}
@media (max-width:950px) {
  .rfm-page {
    padding: 0 22px;
  }
  .setup-grid {
    grid-template-columns: 1fr;
  }
  .order-method {
    display: grid;
    grid-template-columns: repeat(3,1fr);
    gap: 12px;
  }
  .order-method .subheading {
    grid-column: 1/-1;
    margin-bottom: 0;
  }
  .method-row {
    margin: 0;
  }
  .controls-grid {
    grid-template-columns: repeat(2,minmax(0,1fr));
  }
  .group-grid {
    grid-template-columns: repeat(2,minmax(0,1fr));
  }
}
@media (max-width:620px) {
  .rfm-page {
    margin: 28px auto 52px;
    padding: 0 14px;
  }
  .page-heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 13px;
  }
  .page-heading h1 {
    font-size: 34px;
  }
  .source-panel,.customer-panel {
    padding: 17px;
  }
  .panel-title {
    align-items: flex-start;
  }
  .file-picker {
    width: auto;
    min-width: 0;
  }
  .setup-grid {
    gap: 20px;
  }
  .mapping-grid,.controls-grid {
    grid-template-columns: 1fr;
  }
  .order-method {
    display: block;
    padding: 15px;
  }
  .order-method .subheading {
    margin-bottom: 12px;
  }
  .method-row {
    margin-top: 12px;
  }
  .summary-grid {
    grid-template-columns: repeat(2,minmax(0,1fr));
    gap: 9px;
  }
  .summary-card {
    min-height: 88px;
    padding: 13px;
  }
  .summary-card strong {
    font-size: 23px;
  }
  .group-grid {
    grid-template-columns: repeat(2,minmax(0,1fr));
    gap: 8px;
  }
  .group-card {
    min-height: 151px;
    padding: 14px;
  }
  .section-heading,.customer-heading {
    align-items: flex-start;
    flex-direction: column;
  }
  .actions {
    width: 100%;
    align-items: stretch;
    flex-direction: column;
  }
  .search-field {
    width: 100%;
  }
  .secondary {
    width: 100%;
  }
  .order-preview-panel {
    padding: 17px;
  }
  .as-of {
    font-size: 11px;
  }
}
</style>
