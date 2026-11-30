<template>
  <div class="graph-scroll" tabindex="0" :aria-label="label">
    <svg :width="graph.width" :height="graph.height" role="group" :aria-label="label">
      <text v-for="(layer, i) in layers" :key="layer" class="lane" :x="16 + i * 232" y="24">{{ layer }}</text>
      <path v-for="({edge, path}, i) in graph.links" :key="i" :d="path" :class="{strong: trace.edges.has(edge), dim: selected && !trace.edges.has(edge)}">
        <title>{{ edge.source }} → {{ edge.target }}{{ edge.formula ? ` · ${edge.formula}` : '' }}</title>
      </path>
      <g v-for="node in graph.points" :key="node.id" class="node" :class="{active: node.id === selected, related: trace.fields.has(node.id), dim: selected && !trace.fields.has(node.id)}"
        :transform="`translate(${node.x}, ${node.y})`" tabindex="0" role="button" :aria-label="node.label || node.id" :aria-pressed="selected === node.id"
        @click="$emit('select', node.id)" @keydown.enter.prevent="$emit('select', node.id)" @keydown.space.prevent="$emit('select', node.id)">
        <rect width="204" height="30" rx="6" />
        <text x="9" y="19">{{ shorten(node.label || node.id) }}</text>
        <title>{{ node.label || node.id }}</title>
      </g>
    </svg>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { layoutGraph, traceField } from '../utils/studio.js'
const props = defineProps({nodes: Array, edges: Array, layers: Array, selected: String, label: String})
defineEmits(['select'])
const graph = computed(() => layoutGraph(props.nodes, props.edges, props.layers))
const trace = computed(() => traceField(props.edges, props.selected))
const shorten = value => value.length > 26 ? value.slice(0, 24) + '…' : value
</script>

<style scoped>
.graph-scroll { overflow: auto; max-height: 550px; border: 1px solid #8596a0; border-radius: 12px; background: var(--color-bg-elevated, #f7fafb); }
svg { display: block; }
text { fill: var(--color-text, #283848); font-size: 12px; }
.lane { fill: var(--color-accent, #087f8c); font-weight: 700; letter-spacing: .12em; }
path { fill: none; stroke: #718592; stroke-width: 1.4; }
path.strong { stroke: var(--color-accent, #087f8c); stroke-width: 3; }
.node { cursor: pointer; }
.node rect { fill: var(--color-bg-elevated, #fff); stroke: #758b97; }
.node.related rect { stroke: var(--color-accent, #087f8c); stroke-width: 2; }
.node.active rect { fill: var(--color-accent, #087f8c); }
.node.active text { fill: white; }
.node:focus-visible rect { stroke: #dd8d20; stroke-width: 3; }
.dim { opacity: .36; }
</style>
