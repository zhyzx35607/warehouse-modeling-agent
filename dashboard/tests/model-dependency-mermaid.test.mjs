import assert from 'node:assert/strict'
import test from 'node:test'
import {buildModelDependencyMermaid} from '../src/utils/modelDependencyMermaid.js'

function dependencyResult(table, {upstream = [], downstream = [], unresolved = []} = {}) {
  return {table, upstream, downstream, unresolved}
}

function nodeDeclarations(graph) {
  return [...graph.source.matchAll(/^\s+([A-Za-z_][A-Za-z0-9_]*)\["([^"\r\n]*)"\]$/gm)]
    .map(([, id, label]) => ({id, label}))
}

function edgeDeclarations(graph) {
  return [...graph.source.matchAll(/^\s+([A-Za-z_][A-Za-z0-9_]*)\s+(-->|-\.->)\s+([A-Za-z_][A-Za-z0-9_]*)$/gm)]
    .map(([, source, operator, target]) => ({source, operator, target}))
}

function namedEdges(graph) {
  return graph.modelEdges.map(({sourceName, targetName}) => [sourceName, targetName])
}

test('omits the diagram until a named selected model exists', () => {
  for (const result of [null, undefined, {}, {table: {}}, {table: {name: ''}}, {table: {name: ' '}}]) {
    assert.equal(buildModelDependencyMermaid(result), null)
  }
})

test('exports source-to-model arrows from upstream through the selected model to downstream', () => {
  const graph = buildModelDependencyMermaid(dependencyResult(
    {name: 'dwd_sales', layer: 'DWD', source: 'ods_sales'},
    {
      upstream: [{name: 'ods_sales', layer: 'ODS', source: 'sales', distance: 1}],
      downstream: [
        {name: 'dws_sales', layer: 'DWS', source: 'dwd_sales', distance: 1},
        {name: 'ads_sales', layer: 'ADS', source: 'dws_sales', distance: 2},
      ],
    },
  ))

  assert.match(graph.source, /^flowchart LR\n/)
  assert.equal(graph.modelCount, 4)
  assert.deepEqual(namedEdges(graph), [
    ['ods_sales', 'dwd_sales'],
    ['dwd_sales', 'dws_sales'],
    ['dws_sales', 'ads_sales'],
  ])
  for (const edge of graph.modelEdges) {
    assert.ok(edgeDeclarations(graph).some(item => item.source === edge.source
      && item.target === edge.target && item.operator === '-->'))
  }
  const selectedNode = nodeDeclarations(graph).find(node => node.label === 'dwd_sales · 当前模型')
  assert.ok(selectedNode)
  assert.ok(graph.source.includes(`  class ${selectedNode.id} current`))
  assert.equal(graph.isolated, false)
})

test('deduplicates models and dependency edges repeated across both traversal results', () => {
  const selected = {name: 'dwd_orders', layer: 'DWD', source: 'ods_orders'}
  const upstream = {name: 'ods_orders', layer: 'ODS'}
  const downstream = {name: 'dws_orders', layer: 'DWS', source: 'dwd_orders'}
  const graph = buildModelDependencyMermaid(dependencyResult(selected, {
    upstream: [upstream, upstream, selected],
    downstream: [downstream, downstream, upstream, selected],
  }))

  assert.equal(graph.modelCount, 3)
  assert.deepEqual(namedEdges(graph), [
    ['ods_orders', 'dwd_orders'],
    ['dwd_orders', 'dws_orders'],
  ])
  const nodes = nodeDeclarations(graph)
  const edges = edgeDeclarations(graph)
  assert.equal(nodes.length, 3)
  assert.equal(new Set(nodes.map(node => node.id)).size, nodes.length)
  assert.equal(edges.length, 2)
  assert.equal(new Set(edges.map(edge => `${edge.source}:${edge.target}`)).size, edges.length)
})

test('retains a complete cycle once even when upstream and downstream overlap', () => {
  const selected = {name: 'dwd_first', layer: 'DWD', source: 'dwd_third'}
  const second = {name: 'dwd_second', layer: 'DWD', source: 'dwd_first'}
  const third = {name: 'dwd_third', layer: 'DWD', source: 'dwd_second'}
  const graph = buildModelDependencyMermaid(dependencyResult(selected, {
    upstream: [third, second],
    downstream: [second, third],
  }))

  assert.equal(graph.modelCount, 3)
  assert.equal(graph.modelEdges.length, 3)
  assert.equal(graph.cycles.length, 1)
  const cycle = graph.cycles[0]
  assert.equal(cycle.length, 4)
  assert.equal(cycle[0], cycle.at(-1))
  assert.deepEqual(new Set(cycle), new Set(['dwd_first', 'dwd_second', 'dwd_third']))
  assert.match(graph.source, /%% 循环依赖：/)
  assert.match(graph.source, /linkStyle 0,1,2 stroke:/)
  assert.equal(graph.isolated, false)
})

test('preserves a self-dependency as a visible self-loop and cycle', () => {
  const graph = buildModelDependencyMermaid(dependencyResult({
    name: 'dwd_recursive', layer: 'DWD', source: 'dwd_recursive',
  }))

  assert.equal(graph.modelCount, 1)
  assert.deepEqual(namedEdges(graph), [['dwd_recursive', 'dwd_recursive']])
  assert.deepEqual(graph.cycles, [['dwd_recursive', 'dwd_recursive']])
  const [edge] = edgeDeclarations(graph)
  assert.equal(edge.source, edge.target)
  assert.equal(edge.operator, '-->')
  assert.match(graph.source, /linkStyle 0 stroke:/)
  assert.equal(graph.isolated, false)
})

test('keeps an isolated selected model as a single exportable node', () => {
  const graph = buildModelDependencyMermaid(dependencyResult({
    name: 'dim_calendar', layer: 'DIM', source: null,
  }))

  assert.equal(graph.modelCount, 1)
  assert.deepEqual(graph.modelEdges, [])
  assert.deepEqual(graph.cycles, [])
  assert.deepEqual(graph.unresolved, [])
  assert.equal(graph.isolated, true)
  assert.equal(nodeDeclarations(graph).length, 1)
  assert.equal(nodeDeclarations(graph)[0].label, 'dim_calendar · 当前模型')
  assert.deepEqual(edgeDeclarations(graph), [])
  assert.match(graph.source, /%% 孤立模型：dim_calendar/)
})

test('uses safe node IDs and escapes special model names without creating Mermaid statements', () => {
  const name = 'dwd_订单"]\nunsafe --> node & <tag> #1\\path | {x} (x) `x` 50%;'
  const source = 'ods_[订单]\r\nsource\u2028%% forged'
  const graph = buildModelDependencyMermaid(dependencyResult(
    {name, layer: 'DWD', source},
    {upstream: [{name: source, layer: 'ODS'}]},
  ))

  const nodes = nodeDeclarations(graph)
  assert.equal(nodes.length, 2)
  assert.equal(edgeDeclarations(graph).length, 1)
  for (const node of nodes) assert.match(node.id, /^[A-Za-z_][A-Za-z0-9_]*$/)
  assert.equal(new Set(nodes.map(node => node.id)).size, 2)
  assert.equal(nodes[0].label,
    'dwd_订单#quot;#93; unsafe --#gt; node #amp; #lt;tag#gt; #35;1#92;path #124; #123;x#125; #40;x#41; #96;x#96; 50#37;#59; · 当前模型')
  assert.equal(nodes[1].label, 'ods_#91;订单#93; source #37;#37; forged')
  assert.equal(graph.source.includes('\r'), false)
  assert.equal(graph.source.includes('\u2028'), false)
  assert.equal(graph.source.includes('\nunsafe --> node'), false)
  assert.equal(graph.source.includes('\n%% forged'), false)
})

test('renders missing sources as unconfirmed dashed edges rather than model dependencies', () => {
  const missing = {table: 'dwd_sales', source: 'missing_orders', reason: 'unknown_source_table'}
  const graph = buildModelDependencyMermaid(dependencyResult(
    {name: 'dwd_sales', layer: 'DWD', source: 'missing_orders'},
    {
      downstream: [{name: 'dws_sales', layer: 'DWS', source: 'dwd_sales'}],
      unresolved: [missing, {...missing}],
    },
  ))

  assert.equal(graph.modelCount, 2)
  assert.deepEqual(namedEdges(graph), [['dwd_sales', 'dws_sales']])
  assert.deepEqual(graph.unresolved, [{table: 'dwd_sales', source: 'missing_orders'}])
  const missingNode = nodeDeclarations(graph).find(node => node.label === 'missing_orders · 未匹配来源')
  const selectedNode = nodeDeclarations(graph).find(node => node.label === 'dwd_sales · 当前模型')
  assert.ok(missingNode)
  assert.ok(selectedNode)
  assert.deepEqual(edgeDeclarations(graph).filter(edge => edge.source === missingNode.id), [
    {source: missingNode.id, operator: '-.->', target: selectedNode.id},
  ])
  assert.equal(graph.cycles.length, 0)
})

test('preserves API-only unresolved entries instead of swallowing them during deduplication', () => {
  const unresolved = {table: 'dwd_sales', source: 'legacy_orders', reason: 'unknown_source_table'}
  const graph = buildModelDependencyMermaid(dependencyResult(
    {name: 'dwd_sales', layer: 'DWD', source: null},
    {unresolved: [unresolved, {...unresolved}]},
  ))

  assert.deepEqual(graph.unresolved, [{table: 'dwd_sales', source: 'legacy_orders'}])
  assert.deepEqual(graph.modelEdges, [])
  assert.equal(nodeDeclarations(graph).length, 2)
  assert.equal(edgeDeclarations(graph).length, 1)
  assert.equal(edgeDeclarations(graph)[0].operator, '-.->')
  assert.match(graph.source, /dwd_sales <- legacy_orders/)
  assert.equal(graph.isolated, false)
})

test('does not promote API-reported unresolved sources into confirmed edges on a name match', () => {
  const graph = buildModelDependencyMermaid(dependencyResult(
    {name: 'dwd_orders', layer: 'DWD', source: 'orders'},
    {
      upstream: [{name: 'orders', layer: 'ODS'}],
      unresolved: [{table: 'dwd_orders', source: 'orders', reason: 'unknown_source_table'}],
    },
  ))

  assert.equal(graph.modelCount, 2)
  assert.deepEqual(graph.modelEdges, [])
  assert.deepEqual(graph.unresolved, [{table: 'dwd_orders', source: 'orders'}])
  assert.deepEqual(graph.cycles, [])
  assert.equal(edgeDeclarations(graph).length, 1)
  assert.equal(edgeDeclarations(graph)[0].operator, '-.->')
})

test('treats ODS sources as external even when their names also identify a model', () => {
  const graph = buildModelDependencyMermaid(dependencyResult(
    {name: 'ods_orders', layer: 'ODS', source: 'orders'},
    {downstream: [{name: 'orders', layer: 'DWD', source: 'ods_orders'}]},
  ))

  assert.equal(graph.modelCount, 2)
  assert.deepEqual(namedEdges(graph), [['ods_orders', 'orders']])
  assert.deepEqual(graph.cycles, [])
  assert.deepEqual(graph.unresolved, [])
  const nodes = nodeDeclarations(graph)
  const externalNode = nodes.find(node => node.label === 'orders · 外部源表')
  const odsNode = nodes.find(node => node.label === 'ods_orders · 当前模型')
  const modelNode = nodes.find(node => node.label === 'orders')
  assert.ok(externalNode)
  assert.ok(odsNode)
  assert.ok(modelNode)
  assert.notEqual(externalNode.id, modelNode.id)
  assert.ok(edgeDeclarations(graph).some(edge => edge.source === externalNode.id && edge.target === odsNode.id))
  assert.equal(edgeDeclarations(graph).some(edge => edge.source === modelNode.id && edge.target === odsNode.id), false)
})

test('generates deterministic Mermaid without mutating dependency API results', () => {
  const result = Object.freeze(dependencyResult(
    Object.freeze({name: 'dwd_sales', layer: 'DWD', source: 'ods_sales'}),
    {
      upstream: Object.freeze([Object.freeze({name: 'ods_sales', layer: 'ODS', source: 'sales'})]),
      downstream: Object.freeze([]),
      unresolved: Object.freeze([]),
    },
  ))
  const original = JSON.stringify(result)

  assert.deepEqual(buildModelDependencyMermaid(result), buildModelDependencyMermaid(result))
  assert.equal(JSON.stringify(result), original)
})
