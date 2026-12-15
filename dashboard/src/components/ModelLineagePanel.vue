<template>
  <section class="panel model-lineage-panel" :aria-labelledby="`${diagramId}-title`" data-testid="model-lineage-panel">
    <h2 :id="`${diagramId}-title`">模型血缘导出</h2>
    <p>预览已编译模型的表级血缘与声明字段。实线表示读取来源，虚线表示关联键。</p>
    <div class="controls">
      <button type="button" data-testid="model-lineage-copy" :disabled="!canExport || copying" @click="copySource">
        {{ copying ? '正在复制…' : '复制 Mermaid' }}
      </button>
      <button type="button" data-testid="model-lineage-download" :disabled="!canExport" @click="downloadSource">下载 .mmd</button>
    </div>
    <p v-if="statusText" class="note" :class="{error: actionFailed}" role="status" data-testid="model-lineage-status">{{ statusText }}</p>
    <p v-if="!blueprint" class="note" data-testid="model-lineage-empty">导入并编译模型后，可预览、复制或下载 Mermaid 血缘。</p>
    <template v-else-if="requestError">
      <p class="error" role="alert">{{ requestError }}</p>
      <button type="button" class="subtle" @click="loadExport(blueprint)">重新生成血缘</button>
    </template>
    <p v-else-if="result && !hasTables" class="note" data-testid="model-lineage-empty">当前模型没有可导出的模型表，请在蓝图中补充模型表后重新编译。</p>
    <p v-else-if="result && !hasRelationships" class="note" data-testid="model-lineage-empty">当前模型暂无关系，仍可查看、复制或下载孤立模型表。请在蓝图中补充表来源或 relationships 关系后重新编译。</p>
    <template v-if="canExport">
      <p v-if="renderError" class="error" role="alert">{{ renderError }}</p>
      <div v-if="svg" class="lineage-preview" role="img" aria-label="已编译模型的表级血缘与声明字段图" data-testid="model-lineage-preview" v-html="svg"></div>
      <details>
        <summary>查看 Mermaid 源码</summary>
        <pre tabindex="0" data-testid="model-lineage-source"><code>{{ result.mermaid }}</code></pre>
      </details>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { studioRequest } from '../utils/studio.js'

const props = defineProps({blueprint: {type: Object, default: null}})
const diagramId = `model-lineage-${useId()}`
const result = ref(null)
const svg = ref('')
const requestLoading = ref(false)
const rendering = ref(false)
const requestError = ref('')
const renderError = ref('')
const copying = ref(false)
const actionMessage = ref('')
const actionFailed = ref(false)
let requestVersion = 0

const hasTables = computed(() => result.value?.table_count > 0)
const hasRelationships = computed(() => result.value?.relationship_count > 0)
const canExport = computed(() => !requestLoading.value && hasTables.value && !!result.value?.mermaid)
const statusText = computed(() => {
  if (requestLoading.value) return '正在生成模型血缘…'
  if (copying.value) return '正在复制 Mermaid…'
  if (actionMessage.value) return actionMessage.value
  if (rendering.value) return '正在绘制血缘图…'
  if (canExport.value) return `${result.value.table_count} 张表 · ${result.value.relationship_count} 条关系`
  return ''
})

async function loadExport(blueprint) {
  const version = ++requestVersion
  result.value = null
  svg.value = ''
  requestError.value = ''
  renderError.value = ''
  actionMessage.value = ''
  actionFailed.value = false
  copying.value = false
  rendering.value = false
  requestLoading.value = !!blueprint
  if (!blueprint) return

  try {
    const value = await studioRequest('model-lineage-export', {blueprint})
    if (version !== requestVersion) return
    if (typeof value.mermaid !== 'string' || !value.mermaid.trim()
      || !Number.isInteger(value.relationship_count) || value.relationship_count < 0
      || !Number.isInteger(value.table_count) || value.table_count < 0) {
      throw new Error('服务器返回了无法使用的模型血缘数据。')
    }
    result.value = value
  } catch (exception) {
    if (version === requestVersion) {
      requestError.value = `生成模型血缘失败：${exception.message || '服务器暂时不可用。'} 请点击“重新生成血缘”重试。`
    }
  } finally {
    if (version === requestVersion) requestLoading.value = false
  }

  if (version !== requestVersion || !hasTables.value) return
  rendering.value = true
  try {
    const {default: mermaid} = await import('mermaid')
    if (version !== requestVersion) return
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      theme: 'default',
      flowchart: {htmlLabels: false, useMaxWidth: false},
    })
    const rendered = await mermaid.render(`${diagramId}-${version}`, result.value.mermaid)
    if (version === requestVersion) svg.value = rendered.svg
  } catch {
    if (version === requestVersion) renderError.value = '血缘图预览失败，请复制或下载 Mermaid 源码查看。'
  } finally {
    if (version === requestVersion) rendering.value = false
  }
}

async function copySource() {
  if (!canExport.value || copying.value) return
  const version = requestVersion
  const source = result.value.mermaid
  copying.value = true
  actionMessage.value = ''
  actionFailed.value = false
  try {
    await navigator.clipboard.writeText(source)
    if (version === requestVersion) actionMessage.value = 'Mermaid 源码已复制。'
  } catch {
    if (version === requestVersion) {
      actionMessage.value = '复制失败，请展开 Mermaid 源码后手动复制。'
      actionFailed.value = true
    }
  } finally {
    if (version === requestVersion) copying.value = false
  }
}

function downloadSource() {
  if (!canExport.value) return
  actionMessage.value = ''
  actionFailed.value = false
  let url = ''
  const link = document.createElement('a')
  try {
    const blob = new Blob([result.value.mermaid], {type: 'text/plain;charset=utf-8'})
    url = URL.createObjectURL(blob)
    link.href = url
    link.download = 'model-lineage.mmd'
    document.body.append(link)
    link.click()
    actionMessage.value = '已下载 model-lineage.mmd。'
  } catch {
    actionMessage.value = '下载失败，请展开 Mermaid 源码后手动保存。'
    actionFailed.value = true
  } finally {
    link.remove()
    if (url) setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

watch(() => props.blueprint, loadExport, {immediate: true})
onBeforeUnmount(() => { requestVersion++ })
</script>

<style scoped>
h2 { margin: 0 0 16px; font-size: 22px; }
p { color: var(--color-text-secondary, #546374); line-height: 1.65; }
.controls { display: flex; flex-wrap: wrap; gap: 12px; }
button { padding: 10px 15px; border: 1px solid transparent; border-radius: 8px; background: var(--color-accent, #087f8c); color: white; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
button.subtle { border-color: #8596a0; background: transparent; color: var(--color-text, #283848); }
.note { font-size: 13px; }
.error { color: var(--color-danger, #c43223); }
.lineage-preview { max-height: 600px; overflow: auto; padding: 18px; border: 1px solid #8596a0; border-radius: 8px; background: #fff; }
.lineage-preview :deep(svg) { display: block; max-width: none; margin: 0 auto; }
details { margin-top: 16px; }
summary { margin-bottom: 10px; color: var(--color-accent, #087f8c); cursor: pointer; }
pre { max-height: 360px; margin: 0; padding: 14px; overflow: auto; border: 1px solid #8596a0; border-radius: 8px; background: var(--color-bg-elevated, #f7fafb); }
</style>
