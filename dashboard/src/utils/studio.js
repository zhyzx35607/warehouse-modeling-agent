export const DIALECTS = Object.freeze({sqlite: 'SQLite', postgresql: 'PostgreSQL', doris: 'Apache Doris', duckdb: 'DuckDB'})
export const LAYERS = ['SOURCE', 'ODS', 'DIM', 'DWD', 'DWS', 'ADS']
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024

const FIELD_CONTRACT_CHANGE_LABELS = Object.freeze({
  added: '新增', add: '新增', removed: '删除', remove: '删除', modified: '修改',
  type: '类型', nullable: '可空性', nullability: '可空性', description: '描述', source: '来源',
})

export function fieldContractChangeLabel(change) {
  return FIELD_CONTRACT_CHANGE_LABELS[change] || change || '未知'
}

export function fieldContractChangeTypes(row) {
  if (!Array.isArray(row?.change_types)) return []
  return row.change_types.map(change => fieldContractChangeLabel(change))
}

export function fieldContractValue(side, property) {
  const value = side?.[property]
  if (property === 'nullable' && typeof value === 'boolean') return value ? '是' : '否'
  if (value === undefined || value === null || value === '') return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

export function filterFieldContracts(rows, filter = 'all') {
  const contracts = Array.isArray(rows) ? rows : []
  if (filter === 'all') return contracts
  if (filter === 'added' || filter === 'add') return contracts.filter(row => ['added', 'add'].includes(row?.change))
  if (filter === 'removed' || filter === 'remove') return contracts.filter(row => ['removed', 'remove'].includes(row?.change))
  const changeType = ({type: 'type', nullability: 'nullability', nullable: 'nullability', description: 'description', source: 'source'})[filter]
  if (!changeType) return contracts
  return contracts.filter(row => Array.isArray(row?.change_types) && row.change_types.some(change =>
    change === changeType || (changeType === 'nullability' && change === 'nullable')))
}

function fieldContractReportVersion(version) {
  if (!version || typeof version !== 'object') return {label: String(version ?? '—'), id: '—'}
  const id = version.id === undefined || version.id === null ? '—' : String(version.id)
  return {label: String(version.label || version.name || `版本 ${id}`), id}
}

function fieldContractReportModelName(rows, relationships, modelName) {
  if (modelName) return String(modelName)
  const names = [...new Set([
    ...(Array.isArray(rows) ? rows : []).map(row => row?.table),
    ...(Array.isArray(relationships) ? relationships : []).flatMap(row => [row?.source_table, row?.target_table]),
  ].filter(name => typeof name === 'string' && name))].sort((left, right) => left.localeCompare(right))
  return names.join('、') || '—'
}

function fieldContractMarkdownCell(value) {
  return String(value ?? '—').replace(/\\/g, '\\\\').replace(/\|/g, '\\|').replace(/\r?\n/g, '<br>')
}

function fieldContractReportRows(rows) {
  return (Array.isArray(rows) ? rows : []).map(row => ({
    table: row?.table || '—',
    field: row?.field || '—',
    change: fieldContractChangeLabel(row?.change),
    changeTypes: fieldContractChangeTypes(row).join('、') || '—',
    beforeType: fieldContractValue(row?.before, 'type'),
    beforeNullable: fieldContractValue(row?.before, 'nullable'),
    beforeDescription: fieldContractValue(row?.before, 'description'),
    beforeSource: fieldContractValue(row?.before, 'source'),
    afterType: fieldContractValue(row?.after, 'type'),
    afterNullable: fieldContractValue(row?.after, 'nullable'),
    afterDescription: fieldContractValue(row?.after, 'description'),
    afterSource: fieldContractValue(row?.after, 'source'),
  }))
}

function reportJsonValue(value) {
  if (value === undefined || value === null || value === '') return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function relationshipIdentity(value) {
  if (!value || typeof value !== 'object') return null
  const first = (...keys) => keys.map(key => value[key]).find(item => item !== undefined && item !== null)
  const columns = value => Array.isArray(value) ? value : value === undefined || value === null || value === '' ? [] : [value]
  return {
    name: first('name'),
    sourceTable: first('source_table', 'from_table', 'source', 'from', 'sourceTable'),
    sourceColumns: columns(first('source_columns', 'source_column', 'from_columns', 'from_column', 'sourceColumns')),
    targetTable: first('target_table', 'to_table', 'target', 'to', 'targetTable'),
    targetColumns: columns(first('target_columns', 'target_column', 'to_columns', 'to_column', 'targetColumns')),
  }
}

function relationshipEndpoint(value, fallback) {
  const identity = relationshipIdentity(value) || fallback
  if (!identity) return '—'
  const endpoint = (table, columns) => [table, (columns || []).join(', ')].filter(Boolean).join('.') || '—'
  return `${endpoint(identity.sourceTable, identity.sourceColumns)} → ${endpoint(identity.targetTable, identity.targetColumns)}`
}

function relationshipReportRows(relationships) {
  return (Array.isArray(relationships) ? relationships : []).map(row => {
    const beforeIdentity = relationshipIdentity(row?.before_identity) || relationshipIdentity(row?.before)
    const afterIdentity = relationshipIdentity(row?.after_identity) || relationshipIdentity(row?.after)
    const identity = relationshipIdentity(row)
    const name = afterIdentity?.name ?? beforeIdentity?.name ?? identity?.name
    const before = row?.before ?? null
    const after = row?.after ?? null
    const fallback = identity || afterIdentity || beforeIdentity
    const changedProperties = Array.isArray(row?.changed_properties) ? row.changed_properties.join('、') : ''
    return {
      name: reportJsonValue(name),
      change: fieldContractChangeLabel(row?.change),
      changedProperties: changedProperties || '—',
      beforeEndpoint: before === null ? '—' : relationshipEndpoint(beforeIdentity || before || fallback, fallback),
      afterEndpoint: after === null ? '—' : relationshipEndpoint(afterIdentity || after || fallback, fallback),
      beforeSnapshot: reportJsonValue(before),
      afterSnapshot: reportJsonValue(after),
    }
  })
}

export function formatFieldContractMarkdown({rows = [], relationships = [], modelName, beforeVersion, afterVersion} = {}) {
  const left = fieldContractReportVersion(beforeVersion)
  const right = fieldContractReportVersion(afterVersion)
  const reportRows = fieldContractReportRows(rows)
  const relationRows = relationshipReportRows(relationships)
  const name = fieldContractReportModelName(rows, relationships, modelName)
  const headers = ['模型/表', '字段', '变更', '变更内容', '变更前类型', '变更前可空', '变更前描述', '变更前来源', '变更后类型', '变更后可空', '变更后描述', '变更后来源']
  const relationshipHeaders = ['关系名称', '变更', '变更属性', '变更前端点', '变更后端点', '变更前关系快照', '变更后关系快照']
  return [
    '# 模型结构差异报告',
    '',
    `- 模型名称：${fieldContractMarkdownCell(name)}`,
    `- 变更前版本：${fieldContractMarkdownCell(left.label)}（ID：${fieldContractMarkdownCell(left.id)}）`,
    `- 变更后版本：${fieldContractMarkdownCell(right.label)}（ID：${fieldContractMarkdownCell(right.id)}）`,
    `- 字段契约差异：${reportRows.length} 项`,
    `- 关系差异：${relationRows.length} 项`,
    '',
    '## 字段契约差异',
    '',
    `| ${headers.join(' | ')} |`,
    `| ${headers.map(() => '---').join(' | ')} |`,
    ...reportRows.map(row => `| ${[
      row.table, row.field, row.change, row.changeTypes,
      row.beforeType, row.beforeNullable, row.beforeDescription, row.beforeSource,
      row.afterType, row.afterNullable, row.afterDescription, row.afterSource,
    ].map(fieldContractMarkdownCell).join(' | ')} |`),
    '',
    '## 关系差异',
    '',
    `| ${relationshipHeaders.join(' | ')} |`,
    `| ${relationshipHeaders.map(() => '---').join(' | ')} |`,
    ...relationRows.map(row => `| ${[
      row.name, row.change, row.changedProperties, row.beforeEndpoint, row.afterEndpoint,
      row.beforeSnapshot, row.afterSnapshot,
    ].map(fieldContractMarkdownCell).join(' | ')} |`),
    '',
  ].join('\n')
}

export function formatFieldContractCsv({rows = [], relationships = [], modelName, beforeVersion, afterVersion} = {}) {
  const left = fieldContractReportVersion(beforeVersion)
  const right = fieldContractReportVersion(afterVersion)
  const name = fieldContractReportModelName(rows, relationships, modelName)
  const headers = [
    '模型名称', '变更前版本标签', '变更前版本ID', '变更后版本标签', '变更后版本ID',
    '类型', '模型/表', '字段', '关系名称', '变更', '变更内容',
    '变更前类型', '变更前可空', '变更前描述', '变更前来源',
    '变更后类型', '变更后可空', '变更后描述', '变更后来源',
    '变更前端点', '变更后端点', '变更前关系快照', '变更后关系快照',
  ]
  const reportRows = fieldContractReportRows(rows)
  const relationRows = relationshipReportRows(relationships)
  const records = [
    ...reportRows.map(row => [
    name, left.label, left.id, right.label, right.id,
    '字段', row.table, row.field, '', row.change, row.changeTypes,
    row.beforeType, row.beforeNullable, row.beforeDescription, row.beforeSource,
    row.afterType, row.afterNullable, row.afterDescription, row.afterSource,
    '', '', '', '',
    ]),
    ...relationRows.map(row => [
      name, left.label, left.id, right.label, right.id,
      '关系', '', '', row.name, row.change, row.changedProperties,
      '', '', '', '', '', '', '', '',
      row.beforeEndpoint, row.afterEndpoint, row.beforeSnapshot, row.afterSnapshot,
    ]),
  ]
  if (!records.length) records.push([name, left.label, left.id, right.label, right.id, ...Array(headers.length - 5).fill('')])
  const escape = value => `"${String(value ?? '').replace(/"/g, '""')}"`
  return [headers, ...records].map(record => record.map(escape).join(',')).join('\r\n') + '\r\n'
}

export function csvFiles(files) {
  const entries = [...files]
  if (!entries.length) throw new Error('请选择至少一份 CSV')
  if (entries.some(file => !/^[A-Za-z_][A-Za-z0-9_]*\.csv$/i.test(file.name))) {
    throw new Error('CSV 文件名请使用英文字母、数字和下划线，并以字母或下划线开头')
  }
  const stems = entries.map(file => file.name.slice(0, -4))
  if (new Set(stems.map(name => name.toLowerCase())).size !== stems.length) throw new Error('表名不能重复')
  if (entries.reduce((total, file) => total + file.size, 0) > MAX_UPLOAD_BYTES) {
    throw new Error('文件总大小不能超过 10 MiB')
  }
  return entries.map((file, i) => [stems[i], file])
}

export async function importPayload(files, mode) {
  if (mode === 'sqlite') {
    const [file] = files
    if (files.length !== 1 || file.size > MAX_UPLOAD_BYTES || !/\.(db|sqlite|sqlite3)$/i.test(file.name)) throw new Error('请选择一份不超过 10 MiB 的 SQLite 数据库')
    const bytes = new Uint8Array(await file.arrayBuffer())
    const signature = new TextDecoder().decode(bytes.subarray(0, 16))
    if (signature !== 'SQLite format 3\0') throw new Error('文件没有有效的 SQLite 文件头')
    let binary = ''
    for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192))
    return {sqlite_base64: btoa(binary)}
  }
  const decode = new TextDecoder('utf-8', {fatal: true})
  const tables = await Promise.all(csvFiles(files).map(async ([name, file]) => [name, decode.decode(await file.arrayBuffer())]))
  return {tables: Object.fromEntries(tables)}
}

export function parseBlueprint(text) {
  const value = JSON.parse(text)
  if (!value || !Array.isArray(value.tables) || !value.tables.length || !Array.isArray(value.relationships)) {
    throw new Error('蓝图应包含至少一张模型表和 relationships 数组')
  }
  const seen = new Set()
  for (const table of value.tables) {
    if (!table || typeof table.name !== 'string' || !table.name.trim() || !LAYERS.slice(1).includes(table.layer) || !Array.isArray(table.columns)) {
      throw new Error('每张模型表必须有名称、有效层级和 columns 数组')
    }
    const name = table.name.toLowerCase()
    if (seen.has(name)) throw new Error(`模型表名重复：${table.name}`)
    seen.add(name)
  }
  return value
}

// Walk ancestors and descendants separately: siblings sharing a source are not affected by a target.
export function traceField(edges, field) {
  const walk = (from, to, reverse) => {
    const index = new Map()
    for (const edge of edges) {
      if (!index.has(edge[from])) index.set(edge[from], [])
      index.get(edge[from]).push(edge)
    }
    for (const adjacent of index.values()) {
      adjacent.sort((left, right) => {
        const leftKey = `${left.source}\u0000${left.target}\u0000${left.formula ?? ''}`
        const rightKey = `${right.source}\u0000${right.target}\u0000${right.formula ?? ''}`
        return leftKey < rightKey ? -1 : leftKey > rightKey ? 1 : 0
      })
    }
    const fields = new Set(field ? [field] : [])
    const path = new Set()
    const previous = new Map()
    const queue = [...fields]
    for (let fieldIndex = 0; fieldIndex < queue.length; fieldIndex++) {
      const current = queue[fieldIndex]
      for (const edge of index.get(current) || []) {
        path.add(edge)
        const next = edge[to]
        if (fields.has(next)) continue
        fields.add(next)
        previous.set(next, {field: current, edge})
        queue.push(next)
      }
    }
    const paths = []
    for (const terminal of fields) {
      if ((index.get(terminal) || []).length) continue
      const pathFields = [terminal]
      const pathEdges = []
      let current = terminal
      while (current !== field) {
        const step = previous.get(current)
        if (!step) break
        pathEdges.push(step.edge)
        pathFields.push(step.field)
        current = step.field
      }
      if (current !== field || !pathEdges.length) continue
      if (!reverse) {
        pathFields.reverse()
        pathEdges.reverse()
      }
      paths.push({fields: pathFields, edges: pathEdges})
    }
    paths.sort((left, right) => {
      const leftKey = JSON.stringify(left.fields)
      const rightKey = JSON.stringify(right.fields)
      return leftKey < rightKey ? -1 : leftKey > rightKey ? 1 : 0
    })
    return {fields, path, paths}
  }
  const upstream = walk('target', 'source', true)
  const downstream = walk('source', 'target', false)
  const upstreamSources = [...upstream.path].map(edge => {
    const separator = edge.source.lastIndexOf('.')
    return {
      source: edge.source,
      target: edge.target,
      model: separator > 0 ? edge.source.slice(0, separator) : '',
      field: separator > 0 ? edge.source.slice(separator + 1) : edge.source,
      resolved: separator > 0 && separator < edge.source.length - 1,
      expression: edge.formula,
    }
  })
  return {
    upstream: [...upstream.fields].filter(f => f !== field),
    downstream: [...downstream.fields].filter(f => f !== field),
    upstreamSources,
    upstreamPaths: upstream.paths,
    downstreamPaths: downstream.paths,
    fields: new Set([...upstream.fields, ...downstream.fields]),
    edges: new Set([...upstream.path, ...downstream.path]),
  }
}

export function findUniqueSavedLineageMatch(sourceField, details) {
  if (typeof sourceField !== 'string' || !sourceField || !Array.isArray(details)) return null
  const matches = []
  for (const detail of details) {
    if (!detail || typeof detail !== 'object' || !detail.version || detail.version.id === undefined
      || !detail.blueprint || !Array.isArray(detail.blueprint.tables) || !Array.isArray(detail.lineage)
      || detail.lineage.some(edge => !edge || typeof edge.source !== 'string' || typeof edge.target !== 'string')) {
      return null
    }
    if (detail.lineage.some(edge => edge.source === sourceField || edge.target === sourceField)) matches.push(detail)
  }
  return matches.length === 1 ? matches[0] : null
}

export function layoutGraph(nodes, edges, layers) {
  const grouped = new Map(layers.map(layer => [layer, []]))
  const points = new Map()
  for (const node of nodes) if (grouped.has(node.layer)) grouped.get(node.layer).push(node)
  layers.forEach((layer, col) => grouped.get(layer).forEach((node, row) => {
    points.set(node.id, {...node, x: 16 + 232 * col, y: 48 + 42 * row})
  }))
  const links = edges.flatMap(edge => {
    const a = points.get(edge.source), b = points.get(edge.target)
    if (!a || !b) return []
    const forward = a.x < b.x
    const x1 = a.x + (forward ? 204 : 0), x2 = b.x + (forward ? 0 : 204)
    const y1 = a.y + 15, y2 = b.y + 15
    const middle = (x1 + x2) / 2
    const path = a.x === b.x
      ? `M ${a.x} ${y1} C 3 ${y1}, 3 ${y2}, ${b.x} ${y2}`
      : `M ${x1} ${y1} C ${middle} ${y1}, ${middle} ${y2}, ${x2} ${y2}`
    return [{edge, path}]
  })
  return {
    points: [...points.values()], links,
    width: layers.length * 232,
    height: Math.max(115, ...[...grouped.values()].map(group => 62 + 42 * group.length)),
  }
}

export async function studioRequest(action, payload, fetcher = fetch) {
  const method = action === 'lineage' ? 'GET' : 'POST'
  const response = await fetcher('/api/demo/v2/' + action, method === 'GET' ? undefined : {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
  })
  const value = await response.json().catch(() => null)
  if (!response.ok) throw new Error(value?.detail || `操作失败（HTTP ${response.status}）`)
  if (!value || typeof value !== 'object') throw new Error('服务器返回了无法使用的数据')
  return value
}

export function makeLineageNodes(edges, tables = []) {
  const known = new Map(tables.map(table => [table.name, table.layer]))
  const fields = new Set(edges.flatMap(edge => [edge.source, edge.target]))
  for (const table of tables) for (const column of table.columns) fields.add(table.name + '.' + column.name)
  return [...fields].map(id => {
    const table = id.slice(0, id.lastIndexOf('.'))
    const prefix = table.split('_', 1)[0].toUpperCase()
    const index = id.lastIndexOf('.')
    return {id, label: index < 0 ? id : id.slice(index + 1), layer: known.get(table) || (LAYERS.includes(prefix) ? prefix : 'SOURCE')}
  })
}
