<template>
  <section class="dependency-mermaid" :aria-labelledby="`${diagramId}-title`" data-testid="model-dependency-mermaid">
    <h4 :id="`${diagramId}-title`">Mermaid 依赖导出</h4>
    <p class="note">图中包含当前模型、已解析的模型依赖与外部源表；虚线仅提示未解析来源，不代表已确认的模型依赖，循环依赖边以红色标示。</p>
    <div class="controls">
      <button type="button" data-testid="model-dependency-mermaid-copy" :disabled="!canExport || copying" @click="copySource">
        {{ copying ? '正在复制…' : '复制 Mermaid' }}
      </button>
      <button type="button" data-testid="model-dependency-mermaid-download" :disabled="!canExport" @click="downloadSource">下载 .mmd</button>
    </div>
    <p v-if="statusText" class="note" :class="{error: actionFailed}" role="status" data-testid="model-dependency-mermaid-status">{{ statusText }}</p>
    <p v-if="graph?.isolated" class="note" role="status" data-testid="model-dependency-mermaid-isolated">当前模型没有上游或下游模型依赖，是一个孤立模型。</p>
    <p v-if="graph?.cycles.length" class="cycle-note" role="status" data-testid="model-dependency-mermaid-cycles">
      检测到循环依赖：{{ graph.cycles.map(cycle => cycle.join(' → ')).join('；') }}
    </p>
    <div v-if="graph?.unresolved.length" class="unresolved-note" role="status" data-testid="model-dependency-mermaid-unresolved">
      <p>以下来源未匹配到蓝图模型；它们可能是外部源表，也可能是缺失的模型引用，不作为已确认的模型依赖：</p>
      <ul>
        <li v-for="item in graph.unresolved" :key="`${item.table}-${item.source}`">模型 {{ item.table }} 的来源：{{ item.source }}</li>
      </ul>
    </div>
    <p v-if="renderError" class="error" role="alert">预览绘制失败，可复制或下载 Mermaid 源码查看。</p>
    <div v-if="svg" class="dependency-preview" role="img" aria-label="所选模型的 Mermaid 依赖图" data-testid="model-dependency-mermaid-preview" v-html="svg"></div>
    <details>
      <summary>查看 Mermaid 源码</summary>
      <pre tabindex="0" data-testid="model-dependency-mermaid-source"><code>{{ graph?.source }}</code></pre>
    </details>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { buildModelDependencyMermaid } from '../utils/modelDependencyMermaid.js'

const props = defineProps({result: {type: Object, default: null}})
const diagramId = `model-dependency-mermaid-${useId()}`
const svg = ref('')
const rendering = ref(false)
const renderError = ref(false)
const copying = ref(false)
const actionMessage = ref('')
const actionFailed = ref(false)
let renderVersion = 0

const graph = computed(() => buildModelDependencyMermaid(props.result))
const canExport = computed(() => !!graph.value?.source)
const statusText = computed(() => {
  if (copying.value) return '正在复制 Mermaid…'
  if (actionMessage.value) return actionMessage.value
  if (rendering.value) return '正在绘制依赖图…'
  if (!graph.value) return ''
  const unresolvedCount = graph.value.unresolved.length
  return `${graph.value.modelCount} 个模型 · ${graph.value.modelEdges.length} 条模型依赖${unresolvedCount ? ` · ${unresolvedCount} 个未匹配来源` : ''}`
})

async function renderGraph() {
  const version = ++renderVersion
  svg.value = ''
  renderError.value = false
  copying.value = false
  actionMessage.value = ''
  actionFailed.value = false
  const source = graph.value?.source
  if (!source) {
    rendering.value = false
    return
  }

  rendering.value = true
  try {
    const {default: mermaid} = await import('mermaid')
    if (version !== renderVersion) return
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      theme: 'default',
      flowchart: {htmlLabels: false, useMaxWidth: false},
    })
    const rendered = await mermaid.render(`${diagramId}-${version}`, source)
    if (version === renderVersion) svg.value = rendered.svg
  } catch {
    if (version === renderVersion) renderError.value = true
  } finally {
    if (version === renderVersion) rendering.value = false
  }
}

async function copySource() {
  if (!canExport.value || copying.value) return
  const version = renderVersion
  copying.value = true
  actionMessage.value = ''
  actionFailed.value = false
  try {
    await navigator.clipboard.writeText(graph.value.source)
    if (version === renderVersion) actionMessage.value = 'Mermaid 源码已复制。'
  } catch {
    if (version === renderVersion) {
      actionMessage.value = '复制失败，请展开 Mermaid 源码后手动复制。'
      actionFailed.value = true
    }
  } finally {
    if (version === renderVersion) copying.value = false
  }
}

function downloadSource() {
  if (!canExport.value) return
  actionMessage.value = ''
  actionFailed.value = false
  let url = ''
  const link = document.createElement('a')
  try {
    const blob = new Blob([graph.value.source], {type: 'text/plain;charset=utf-8'})
    url = URL.createObjectURL(blob)
    link.href = url
    const modelName = props.result.table.name.replace(/[\\/:*?"<>|]+/g, '_').trim() || 'model'
    link.download = `${modelName}-dependencies.mmd`
    document.body.append(link)
    link.click()
    actionMessage.value = `已下载 ${link.download}。`
  } catch {
    actionMessage.value = '下载失败，请展开 Mermaid 源码后手动保存。'
    actionFailed.value = true
  } finally {
    link.remove()
    if (url) setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

watch(graph, renderGraph, {immediate: true})
onBeforeUnmount(() => { renderVersion++ })
</script>

<style scoped>
.dependency-mermaid { padding: 14px; margin: 16px 0; border: 1px solid #8596a0; border-radius: 8px; }
.dependency-mermaid h4 { margin: 0 0 8px; }
.dependency-mermaid p { color: var(--color-text-secondary, #546374); line-height: 1.6; }
.controls { display: flex; flex-wrap: wrap; gap: 12px; }
button { padding: 9px 13px; border: 1px solid transparent; border-radius: 8px; background: var(--color-accent, #087f8c); color: white; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
.note, .unresolved-note, .cycle-note { font-size: 13px; }
.unresolved-note, .cycle-note { padding: 8px 12px; border-radius: 6px; }
.unresolved-note { color: #805000; background: #fff4df; }
.dependency-mermaid .cycle-note { color: var(--color-danger, #c43223); background: #fff0ee; }
.unresolved-note p { margin: 0; }
.unresolved-note ul { margin-bottom: 0; }
.dependency-mermaid .error { color: var(--color-danger, #c43223); }
.dependency-preview { max-height: 520px; overflow: auto; padding: 16px; border: 1px solid #8596a0; border-radius: 8px; background: #fff; }
.dependency-preview :deep(svg) { display: block; max-width: none; margin: 0 auto; }
details { margin-top: 14px; }
summary { margin-bottom: 10px; color: var(--color-accent, #087f8c); cursor: pointer; }
pre { max-height: 340px; margin: 0; padding: 12px; overflow: auto; border: 1px solid #8596a0; border-radius: 8px; background: var(--color-bg-elevated, #f7fafb); }
</style>
