export const DIALECTS = Object.freeze({sqlite: 'SQLite', postgresql: 'PostgreSQL', doris: 'Apache Doris', duckdb: 'DuckDB'})
export const LAYERS = ['SOURCE', 'ODS', 'DIM', 'DWD', 'DWS', 'ADS']
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024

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
  const walk = (from, to) => {
    const index = new Map()
    for (const edge of edges) {
      if (!index.has(edge[from])) index.set(edge[from], [])
      index.get(edge[from]).push(edge)
    }
    const fields = new Set(field ? [field] : [])
    const path = new Set()
    const queue = [...fields]
    for (let i = 0; i < queue.length; i++) {
      for (const edge of index.get(queue[i]) || []) {
        path.add(edge)
        if (!fields.has(edge[to])) {
          fields.add(edge[to])
          queue.push(edge[to])
        }
      }
    }
    return {fields, path}
  }
  const upstream = walk('target', 'source')
  const downstream = walk('source', 'target')
  return {
    upstream: [...upstream.fields].filter(f => f !== field),
    downstream: [...downstream.fields].filter(f => f !== field),
    fields: new Set([...upstream.fields, ...downstream.fields]),
    edges: new Set([...upstream.path, ...downstream.path]),
  }
}

export function traceTableImpact(blueprint, sourceName) {
  if (!sourceName || !Array.isArray(blueprint?.tables)) return []

  const tables = new Map()
  const dependencies = new Map()
  const keyOf = name => name.toLocaleLowerCase()
  for (const table of blueprint.tables) {
    if (typeof table?.name !== 'string') continue
    tables.set(keyOf(table.name), table)
    if (typeof table.source !== 'string') continue
    const source = keyOf(table.source)
    if (!dependencies.has(source)) dependencies.set(source, [])
    dependencies.get(source).push(table.name)
  }

  const start = keyOf(sourceName)
  const distances = new Map([[start, 0]])
  const paths = new Map([[start, [sourceName]]])
  const queue = [start]
  for (let index = 0; index < queue.length; index++) {
    const current = queue[index]
    for (const dependent of dependencies.get(current) || []) {
      const key = keyOf(dependent)
      if (distances.has(key)) continue
      distances.set(key, distances.get(current) + 1)
      paths.set(key, [...paths.get(current), dependent])
      queue.push(key)
    }
  }

  return [...distances]
    .filter(([key, distance]) => distance > 0 && tables.has(key))
    .map(([key, distance]) => ({table: tables.get(key), distance, path: paths.get(key)}))
    .sort((left, right) => left.distance - right.distance || left.table.name.localeCompare(right.table.name))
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
