<template>
  <div v-if="rows.length" class="table-wrap">
    <table><thead><tr><th v-for="key in keys" :key="key">{{ key }}</th></tr></thead>
      <tbody><tr v-for="(row, i) in rows" :key="i"><td v-for="key in keys" :key="key">{{ row[key] ?? 'NULL' }}</td></tr></tbody>
    </table>
  </div>
  <p v-else>该时间没有有效记录。</p>
</template>
<script setup>
import { computed } from 'vue'
const props = defineProps({rows: {type: Array, required: true}})
const keys = computed(() => [...new Set(props.rows.flatMap(row => Object.keys(row)))])
</script>
<style scoped>
.table-wrap { overflow: auto; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 9px 12px; border-bottom: 1px solid #8596a0; text-align: left; white-space: nowrap; }
</style>
