import test from 'node:test'
import assert from 'node:assert/strict'
import {
  DIALECTS, LAYERS, MAX_UPLOAD_BYTES, csvFiles, importPayload, parseBlueprint,
  traceField, findUniqueSavedLineageMatch, layoutGraph, studioRequest, makeLineageNodes,
  fieldContractValue, filterFieldContracts, formatFieldContractMarkdown, formatFieldContractCsv,
} from '../src/utils/studio.js'

const csv = (name, size = 12, content = 'id,value\n1,a\n') => ({
  name, size, arrayBuffer: async () => new TextEncoder().encode(content).buffer,
})
const blueprint = {
  tables: [{name: 'dwd_orders', layer: 'DWD', source: 'orders', columns: [{name: 'id', type: 'INTEGER'}]}],
  relationships: [],
}

test('defines all four SQL dialects', () => {
  assert.deepEqual(Object.keys(DIALECTS), ['sqlite', 'postgresql', 'doris', 'duckdb'])
})
test('provides the six standard modeling layers', () => assert.deepEqual(LAYERS, ['SOURCE', 'ODS', 'DIM', 'DWD', 'DWS', 'ADS']))
test('sets a 10 MiB per-file import bound', () => assert.equal(MAX_UPLOAD_BYTES, 10 * 1024 * 1024))
test('filters field contracts by addition, removal, and changed property', () => {
  const contracts = [
    {field: 'new_field', change: 'added', change_types: ['added']},
    {field: 'old_field', change: 'removed', change_types: ['removed']},
    {field: 'type_field', change: 'modified', change_types: ['type']},
    {field: 'nullable_field', change: 'modified', change_types: ['nullable']},
    {field: 'source_field', change: 'modified', change_types: ['source']},
  ]
  assert.deepEqual(filterFieldContracts(contracts, 'added'), [contracts[0]])
  assert.deepEqual(filterFieldContracts(contracts, 'removed'), [contracts[1]])
  assert.deepEqual(filterFieldContracts(contracts, 'type'), [contracts[2]])
  assert.deepEqual(filterFieldContracts(contracts, 'nullability'), [contracts[3]])
  assert.deepEqual(filterFieldContracts(contracts, 'source'), [contracts[4]])
  assert.deepEqual(filterFieldContracts(contracts), contracts)
})
test('renders nested field contract metadata as readable JSON', () => {
  assert.equal(fieldContractValue({source: {table: 'orders', expression: 'SUM(amount)'}}, 'source'), '{"table":"orders","expression":"SUM(amount)"}')
})
test('formats Markdown reports with model/version metadata and escaped cells', () => {
  const report = formatFieldContractMarkdown({
    modelName: 'dwd_orders',
    beforeVersion: {id: 4, label: '版本 4'},
    afterVersion: {id: 5, label: '版本 5'},
    rows: [{
      table: 'dwd_orders', field: 'gross|amount', change: 'modified', change_types: ['type'],
      before: {type: 'INTEGER'}, after: {type: 'DECIMAL(10,2)'},
    }],
  })
  assert.match(report, /模型名称：dwd_orders/)
  assert.match(report, /变更前版本：版本 4（ID：4）/)
  assert.match(report, /变更后版本：版本 5（ID：5）/)
  assert.match(report, /\| dwd_orders \| gross\\\|amount \| 修改 \| 类型 \|/)
})
test('formats CSV reports with model/version metadata and escaped values', () => {
  const report = formatFieldContractCsv({
    modelName: 'dwd_orders,dim_users',
    beforeVersion: {id: 1, label: 'old "stable"'},
    afterVersion: {id: 2, label: 'new'},
    rows: [{
      table: 'dwd_orders', field: 'gross,"total"', change: 'modified', change_types: ['type'],
      before: {type: 'TEXT'}, after: {type: 'VARCHAR'},
    }],
  })
  assert.match(report, /"dwd_orders,dim_users","old ""stable""","1","new","2"/)
  assert.match(report, /"dwd_orders","gross,""total""","修改","类型","TEXT"/)
})
test('keeps model and version metadata in empty field contract reports', () => {
  const report = formatFieldContractMarkdown({
    modelName: 'dwd_orders、dim_users',
    beforeVersion: {id: 1, label: '版本 1'},
    afterVersion: {id: 2, label: '版本 2'},
    rows: [],
  })
  assert.match(report, /模型名称：dwd_orders、dim_users/)
  assert.match(report, /变更前版本：版本 1（ID：1）/)
  assert.match(report, /变更后版本：版本 2（ID：2）/)
  assert.match(report, /字段契约差异：0 项/)
})
test('accepts multiple safe CSV tables', () => assert.equal(csvFiles([csv('orders.csv'), csv('users.csv')]).length, 2))
test('rejects an empty CSV selection', () => assert.throws(() => csvFiles([]), /至少一份/))
test('rejects unsafe file names', () => assert.throws(() => csvFiles([csv('../secret.csv')]), /文件名/))
test('rejects duplicate table names independent of case', () => assert.throws(() => csvFiles([csv('Orders.csv'), csv('orders.csv')]), /重复/))
test('rejects aggregate CSV size above limit', () => assert.throws(() => csvFiles([csv('a.csv', MAX_UPLOAD_BYTES), csv('b.csv', 1)]), /10 MiB/))
test('imports CSV files as named table strings', async () => {
  assert.deepEqual(await importPayload([csv('orders.csv', 12, 'id\n3')], 'csv'), {tables: {orders: 'id\n3'}})
})
test('rejects invalid UTF-8 CSV', async () => {
  const bad = {name: 'bad.csv', size: 1, arrayBuffer: async () => new Uint8Array([255]).buffer}
  await assert.rejects(importPayload([bad], 'csv'))
})
test('rejects malformed blueprints', () => assert.throws(() => parseBlueprint('{}'), /蓝图/))
test('rejects empty model table lists', () => assert.throws(() => parseBlueprint('{"tables":[],"relationships":[]}'), /蓝图/))
test('rejects invalid model layer', () => assert.throws(() => parseBlueprint(JSON.stringify({tables: [{...blueprint.tables[0], layer: 'RAW'}], relationships: []})), /有效层级/))
test('rejects missing model columns', () => assert.throws(() => parseBlueprint(JSON.stringify({tables: [{name:'x',layer:'DIM'}],relationships:[]})), /columns/))
test('rejects duplicate model table names case-insensitively', () => assert.throws(() => parseBlueprint(JSON.stringify({tables: [{...blueprint.tables[0]}, {...blueprint.tables[0], name:'DWD_ORDERS'}], relationships: []})), /重复/))
test('accepts well-shaped blueprint tables', () => assert.equal(parseBlueprint(JSON.stringify(blueprint)).tables[0].name, 'dwd_orders'))

const edges = [
  {source: 'ods.orders.id', target: 'dwd.orders.id', formula: 'identity'},
  {source: 'dwd.orders.id', target: 'ads.daily.order_id', formula: 'group'},
  {source: 'ods.users.id', target: 'dwd.users.id'},
  {source: 'dwd.users.id', target: 'ads.daily.user_id'},
]
test('traces ancestors from a selected metric', () => assert.ok(traceField(edges, 'ads.daily.order_id').upstream.includes('ods.orders.id')))
test('traces descendants from an origin field', () => assert.ok(traceField(edges, 'ods.orders.id').downstream.includes('ads.daily.order_id')))
test('does not mark unrelated sibling branches as impacts', () => {
  const result = traceField(edges, 'ads.daily.order_id')
  assert.ok(!result.fields.has('ods.users.id'))
})
test('returns selected field even when no lineage edge exists', () => assert.equal(traceField([], 'unknown').fields.has('unknown'), true))
test('preserves calculation formulas on lineage edges', () => assert.equal(traceField(edges, 'ads.daily.order_id').edges.has(edges[1]), true))
test('explains resolved upstream fields with their model and expression', () => {
  const result = traceField(edges, 'ads.daily.order_id')
  const source = result.upstreamSources.find(item => item.source === 'ods.orders.id')
  assert.deepEqual(source, {
    source: 'ods.orders.id', target: 'dwd.orders.id', model: 'ods.orders', field: 'id',
    resolved: true, expression: 'identity',
  })
})
test('preserves unqualified upstream references as unresolved sources', () => {
  const result = traceField([{source: 'amount', target: 'dws.sales.total'}], 'dws.sales.total')
  assert.deepEqual(result.upstreamSources, [{
    source: 'amount', target: 'dws.sales.total', model: '', field: 'amount',
    resolved: false, expression: undefined,
  }])
})
test('matches a saved graph by the complete source field ID', () => {
  const detail = {version: {id: 'v1'}, blueprint, lineage: [{source: 'ods.orders.id', target: 'dwd_orders.id'}]}
  assert.equal(findUniqueSavedLineageMatch('ods.orders.id', [detail]), detail)
  assert.equal(findUniqueSavedLineageMatch('orders.id', [detail]), null)
})
test('does not navigate to missing, ambiguous, or unverifiable saved graphs', () => {
  const first = {version: {id: 'v1'}, blueprint, lineage: [{source: 'ods.orders.id', target: 'dwd_orders.id'}]}
  const second = {version: {id: 'v2'}, blueprint, lineage: [{source: 'ods.orders.id', target: 'dim.orders.id'}]}
  assert.equal(findUniqueSavedLineageMatch('not.present', [first]), null)
  assert.equal(findUniqueSavedLineageMatch('ods.orders.id', [first, second]), null)
  assert.equal(findUniqueSavedLineageMatch('ods.orders.id', [first, {...second, lineage: undefined}]), null)
})
test('lays out nodes by the requested layer columns', () => {
  const graph = layoutGraph([{id:'a',layer:'ODS'}, {id:'b',layer:'ADS'}], [{source:'a',target:'b'}], ['ODS','ADS'])
  assert.equal(graph.points[0].x, 16)
  assert.equal(graph.points[1].x, 248)
})
test('omits edges referencing absent graph nodes', () => assert.equal(layoutGraph([], [{source:'x',target:'y'}], ['ODS']).links.length, 0))
test('returns stable directed SVG paths', () => assert.match(layoutGraph([{id:'a',layer:'ODS'},{id:'b',layer:'ADS'}],[{source:'a',target:'b'}],['ODS','ADS']).links[0].path, /^M 220 63 C/))
test('maps source and modeled fields into lineage layers', () => {
  const nodes = makeLineageNodes([{source:'orders.id',target:'dwd_orders.id'}], [{name:'dwd_orders',layer:'DWD',columns:[{name:'id'}]}])
  assert.equal(nodes.find(node => node.id === 'orders.id').layer, 'SOURCE')
  assert.equal(nodes.find(node => node.id === 'dwd_orders.id').layer, 'DWD')
})
test('calls compile with JSON and returns parsed response', async () => {
  let call
  const value = await studioRequest('compile', {tables: {x: 'a'}}, async (...args) => {
    call = args
    return {ok: true, json: async () => ({sql: {sqlite: 'select 1'}})}
  })
  assert.equal(call[0], '/api/demo/v2/compile')
  assert.equal(JSON.parse(call[1].body).tables.x, 'a')
  assert.equal(value.sql.sqlite, 'select 1')
})
test('surfaces server validation details', async () => {
  await assert.rejects(studioRequest('profile', {}, async () => ({ok:false,status:422,json:async()=>({detail:'bad CSV'})})), /bad CSV/)
})
test('handles a non-JSON server response', async () => {
  await assert.rejects(studioRequest('profile', {}, async () => ({ok:false,status:502,json:async()=>{throw Error()}})), /HTTP 502/)
})
test('rejects successful responses without a JSON object', async () => {
  await assert.rejects(studioRequest('profile', {}, async () => ({ok:true,json:async()=>null})), /无法使用/)
})
test('accepts a SQLite header and emits base64 database content', async () => {
  const bytes = new Uint8Array(24)
  bytes.set(new TextEncoder().encode('SQLite format 3\0'))
  const result = await importPayload([{name:'warehouse.db',size:24,arrayBuffer:async()=>bytes.buffer}], 'sqlite')
  assert.equal(atob(result.sqlite_base64).slice(0,16), 'SQLite format 3\0')
})
test('rejects invalid SQLite file headers', async () => {
  await assert.rejects(importPayload([csv('warehouse.db', 4)], 'sqlite'), /文件头/)
})
test('rejects multiple SQLite files', async () => {
  await assert.rejects(importPayload([csv('a.db'),csv('b.db')], 'sqlite'), /一份/)
})
