<template>
  <section v-if="graph" :aria-labelledby="titleId" data-testid="model-dependency-map">
    <component :is="headingTag" :id="titleId" class="map-title">模型依赖图</component>
    <div ref="viewport" class="map-viewport" tabindex="0" role="group" :aria-labelledby="titleId">
      <div class="map-canvas" :style="{width: `${graph.width}px`, height: `${graph.height}px`}">
        <svg class="map-edges" :width="graph.width" :height="graph.height" aria-hidden="true">
          <defs>
            <marker :id="arrowId" viewBox="0 0 8 8" refX="8" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">
              <path class="map-arrow" d="M 0 0 L 8 4 L 0 8 Z" />
            </marker>
          </defs>
          <path v-for="{edge, path} in graph.links" :key="edge.target" class="map-edge" :d="path"
            :marker-end="`url(#${arrowId})`" data-testid="model-dependency-map-edge" :data-source="edge.source" :data-target="edge.target" />
        </svg>
        <span v-for="(distance, index) in graph.columns" :id="`${titleId}-${distance}`" :key="distance"
          class="map-column" :style="{left: `${16 + 232 * index}px`}">{{ columnLabel(distance) }}</span>
        <button v-for="node in graph.points" :key="node.id" type="button" class="map-node" data-testid="model-dependency-map-node"
          :aria-current="node.layer === 0 ? 'true' : undefined" :aria-describedby="`${titleId}-${node.layer}`" :title="node.id"
          :style="{left: `${node.x}px`, top: `${node.y}px`}" @click="selectModel(node.id, $event)">{{ node.id }}</button>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, useId, watchPostEffect } from 'vue'
import { layoutGraph } from '../utils/studio.js'

const props = defineProps({result: Object, headingTag: {type: String, default: 'h3'}})
const emit = defineEmits(['select'])
const titleId = useId()
const arrowId = `${titleId}-arrow`
const viewport = ref(null)
let focusModel = null

const graph = computed(() => {
  if (!props.result) return null
  const {table, upstream, downstream} = props.result
  const models = new Map([[table.name, {model: table, distance: 0}]])
  for (const model of upstream) {
    if (model.name === table.name) continue
    const distance = -model.distance
    const existing = models.get(model.name)
    if (!existing || Math.abs(distance) < Math.abs(existing.distance)) {
      models.set(model.name, {model, distance})
    }
  }
  for (const model of downstream) {
    if (model.name === table.name) continue
    const existing = models.get(model.name)
    if (!existing || model.distance < Math.abs(existing.distance)) {
      models.set(model.name, {model, distance: model.distance})
    }
  }

  const nodes = []
  const edges = []
  for (const {model, distance} of models.values()) {
    nodes.push({id: model.name, layer: distance})
    if (model.layer !== 'ODS' && model.source !== model.name && models.has(model.source)) {
      edges.push({source: model.source, target: model.name})
    }
  }
  const columns = [...new Set(nodes.map(node => node.layer))].sort((a, b) => a - b)
  const layout = layoutGraph(nodes, edges, columns)
  const positions = new Map(layout.points.map(node => [node.id, node]))
  for (const link of layout.links) {
    const source = positions.get(link.edge.source)
    const target = positions.get(link.edge.target)
    if (source.x > target.x) {
      link.path = `M ${source.x + 102} ${source.y} V 37 H ${target.x + 102} V ${target.y}`
    }
  }
  return {...layout, columns}
})

function columnLabel(distance) {
  if (distance === 0) return '当前模型'
  const direction = distance < 0 ? '上游' : '下游'
  const depth = Math.abs(distance)
  return depth === 1 ? `直接${direction}` : `间接${direction} · ${depth} 层`
}

function selectModel(name, event) {
  if (name === props.result.table.name) return
  focusModel = document.activeElement === event.currentTarget ? name : null
  emit('select', name)
}

watchPostEffect(() => {
  const name = props.result?.table.name
  const current = viewport.value?.querySelector('[aria-current="true"]')
  if (!name || !current) return
  viewport.value.scrollLeft = current.offsetLeft + (current.offsetWidth - viewport.value.clientWidth) / 2
  if (name === focusModel && document.activeElement === document.body) current.focus()
  focusModel = null
})
</script>

<style scoped>
.map-title { margin: 16px 0 8px; font-size: 15px; }
.map-viewport { max-height: 420px; overflow: auto; border: 1px solid #8596a0; border-radius: 10px; background: var(--color-bg-elevated, #f7fafb); }
.map-canvas { position: relative; }
.map-edges { position: absolute; inset: 0; color: var(--color-text-secondary, #546374); pointer-events: none; }
.map-edge { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linejoin: round; }
.map-arrow { fill: currentColor; }
.map-column { position: absolute; top: 13px; color: var(--color-text-secondary, #546374); font-size: 12px; font-weight: 650; }
.map-node {
  position: absolute;
  width: 204px;
  height: 30px;
  padding: 0 9px;
  overflow: hidden;
  border: 1px solid #8596a0;
  border-radius: 6px;
  background: var(--color-bg-elevated, #fff);
  color: var(--color-text, #283848);
  font: inherit;
  font-size: 13px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}
.map-node:hover { border-color: var(--color-accent, #087f8c); }
.map-node[aria-current="true"] { padding-inline: 8px; border: 2px solid var(--color-accent, #087f8c); background: var(--color-accent-glass, #e6f0f6); font-weight: 700; cursor: default; }
.map-viewport:focus-visible, .map-node:focus-visible { outline: 2px solid var(--color-accent-hover, #087f8c); outline-offset: 2px; }
</style>
