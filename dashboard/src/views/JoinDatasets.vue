<template>
  <main class="join-page">
    <p class="eyebrow">WAREHOUSE LAB / DATA PREPARATION</p>
    <h1>Join datasets</h1>
    <p class="intro">Choose two saved CSV datasets, match one or more key pairs, and inspect the output before using it in the modeling studio.</p>

    <section class="panel">
      <div class="section-heading">
        <div><h2>Datasets</h2><p>Upload CSV files or start with the customers and orders example.</p></div>
        <button class="secondary" :disabled="busy" @click="loadExamples">Load customers and orders example</button>
      </div>
      <label class="file-picker">Upload CSV datasets
        <input type="file" accept=".csv,text/csv" multiple @change="uploadFiles">
      </label>
      <p v-if="uploading" class="hint" role="status">Uploading {{ uploading }}…</p>
      <p v-if="datasets.length" class="hint">{{ datasets.length }} saved dataset{{ datasets.length === 1 ? '' : 's' }} available.</p>
    </section>

    <section class="panel">
      <h2>Join setup</h2>
      <div class="selection-grid">
        <label>Left dataset
          <select v-model="leftId" @change="resetPreview">
            <option value="">Select a dataset</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} rows</option>
          </select>
        </label>
        <label>Right dataset
          <select v-model="rightId" @change="resetPreview">
            <option value="">Select a dataset</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} rows</option>
          </select>
        </label>
        <label>Join type
          <select v-model="joinType" @change="resetPreview"><option value="left">Left join</option><option value="inner">Inner join</option></select>
        </label>
      </div>

      <div v-if="leftDataset && rightDataset" class="key-section">
        <div class="section-heading"><h3>Key pairs</h3><button class="text-button" :disabled="!canAddKey" @click="addKeyPair">Add key pair</button></div>
        <div v-for="(pair, index) in keyPairs" :key="index" class="key-row">
          <label>Left key
            <select v-model="pair.left" @change="resetPreview"><option value="">Select a column</option><option v-for="column in leftDataset.columns" :key="column" :value="column">{{ column }}</option></select>
          </label>
          <span class="equals">equals</span>
          <label>Right key
            <select v-model="pair.right" @change="resetPreview"><option value="">Select a column</option><option v-for="column in rightDataset.columns" :key="column" :value="column">{{ column }}</option></select>
          </label>
          <button v-if="keyPairs.length > 1" class="remove-button" :aria-label="`Remove key pair ${index + 1}`" @click="removeKeyPair(index)">Remove</button>
        </div>
      </div>

      <details v-if="leftDataset && rightDataset" class="suffix-controls">
        <summary>Overlapping column suffixes</summary>
        <div class="selection-grid">
          <label>Left suffix<input v-model="suffixes.left" @input="resetPreview" maxlength="20"></label>
          <label>Right suffix<input v-model="suffixes.right" @input="resetPreview" maxlength="20"></label>
        </div>
        <p class="hint">Suffixes are added only to column names that occur in both datasets.</p>
      </details>

      <button class="primary" :disabled="busy || !canPreview" @click="previewJoin">{{ busy === 'preview' ? 'Building preview…' : 'Preview join' }}</button>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="preview">
      <section class="summary-grid" aria-label="Join counts">
        <article><span>Output rows</span><strong>{{ preview.stats.output_row_count }}</strong></article>
        <article><span>Matched left rows</span><strong>{{ preview.stats.matched_left_rows }}</strong><small>{{ preview.stats.unmatched_left_rows }} unmatched</small></article>
        <article><span>Matched right rows</span><strong>{{ preview.stats.matched_right_rows }}</strong><small>{{ preview.stats.unmatched_right_rows }} unmatched</small></article>
        <article><span>Duplicate-key groups</span><strong>{{ preview.stats.left_duplicate_key_groups + preview.stats.right_duplicate_key_groups }}</strong><small>{{ preview.stats.left_duplicate_key_groups }} left · {{ preview.stats.right_duplicate_key_groups }} right</small></article>
      </section>

      <section class="panel unmatched-panel">
        <h2>Unmatched source rows</h2>
        <p>Rows with missing or unmatched join keys remain unmatched. These examples show the original CSV row number and values.</p>
        <div class="example-columns">
          <div><h3>Left · {{ preview.stats.unmatched_left_rows }} unmatched</h3><pre>{{ formatRows(preview.unmatched_left_examples || []) || 'No unmatched left rows.' }}</pre></div>
          <div><h3>Right · {{ preview.stats.unmatched_right_rows }} unmatched</h3><pre>{{ formatRows(preview.unmatched_right_examples || []) || 'No unmatched right rows.' }}</pre></div>
        </div>
      </section>

      <section class="panel expansion-panel">
        <h2>Duplicate-key row expansion</h2>
        <p>{{ preview.stats.expanded_left_rows }} left rows match multiple right rows, adding {{ preview.stats.extra_output_rows_from_duplicates }} output rows from duplicate-key combinations across {{ preview.stats.many_to_many_key_groups }} many-to-many key groups.</p>
        <p class="hint">Missing key rows are counted as unmatched. Left {{ preview.stats.missing_left_key_rows }} · right {{ preview.stats.missing_right_key_rows }}.</p>
        <div v-if="preview.expansion_examples.length" class="expansion-list">
          <article v-for="(example, index) in preview.expansion_examples" :key="index" class="expansion-example">
            <h3>Key {{ keyLabel(example.key) }}</h3>
            <div class="example-columns">
              <div><h4>Left source rows · {{ example.left_count }}</h4><pre>{{ formatRows(example.left_rows) }}</pre></div>
              <div><h4>Right source rows · {{ example.right_count }}</h4><pre>{{ formatRows(example.right_rows) }}</pre></div>
            </div>
            <p>{{ example.output_row_count }} joined rows result from this key.</p>
            <details><summary>Joined example rows</summary><pre class="joined-example-rows">{{ formatRows(example.joined_rows) }}</pre></details>
          </article>
        </div>
        <p v-else class="hint">No left rows expand from duplicate matches with these keys.</p>
      </section>

      <section class="panel preview-panel">
        <div class="section-heading"><div><h2>Joined rows</h2><p>Showing {{ previewRows.length }} of {{ preview.stats.output_row_count }} rows.</p></div></div>
        <div class="table-scroll"><table>
          <thead><tr><th v-for="column in preview.columns" :key="column">{{ column }}</th></tr></thead>
          <tbody><tr v-for="(row, index) in previewRows" :key="index"><td v-for="column in preview.columns" :key="column">{{ row[column] ?? '' }}</td></tr></tbody>
        </table></div>
      </section>

      <section class="panel save-panel">
        <h2>Save joined dataset</h2>
        <div class="save-controls">
          <label>Dataset name<input v-model.trim="saveName" maxlength="100" placeholder="customers_orders_joined"></label>
          <button class="primary" :disabled="busy || !saveName" @click="saveJoin">{{ busy === 'save' ? 'Saving…' : 'Save dataset' }}</button>
        </div>
        <div v-if="savedDataset" class="saved-result" role="status">
          <p><strong>{{ savedDataset.name }}</strong> · {{ savedDataset.row_count }} rows · {{ savedDataset.columns.length }} columns</p>
          <div class="actions">
            <a class="button secondary" :href="`/api/demo/join/datasets/${encodeURIComponent(savedDataset.id)}/csv`">Download joined CSV</a>
            <button class="primary" @click="openModeling">Open in modeling studio</button>
          </div>
        </div>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

const router = useRouter()
const datasets = ref([])
const leftId = ref('')
const rightId = ref('')
const joinType = ref('left')
const keyPairs = ref([{left: '', right: ''}])
const suffixes = reactive({left: '_left', right: '_right'})
const preview = ref(null)
const savedDataset = ref(null)
const saveName = ref('')
const busy = ref('')
const uploading = ref('')
const error = ref('')

const leftDataset = computed(() => datasets.value.find(dataset => dataset.id === leftId.value))
const rightDataset = computed(() => datasets.value.find(dataset => dataset.id === rightId.value))
const previewRows = computed(() => preview.value?.preview_rows ?? preview.value?.rows ?? [])
const canAddKey = computed(() => keyPairs.value.every(pair => pair.left && pair.right))
const canPreview = computed(() => Boolean(
  leftDataset.value && rightDataset.value && leftId.value !== rightId.value &&
  keyPairs.value.length && keyPairs.value.every(pair => pair.left && pair.right) &&
  new Set(keyPairs.value.map(pair => pair.left)).size === keyPairs.value.length &&
  new Set(keyPairs.value.map(pair => pair.right)).size === keyPairs.value.length
))

onMounted(loadDatasets)

watch([leftId, rightId], () => {
  keyPairs.value = [{
    left: leftDataset.value?.columns.find(column => rightDataset.value?.columns.includes(column)) || '',
    right: leftDataset.value?.columns.find(column => rightDataset.value?.columns.includes(column)) || '',
  }]
  saveName.value = leftDataset.value && rightDataset.value
    ? `${safeName(leftDataset.value.name)}_${safeName(rightDataset.value.name)}_joined`
    : ''
})

function safeName(value) {
  return value.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'dataset'
}

async function requestJson(path, options) {
  const response = await fetch(path, options)
  const result = await response.json().catch(() => null)
  if (!response.ok) throw new Error(result?.detail || `Request failed (HTTP ${response.status})`)
  return result
}

async function loadDatasets() {
  try {
    const result = await requestJson('/api/demo/join/datasets')
    datasets.value = result.datasets || []
  } catch (exception) {
    error.value = exception.message
  }
}

async function loadExamples() {
  error.value = ''
  busy.value = 'examples'
  try {
    const result = await requestJson('/api/demo/join/examples')
    await loadDatasets()
    leftId.value = result.customers.id
    rightId.value = result.orders.id
    keyPairs.value = [{left: 'customer_id', right: 'customer_id'}]
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function uploadFiles(event) {
  const selected = [...event.target.files]
  event.target.value = ''
  if (!selected.length) return
  error.value = ''
  busy.value = 'upload'
  try {
    for (const file of selected) {
      if (!file.name.toLowerCase().endsWith('.csv')) throw new Error('Choose CSV files only.')
      const csvText = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer())
      uploading.value = file.name
      await requestJson('/api/demo/join/datasets', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: file.name.replace(/\.csv$/i, ''), csv_text: csvText}),
      })
    }
    await loadDatasets()
  } catch (exception) {
    error.value = exception.message || 'Could not upload the CSV files.'
  } finally {
    busy.value = ''
    uploading.value = ''
  }
}

function resetPreview() {
  preview.value = null
  savedDataset.value = null
  error.value = ''
}

function addKeyPair() {
  keyPairs.value.push({left: '', right: ''})
  resetPreview()
}

function removeKeyPair(index) {
  keyPairs.value.splice(index, 1)
  resetPreview()
}

function requestPayload() {
  return {
    left_dataset_id: leftId.value,
    right_dataset_id: rightId.value,
    key_pairs: keyPairs.value.map(pair => ({...pair})),
    join_type: joinType.value,
    suffixes: {...suffixes},
  }
}

async function previewJoin() {
  if (!canPreview.value || busy.value) return
  busy.value = 'preview'
  error.value = ''
  savedDataset.value = null
  try {
    preview.value = await requestJson('/api/demo/join/preview', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestPayload()),
    })
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

async function saveJoin() {
  if (!preview.value || !saveName.value || busy.value) return
  busy.value = 'save'
  error.value = ''
  try {
    const result = await requestJson('/api/demo/join/save', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...requestPayload(), name: saveName.value}),
    })
    savedDataset.value = result.dataset
    await loadDatasets()
  } catch (exception) {
    error.value = exception.message
  } finally {
    busy.value = ''
  }
}

function openModeling() {
  if (savedDataset.value) router.push({path: '/studio', query: {dataset_id: savedDataset.value.id}})
}

function formatRows(rows) {
  return rows.map(source => {
    const rowNumber = source.row_number ?? [source.left_row_number, source.right_row_number].filter(value => value != null).join('/')
    const label = rowNumber ? `CSV row ${rowNumber}` : 'Joined row'
    return `${label}: ${JSON.stringify(source.values ?? source.row ?? source)}`
  }).join('\n')
}

function keyLabel(value) {
  return typeof value === 'object' ? Object.values(value).join(' · ') : String(value)
}
</script>

<style scoped>
.join-page{max-width:1240px;margin:40px auto;padding:0 24px 72px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}
h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:14px 0}
h2{font-size:21px;margin:0 0 12px}h3{font-size:16px;margin:10px 0}
.intro,.hint,.section-heading p,.preview-panel p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:22px 0}
.section-heading{display:flex;justify-content:space-between;align-items:center;gap:18px}.section-heading p{margin:5px 0 12px}
.file-picker,.selection-grid label,.key-row label,.save-controls label{display:grid;gap:7px;font-size:13px;font-weight:600}
.file-picker{display:inline-grid;margin-top:14px}
.selection-grid{display:grid;grid-template-columns:repeat(3,minmax(160px,1fr));gap:14px;margin:18px 0}
select,input{min-width:0;padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit}
button,.button{padding:10px 15px;border:1px solid transparent;border-radius:8px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer;text-decoration:none;font:inherit;font-size:13px}
button:disabled{opacity:.5;cursor:default}.secondary{background:transparent;border-color:#789096;color:var(--color-text,#283848)}
.text-button{background:transparent;color:var(--color-accent,#087f8c);padding:4px}.key-section{margin:22px 0}.key-row{display:grid;grid-template-columns:minmax(160px,1fr) auto minmax(160px,1fr) auto;gap:12px;align-items:end;margin:12px 0}.equals{padding-bottom:10px;color:#65767b}
.remove-button{background:transparent;color:#a43b35;border-color:#c78e89}.suffix-controls{margin:18px 0}.suffix-controls summary{cursor:pointer;color:var(--color-accent,#087f8c);margin-bottom:8px}
.primary{background:var(--color-accent,#087f8c);color:#fff}.error{color:#b42318;margin:16px 0}.hint{font-size:13px}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:20px 0}.summary-grid article{border:1px solid #a6b4b8;border-radius:12px;padding:16px}.summary-grid span,.summary-grid small{display:block;color:#65767b;font-size:13px}.summary-grid strong{display:block;font-size:26px;margin:6px 0;font-variant-numeric:tabular-nums}
.expansion-example{border-top:1px solid #ccd4d6;padding:12px 0}.example-columns{display:grid;grid-template-columns:1fr 1fr;gap:14px}.example-columns h4{font-size:13px;margin:4px 0}.example-columns pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px;margin:0;font-size:12px}
.unmatched-panel .example-columns h3{font-size:14px}.unmatched-panel .example-columns pre,.joined-example-rows{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--color-bg-elevated,#f7fafb);padding:12px;border-radius:8px;margin:0;font-size:12px}
.table-scroll{overflow:auto;margin-top:12px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:280px;overflow:hidden;text-overflow:ellipsis}
.save-controls,.actions{display:flex;align-items:end;gap:12px;flex-wrap:wrap}.save-controls label{min-width:min(360px,100%);flex:1}.saved-result{margin-top:20px;padding-top:14px;border-top:1px solid #ccd4d6}.saved-result p{color:#546374}.actions{align-items:center}
@media(max-width:760px){.join-page{padding:0 15px 48px}.panel{padding:15px}.section-heading{align-items:flex-start;flex-direction:column}.selection-grid,.summary-grid,.example-columns{grid-template-columns:1fr 1fr}.key-row{grid-template-columns:1fr 1fr}.equals{display:none}}
@media(max-width:520px){.selection-grid,.summary-grid,.example-columns,.key-row{grid-template-columns:1fr}.file-picker input{max-width:100%}}
</style>
