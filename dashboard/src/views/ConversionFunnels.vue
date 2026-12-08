<template>
  <main class="funnels-page">
    <p class="eyebrow">数据分析 / 转化漏斗</p>
    <h1>转化漏斗</h1>
    <p class="intro">上传事件明细，按用户和事件顺序查看每一步到达人数、转化率与流失人数，并比较不同渠道的表现。</p>

    <section class="panel setup-panel">
      <h2>事件数据与列映射</h2>
      <p>CSV 每行代表一条用户事件。支持 UTF-8 文件，最大 4 MiB。</p>
      <label class="file-picker">
        <span>{{ fileName || '选择事件 CSV' }}</span>
        <input type="file" accept=".csv,text/csv" @change="loadFile">
      </label>
      <span v-if="preview" class="file-meta">{{ preview.row_count }} 条事件记录</span>

      <div v-if="columns.length" class="mapping-grid">
        <label>用户标识列
          <select v-model="userColumn" aria-label="用户标识列">
            <option value="">请选择用户列</option>
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
        <label>事件名列
          <select v-model="eventColumn" aria-label="事件名列" @change="loadEventValues">
            <option value="">请选择事件列</option>
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
        <label>事件时间列
          <select v-model="timestampColumn" aria-label="事件时间列">
            <option value="">请选择时间列</option>
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
        <label>分组比较列（可选）
          <select v-model="dimensionColumn" aria-label="分组比较列">
            <option value="">不分组</option>
            <option v-for="column in columns" :key="column" :value="column">{{ column }}</option>
          </select>
        </label>
      </div>

      <div v-if="columns.length" class="funnel-config">
        <div class="steps-heading">
          <div>
            <h3>漏斗步骤</h3>
            <p>按用户完成顺序排列事件，可使用右侧按钮调整顺序。</p>
          </div>
          <button class="secondary add-step" :disabled="steps.length >= 5" @click="addStep">添加步骤</button>
        </div>
        <ol class="step-list">
          <li v-for="(step, index) in steps" :key="step.id" class="step-row">
            <span class="step-index">{{ index + 1 }}</span>
            <select v-model="step.event" :aria-label="`第 ${index + 1} 步事件`">
              <option value="">请选择事件</option>
              <option v-for="event in eventValues" :key="event" :value="event">{{ event }}</option>
            </select>
            <div class="step-actions">
              <button class="icon-button" :disabled="index === 0" :aria-label="`第 ${index + 1} 步上移`" @click="moveStep(index, -1)">上移</button>
              <button class="icon-button" :disabled="index === steps.length - 1" :aria-label="`第 ${index + 1} 步下移`" @click="moveStep(index, 1)">下移</button>
              <button class="icon-button remove-button" :disabled="steps.length <= 2" :aria-label="`移除第 ${index + 1} 步`" @click="removeStep(index)">移除</button>
            </div>
          </li>
        </ol>

        <div class="window-row">
          <label>转化时间窗口
            <span class="window-input"><input v-model.number="windowHours" type="number" min="1" step="1" aria-label="转化窗口小时数"><span>小时</span></span>
          </label>
          <p>从用户首次完成第一步时开始计时，后续步骤需在窗口内按顺序完成。</p>
        </div>

        <div class="rule-note">
          <strong>重复事件计数规则</strong>
          <p>每位用户在每个步骤最多计数一次。重复事件不会增加人数，系统会按时间顺序匹配首次满足条件的事件。</p>
        </div>
        <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">{{ busy ? '正在计算…' : '分析转化漏斗' }}</button>
      </div>

      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div v-if="preview?.preview?.length" class="preview-wrap">
        <strong>CSV 数据预览</strong>
        <div class="table-scroll"><table>
          <thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in preview.preview" :key="index"><td v-for="column in columns" :key="column">{{ row[column] }}</td></tr></tbody>
        </table></div>
      </div>
    </section>

    <template v-if="analysis">
      <section class="summary-grid" aria-label="漏斗概览">
        <article class="summary-card"><span>进入漏斗</span><strong>{{ analysis.entry_users }}</strong><small>{{ analysis.steps[0]?.event }}</small></article>
        <article class="summary-card"><span>完成全部步骤</span><strong>{{ finalStep?.reached_users ?? 0 }}</strong><small>{{ formatPercent(finalStep?.overall_conversion_rate) }} 首步转化</small></article>
        <article class="summary-card loss-card"><span>流失最多的步骤</span><strong>{{ largestDropoffs[0]?.dropoff_users ?? 0 }}</strong><small>{{ largestDropoffs.length ? largestDropoffs.map(step => `第 ${step.step - 1} 步 → 第 ${step.step} 步`).join('、') : '各步骤均无流失' }}</small></article>
      </section>

      <section class="panel result-panel">
        <div class="section-heading">
          <div>
            <h2>总体转化漏斗</h2>
            <p>
              {{ analysis.window_hours }} 小时窗口 · {{ analysis.analyzed_row_count }} 条有效事件 · {{ analysis.missing_required_row_count }} 条缺少必要字段并已排除
              <span v-if="missingFieldSummary">（字段缺失次数：{{ missingFieldSummary }}）</span>
              · 每位用户从最早的首步事件进入
            </p>
          </div>
          <div class="export-actions">
            <button class="secondary" :disabled="exporting" @click="downloadExport('csv')">{{ exporting === 'csv' ? '正在准备…' : '下载汇总 CSV' }}</button>
            <button class="secondary" :disabled="exporting" @click="downloadExport('users.csv')">{{ exporting === 'users.csv' ? '正在准备…' : '下载用户步骤明细' }}</button>
            <button class="secondary" :disabled="sqlLoading" @click="toggleSql">{{ sqlLoading ? '正在读取…' : sqlVisible ? '收起 SQL' : '查看本次 SQL' }}</button>
            <button class="secondary" :disabled="exporting" @click="downloadExport('sql')">{{ exporting === 'sql' ? '正在准备…' : '下载 SQL' }}</button>
          </div>
        </div>
        <ol class="funnel-chart" aria-label="各步骤到达人数漏斗图">
          <li v-for="step in analysis.steps" :key="step.step" class="funnel-stage">
            <div class="stage-heading"><strong>第 {{ step.step }} 步 · {{ step.event }}</strong><span>{{ step.reached_users }} 人</span></div>
            <div class="funnel-track"><div class="funnel-bar" :style="{ width: funnelWidth(step.reached_users) }"></div></div>
            <div class="stage-meta"><span>上步转化 {{ formatPercent(step.step_conversion_rate) }}</span><span>首步转化 {{ formatPercent(step.overall_conversion_rate) }}</span><span>流失 {{ step.dropoff_users }} 人</span></div>
          </li>
        </ol>
      </section>

      <section v-if="sqlVisible" class="panel sql-panel">
        <h2>本次执行 SQL</h2>
        <pre>{{ sqlText || '正在读取 SQL…' }}</pre>
      </section>

      <section class="panel table-panel">
        <h2>逐步人数与转化</h2>
        <div class="table-scroll"><table>
          <thead><tr><th>步骤</th><th>事件</th><th>到达人数</th><th>上步转化率</th><th>首步转化率</th><th>流失人数</th></tr></thead>
          <tbody><tr v-for="step in analysis.steps" :key="step.step">
            <td>{{ step.step }}</td><td>{{ step.event }}</td>
            <td><button class="table-link" @click="openUserDetails(step.step, '到达')">{{ step.reached_users }}</button></td>
            <td>{{ formatPercent(step.step_conversion_rate) }}</td><td>{{ formatPercent(step.overall_conversion_rate) }}</td>
            <td><button class="table-link" :disabled="step.step === 1 || step.dropoff_users === 0" @click="openUserDetails(step.step, '流失')">{{ step.dropoff_users }}</button></td>
          </tr></tbody>
        </table></div>
      </section>

      <section v-if="selectedDetail" class="panel table-panel">
        <div class="section-heading">
          <div>
            <h2>第 {{ selectedDetail.step }} 步{{ selectedDetail.status }}用户</h2>
            <p>共 {{ matchingDetailRows.length }} 位用户，按用户标识分页展示。</p>
          </div>
          <button class="secondary" @click="selectedDetail = null">收起明细</button>
        </div>
        <div class="table-scroll"><table>
          <thead><tr><th>用户标识</th><th v-if="analysis.dimension_column">分组</th><th>步骤事件</th><th>事件时间</th></tr></thead>
          <tbody><tr v-for="(row, index) in visibleDetailRows" :key="`${row.user_id}-${row.step}-${index}`">
            <td>{{ row.user_id }}</td><td v-if="analysis.dimension_column">{{ row.dimension || '（空）' }}</td><td>{{ row.event }}</td><td>{{ row.event_time || '—' }}</td>
          </tr></tbody>
        </table></div>
        <div v-if="matchingDetailRows.length > detailPageSize" class="detail-pagination">
          <button class="icon-button" :disabled="detailPage === 1" @click="detailPage--">上一页</button>
          <span>第 {{ detailPage }} / {{ detailPageCount }} 页</span>
          <button class="icon-button" :disabled="detailPage === detailPageCount" @click="detailPage++">下一页</button>
        </div>
      </section>

      <section v-if="analysis.groups?.length" class="panel table-panel">
        <h2>按「{{ analysis.dimension_column }}」比较</h2>
        <div class="table-scroll"><table>
          <thead><tr><th>分组</th><template v-for="step in analysis.steps" :key="step.step"><th>第 {{ step.step }} 步人数</th><th>转化率</th></template></tr></thead>
          <tbody><tr v-for="group in analysis.groups" :key="group.dimension">
            <td>{{ group.dimension }}</td>
            <template v-for="step in group.steps" :key="step.step"><td>{{ step.reached_users }}</td><td>{{ formatPercent(step.step_conversion_rate) }}</td></template>
          </tr></tbody>
        </table></div>
        <p class="hint">用户按其最早首步事件所在行的分组值归类，每位用户只进入一个分组。</p>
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
const eventValues = ref([])
const userColumn = ref('')
const eventColumn = ref('')
const timestampColumn = ref('')
const dimensionColumn = ref('')
const steps = ref([])
const windowHours = ref(24)
const analysis = ref(null)
const busy = ref(false)
const exporting = ref('')
const selectedDetail = ref(null)
const detailPage = ref(1)
const detailPageSize = 100
const sqlText = ref('')
const sqlVisible = ref(false)
const sqlLoading = ref(false)
const error = ref('')
let nextStepId = 1

const canAnalyze = computed(() => Boolean(
  csvText.value && userColumn.value && eventColumn.value && timestampColumn.value &&
  steps.value.length >= 2 && steps.value.length <= 5 && steps.value.every(step => step.event) &&
  new Set(steps.value.map(step => step.event)).size === steps.value.length &&
  Number.isInteger(windowHours.value) && windowHours.value >= 1
))
const finalStep = computed(() => analysis.value?.steps?.at(-1))
const largestDropoffs = computed(() => {
  if (!analysis.value) return []
  const transitions = analysis.value.steps.slice(1)
  const largest = Math.max(0, ...transitions.map(step => step.dropoff_users))
  return largest ? transitions.filter(step => step.dropoff_users === largest) : []
})
const matchingDetailRows = computed(() => {
  if (!analysis.value || !selectedDetail.value) return []
  return analysis.value.user_step_details.filter(row =>
    row.step === selectedDetail.value.step && row.status === selectedDetail.value.status
  )
})
const visibleDetailRows = computed(() => {
  const start = (detailPage.value - 1) * detailPageSize
  return matchingDetailRows.value.slice(start, start + detailPageSize)
})
const detailPageCount = computed(() => Math.max(1, Math.ceil(matchingDetailRows.value.length / detailPageSize)))
const missingFieldSummary = computed(() => Object.entries(analysis.value?.missing_field_counts || {})
  .filter(([, count]) => count > 0)
  .map(([column, count]) => `${column} ${count} 条`)
  .join('、'))

watch(() => [
  csvText.value, userColumn.value, eventColumn.value, timestampColumn.value,
  dimensionColumn.value, windowHours.value, steps.value.map(step => step.event).join('\u0000'),
], () => {
  analysis.value = null
  selectedDetail.value = null
  sqlText.value = ''
  sqlVisible.value = false
})

async function loadFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  resetFile()
  if (file.size > MAX_BYTES) {
    error.value = 'CSV 文件不得超过 4 MiB。'
    return
  }
  try {
    csvText.value = (await file.text()).replace(/^\uFEFF/, '')
    fileName.value = file.name
    preview.value = await request('/api/demo/conversion-funnels/preview', { csv_text: csvText.value })
    columns.value = preview.value.columns || []
    userColumn.value = chooseColumn(columns.value, [/user|visitor|customer|用户|访客|客户/i])
    eventColumn.value = chooseColumn(columns.value, [/event|action|事件|行为/i])
    timestampColumn.value = chooseColumn(columns.value, [/time|date|时间|日期/i])
    dimensionColumn.value = chooseColumn(columns.value, [/channel|source|渠道|来源|平台/i])
    await loadEventValues()
  } catch (exception) {
    resetFile()
    error.value = exception.message || '无法读取该 CSV 文件。'
  }
}

async function loadEventValues() {
  if (!csvText.value || !eventColumn.value) {
    eventValues.value = []
    steps.value = []
    return
  }
  try {
    const result = await request('/api/demo/conversion-funnels/preview', {
      csv_text: csvText.value,
      event_column: eventColumn.value,
    })
    eventValues.value = result.event_values || []
    steps.value = defaultSteps(eventValues.value)
  } catch (exception) {
    error.value = exception.message || '无法读取事件名称。'
  }
}

function defaultSteps(events) {
  const match = patterns => events.find(event => patterns.some(pattern => pattern.test(event)))
  const preferred = [
    match([/访问|浏览|visit|view/i]),
    match([/注册|register|sign.?up/i]),
    match([/付费|支付|付款|purchase|paid|payment/i]),
  ].filter(Boolean)
  const selected = [...new Set(preferred)]
  for (const event of events) {
    if (selected.length >= 3) break
    if (!selected.includes(event)) selected.push(event)
  }
  return selected.slice(0, 3).map(event => ({ id: nextStepId++, event }))
}

function addStep() {
  if (steps.value.length >= 5) return
  const event = eventValues.value.find(value => !steps.value.some(step => step.event === value)) || ''
  steps.value.push({ id: nextStepId++, event })
}

function removeStep(index) {
  if (steps.value.length > 2) steps.value.splice(index, 1)
}

function moveStep(index, offset) {
  const destination = index + offset
  if (destination < 0 || destination >= steps.value.length) return
  const [step] = steps.value.splice(index, 1)
  steps.value.splice(destination, 0, step)
}

function resetFile() {
  error.value = ''
  csvText.value = ''
  fileName.value = ''
  columns.value = []
  preview.value = null
  eventValues.value = []
  userColumn.value = ''
  eventColumn.value = ''
  timestampColumn.value = ''
  dimensionColumn.value = ''
  steps.value = []
  analysis.value = null
  selectedDetail.value = null
  sqlText.value = ''
  sqlVisible.value = false
}

function analysisPayload() {
  return {
    csv_text: csvText.value,
    user_column: userColumn.value,
    event_column: eventColumn.value,
    timestamp_column: timestampColumn.value,
    steps: steps.value.map(step => step.event),
    window_hours: windowHours.value,
    dimension_column: dimensionColumn.value || null,
    source_name: fileName.value || 'events.csv',
  }
}

async function analyze() {
  if (busy.value || !canAnalyze.value) return
  busy.value = true
  error.value = ''
  selectedDetail.value = null
  sqlText.value = ''
  sqlVisible.value = false
  try {
    analysis.value = await request('/api/demo/conversion-funnels/analyze', analysisPayload())
    selectedDetail.value = null
  } catch (exception) {
    error.value = exception.message || '漏斗分析失败。'
  } finally {
    busy.value = false
  }
}

function openUserDetails(step, status) {
  selectedDetail.value = { step, status }
  detailPage.value = 1
}

async function toggleSql() {
  if (sqlVisible.value) {
    sqlVisible.value = false
    return
  }
  if (sqlText.value) {
    sqlVisible.value = true
    return
  }
  sqlLoading.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/conversion-funnels/export/sql', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(analysisPayload()),
    })
    if (!response.ok) {
      const body = await response.json()
      throw new Error(body.detail || '无法读取本次 SQL。')
    }
    sqlText.value = await response.text()
    sqlVisible.value = true
  } catch (exception) {
    error.value = exception.message || '无法读取本次 SQL。'
  } finally {
    sqlLoading.value = false
  }
}

async function downloadExport(kind) {
  if (exporting.value || !analysis.value) return
  exporting.value = kind
  error.value = ''
  try {
    const response = await fetch(`/api/demo/conversion-funnels/export/${kind}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(analysisPayload()),
    })
    if (!response.ok) {
      const body = await response.json()
      throw new Error(body.detail || '无法导出漏斗结果。')
    }
    const url = URL.createObjectURL(await response.blob())
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = {
      csv: '转化漏斗汇总.csv',
      'users.csv': '转化漏斗用户步骤明细.csv',
      sql: '转化漏斗.sql',
    }[kind]
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (exception) {
    error.value = exception.message || '导出失败。'
  } finally {
    exporting.value = ''
  }
}

async function request(url, payload) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail || '无法处理该 CSV 文件。')
  return body
}

function chooseColumn(names, patterns) {
  return names.find(name => patterns.some(pattern => pattern.test(name))) || ''
}

function formatPercent(value) {
  return value == null ? '—' : `${(Number(value) * 100).toFixed(1)}%`
}

function funnelWidth(users) {
  const entryUsers = analysis.value?.entry_users || 0
  return `${entryUsers ? Math.max(0, Math.min(100, users / entryUsers * 100)) : 0}%`
}
</script>

<style scoped>
.funnels-page{max-width:1180px;margin:38px auto;padding:0 24px 76px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.14em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:12px 0}
h2{font-size:20px;margin:0 0 8px}h3{font-size:16px;margin:0 0 4px}
.intro,.panel>p,.steps-heading p,.window-row>p,.hint,.section-heading p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.intro{max-width:780px;margin-bottom:24px}
.panel,.summary-card{border:1px solid var(--color-border,#c7d1d5);border-radius:14px;background:var(--color-bg-elevated,#fff);padding:22px;margin:18px 0}
.setup-panel>p{margin:6px 0 16px}
.file-picker{display:inline-flex;align-items:center;gap:12px;padding:10px 14px;border:1px solid var(--color-accent,#087f8c);border-radius:8px;color:var(--color-accent,#087f8c);font-weight:650;cursor:pointer}
.file-picker input{max-width:240px;font-weight:400}.file-meta{margin-left:12px;color:var(--color-text-secondary,#546374);font-size:13px}
.mapping-grid{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:14px;margin:22px 0}
label{display:grid;gap:7px;font-size:13px;font-weight:650}
select,input{width:100%;min-width:0;min-height:40px;padding:9px 10px;border:1px solid var(--color-border,#aab8be);border-radius:8px;background:var(--color-bg-elevated,#fff);color:inherit;font:inherit}
.funnel-config{border-top:1px solid var(--color-border,#d5dee2);padding-top:20px;margin-top:22px}
.steps-heading,.section-heading{display:flex;justify-content:space-between;align-items:flex-start;gap:18px}
.steps-heading p,.section-heading p{margin:4px 0 0;font-size:13px}
.step-list{list-style:none;padding:0;margin:14px 0}
.step-row{display:grid;grid-template-columns:36px minmax(150px,1fr) auto;align-items:center;gap:10px;margin:9px 0}
.step-index{display:grid;place-items:center;width:30px;height:30px;border-radius:50%;background:color-mix(in srgb,var(--color-accent,#087f8c) 13%,transparent);color:var(--color-accent,#087f8c);font-weight:700}
.step-actions{display:flex;gap:5px}.icon-button,.secondary,.primary{border-radius:8px;padding:9px 12px;font:inherit;cursor:pointer}
.icon-button{border:1px solid var(--color-border,#c7d1d5);background:transparent;color:inherit;font-size:12px}
.remove-button{color:#9f3b35}.secondary{border:1px solid var(--color-accent,#087f8c);background:transparent;color:var(--color-accent,#087f8c)}
.primary{border:0;background:var(--color-accent,#087f8c);color:#fff;margin-top:14px;padding:11px 16px}
button:disabled{opacity:.5;cursor:default}.window-row{display:flex;align-items:end;gap:18px;flex-wrap:wrap;margin:18px 0}
.window-row label{width:170px}.window-input{position:relative}.window-input input{padding-right:54px}.window-input span{position:absolute;right:12px;top:11px;color:var(--color-text-secondary,#546374);font-weight:400}
.window-row>p{margin:0 0 10px;font-size:13px}.rule-note{border-left:3px solid var(--color-accent,#087f8c);background:color-mix(in srgb,var(--color-accent,#087f8c) 7%,transparent);padding:12px 15px;margin:18px 0;border-radius:0 8px 8px 0}.rule-note p{margin:5px 0 0;color:var(--color-text-secondary,#546374);font-size:13px;line-height:1.6}
.error{color:#b42318;background:#fff1ef;padding:11px 13px;border-radius:8px}.preview-wrap{margin-top:22px}.table-scroll{overflow:auto;margin-top:12px;max-height:52vh}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{text-align:left;padding:10px 11px;border-bottom:1px solid var(--color-border,#d5dee2);white-space:nowrap}th{font-weight:650;color:var(--color-text-secondary,#546374)}
.summary-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:22px 0}.summary-card{display:flex;flex-direction:column;gap:7px;margin:0;min-width:0}.summary-card span,.summary-card small{font-size:13px;color:var(--color-text-secondary,#546374)}.summary-card strong{font-size:clamp(22px,3vw,32px);font-variant-numeric:tabular-nums}.loss-card strong{color:#b5473b}
.result-panel h2,.table-panel h2{margin-bottom:5px}.section-heading{align-items:center}.funnel-chart{list-style:none;padding:8px 0 0;margin:18px 0 0;max-width:820px}.funnel-stage{margin:18px 0}.stage-heading{display:flex;justify-content:space-between;gap:12px;font-size:14px}.stage-heading span{font-weight:700;font-variant-numeric:tabular-nums}.funnel-track{height:22px;margin:8px 0 5px;background:color-mix(in srgb,var(--color-border,#d5dee2) 48%,transparent);border-radius:5px;overflow:hidden}.funnel-bar{height:100%;min-width:0;background:linear-gradient(90deg,#087f8c,#48b8ae);border-radius:5px;transition:width .25s ease}.stage-meta{display:flex;gap:16px;flex-wrap:wrap;color:var(--color-text-secondary,#546374);font-size:12px}.table-panel{margin-top:16px}.hint{font-size:12px;margin:12px 0 0}
.export-actions{display:flex;gap:8px;flex-wrap:wrap}.table-link{border:0;padding:0;background:transparent;color:var(--color-accent,#087f8c);font:inherit;font-weight:650;text-decoration:underline;text-underline-offset:3px;cursor:pointer}.table-link:disabled{color:inherit;text-decoration:none;cursor:default;opacity:.65}.detail-pagination{display:flex;align-items:center;justify-content:center;gap:14px;padding:12px;color:var(--color-text-secondary,#546374);font-size:13px}
.sql-panel pre{max-height:60vh;overflow:auto;padding:14px;border-radius:8px;background:#14212b;color:#e5f1f3;font:12px/1.6 "IBM Plex Mono",monospace;white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:900px){.mapping-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.section-heading{align-items:flex-start}.summary-grid{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:600px){.funnels-page{padding:0 15px 52px}.panel{padding:16px}.mapping-grid,.summary-grid{grid-template-columns:1fr}.step-row{grid-template-columns:32px minmax(0,1fr)}.step-actions{grid-column:2}.section-heading{flex-direction:column}.file-meta{display:block;margin:10px 0}.file-picker{align-items:flex-start;flex-direction:column}.stage-meta{gap:8px 13px}}
</style>
