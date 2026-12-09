<template>
  <section class="scaffold-page">
    <p class="eyebrow">数据准备 / dbt 建模</p>
    <h1>dbt 模型草稿</h1>
    <p class="intro">从已导入的数据表选择字段并确认类型，生成可编辑的 SQL 模型和 schema.yml。</p>

    <section class="panel setup-panel">
      <div class="setup-grid">
        <label>数据表
          <select v-model="datasetId" :disabled="loadingDatasets || generating || downloading" @change="loadDictionary">
            <option value="">{{ loadingDatasets ? '正在读取数据表…' : '选择数据表' }}</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="String(dataset.id)">
              {{ dataset.name }}<template v-if="dataset.row_count != null"> · {{ dataset.row_count }} 行</template>
            </option>
          </select>
        </label>
        <label>模型名称
          <input v-model="modelName" :disabled="generating || downloading" maxlength="100" placeholder="例如：orders_cleaned" @input="invalidateGenerated">
        </label>
      </div>
      <p v-if="!loadingDatasets && !datasets.length" class="hint">还没有已保存的数据表。<router-link to="/join-datasets">先导入 CSV 数据</router-link></p>
      <p v-else class="hint">字段类型按需确认，业务说明来自数据字典。<router-link v-if="datasetId" :to="{ path: '/data-dictionary', query: { dataset: datasetId } }">编辑字段说明</router-link></p>
    </section>

    <section v-if="datasetId" class="field-panel">
      <div class="section-heading">
        <div><h2>入模字段</h2><p>可调整导入时推断的类型，并勾选主键候选。</p></div>
        <button class="text-button" :disabled="generating || downloading || !fields.length" @click="selectAll">{{ allSelected ? '取消全选' : '全选字段' }}</button>
      </div>
      <p v-if="loading" class="status" role="status">正在读取字段类型和业务说明…</p>
      <div v-if="!loading && fields.length" class="table-wrap">
        <table>
          <thead><tr><th>入模</th><th>字段名</th><th>确认类型</th><th>主键候选</th><th>业务说明</th></tr></thead>
          <tbody>
            <tr v-for="field in fields" :key="field.column">
              <td><input v-model="field.selected" type="checkbox" :disabled="loading || generating || downloading" :aria-label="`选择字段 ${field.column}`" @change="fieldChanged(field)"></td>
              <th scope="row"><code>{{ field.column }}</code><small v-if="field.chinese_name">{{ field.chinese_name }}</small></th>
              <td>
                <select v-model="field.data_type" :disabled="!field.selected || generating || downloading" :aria-label="`${field.column} 的确认类型`" @change="invalidateGenerated">
                  <option v-for="type in dataTypes" :key="type.value" :value="type.value">{{ type.label }}</option>
                </select>
              </td>
              <td><input v-model="field.primaryKey" type="checkbox" :disabled="!field.selected || generating || downloading" :aria-label="`${field.column} 作为主键候选`" @change="invalidateGenerated"></td>
              <td class="description">{{ field.description || '暂无业务说明' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!loading && datasetId && !fields.length && !error" class="hint">这张数据表没有可生成的字段。</p>
      <div class="generate-row">
        <span class="hint">已选择 {{ selectedFields.length }} 个字段</span>
        <button class="primary" :disabled="!canGenerate" @click="generate">{{ generating ? '正在生成…' : '生成模型草稿' }}</button>
      </div>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="downloaded" class="success" role="status">已下载包含 SQL 模型和 schema.yml 的 ZIP 文件。</p>

    <section v-if="generated" class="result-panel">
      <div class="section-heading">
        <div><h2>{{ generated.model_name }}</h2><p>可在下方继续编辑，下载时会包含当前内容。</p></div>
        <button class="primary" :disabled="generating || downloading" @click="downloadZip">{{ downloading ? '正在准备 ZIP…' : '下载 ZIP' }}</button>
      </div>
      <div class="editors">
        <label>SQL 模型<textarea v-model="generated.sql" spellcheck="false" aria-label="编辑 SQL 模型"></textarea></label>
        <label>schema.yml<textarea v-model="generated.schema_yml" spellcheck="false" aria-label="编辑 schema.yml"></textarea></label>
      </div>
    </section>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const datasets = ref([])
const datasetId = ref('')
const modelName = ref('')
const fields = ref([])
const generated = ref(null)
const generationSnapshot = ref(null)
const loadingDatasets = ref(false)
const loading = ref(false)
const generating = ref(false)
const downloading = ref(false)
const downloaded = ref(false)
const error = ref('')
const dataTypes = [
  { value: 'boolean', label: '布尔' },
  { value: 'integer', label: '整数' },
  { value: 'number', label: '数值' },
  { value: 'date', label: '日期' },
  { value: 'datetime', label: '日期时间' },
  { value: 'text', label: '文本' },
]

const selectedFields = computed(() => fields.value.filter(field => field.selected))
const allSelected = computed(() => fields.value.length > 0 && selectedFields.value.length === fields.value.length)
const canGenerate = computed(() => Boolean(datasetId.value && modelName.value.trim() && selectedFields.value.length) && !loading.value && !generating.value && !downloading.value)
const safeFilename = computed(() => (generated.value?.model_name || modelName.value || 'dbt-model').replace(/[^a-zA-Z0-9_-]+/g, '_'))

onMounted(loadDatasets)

async function responseJson(response, fallback) {
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(body.detail || fallback)
  return body
}

async function loadDatasets() {
  loadingDatasets.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/join/datasets')
    const body = await responseJson(response, '无法读取已导入的数据表。')
    datasets.value = body.datasets || []
    const requestedId = String(route.query.dataset || '')
    if (datasets.value.some(dataset => String(dataset.id) === requestedId)) {
      datasetId.value = requestedId
    } else if (datasets.value.length === 1) {
      datasetId.value = String(datasets.value[0].id)
    }
    if (datasetId.value) await loadDictionary()
  } catch (exception) {
    error.value = exception.message || '无法读取已导入的数据表。'
  } finally {
    loadingDatasets.value = false
  }
}

async function loadDictionary() {
  fields.value = []
  generated.value = null
  generationSnapshot.value = null
  downloaded.value = false
  error.value = ''
  modelName.value = datasets.value.find(dataset => String(dataset.id) === datasetId.value)?.name
    ?.replace(/\.csv$/i, '').replace(/[^a-zA-Z0-9_]+/g, '_').replace(/^_+|_+$/g, '').toLowerCase() || ''
  if (!datasetId.value) return
  loading.value = true
  try {
    const response = await fetch(`/api/demo/data-dictionary/${encodeURIComponent(datasetId.value)}`)
    const body = await responseJson(response, '无法读取字段类型和业务说明。')
    fields.value = (body.fields || []).map(field => ({
      ...field,
      selected: true,
      primaryKey: false,
      data_type: dataTypes.some(type => type.value === field.data_type) ? field.data_type : 'text',
      chinese_name: field.chinese_name || '',
      description: field.description || '',
    }))
  } catch (exception) {
    error.value = exception.message || '无法读取字段类型和业务说明。'
  } finally {
    loading.value = false
  }
}

function selectAll() {
  const selected = !allSelected.value
  fields.value.forEach(field => {
    field.selected = selected
    if (!selected) field.primaryKey = false
  })
  invalidateGenerated()
}

function fieldChanged(field) {
  if (!field.selected) field.primaryKey = false
  invalidateGenerated()
}

function invalidateGenerated() {
  generated.value = null
  generationSnapshot.value = null
  downloaded.value = false
}

function generationPayload() {
  return {
    model_name: modelName.value.trim(),
    fields: selectedFields.value.map(({ column, data_type, description }) => ({ column, data_type, description })),
    primary_keys: selectedFields.value.filter(field => field.primaryKey).map(field => field.column),
  }
}

async function generate() {
  if (!canGenerate.value) return
  const payload = generationPayload()
  const requestedDatasetId = datasetId.value
  generating.value = true
  error.value = ''
  downloaded.value = false
  try {
    const response = await fetch(`/api/demo/dbt-scaffold/${encodeURIComponent(requestedDatasetId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    generated.value = await responseJson(response, '生成 dbt 草稿失败。')
    generationSnapshot.value = { datasetId: requestedDatasetId, payload }
  } catch (exception) {
    generated.value = null
    generationSnapshot.value = null
    error.value = exception.message || '生成 dbt 草稿失败。'
  } finally {
    generating.value = false
  }
}

async function downloadZip() {
  if (!generated.value || !generationSnapshot.value || downloading.value) return
  downloading.value = true
  error.value = ''
  downloaded.value = false
  try {
    const { datasetId: generatedDatasetId, payload } = generationSnapshot.value
    const response = await fetch(`/api/demo/dbt-scaffold/${encodeURIComponent(generatedDatasetId)}/download`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...payload,
        sql: generated.value.sql,
        schema_yml: generated.value.schema_yml,
      }),
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.detail || '下载 ZIP 失败。')
    }
    const url = URL.createObjectURL(await response.blob())
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${safeFilename.value}.zip`
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    downloaded.value = true
  } catch (exception) {
    error.value = exception.message || '下载 ZIP 失败。'
  } finally {
    downloading.value = false
  }
}
</script>

<style scoped>
.scaffold-page { max-width: 1240px; margin: 0 auto; padding: 28px 24px 64px; }
.eyebrow { margin: 0 0 8px; color: var(--color-accent); font-size: 12px; font-weight: 700; letter-spacing: .08em; }
h1 { margin: 0; color: var(--color-text); font-size: clamp(30px, 4vw, 42px); }
.intro { max-width: 760px; margin: 10px 0 24px; color: var(--color-text-secondary); line-height: 1.65; }
.panel, .field-panel, .result-panel { margin-top: 18px; padding: 20px; border: 1px solid var(--color-border); border-radius: 14px; background: var(--color-bg-elevated); }
.setup-grid { display: grid; grid-template-columns: minmax(220px, 1fr) minmax(220px, 1fr); gap: 14px; max-width: 800px; }
label { display: grid; gap: 7px; color: var(--color-text); font-size: 13px; font-weight: 600; }
select, input:not([type="checkbox"]), textarea { box-sizing: border-box; width: 100%; min-width: 0; border: 1px solid var(--color-border); border-radius: 8px; padding: 9px 10px; color: var(--color-text); background: var(--color-bg-elevated); font: inherit; }
a { color: var(--color-accent); }
.hint, .section-heading p, .status { color: var(--color-text-secondary); font-size: 13px; line-height: 1.55; }
.hint { margin: 12px 0 0; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.section-heading h2 { margin: 0; color: var(--color-text); font-size: 21px; }
.section-heading p { margin: 5px 0 0; }
button { display: inline-flex; align-items: center; justify-content: center; min-height: 38px; border: 1px solid var(--color-border); border-radius: 8px; padding: 8px 12px; color: var(--color-text); background: var(--color-bg-elevated); font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; }
button:hover { border-color: var(--color-accent); color: var(--color-accent); }
button:disabled { opacity: .55; cursor: not-allowed; }
.text-button { border: 0; }
.primary { border-color: var(--color-accent); color: white; background: var(--color-accent); }
.primary:hover { color: white; filter: brightness(.94); }
.table-wrap { overflow: auto; border: 1px solid var(--color-border); border-radius: 12px; }
table { width: 100%; min-width: 820px; border-collapse: collapse; text-align: left; }
th, td { padding: 11px 12px; border-bottom: 1px solid var(--color-border); vertical-align: top; color: var(--color-text); font-size: 13px; }
thead th { color: var(--color-text-secondary); font-size: 12px; white-space: nowrap; }
tbody tr:last-child th, tbody tr:last-child td { border-bottom: 0; }
tbody th { font-weight: 600; }
tbody th small { display: block; margin-top: 4px; color: var(--color-text-secondary); font-weight: 400; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--color-accent); }
td select { max-width: 160px; }
.description { min-width: 240px; color: var(--color-text-secondary); white-space: pre-wrap; }
.generate-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 16px; }
.generate-row .hint { margin: 0; }
.editors { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.editors textarea { min-height: 390px; resize: vertical; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; line-height: 1.55; tab-size: 2; }
.error, .success { margin: 14px 2px; font-size: 13px; }
.error { color: #c0392b; }
.success { color: #168348; }
@media (max-width: 760px) { .setup-grid, .editors { grid-template-columns: 1fr; } }
@media (max-width: 680px) { .scaffold-page { padding: 20px 14px 48px; } .section-heading { align-items: flex-start; flex-direction: column; } }
</style>
