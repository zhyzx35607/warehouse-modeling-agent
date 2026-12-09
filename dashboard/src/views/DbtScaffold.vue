<template>
  <section class="dbt-page">
    <p class="eyebrow">数据建模 / dbt</p>
    <h1>dbt 模型草稿</h1>
    <p class="intro">从已导入的数据表选择字段并确认类型，生成可继续编辑的 SQL 模型和 schema.yml。</p>

    <section class="panel picker-panel" aria-label="模型设置">
      <div class="settings-grid">
        <label>已导入的数据表
          <select v-model="datasetId" :disabled="loadingDatasets || loadingFields || busy" @change="loadFields">
            <option value="">{{ loadingDatasets ? '正在读取数据表…' : '选择数据表' }}</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="String(dataset.id)">
              {{ dataset.name }}<template v-if="dataset.row_count != null"> · {{ dataset.row_count }} 行</template>
            </option>
          </select>
        </label>
        <label>模型名称
          <input v-model.trim="modelName" :disabled="busy" placeholder="例如：stg_orders" @input="clearGenerated">
        </label>
        <router-link class="secondary link-button" to="/join-datasets">导入 CSV 数据</router-link>
      </div>
      <p v-if="datasets.length" class="hint">选择的数据表会提供字段类型和已保存的业务说明。</p>
      <p v-else-if="!loadingDatasets && !error" class="hint">还没有已保存的数据表。请先导入 CSV 文件。</p>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <section v-if="datasetId" class="content-panel">
      <div class="section-heading">
        <div>
          <h2>{{ selectedDataset?.name || '字段选择' }}</h2>
          <p v-if="fields.length">选择要纳入模型的字段，确认字段类型，并标记主键候选。</p>
        </div>
        <div class="selection-actions">
          <button class="text-button" :disabled="!fields.length || busy" @click="selectAll(true)">全选字段</button>
          <button class="text-button" :disabled="!fields.length || busy" @click="selectAll(false)">清除选择</button>
        </div>
      </div>

      <p v-if="loadingFields" class="status" role="status">正在读取字段类型和说明…</p>
      <div v-if="!loadingFields && fields.length" class="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">纳入模型</th>
              <th scope="col">字段名</th>
              <th scope="col">类型</th>
              <th scope="col">主键候选</th>
              <th scope="col">业务说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="field in fields" :key="field.column">
              <td><input v-model="selectedColumns" type="checkbox" :value="field.column" :disabled="busy" :aria-label="`纳入字段 ${field.column}`" @change="onColumnChange(field.column)"></td>
              <th scope="row"><code>{{ field.column }}</code><small v-if="field.chinese_name">{{ field.chinese_name }}</small></th>
              <td>
                <select v-model="field.data_type" :disabled="busy" :aria-label="`${field.column} 的字段类型`" @change="clearGenerated">
                  <option v-for="(label, value) in dataTypeLabels" :key="value" :value="value">{{ label }}</option>
                </select>
              </td>
              <td><input v-model="primaryKey" type="checkbox" :value="field.column" :disabled="busy || !selectedColumns.includes(field.column)" :aria-label="`${field.column} 作为主键候选`" @change="clearGenerated"></td>
              <td class="description">{{ field.description || '尚未填写字段说明' }}</td>
            </tr>
          </tbody>
        </table>
        <p class="hint dictionary-link">字段说明可在<router-link to="/data-dictionary">数据字典</router-link>中维护。</p>
      </div>
      <p v-if="!loadingFields && !fields.length && !error" class="hint">这张数据表没有可用字段。</p>

      <div class="generate-row">
        <span class="hint">已选 {{ selectedColumns.length }} 个字段<span v-if="primaryKey.length"> · {{ primaryKey.length }} 个主键候选</span></span>
        <button class="primary" :disabled="!canGenerate" @click="generate">{{ generating ? '正在生成…' : '确认类型并生成草稿' }}</button>
      </div>
    </section>

    <section v-if="modelSql || schemaYml" class="content-panel preview-panel">
      <div class="section-heading">
        <div>
          <h2>生成内容</h2>
          <p>可直接编辑文件内容，下载的 ZIP 会保留当前编辑。</p>
        </div>
        <button class="secondary" :disabled="busy" @click="downloadZip">{{ downloading ? '正在打包…' : '下载 ZIP' }}</button>
      </div>
      <div class="editor-grid">
        <label class="editor">模型 SQL
          <textarea v-model="modelSql" :disabled="busy" rows="24" spellcheck="false" aria-label="编辑 dbt SQL 模型"></textarea>
        </label>
        <label class="editor">schema.yml
          <textarea v-model="schemaYml" :disabled="busy" rows="24" spellcheck="false" aria-label="编辑 schema.yml"></textarea>
        </label>
      </div>
    </section>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

const datasets = ref([])
const datasetId = ref('')
const fields = ref([])
const selectedColumns = ref([])
const primaryKey = ref([])
const modelName = ref('')
const modelSql = ref('')
const schemaYml = ref('')
const loadingDatasets = ref(false)
const loadingFields = ref(false)
const generating = ref(false)
const downloading = ref(false)
const error = ref('')

const busy = computed(() => loadingDatasets.value || loadingFields.value || generating.value || downloading.value)
const selectedDataset = computed(() => datasets.value.find(item => String(item.id) === datasetId.value))
const canGenerate = computed(() => Boolean(datasetId.value && modelName.value && selectedColumns.value.length && !busy.value))
const dataTypeLabels = {
  text: '文本',
  integer: '整数',
  number: '数值',
  boolean: '布尔',
  date: '日期',
  datetime: '日期时间',
}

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
    if (datasets.value.length === 1) {
      datasetId.value = String(datasets.value[0].id)
      await loadFields()
    }
  } catch (exception) {
    error.value = exception.message || '无法读取已导入的数据表。'
  } finally {
    loadingDatasets.value = false
  }
}

async function loadFields() {
  fields.value = []
  selectedColumns.value = []
  primaryKey.value = []
  modelName.value = defaultModelName(selectedDataset.value?.name || '')
  clearGenerated()
  if (!datasetId.value) return
  loadingFields.value = true
  error.value = ''
  try {
    const response = await fetch(`/api/demo/data-dictionary/${encodeURIComponent(datasetId.value)}`)
    const body = await responseJson(response, '无法读取数据表字段。')
    fields.value = (body.fields || []).map(field => ({
      ...field,
      data_type: dataTypeLabels[field.data_type] ? field.data_type : 'text',
      chinese_name: field.chinese_name || '',
      description: field.description || '',
    }))
    selectedColumns.value = fields.value.map(field => field.column)
  } catch (exception) {
    error.value = exception.message || '无法读取数据表字段。'
  } finally {
    loadingFields.value = false
  }
}

function defaultModelName(name) {
  const normalized = name.toLowerCase().replace(/\.csv$/i, '').replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '')
  return /^[a-z_]/.test(normalized) ? normalized || 'stg_model' : `stg_${normalized}`
}

function clearGenerated() {
  modelSql.value = ''
  schemaYml.value = ''
}

function onColumnChange(column) {
  if (!selectedColumns.value.includes(column)) {
    primaryKey.value = primaryKey.value.filter(item => item !== column)
  }
  clearGenerated()
}

function selectAll(checked) {
  selectedColumns.value = checked ? fields.value.map(field => field.column) : []
  if (!checked) primaryKey.value = []
  clearGenerated()
}

async function generate() {
  if (!canGenerate.value) return
  generating.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/dbt-scaffold/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: datasetId.value,
        model_name: modelName.value,
        selected_columns: selectedColumns.value,
        primary_key: primaryKey.value,
        field_types: Object.fromEntries(fields.value
          .filter(field => selectedColumns.value.includes(field.column))
          .map(field => [field.column, field.data_type])),
      }),
    })
    const body = await responseJson(response, '生成模型草稿失败。')
    modelSql.value = body.model_sql || ''
    schemaYml.value = body.schema_yml || ''
  } catch (exception) {
    error.value = exception.message || '生成模型草稿失败。'
  } finally {
    generating.value = false
  }
}

async function downloadZip() {
  if (!modelSql.value || !schemaYml.value || busy.value) return
  downloading.value = true
  error.value = ''
  try {
    const response = await fetch('/api/demo/dbt-scaffold/export.zip', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model_name: modelName.value, model_sql: modelSql.value, schema_yml: schemaYml.value }),
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.detail || '下载模型 ZIP 失败。')
    }
    const url = URL.createObjectURL(await response.blob())
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${safeFilename(modelName.value)}-dbt.zip`
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (exception) {
    error.value = exception.message || '下载模型 ZIP 失败。'
  } finally {
    downloading.value = false
  }
}

function safeFilename(value) {
  return (value || 'dbt-model').replace(/[\\/:*?"<>|]+/g, '_')
}

</script>

<style scoped>
.dbt-page { max-width: 1240px; margin: 0 auto; padding: 28px 24px 64px; }
.eyebrow { margin: 0 0 8px; color: var(--color-accent); font-size: 12px; font-weight: 700; letter-spacing: .08em; }
h1 { margin: 0; color: var(--color-text); font-size: clamp(30px, 4vw, 42px); }
.intro { max-width: 760px; margin: 10px 0 24px; color: var(--color-text-secondary); line-height: 1.65; }
.panel, .content-panel { padding: 20px; border: 1px solid var(--color-border); border-radius: 14px; background: var(--color-bg-elevated); }
.settings-grid { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
label { display: grid; gap: 7px; color: var(--color-text); font-size: 13px; font-weight: 600; }
select, input:not([type="checkbox"]), textarea { min-width: 200px; border: 1px solid var(--color-border); border-radius: 8px; padding: 9px 10px; color: var(--color-text); background: var(--color-bg-elevated); font: inherit; }
.settings-grid label { min-width: min(280px, 100%); }
.hint, .section-heading p, .status { color: var(--color-text-secondary); font-size: 13px; line-height: 1.55; }
.hint { margin: 12px 0 0; }
.content-panel { margin-top: 24px; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.section-heading h2 { margin: 0; color: var(--color-text); font-size: 20px; }
.section-heading p { margin: 5px 0 0; }
.selection-actions, .generate-row { display: flex; align-items: center; gap: 12px; }
.text-button { border: 0; padding: 6px 0; color: var(--color-accent); background: transparent; font: inherit; cursor: pointer; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; color: var(--color-text); font-size: 13px; }
th, td { border-bottom: 1px solid var(--color-border); padding: 11px 10px; text-align: left; vertical-align: top; }
thead th { color: var(--color-text-secondary); font-size: 12px; white-space: nowrap; }
tbody th { font-weight: 600; }
tbody th small { display: block; margin-top: 4px; color: var(--color-text-secondary); font-weight: 400; }
td input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--color-accent); }
td select { min-width: 120px; width: 100%; }
td.description { min-width: 260px; color: var(--color-text-secondary); line-height: 1.5; }
.dictionary-link a { color: var(--color-accent); }
.generate-row { justify-content: space-between; margin-top: 18px; }
.generate-row .hint { margin: 0; }
.primary, .secondary, .link-button { display: inline-flex; align-items: center; justify-content: center; min-height: 38px; border: 1px solid var(--color-border); border-radius: 8px; padding: 8px 13px; color: var(--color-text); background: var(--color-bg-elevated); font: inherit; text-decoration: none; cursor: pointer; }
.primary { border-color: var(--color-accent); color: #fff; background: var(--color-accent); }
button:disabled, select:disabled, input:disabled, textarea:disabled { opacity: .6; cursor: not-allowed; }
.preview-panel .section-heading { margin-bottom: 18px; }
.editor-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.editor textarea { width: 100%; min-width: 0; min-height: 420px; resize: vertical; font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); font-size: 12px; line-height: 1.55; tab-size: 2; }
.error { margin: 14px 0; border-radius: 8px; padding: 10px 12px; color: #b42318; background: #fff1ef; font-size: 13px; }
.status { margin: 12px 0; }
@media (max-width: 760px) {
  .dbt-page { padding: 22px 14px 42px; }
  .section-heading { align-items: flex-start; }
  .selection-actions { flex-wrap: wrap; justify-content: flex-end; }
  .editor-grid { grid-template-columns: 1fr; }
  .editor textarea { min-height: 320px; }
}
</style>
