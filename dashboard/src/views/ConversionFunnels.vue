<template>
  <main class="funnel-page">
    <p class="eyebrow">WAREHOUSE LAB / CONVERSION ANALYSIS</p>
    <h1>Conversion Funnels</h1>
    <p class="intro">Upload an event CSV, map its user, event, and timestamp columns, then count users moving through an ordered sequence of events.</p>

    <section class="panel">
      <h2>1. Choose an event CSV</h2>
      <div class="source-row">
        <label>Saved CSV dataset
          <select v-model="selectedDatasetId">
            <option value="">Choose a saved dataset</option>
            <option v-for="dataset in datasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · {{ dataset.row_count }} rows</option>
          </select>
        </label>
        <button class="secondary" :disabled="!selectedDatasetId || loadingDataset" @click="loadSavedDataset">{{ loadingDataset ? 'Loading…' : 'Load saved dataset' }}</button>
        <label class="file-picker">Or choose a CSV file<input type="file" accept=".csv,text/csv" @change="loadFile($event.target.files?.[0])"></label>
        <button v-if="csvText && !selectedDatasetId" class="secondary" :disabled="savingDataset" @click="saveSourceDataset">{{ savingDataset ? 'Saving…' : 'Save CSV dataset' }}</button>
      </div>
      <p v-if="fileName" class="hint">{{ fileName }} · {{ sourceRecords.length }} event rows · UTF-8 CSV up to 4 MiB</p>

      <div v-if="columns.length" class="mapping-grid">
        <label>User identifier column<select v-model="userColumn"><option value="">Choose user ID</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select></label>
        <label>Event name column<select v-model="eventColumn" @change="resetStepSuggestions"><option value="">Choose event name</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select></label>
        <label>Event timestamp column<select v-model="timestampColumn"><option value="">Choose timestamp</option><option v-for="column in columns" :key="column" :value="column">{{ column }}</option></select></label>
      </div>
      <div v-if="columns.length" class="preview-wrap">
        <strong>CSV preview</strong><div class="table-scroll"><table><thead><tr><th v-for="column in columns" :key="column">{{ column }}</th></tr></thead><tbody><tr v-for="(row,index) in previewRows" :key="index"><td v-for="column in columns" :key="column">{{ row[column] }}</td></tr></tbody></table></div>
      </div>
    </section>

    <section v-if="columns.length" class="panel builder-panel">
      <h2>2. Define the funnel</h2>
      <div class="step-builder">
        <div v-for="(step,index) in steps" :key="index" class="step-row">
          <span class="step-index">{{ index + 1 }}</span>
          <label>Event for step {{ index + 1 }}<select v-model="steps[index]"><option value="">Choose an event</option><option v-for="eventName in eventNames" :key="eventName" :value="eventName">{{ eventName }}</option></select></label>
          <button v-if="steps.length > 2" class="remove-step" :aria-label="`Remove step ${index + 1}`" @click="removeStep(index)">Remove</button>
          <span v-if="index < steps.length - 1" class="step-arrow" aria-hidden="true">→</span>
        </div>
        <button class="secondary" :disabled="steps.length >= 20 || !eventNames.length" @click="addStep">Add step</button>
      </div>
      <div class="controls-grid">
        <label>Observation start date<input v-model="startDate" type="date"></label>
        <label>Observation end date<input v-model="endDate" type="date"></label>
        <label>Completion window (days, optional)<input v-model="windowInput" type="number" min="0" step="1" placeholder="No limit"></label>
      </div>
      <p class="hint">Dates include the full calendar day in UTC. Events must occur in the selected order by timestamp; input row order does not affect progression. Repeated events count one user per step. When a completion window is set, it starts at the first step and includes its exact boundary.</p>
      <div class="actions">
        <button class="primary" :disabled="busy || !canAnalyze" @click="analyze">{{ busy ? 'Calculating…' : 'Calculate funnel' }}</button>
        <label v-if="savedDefinitions.length" class="saved-definition-picker">Saved funnel<select v-model="selectedDefinitionId"><option value="">Choose a saved definition</option><option v-for="item in savedDefinitions" :key="item.id" :value="item.id">{{ item.name }}</option></select></label>
        <button v-if="savedDefinitions.length" class="secondary" :disabled="!selectedDefinitionId" @click="applyDefinition">Apply saved definition</button>
        <input v-model.trim="definitionName" class="definition-name" aria-label="Funnel name" placeholder="Name this funnel">
        <button class="secondary" :disabled="savingDefinition || !canAnalyze" @click="saveDefinition">{{ savingDefinition ? 'Saving…' : 'Save funnel definition' }}</button>
      </div>
    </section>

    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="result">
      <section class="summary-grid" aria-label="Funnel totals">
        <article><strong>{{ formatNumber(result.entrant_count) }}</strong><span>Users who started</span></article>
        <article><strong>{{ formatNumber(result.completed_user_count) }}</strong><span>Completed every step</span></article>
        <article><strong>{{ percent(result.overall_conversion_rate) }}</strong><span>Overall conversion</span></article>
        <article><strong>{{ formatNumber(result.observation_row_count) }}</strong><span>Source rows in date range</span></article>
      </section>

      <section class="panel results-panel">
        <div class="section-heading"><div><h2>Step conversion and drop-off</h2><p>{{ result.definition.source_name }} · {{ result.definition.start_date }} to {{ result.definition.end_date }}{{ result.definition.completion_window_days === null ? '' : ` · ${result.definition.completion_window_days}-day completion window` }}</p></div><button class="secondary" :disabled="exporting" @click="downloadCounts">{{ exporting ? 'Preparing…' : 'Download funnel counts CSV' }}</button></div>
        <div class="step-cards">
          <button v-for="step in result.steps" :key="step.step_number" class="step-card" :class="{ selected: selectedStep === step.step_number }" :aria-pressed="selectedStep === step.step_number" @click="selectStep(step.step_number)">
            <span>Step {{ step.step_number }} · {{ step.event_name }}</span><strong>{{ formatNumber(step.user_count) }}</strong><small>{{ percent(step.overall_conversion_rate) }} of starters</small>
            <small v-if="step.step_number > 1">{{ percent(step.step_conversion_rate) }} from previous step · {{ formatNumber(step.drop_off_count) }} dropped off</small>
            <small v-if="step.incomplete_window_count">{{ formatNumber(step.incomplete_window_count) }} drop-offs still within their observation window</small>
          </button>
        </div>
        <p class="hint">A drop-off is a user who reached the previous step but not this one. Incomplete-window drop-offs started too close to the observation end to receive the full selected window; their final outcome is not yet observable. Repeated matching events do not add users, and each user must progress by event timestamp.</p>
      </section>

      <section class="panel journey-panel">
        <div class="section-heading"><div><h2>Inspect user journeys · step {{ selectedStep }}</h2><p>Matched source rows make each distinct-user count inspectable.</p></div>
          <div class="actions"><label>Show<select v-model="journeyType"><option value="converted">Users who reached this step</option><option value="dropped_off" :disabled="selectedStep === 1">Users who dropped off before this step</option></select></label><button class="secondary" :disabled="exporting || !journeyRows.length" @click="downloadJourneys">{{ exporting ? 'Preparing…' : 'Download selected journey rows' }}</button></div>
        </div>
        <p class="hint">{{ journeyRows.length }} {{ journeyType === 'converted' ? 'users reached' : 'users dropped off before' }} {{ currentStep?.event_name }}. Expand a user to inspect their original in-range CSV rows, including repeated events.</p>
        <div class="table-scroll"><table><thead><tr><th>User ID</th><th>Reached step</th><th>First-step timestamp</th><th>Window observation</th><th>Source-row drill-through</th></tr></thead><tbody>
          <template v-for="journey in journeyRows" :key="journey.user_id"><tr><td>{{ journey.user_id }}</td><td>{{ journey.reached_step }} / {{ result.steps.length }}</td><td>{{ journey.entry_timestamp }}</td><td>{{ journey.window_observation === 'incomplete' ? 'Incomplete' : 'Complete' }}</td><td><button class="text-button" @click="selectedUser = selectedUser === journey.user_id ? '' : journey.user_id">{{ selectedUser === journey.user_id ? 'Hide rows' : `${journey.source_rows.length} source rows` }}</button></td></tr>
            <tr v-if="selectedUser === journey.user_id" class="source-detail"><td colspan="5"><div class="table-scroll"><table><thead><tr><th>CSV row</th><th>Timestamp</th><th>Event</th><th>Funnel match</th><th v-for="column in otherColumns" :key="column">{{ column }}</th></tr></thead><tbody><tr v-for="row in journey.source_rows" :key="row.row_number"><td>{{ row.row_number }}</td><td>{{ row.timestamp }}</td><td>{{ row.event_name }}</td><td>{{ matchedLabel(journey, row) }}</td><td v-for="column in otherColumns" :key="column">{{ row.values[column] }}</td></tr></tbody></table></div></td></tr>
          </template><tr v-if="!journeyRows.length"><td class="empty" colspan="5">No users in this group for the selected step.</td></tr>
        </tbody></table></div>
      </section>
    </template>
  </main>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'

const MAX_BYTES = 4 * 1024 * 1024
const csvText = ref('')
const fileName = ref('')
const columns = ref([])
const sourceRecords = ref([])
const previewRows = ref([])
const userColumn = ref('')
const eventColumn = ref('')
const timestampColumn = ref('')
const steps = ref(['', '', ''])
const startDate = ref('')
const endDate = ref('')
const windowInput = ref('')
const result = ref(null)
const selectedStep = ref(1)
const journeyType = ref('converted')
const selectedUser = ref('')
const datasets = ref([])
const selectedDatasetId = ref('')
const savedDefinitions = ref([])
const selectedDefinitionId = ref('')
const definitionName = ref('')
const busy = ref(false)
const exporting = ref(false)
const loadingDataset = ref(false)
const savingDataset = ref(false)
const savingDefinition = ref(false)
const error = ref('')

const eventNames = computed(() => [...new Set(sourceRecords.value.map(row => row[eventColumn.value]?.trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b)))
const canAnalyze = computed(() => Boolean(csvText.value && userColumn.value && eventColumn.value && timestampColumn.value && startDate.value && endDate.value && steps.value.length >= 2 && steps.value.every(Boolean) && (windowInput.value === '' || Number.isInteger(Number(windowInput.value)) && Number(windowInput.value) >= 0)))
const currentStep = computed(() => result.value?.steps?.[selectedStep.value - 1] || null)
const journeyRows = computed(() => {
  if (!result.value || !currentStep.value) return []
  const users = new Set(journeyType.value === 'converted' ? currentStep.value.converted_users : currentStep.value.dropped_off_users)
  return (result.value.journeys || []).filter(journey => users.has(journey.user_id))
})
const otherColumns = computed(() => (result.value?.source_columns || []).filter(column => ![userColumn.value, eventColumn.value, timestampColumn.value].includes(column)))

onMounted(() => { loadDatasets(); loadDefinitions() })

watch([userColumn, eventColumn, timestampColumn, steps, startDate, endDate, windowInput], () => {
  result.value = null
  selectedUser.value = ''
}, { deep: true })
watch([journeyType, selectedStep], () => { selectedUser.value = '' })

function parseCsv(text) {
  const rows = []
  let row = [], field = '', quoted = false
  for (let index = 0; index < text.length; index++) {
    const char = text[index]
    if (quoted) {
      if (char === '"' && text[index + 1] === '"') { field += '"'; index++ }
      else if (char === '"') quoted = false
      else field += char
    } else if (char === '"' && field === '') quoted = true
    else if (char === ',') { row.push(field); field = '' }
    else if (char === '\n' || char === '\r') {
      row.push(field); field = ''
      if (row.some(value => value !== '')) rows.push(row)
      row = []
      if (char === '\r' && text[index + 1] === '\n') index++
    } else field += char
  }
  if (quoted) throw new Error('CSV has an unclosed quoted field.')
  row.push(field)
  if (row.some(value => value !== '')) rows.push(row)
  if (rows.length < 2 || rows[0].length < 3 || rows[0].some(value => !value.trim())) throw new Error('CSV needs at least three named columns and one event row.')
  const headers = rows[0].map(value => value.trim())
  if (new Set(headers).size !== headers.length) throw new Error('CSV column names must be unique.')
  if (rows.slice(1).some(values => values.length !== headers.length)) throw new Error('A CSV record has a different number of columns than the header.')
  return { headers, records: rows.slice(1).map(values => Object.fromEntries(headers.map((header, index) => [header, values[index]]))) }
}

function chooseColumn(names, patterns) { return names.find(name => patterns.some(pattern => pattern.test(name))) || '' }
function recommendSteps(names) {
  const choose = patterns => names.find(name => patterns.some(pattern => pattern.test(name)))
  const guesses = [choose([/sign.?up/i, /register/i]), choose([/trial/i, /activate/i]), choose([/purchase/i, /pay/i, /checkout/i])].filter(Boolean)
  return guesses.length >= 2 ? guesses : names.slice(0, Math.max(2, Math.min(3, names.length)))
}
function resetStepSuggestions() { steps.value = recommendSteps(eventNames.value) }

async function loadCsv(text, name, datasetId = '') {
  const content = text.replace(/^\uFEFF/, '')
  if (new TextEncoder().encode(content).length > MAX_BYTES) throw new Error('CSV must be 4 MiB or smaller.')
  const parsed = parseCsv(content)
  const response = await fetch('/api/demo/conversion-funnels/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ csv_text: content }),
  })
  const preview = await response.json()
  if (!response.ok) throw new Error(preview.detail || 'Could not read this CSV.')
  csvText.value = content
  fileName.value = name
  selectedDatasetId.value = datasetId
  columns.value = preview.columns
  sourceRecords.value = parsed.records
  previewRows.value = preview.preview.slice(0, 8)
  userColumn.value = chooseColumn(columns.value, [/user/i, /customer/i, /member/i, /account/i])
  eventColumn.value = chooseColumn(columns.value, [/event.*name/i, /event/i, /action/i, /activity/i])
  timestampColumn.value = chooseColumn(columns.value, [/timestamp/i, /event.*at/i, /created.*at/i, /date/i, /time/i])
  const dates = parsed.records.map(row => Date.parse(row[timestampColumn.value])).filter(Number.isFinite).map(value => new Date(value).toISOString().slice(0, 10)).sort()
  startDate.value = dates[0] || ''
  endDate.value = dates.at(-1) || ''
  steps.value = recommendSteps([...new Set(parsed.records.map(row => row[eventColumn.value]?.trim()).filter(Boolean))].sort())
  result.value = null
  error.value = ''
}

async function loadFile(file) {
  if (!file) return
  selectedDatasetId.value = ''
  try { await loadCsv(await file.text(), file.name) } catch (exception) { clearSource(); error.value = exception.message || 'Could not read this CSV.' }
}
function clearSource() {
  csvText.value = ''; fileName.value = ''; columns.value = []; sourceRecords.value = []; previewRows.value = []; result.value = null
}
async function loadDatasets() {
  try {
    const response = await fetch('/api/demo/join/datasets')
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not load saved datasets.')
    datasets.value = body.datasets || []
  } catch { datasets.value = [] }
}
async function loadSavedDataset() {
  if (!selectedDatasetId.value || loadingDataset.value) return
  loadingDataset.value = true; error.value = ''
  try {
    const dataset = datasets.value.find(item => item.id === selectedDatasetId.value)
    const response = await fetch(`/api/demo/join/datasets/${encodeURIComponent(selectedDatasetId.value)}/csv`)
    if (!response.ok) throw new Error((await response.json()).detail || 'Could not load the saved CSV dataset.')
    await loadCsv(await response.text(), dataset?.name || 'events.csv', selectedDatasetId.value)
  } catch (exception) { error.value = exception.message || 'Could not load the saved CSV dataset.' }
  finally { loadingDataset.value = false }
}
async function saveSourceDataset() {
  if (savingDataset.value || !csvText.value) return
  savingDataset.value = true; error.value = ''
  try {
    const response = await fetch('/api/demo/join/datasets', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: fileName.value, csv_text: csvText.value }) })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not save the CSV dataset.')
    await loadDatasets()
    selectedDatasetId.value = body.dataset.id
  } catch (exception) { error.value = exception.message || 'Could not save the CSV dataset.' }
  finally { savingDataset.value = false }
}

function addStep() { if (steps.value.length < 20) steps.value.push(eventNames.value[0] || '') }
function removeStep(index) { if (steps.value.length > 2) steps.value.splice(index, 1) }
function selectStep(stepNumber) {
  selectedStep.value = stepNumber
  if (stepNumber === 1) journeyType.value = 'converted'
  selectedUser.value = ''
}
function analysisPayload() {
  return {
    csv_text: csvText.value, user_column: userColumn.value, event_column: eventColumn.value,
    timestamp_column: timestampColumn.value, steps: steps.value, start_date: startDate.value,
    end_date: endDate.value, completion_window_days: windowInput.value === '' ? null : Number(windowInput.value),
    source_name: fileName.value.split(/[\\/]/).pop() || 'upload.csv',
  }
}
async function analyze() {
  if (busy.value || !canAnalyze.value) return
  busy.value = true; error.value = ''; selectedUser.value = ''
  try {
    const response = await fetch('/api/demo/conversion-funnels/analyze', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(analysisPayload()) })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not calculate this funnel.')
    result.value = body; selectedStep.value = 1; journeyType.value = 'converted'
  } catch (exception) { error.value = exception.message || 'Funnel analysis failed.' }
  finally { busy.value = false }
}

async function loadDefinitions() {
  try {
    const response = await fetch('/api/demo/conversion-funnels/definitions')
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not load saved funnels.')
    savedDefinitions.value = body.definitions || []
  } catch { savedDefinitions.value = [] }
}
async function saveDefinition() {
  if (savingDefinition.value || !canAnalyze.value || !definitionName.value) return
  savingDefinition.value = true; error.value = ''
  try {
    const payload = analysisPayload()
    const definition = Object.fromEntries(Object.entries(payload).filter(([key]) => key !== 'csv_text'))
    const response = await fetch('/api/demo/conversion-funnels/definitions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: definitionName.value, definition }) })
    const body = await response.json()
    if (!response.ok) throw new Error(body.detail || 'Could not save this funnel definition.')
    await loadDefinitions(); selectedDefinitionId.value = body.saved.id
  } catch (exception) { error.value = exception.message || 'Could not save this funnel definition.' }
  finally { savingDefinition.value = false }
}
async function applyDefinition() {
  const item = savedDefinitions.value.find(saved => saved.id === selectedDefinitionId.value)
  if (!item) return
  const definition = item.definition
  if (definition.source_name && definition.source_name !== fileName.value) {
    const dataset = datasets.value.find(saved => saved.name === definition.source_name)
    if (dataset) { selectedDatasetId.value = dataset.id; await loadSavedDataset() }
    else { error.value = `Load ${definition.source_name} before applying this definition.`; return }
  }
  userColumn.value = definition.user_column; eventColumn.value = definition.event_column; timestampColumn.value = definition.timestamp_column
  steps.value = [...definition.steps]; startDate.value = definition.start_date; endDate.value = definition.end_date
  windowInput.value = definition.completion_window_days === null ? '' : String(definition.completion_window_days)
  definitionName.value = item.name
}

function formatNumber(value) { return new Intl.NumberFormat().format(Number(value) || 0) }
function percent(value) { return `${((Number(value) || 0) * 100).toFixed(1)}%` }
function matchedLabel(journey, row) {
  const matches = journey.steps.filter(step => step.matched && step.row_number === row.row_number)
  if (matches.length) return matches.map(step => `Step ${step.step_number}: ${step.event_name}`).join(', ')
  return steps.value.includes(row.event_name) ? 'Funnel event not used for progression' : 'Event row'
}
function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = name; anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function exportRequest(path, extra = {}, name) {
  if (exporting.value) return
  exporting.value = true; error.value = ''
  try {
    const response = await fetch(`/api/demo/conversion-funnels/export/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...analysisPayload(), ...extra }) })
    if (!response.ok) { const body = await response.json(); throw new Error(body.detail || 'Could not export this funnel.') }
    downloadBlob(await response.blob(), name)
  } catch (exception) { error.value = exception.message || 'Export failed.' }
  finally { exporting.value = false }
}
function downloadCounts() { return exportRequest('counts', {}, 'conversion-funnel-counts.csv') }
function downloadJourneys() { return exportRequest('journeys', { step_number: selectedStep.value, journey_type: journeyType.value }, 'conversion-funnel-journeys.csv') }
</script>

<style scoped>
.funnel-page{max-width:1240px;margin:38px auto;padding:0 24px 76px;color:var(--color-text,#18252d)}
.eyebrow{font-size:12px;letter-spacing:.18em;color:var(--color-accent,#087f8c)}h1{font-size:clamp(30px,4vw,46px);letter-spacing:-.03em;margin:12px 0}.intro,.hint,.panel>p,.section-heading p{line-height:1.65;color:var(--color-text-secondary,#546374)}
.panel{border:1px solid #a6b4b8;border-radius:14px;padding:22px;margin:24px 0;background:var(--color-bg-elevated,#fff)}.panel h2{margin:0 0 8px}.panel>p{margin:8px 0 16px}.hint{font-size:13px;margin:14px 0}
label{display:grid;gap:6px;font-size:13px;font-weight:600}select,input{padding:10px;border:1px solid #a6b4b8;border-radius:8px;background:var(--color-bg-elevated,#f7fafb);color:inherit;min-width:0;font:inherit}.source-row,.actions{display:flex;align-items:end;gap:12px;flex-wrap:wrap}.source-row>label:first-child{min-width:260px}.file-picker{display:flex;align-items:center;gap:10px;border:1px solid #789096;border-radius:8px;padding:9px 12px;color:var(--color-accent,#087f8c)}.file-picker input{max-width:240px;padding:2px;border:0}
.mapping-grid,.controls-grid{display:grid;grid-template-columns:repeat(3,minmax(160px,1fr));gap:14px;margin:20px 0}.preview-wrap{margin-top:20px}.table-scroll{overflow:auto;margin-top:12px;max-height:60vh}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ccd4d6;padding:9px 11px;text-align:left;white-space:nowrap}td{max-width:300px;overflow:hidden;text-overflow:ellipsis}
.step-builder{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.step-row{display:flex;align-items:center;gap:8px}.step-row label{min-width:170px}.step-index{width:27px;height:27px;border-radius:50%;display:grid;place-items:center;background:#e4f3f3;color:#087f8c;font-weight:700}.step-arrow{color:#65767b;font-size:20px}.remove-step,.text-button{border:0;background:transparent;color:var(--color-accent,#087f8c);cursor:pointer;padding:8px}.controls-grid{margin-top:20px}.primary,.secondary{border:0;border-radius:8px;padding:11px 16px;background:var(--color-accent,#087f8c);color:#fff;cursor:pointer;font:inherit}.secondary{background:transparent;border:1px solid #789096;color:var(--color-accent,#087f8c)}.primary:disabled,.secondary:disabled{opacity:.5;cursor:default}.saved-definition-picker{min-width:220px}.definition-name{min-width:170px}.error{color:#c33;margin:14px 0}
.summary-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:24px 0}.summary-grid article{border:1px solid #a6b4b8;border-radius:12px;padding:16px;background:var(--color-bg-elevated,#fff)}.summary-grid strong{display:block;font-size:25px;font-variant-numeric:tabular-nums}.summary-grid span{display:block;color:#65767b;font-size:12px;margin-top:6px}.section-heading{display:flex;align-items:end;justify-content:space-between;gap:18px}.section-heading h2{margin:0 0 6px}.section-heading p{margin:0}.step-cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:18px 0}.step-card{display:grid;justify-items:start;gap:5px;text-align:left;border:1px solid #a6b4b8;border-radius:12px;padding:16px;background:var(--color-bg-elevated,#fff);color:inherit;cursor:pointer}.step-card.selected{border-color:var(--color-accent,#087f8c);box-shadow:0 0 0 2px color-mix(in srgb,var(--color-accent,#087f8c) 20%,transparent)}.step-card strong{font-size:28px}.step-card small{color:#65767b}.journey-panel .actions label{min-width:230px}.source-detail>td{padding:10px;background:rgba(8,127,140,.06)}.empty{text-align:center;color:#65767b;padding:24px}
@media(max-width:900px){.mapping-grid,.controls-grid{grid-template-columns:repeat(2,minmax(140px,1fr))}.summary-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.step-cards{grid-template-columns:1fr}.section-heading{align-items:start;flex-direction:column}}@media(max-width:560px){.funnel-page{padding:0 15px 48px}.panel{padding:15px}.mapping-grid,.controls-grid,.summary-grid{grid-template-columns:1fr}.step-builder,.source-row,.actions{align-items:stretch;flex-direction:column}.step-row{align-items:end}.step-row label{flex:1}.step-arrow{display:none}.file-picker{align-items:start;flex-direction:column}.source-row>label:first-child{min-width:0}}
</style>
