export function buildModelDependencyMermaid(result) {
  if (!result?.table || typeof result.table.name !== 'string' || !result.table.name.trim()) return null

  const models = new Map()
  const addModel = model => {
    if (model && typeof model.name === 'string' && model.name.trim() && !models.has(model.name)) models.set(model.name, model)
  }
  addModel(result.table)
  for (const model of result.upstream || []) addModel(model)
  for (const model of result.downstream || []) addModel(model)

  const names = [...models.keys()]
  const modelIds = new Map(names.map((name, index) => [name, `model_${index}`]))
  const modelEdges = []
  const unresolved = []
  const sourceEdges = []
  const unresolvedPairs = new Set()
  const unresolvedSources = new Map()
  const externalSources = new Map()
  const reportedUnresolved = (result.unresolved || []).filter(item => item && models.has(item.table)
    && typeof item.source === 'string' && item.source.trim())
  const reportedPairs = new Set(reportedUnresolved.map(item => JSON.stringify([item.table, item.source])))

  const addUnresolved = (table, source) => {
    const pair = JSON.stringify([table, source])
    if (unresolvedPairs.has(pair)) return
    unresolvedPairs.add(pair)
    const id = unresolvedSources.get(source) || `unresolved_${unresolvedSources.size}`
    unresolvedSources.set(source, id)
    unresolved.push({table, source})
    sourceEdges.push({source: id, target: modelIds.get(table), kind: 'unresolved'})
  }

  for (const [name, model] of models) {
    const source = model.source
    if (typeof source !== 'string' || !source.trim()) continue
    if (model.layer === 'ODS') {
      const id = externalSources.get(source) || `source_${externalSources.size}`
      externalSources.set(source, id)
      sourceEdges.push({source: id, target: modelIds.get(name), kind: 'external'})
    } else if (models.has(source) && !reportedPairs.has(JSON.stringify([name, source]))) {
      modelEdges.push({source: modelIds.get(source), target: modelIds.get(name), sourceName: source, targetName: name})
    } else addUnresolved(name, source)
  }

  for (const item of reportedUnresolved) {
    if (models.get(item.table).layer !== 'ODS') addUnresolved(item.table, item.source)
  }

  const cycles = findCycles(names, modelEdges)
  const isolated = modelEdges.length === 0 && unresolved.length === 0
  const lines = ['flowchart LR', '', `%% 当前模型：${commentText(result.table.name)}`]
  if (isolated) lines.push(`%% 孤立模型：${commentText(result.table.name)} 没有上游或下游模型依赖`)
  for (const cycle of cycles) lines.push(`%% 循环依赖：${cycle.map(commentText).join(' -> ')}`)
  for (const item of unresolved) lines.push(`%% 未匹配来源（未确认依赖）：${commentText(item.table)} <- ${commentText(item.source)}`)
  lines.push('')

  for (const name of names) {
    const label = name === result.table.name ? `${name} · 当前模型` : name
    lines.push(`  ${modelIds.get(name)}["${mermaidText(label)}"]`)
  }
  for (const [source, id] of unresolvedSources) {
    lines.push(`  ${id}["${mermaidText(`${source} · 未匹配来源`)}"]`)
  }
  for (const [source, id] of externalSources) {
    lines.push(`  ${id}["${mermaidText(`${source} · 外部源表`)}"]`)
  }

  const edges = [...modelEdges.map(edge => ({...edge, kind: 'model'})), ...sourceEdges]
  for (const edge of edges) {
    lines.push(edge.kind === 'unresolved'
      ? `  ${edge.source} -.-> ${edge.target}`
      : `  ${edge.source} --> ${edge.target}`)
  }

  const currentId = modelIds.get(result.table.name)
  lines.push('', `  class ${currentId} current`)
  if (unresolvedSources.size) lines.push(`  class ${[...unresolvedSources.values()].join(',')} unresolved`)
  if (externalSources.size) lines.push(`  class ${[...externalSources.values()].join(',')} external`)
  lines.push('  classDef current fill:#e8f5f5,stroke:#087f8c,stroke-width:3px')
  lines.push('  classDef unresolved fill:#fff4df,stroke:#c47b00,stroke-dasharray:5 5')
  lines.push('  classDef external fill:#f2f4f5,stroke:#8596a0')

  const cycleLinks = edges.flatMap((edge, index) => edge.kind === 'model'
    && cycles.some(cycle => cycle.slice(0, -1).some((name, cycleIndex) => name === edge.sourceName && cycle[cycleIndex + 1] === edge.targetName))
    ? [index] : [])
  const unresolvedLinks = edges.flatMap((edge, index) => edge.kind === 'unresolved' ? [index] : [])
  if (cycleLinks.length) lines.push(`  linkStyle ${cycleLinks.join(',')} stroke:#c43223,stroke-width:3px`)
  if (unresolvedLinks.length) lines.push(`  linkStyle ${unresolvedLinks.join(',')} stroke:#c47b00,stroke-dasharray:5 5`)

  return {source: lines.join('\n'), modelCount: models.size, modelEdges, cycles, unresolved, isolated}
}

function findCycles(names, edges) {
  const adjacency = new Map(names.map(name => [name, []]))
  for (const edge of edges) adjacency.get(edge.sourceName)?.push(edge.targetName)
  const visited = new Set()
  const active = new Map()
  const stack = []
  const found = new Map()

  function visit(name) {
    visited.add(name)
    active.set(name, stack.length)
    stack.push(name)
    for (const target of adjacency.get(name) || []) {
      if (active.has(target)) {
        const cycle = stack.slice(active.get(target)).concat(target)
        const key = JSON.stringify(cycle.slice(0, -1).sort())
        if (!found.has(key)) found.set(key, cycle)
      } else if (!visited.has(target)) visit(target)
    }
    stack.pop()
    active.delete(name)
  }

  for (const name of names) if (!visited.has(name)) visit(name)
  return [...found.values()]
}

function mermaidText(value) {
  const entities = {'&': '#amp;', '#': '#35;', '"': '#quot;', '<': '#lt;', '>': '#gt;'}
  return String(value).replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, ' ')
    .replace(/[&#"<>\\[\]{}()|`%;]/g, character => entities[character] || `#${character.charCodeAt(0)};`)
}

function commentText(value) {
  return String(value).replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, ' ').replace(/%/g, '#37;')
}
