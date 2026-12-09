<template>
  <section class="dictionary-page">
    <p class="eyebrow">数据准备 / 字段口径</p>
    <h1>字段说明书</h1>
    <p class="intro">查看导入表的字段类型、空值和示例，并记录团队共用的字段名称与业务含义。</p>

    <section class="panel picker-panel" aria-label="选择数据表">
      <div class="picker-row">
        <label>已导入的数据表
          <select v-model="datasetId" :disabled="loadingDatasets || saving || exporting || !datasets.length" @change="handleDatasetChange">
            <option value="">{{ loadingDatasets ? '正在读取数据表…' : '选择数据表' }}</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="String(dataset.id)">
              {{ dataset.name }}<template v-if="dataset.row_count != null"> · {{ dataset.row_count }} 行</template>
            </option>
          </select>
        </label>
        <router-link class="secondary link-button" to="/join-datasets">导入 CSV 数据</router-link>
      </div>
      <p v-if="datasets.length" class="hint">共 {{ datasets.length }} 张已保存的数据表。切换数据表后会读取对应字段说明。</p>
      <p v-else-if="!loadingDatasets" class="hint">还没有已保存的数据表。请先导入 CSV 文件。</p>
    </section>

    <section v-if="datasetId" class="dictionary-content">
      <div class="section-heading">
        <div>
          <h2>{{ selectedDataset?.name || '字段说明' }}</h2>
          <p v-if="fields.length">{{ fields.length }} 个字段<span v-if="selectedDataset?.row_count != null"> · {{ selectedDataset.row_count }} 行数据</span></p>
        </div>
        <div class="actions">
          <button class="secondary" :disabled="loading || saving || exporting || !fields.length" @click="saveDictionary">{{ saving ? '正在保存…' : '保存字段说明' }}</button>
          <button class="secondary" :disabled="loading || saving || exporting || !fields.length" @click="openDbtScaffold">生成 dbt 草稿</button>
          <button v-if="fields.length" class="secondary" :disabled="loading || saving || exporting" @click="exportDictionary('csv')">{{ exporting === 'csv' ? '正在保存并导出…' : '导出 CSV' }}</button>
          <button v-if="fields.length" class="secondary" :disabled="loading || saving || exporting" @click="exportDictionary('md')">{{ exporting === 'md' ? '正在保存并导出…' : '导出 Markdown' }}</button>
        </div>
      </div>

      <p v-if="loading" class="status" role="status">正在读取字段概览…</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="saved" class="success" role="status">字段说明已保存。</p>

      <div v-if="!loading && fields.length" class="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">字段名</th>
              <th scope="col">类型</th>
              <th scope="col">空值</th>
              <th scope="col">示例值</th>
              <th scope="col">中文名</th>
              <th scope="col">业务说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="field in fields" :key="field.column">
              <th scope="row"><code>{{ field.column }}</code></th>
              <td>{{ dataTypeLabel(field.data_type) }}</td>
              <td>{{ formatNulls(field) }}</td>
              <td class="examples"><span v-if="field.examples?.length">{{ field.examples.join('、') }}</span><span v-else class="muted">暂无非空示例</span></td>
              <td><input v-model="field.chinese_name" :disabled="saving || exporting" :aria-label="`${field.column} 的中文名`" placeholder="例如：订单金额" @input="markDirty"></td>
              <td><textarea v-model="field.description" :disabled="saving || exporting" :aria-label="`${field.column} 的业务说明`" rows="2" placeholder="说明口径、来源或使用注意事项" @input="markDirty"></textarea></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!loading && datasetId && !fields.length && !error" class="hint">这张数据表没有可展示的字段。</p>
      <p class="footnote">空值比例按导入数据中的空单元格计算；示例值展示前几个不同的非空值。保存后，字段说明书可供团队查看、下载和共享。</p>
    </section>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const datasets = ref([])
const datasetId = ref('')
const fields = ref([])
const loadingDatasets = ref(false)
const loading = ref(false)
const saving = ref(false)
const exporting = ref('')
const error = ref('')
const saved = ref(false)
const dirty = ref(false)
const loadedDatasetId = ref('')
const dataTypeLabels = {
  boolean: '布尔',
  integer: '整数',
  number: '数值',
  date: '日期',
  datetime: '日期时间',
  text: '文本',
}

const selectedDataset = computed(() => datasets.value.find(item => String(item.id) === datasetId.value))
const safeFilename = computed(() => (selectedDataset.value?.name || 'data-dictionary').replace(/[\\/:*?"<>|]+/g, '_'))

onMounted(loadDatasets)

async function responseJson(response, fallback) {
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(body.detail || fallback)
  return body
}

async function loadDatasets() {
  loadingDatasets.value = true
  try {
    const response = await fetch('/api/demo/join/datasets')
    const body = await responseJson(response, '无法读取已导入的数据表。')
    datasets.value = body.datasets || []
    const requestedId = String(route.query.dataset || '')
    if (datasets.value.some(dataset => String(dataset.id) === requestedId)) {
      datasetId.value = requestedId
      await loadDictionary()
    } else if (datasets.value.length === 1) {
      datasetId.value = String(datasets.value[0].id)
      await loadDictionary()
    }
  } catch (exception) {
    error.value = exception.message || '无法读取已导入的数据表。'
  } finally {
    loadingDatasets.value = false
  }
}

async function openDbtScaffold() {
  if (loading.value || saving.value || exporting.value || !datasetId.value || !fields.value.length) return
  if (!await saveDictionary()) return
  await router.push({ name: 'DbtScaffold', query: { dataset: datasetId.value } })
}

function handleDatasetChange() {
  if (dirty.value && !window.confirm('当前字段说明尚未保存。切换数据表会放弃这些修改，是否继续？')) {
    datasetId.value = loadedDatasetId.value
    return
  }
  loadDictionary()
}

function markDirty() {
  dirty.value = true
  saved.value = false
}

async function loadDictionary() {
  fields.value = []
  error.value = ''
  saved.value = false
  dirty.value = false
  loadedDatasetId.value = datasetId.value
  if (!datasetId.value) return
  loading.value = true
  try {
    const response = await fetch(`/api/demo/data-dictionary/${encodeURIComponent(datasetId.value)}`)
    const body = await responseJson(response, '无法读取字段概览。')
    fields.value = (body.fields || []).map(field => ({
      ...field,
      chinese_name: field.chinese_name || '',
      description: field.description || '',
      examples: Array.isArray(field.examples) ? field.examples : [],
    }))
  } catch (exception) {
    error.value = exception.message || '无法读取字段概览。'
  } finally {
    loading.value = false
  }
}

async function saveDictionary() {
  if (!datasetId.value || saving.value || !fields.value.length) return false
  saving.value = true
  saved.value = false
  error.value = ''
  try {
    const response = await fetch(`/api/demo/data-dictionary/${encodeURIComponent(datasetId.value)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fields: fields.value.map(({ column, chinese_name, description }) => ({ column, chinese_name, description })) }),
    })
    await responseJson(response, '保存字段说明失败。')
    saved.value = true
    dirty.value = false
    return true
  } catch (exception) {
    error.value = exception.message || '保存字段说明失败。'
    return false
  } finally {
    saving.value = false
  }
}

function exportUrl(format) {
  return `/api/demo/data-dictionary/${encodeURIComponent(datasetId.value)}/export.${format}`
}

async function exportDictionary(format) {
  if (loading.value || saving.value || exporting.value || !fields.value.length) return
  exporting.value = format
  try {
    if (!await saveDictionary()) return
    const response = await fetch(exportUrl(format))
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.detail || '导出字段说明书失败。')
    }
    const url = URL.createObjectURL(await response.blob())
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${safeFilename.value}.${format === 'md' ? 'md' : 'csv'}`
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (exception) {
    error.value = exception.message || '导出字段说明书失败。'
  } finally {
    exporting.value = ''
  }
}

function formatNulls(field) {
  const count = Number(field.null_count || 0)
  const ratio = Number(field.null_ratio || 0)
  const percent = ratio > 1 ? ratio : ratio * 100
  return `${count} 个 · ${percent.toFixed(1)}%`
}

function dataTypeLabel(type) {
  return dataTypeLabels[type] || '未知'
}
</script>

<style scoped>
.dictionary-page { max-width: 1240px; margin: 0 auto; padding: 28px 24px 64px; }
.eyebrow { margin: 0 0 8px; color: var(--color-accent); font-size: 12px; font-weight: 700; letter-spacing: .08em; }
h1 { margin: 0; color: var(--color-text); font-size: clamp(30px, 4vw, 42px); }
.intro { max-width: 760px; margin: 10px 0 24px; color: var(--color-text-secondary); line-height: 1.65; }
.panel { padding: 20px; border: 1px solid var(--color-border); border-radius: 14px; background: var(--color-bg-elevated); }
.picker-row { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
label { display: grid; gap: 7px; color: var(--color-text); font-size: 13px; font-weight: 600; }
select, input, textarea { min-width: 180px; border: 1px solid var(--color-border); border-radius: 8px; padding: 9px 10px; color: var(--color-text); background: var(--color-bg-elevated); font: inherit; }
.picker-row label { min-width: min(360px, 100%); }
.hint, .footnote, .section-heading p, .status { color: var(--color-text-secondary); font-size: 13px; line-height: 1.55; }
.hint { margin: 12px 0 0; }
.dictionary-content { margin-top: 30px; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.section-heading h2 { margin: 0; color: var(--color-text); font-size: 21px; }
.section-heading p { margin: 5px 0 0; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }
button, .link-button { display: inline-flex; align-items: center; justify-content: center; min-height: 38px; border: 1px solid var(--color-border); border-radius: 8px; padding: 8px 12px; color: var(--color-text); background: var(--color-bg-elevated); font: inherit; font-size: 13px; font-weight: 600; text-decoration: none; cursor: pointer; }
button:hover, .link-button:hover { border-color: var(--color-accent); color: var(--color-accent); }
button:disabled { opacity: .55; cursor: not-allowed; }
.table-wrap { overflow: auto; border: 1px solid var(--color-border); border-radius: 12px; background: var(--color-bg-elevated); }
table { width: 100%; min-width: 980px; border-collapse: collapse; text-align: left; }
th, td { padding: 11px 12px; border-bottom: 1px solid var(--color-border); vertical-align: top; color: var(--color-text); font-size: 13px; }
thead th { position: sticky; top: 0; background: var(--color-bg-elevated); color: var(--color-text-secondary); font-size: 12px; white-space: nowrap; }
tbody tr:last-child th, tbody tr:last-child td { border-bottom: 0; }
tbody th { font-weight: 600; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
td input, td textarea { box-sizing: border-box; width: 100%; min-width: 150px; }
td textarea { min-width: 240px; resize: vertical; }
.examples { max-width: 280px; overflow-wrap: anywhere; }
.muted { color: var(--color-text-secondary); }
.error { color: #c0392b; font-size: 13px; }
.success { color: #168348; font-size: 13px; }
.footnote { margin: 12px 2px 0; }
@media (max-width: 680px) {
  .dictionary-page { padding: 20px 14px 48px; }
  .section-heading { align-items: flex-start; flex-direction: column; }
  .picker-row label, .picker-row label select { width: 100%; }
}
</style>
