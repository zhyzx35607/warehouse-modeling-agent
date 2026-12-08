<template>
  <main class="studio">
    <header>
      <p class="eyebrow">WAREHOUSE STUDIO / V2</p>
      <h1>数仓建模工作台</h1>
      <p>导入任意多张表，检查推断关系和分层蓝图，再编译四种 SQL 方言并在 SQLite 落表。</p>
    </header>

    <section class="panel" aria-labelledby="import-title">
      <h2 id="import-title">1. 导入并探查</h2>
      <form @submit.prevent="profileInput">
        <div class="controls">
          <label>来源类型<select v-model="mode" @change="resetImport"><option value="csv">多表 CSV</option><option value="sqlite">SQLite 数据库</option></select></label>
          <label>源文件
            <input :key="mode" type="file" :accept="mode === 'csv' ? '.csv' : '.db,.sqlite,.sqlite3'" :multiple="mode === 'csv'" @change="selectFiles($event.target.files)">
          </label>
          <button :disabled="!files.length || !!loading || joinBusy" type="submit">{{ loading === 'profile' ? '正在探查…' : '探查源数据' }}</button>
        </div>
      </form>
      <p class="note">{{ mode === 'csv' ? '选择 UTF-8 CSV，文件名用作表名。' : '选择一个 SQLite 数据库文件。' }} 数据文件最多 10 MiB。</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
    </section>

    <template v-if="profile">
      <section class="panel" aria-labelledby="review-title">
        <h2 id="review-title">2. 审核 ER 关系与建模蓝图</h2>
        <p>点击表可查看列和相关关系。候选关系来自名称匹配、值集合覆盖或源库声明。</p>
        <StudioGraph
          :nodes="erNodes" :edges="erEdges" :layers="erLayers" :selected="selectedTable"
          label="源表实体关系图" @select="selectedTable = $event"
        />
        <div v-if="activeTable">
          <h3>{{ activeTable.name }} · {{ activeTable.row_count }} 行 · {{ activeTable.kind }}</h3>
          <div v-if="mode === 'csv' && payload?.tables" class="controls">
            <button type="button" class="subtle" :disabled="!!loading || joinBusy" @click="openJoinWorkbench">
              {{ joinBusy ? '正在导入关联数据表…' : '将 CSV 导入关联工作台' }}
            </button>
            <span class="note">会导入本次选择的全部 CSV，并预选前两张表。</span>
          </div>
          <p v-if="joinError" role="alert" class="error">{{ joinError }}</p>
          <p>主键候选：{{ activeTable.primary_key_columns?.join('、') || activeTable.primary_key || '未发现' }}</p>
          <div class="table-wrap"><table>
            <thead><tr><th>字段</th><th>推断类型</th><th>基数</th><th>空值率</th><th>空值</th><th>唯一度</th><th>时间粒度</th><th>值域 / 分布</th></tr></thead>
            <tbody><tr v-for="col in activeTable.columns" :key="col.name"><td>{{ col.name }}</td><td>{{ col.type ?? col.inferred_type ?? '—' }}</td><td>{{ col.cardinality ?? col.distinct_count ?? '—' }}</td><td>{{ percent(col.null_rate) }}</td><td>{{ col.null_count ?? 0 }}</td><td>{{ percent(col.uniqueness) }}</td><td>{{ col.time_grain ?? col.temporal_grain ?? (col.min && col.max ? col.min + ' – ' + col.max : '—') }}</td><td>{{ (col.distribution || []).map(item => item.value + ' × ' + item.count).join('，') || '—' }}</td></tr></tbody>
          </table></div>
        </div>
        <ul v-if="shownRelationships.length" class="relationships">
          <li v-for="edge in shownRelationships" :key="relationKey(edge)">
            <code>{{ edge.source_table }}({{ edge.source_columns?.join(', ') || edge.source_column }})</code> →
            <code>{{ edge.target_table }}({{ edge.target_columns?.join(', ') || edge.target_column }})</code>
            · {{ edge.declared ? '源库声明' : '名称相似 ' + percent(edge.name_similarity) + ' · 值覆盖 ' + percent(edge.inclusion) }}
          </li>
        </ul>
        <p v-else class="note">没有发现{{ selectedTable ? '与此表相关的' : '' }}关系。</p>
        <div class="table-wrap"><table>
          <thead><tr><th>层</th><th>模型</th><th>读取来源</th><th>字段数</th><th v-if="compiled">SQLite 行数</th></tr></thead>
          <tbody><tr v-for="table in modelTables" :key="table.name"><td>{{ table.layer }}</td><td>{{ table.name }}</td><td>{{ table.source }}</td><td>{{ table.columns.length }}</td><td v-if="compiled">{{ compiled.materialized[table.name] ?? '—' }}</td></tr></tbody>
        </table></div>
        <details class="blueprint">
          <summary>编辑蓝图 JSON</summary>
          <label>模型定义<textarea v-model="blueprintText" spellcheck="false" rows="14" aria-describedby="blueprint-help"></textarea></label>
          <p id="blueprint-help" class="note">可审核和调整表、主键、列映射及聚合分组。重命名时请同步修改引用。</p>
        </details>
        <div class="controls">
          <a v-if="compiled?.download" :href="compiled.download">下载已落表 SQLite 数据库 ↗</a>
          <button type="button" :disabled="!!loading" @click="compileInput">{{ loading === 'compile' ? '正在编译…' : '编译并执行 SQLite' }}</button>
          <button type="button" class="subtle" :disabled="!!loading || blueprintText === originalBlueprint" @click="blueprintText = originalBlueprint">恢复推断蓝图</button>
        </div>
        <p v-if="compileError" role="alert" class="error">{{ compileError }}</p>
        <p v-if="compiled && blueprintText !== compiledBlueprint" class="note">下面显示上次编译的结果。请重新编译以应用当前编辑。</p>
        <p v-if="compiled" role="status">SQLite 已落表：{{ Object.keys(compiled.materialized).length }} 张。</p>
      </section>
    </template>

    <section v-if="compiled" class="panel" aria-labelledby="dialect-title">
      <h2 id="dialect-title">3. SQL 方言对比</h2>
      <div class="controls">
        <label>主视图<select v-model="dialect"><option v-for="(label, key) in DIALECTS" :key="key" :value="key">{{ label }}</option></select></label>
        <label>对比视图<select v-model="compareDialect"><option value="">关闭对比</option><option v-for="(label, key) in DIALECTS" :key="key" :value="key">{{ label }}</option></select></label>
      </div>
      <div class="sql-grid" :class="{split: compareDialect}">
        <article v-for="(key, i) in [dialect, compareDialect].filter(Boolean)" :key="i">
          <h3>{{ DIALECTS[key] }}</h3><pre tabindex="0"><code>{{ compiled.sql[key] }}</code></pre>
        </article>
      </div>
    </section>

    <section class="panel" aria-labelledby="lineage-title">
      <h2 id="lineage-title">字段级血缘与变更影响</h2>
      <p>点击任一字段，查看所有上游来源、下游影响与计算公式。</p>
      <div class="controls">
        <button class="subtle" :disabled="lineageLoading" @click="loadExample">查看电商 ADS 指标示例</button>
        <button v-if="compiled && exampleLineage" class="subtle" @click="showImportLineage">返回本次导入的血缘</button>
        <button v-if="selectedField" class="subtle" @click="selectedField = ''">清除高亮</button>
      </div>
      <p v-if="lineageError" class="error" role="alert">{{ lineageError }}</p>
      <p v-if="lineageEdges.length" class="note">{{ exampleLineage ? '当前：电商指标示例' : '当前：已编译的模型' }}</p>
      <StudioGraph v-if="lineageEdges.length" :nodes="lineageNodes" :edges="lineageEdges" :layers="LAYERS" :selected="selectedField" label="分层字段级血缘图" @select="selectedField = $event" />
      <p v-else class="note">导入编译后查看当前模型的血缘，或加载内置电商示例。</p>
      <div v-if="selectedField" class="impact" aria-live="polite">
        <h3>{{ selectedField }}</h3>
        <p>上游 {{ trace.upstream.length }} 个字段：{{ trace.upstream.join('、') || '无' }}</p>
        <p>下游 {{ trace.downstream.length }} 个字段：{{ trace.downstream.join('、') || '无' }}</p>
        <ul><li v-for="(edge, i) in trace.edges" :key="i"><code>{{ edge.source }}</code> → <code>{{ edge.target }}</code><template v-if="edge.formula"> · <code>{{ edge.formula }}</code></template></li></ul>
      </div>
    </section>

    <section class="panel" aria-labelledby="scd-title">
      <h2 id="scd-title">SCD Type 2 时间点快照</h2>
      <p>按顺序提交两次维度变更。时间使用带时区的 ISO 8601 值，例如 <code>2025-06-01T00:00:00Z</code>。</p>
      <form @submit.prevent="loadSnapshot">
        <div class="controls">
          <label>业务键列<input v-model.trim="scdKey" required></label>
          <label>查询时间<input v-model.trim="asOf" required placeholder="2025-06-01T00:00:00Z"></label>
          <button type="button" class="subtle" @click="loadScdExample">填入示例</button>
        </div>
        <div class="batch-grid">
          <fieldset v-for="(batch, i) in batches" :key="i">
            <legend>批次 {{ i + 1 }}</legend>
            <label>生效时间<input v-model.trim="batch.at" required placeholder="2025-06-01T00:00:00Z"></label>
            <label>导入 CSV 文件<input type="file" accept=".csv" @change="loadBatch($event.target.files[0], i)"></label>
            <label>CSV 内容<textarea v-model="batch.csv" required rows="4" spellcheck="false"></textarea></label>
          </fieldset>
        </div>
        <div class="controls"><button :disabled="scdBusy || batchLoading.some(Boolean)">{{ scdBusy ? '正在查询…' : '加载批次并查询' }}</button></div>
      </form>
      <p v-if="scdError" role="alert" class="error">{{ scdError }}</p>
      <template v-if="scdResult">
        <h3>{{ queriedAt }} 快照 · {{ scdResult.snapshot.length }} 行</h3>
        <StudioRows :rows="scdResult.snapshot" />
        <details open><summary>全部历史 · {{ scdResult.history.length }} 行</summary><StudioRows :rows="scdResult.history" /></details>
      </template>
    </section>
  </main>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import StudioGraph from '../components/StudioGraph.vue'
import StudioRows from '../components/StudioRows.vue'
import { DIALECTS, LAYERS, MAX_UPLOAD_BYTES, importPayload, parseBlueprint, traceField, studioRequest, makeLineageNodes } from '../utils/studio.js'

const mode = ref('csv')
const route = useRoute()
const router = useRouter()
const files = ref([])
const profile = ref(null)
const payload = ref(null)
const originalBlueprint = ref('')
const blueprintText = ref('')
const compiled = ref(null)
const compiledBlueprint = ref('')
const compiledModel = ref(null)
const loading = ref('')
const joinBusy = ref(false)
const joinError = ref('')
const error = ref('')
const compileError = ref('')
const selectedTable = ref('')
const selectedField = ref('')
const exampleLineage = ref(null)
const lineageLoading = ref(false)
const lineageError = ref('')
let importVersion = 0
let exampleVersion = 0
let handoffVersion = 0

const erLayers = ['维度', '事实', '未分类']
const erNodes = computed(() => (profile.value?.tables || []).map(table => ({
  id: table.name, label: table.name, layer: table.kind === 'dimension' ? erLayers[0] : table.kind === 'fact' ? erLayers[1] : erLayers[2],
})))
const relationships = computed(() => profile.value?.relationships || [])
const relationKey = edge => JSON.stringify([edge.source_table, edge.source_columns ?? edge.source_column, edge.target_table, edge.target_columns ?? edge.target_column])
const erEdges = computed(() => relationships.value.flatMap(edge => {
  const source = edge.source_table, target = edge.target_table
  const direct = {source, target}
  return source === target ? [direct] : [{source, target}, {source: target, target: source}]
}))
const activeTable = computed(() => profile.value?.tables.find(table => table.name === selectedTable.value))
const shownRelationships = computed(() => selectedTable.value
  ? relationships.value.filter(edge => [edge.source_table, edge.target_table].includes(selectedTable.value)) : relationships.value)
const modelTables = computed(() => {
  if (compiledModel.value) return compiledModel.value.tables
  try { return JSON.parse(originalBlueprint.value).tables || [] } catch { return [] }
})
const lineageEdges = computed(() => exampleLineage.value || compiled.value?.lineage || [])
const lineageNodes = computed(() => makeLineageNodes(lineageEdges.value, exampleLineage.value ? [] : compiledModel.value?.tables))
const trace = computed(() => traceField(lineageEdges.value, selectedField.value))
const dialect = ref('sqlite')
const compareDialect = ref('doris')
const percent = number => Number.isFinite(number) ? (100 * number).toFixed(1) + '%' : '—'

function resetImport() {
  importVersion++
  files.value = []
  profile.value = null
  payload.value = null
  compiled.value = null
  compiledModel.value = null
  compiledBlueprint.value = ''
  blueprintText.value = ''
  originalBlueprint.value = ''
  selectedTable.value = ''
  if (!exampleLineage.value) selectedField.value = ''
  loading.value = ''
  error.value = ''
  compileError.value = ''
  joinError.value = ''
}

function selectFiles(list) {
  resetImport()
  files.value = [...list]
}

async function profileInput() {
  if (loading.value || joinBusy.value || !files.value.length) return
  const version = ++importVersion
  error.value = ''
  loading.value = 'profile'
  try {
    const upload = await importPayload(files.value, mode.value)
    if (version !== importVersion) return
    const result = await studioRequest('profile', upload)
    if (version !== importVersion) return
    const text = JSON.stringify(result.blueprint, null, 2)
    parseBlueprint(text)
    payload.value = upload
    profile.value = result.profile
    originalBlueprint.value = text
    blueprintText.value = text
    selectedTable.value = result.profile.tables[0]?.name ?? ''
  } catch (exc) {
    if (version === importVersion) error.value = exc.message
  } finally {
    if (version === importVersion) loading.value = ''
  }
}

async function openJoinWorkbench() {
  const tables = Object.entries(payload.value?.tables || {})
  if (!tables.length || joinBusy.value) return
  joinBusy.value = true
  joinError.value = ''
  try {
    const uploaded = await Promise.all(tables.map(async ([name, csv_text]) => {
      const response = await fetch('/api/demo/join/datasets', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name, csv_text}),
      })
      const result = await response.json().catch(() => null)
      if (!response.ok) throw new Error(result?.detail || `导入 ${name} 失败（HTTP ${response.status}）`)
      return result.dataset
    }))
    const query = {left_id: uploaded[0]?.id}
    if (uploaded[1]?.id) query.right_id = uploaded[1].id
    await router.push({
      path: '/join-datasets',
      query,
    })
  } catch (exception) {
    joinError.value = exception.message || '导入关联数据表失败。'
  } finally {
    joinBusy.value = false
  }
}

watch(() => route.query.dataset_id, async datasetId => {
  const version = ++handoffVersion
  if (typeof datasetId !== 'string' || !datasetId) return
  resetImport()
  try {
    const response = await fetch(`/api/demo/join/datasets/${encodeURIComponent(datasetId)}`)
    const result = await response.json().catch(() => null)
    if (!response.ok) throw new Error(result?.detail || `Could not load saved dataset (HTTP ${response.status})`)
    if (version !== handoffVersion || typeof result?.csv_text !== 'string') return
    const name = String(result.dataset?.name || 'joined_dataset').replace(/[^A-Za-z0-9_]/g, '_')
    files.value = [new File([result.csv_text], `${name}.csv`, {type: 'text/csv'})]
    mode.value = 'csv'
    await profileInput()
  } catch (exception) {
    if (version === handoffVersion) error.value = exception.message
  }
}, {immediate: true})

async function compileInput() {
  if (!payload.value || loading.value) return
  const version = importVersion
  const text = blueprintText.value
  compileError.value = ''
  loading.value = 'compile'
  try {
    const blueprint = parseBlueprint(text)
    const result = await studioRequest('compile', {...payload.value, blueprint})
    if (version !== importVersion) return
    compiled.value = result
    compiledModel.value = blueprint
    compiledBlueprint.value = text
    showImportLineage()
  } catch (exc) {
    if (version === importVersion) compileError.value = exc.message
  } finally {
    if (version === importVersion) loading.value = ''
  }
}

function showImportLineage() {
  exampleVersion++
  exampleLineage.value = null
  lineageLoading.value = false
  selectedField.value = ''
  lineageError.value = ''
}

async function loadExample() {
  const version = ++exampleVersion
  lineageLoading.value = true
  lineageError.value = ''
  try {
    const result = await studioRequest('lineage')
    if (version !== exampleVersion) return
    exampleLineage.value = result.lineage
    selectedField.value = exampleLineage.value.find(edge => edge.target.startsWith('ads_'))?.target || ''
  } catch (exc) {
    if (version === exampleVersion) lineageError.value = exc.message
  } finally {
    if (version === exampleVersion) lineageLoading.value = false
  }
}

const batches = ref([{at: '', csv: ''}, {at: '', csv: ''}])
const scdKey = ref('')
const asOf = ref('')
const scdResult = ref(null)
const scdBusy = ref(false)
const scdError = ref('')
const queriedAt = ref('')
const batchLoading = ref([false, false])
const batchVersions = [0, 0]

function loadScdExample() {
  for (let i = 0; i < batchVersions.length; i++) {
    batchVersions[i]++
    batchLoading.value[i] = false
  }
  scdKey.value = 'tenant_id'
  asOf.value = '2025-06-01T00:00:00Z'
  batches.value = [
    {at: '2025-01-01T00:00:00Z', csv: 'tenant_id,service_level\nt001,starter\nt002,standard\n'},
    {at: '2025-07-01T00:00:00Z', csv: 'tenant_id,service_level\nt001,premium\nt002,standard\n'},
  ]
  scdError.value = ''
}

async function loadBatch(file, index) {
  if (!file) return
  const version = ++batchVersions[index]
  batchLoading.value[index] = true
  scdError.value = ''
  try {
    if (file.size > MAX_UPLOAD_BYTES) throw new Error('单个批次文件不能超过 10 MiB')
    const csv = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer())
    if (version === batchVersions[index]) batches.value[index].csv = csv
  } catch (exc) {
    if (version === batchVersions[index]) scdError.value = exc.message
  } finally {
    if (version === batchVersions[index]) batchLoading.value[index] = false
  }
}

async function loadSnapshot() {
  if (scdBusy.value || batchLoading.value.some(Boolean)) return
  scdBusy.value = true
  scdError.value = ''
  const query = {key: scdKey.value, as_of: asOf.value, batches: batches.value.map(batch => ({...batch}))}
  try {
    scdResult.value = await studioRequest('scd2', query)
    queriedAt.value = query.as_of
  } catch (exc) {
    scdError.value = exc.message
  } finally {
    scdBusy.value = false
  }
}
</script>

<style scoped>
.studio { max-width: 1240px; margin: 40px auto; padding: 0 24px 72px; }
.eyebrow { font-size: 12px; letter-spacing: .18em; color: var(--color-accent, #087f8c); }
h1 { font-size: clamp(30px, 4vw, 46px); letter-spacing: -.03em; margin: 14px 0; }
h2 { font-size: 22px; margin: 0 0 16px; }
h3 { font-size: 16px; margin: 16px 0 8px; }
p { color: var(--color-text-secondary, #546374); line-height: 1.65; }
.panel { border: 1px solid #8596a0; border-radius: 14px; padding: 22px; margin: 24px 0; }
.controls { display: flex; align-items: end; flex-wrap: wrap; gap: 16px; margin: 16px 0; }
label { display: grid; gap: 6px; }
input, select, textarea { padding: 9px; border: 1px solid #8596a0; border-radius: 8px; color: inherit; background: var(--color-bg-elevated, #f7fafb); max-width: 100%; }
input[type=file] { max-width: min(310px, 100%); }
textarea { width: 100%; resize: vertical; font-family: monospace; }
button { padding: 10px 15px; border: 1px solid transparent; border-radius: 8px; background: var(--color-accent, #087f8c); color: white; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
button.subtle { border-color: #8596a0; background: transparent; color: var(--color-text, #283848); }
.error { color: var(--color-danger, #c43223); }
.note { font-size: 13px; }
.table-wrap { overflow: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 9px 12px; border-bottom: 1px solid #8596a0; white-space: nowrap; }
.relationships, .impact ul { padding-left: 22px; }
li { padding: 4px 0; overflow-wrap: anywhere; }
details { margin: 16px 0 0; }
summary { cursor: pointer; color: var(--color-accent, #087f8c); margin-bottom: 10px; }
.sql-grid, .batch-grid { display: grid; gap: 14px; }
.sql-grid.split, .batch-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
pre { margin: 0; overflow: auto; max-height: 540px; padding: 14px; border: 1px solid #8596a0; border-radius: 8px; background: var(--color-bg-elevated, #f7fafb); }
fieldset { padding: 12px; border: 1px solid #8596a0; border-radius: 8px; display: grid; gap: 10px; min-width: 0; }
@media (max-width: 680px) {
  .studio { padding: 0 12px 40px; }
  .panel { padding: 14px; }
  .sql-grid.split, .batch-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
