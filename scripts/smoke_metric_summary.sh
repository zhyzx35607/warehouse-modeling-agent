#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  printf '%s\n' \
    '用法：bash scripts/smoke_metric_summary.sh' \
    '真实页面验收：上传 CSV、关联明细、地区金额汇总、保存并应用华东筛选、下载与执行 SQL、回归明细及字段字典。' \
    '要求 Python 3.11+、Node.js、npm 和已缓存的 Playwright Chromium；绝不下载或安装浏览器。' \
    '临时源码、虚拟环境、依赖缓存、服务数据均置于 ${TMPDIR:-/tmp}，退出时清理；日志、截图及对账产物保留。' \
    '可设置 PLAYWRIGHT_BROWSERS_PATH 指向已有浏览器缓存。'
  exit 0
fi
if [[ "$#" -ne 0 ]]; then
  printf '不支持的参数；请运行 --help 查看用法。\n' >&2
  exit 2
fi

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TMP_ROOT=${TMPDIR:-/tmp}
mkdir -p "$TMP_ROOT"
TMP_ROOT=$(cd "$TMP_ROOT" && pwd)
ARTIFACT_DIR=$(mktemp -d "$TMP_ROOT/metric-summary-artifacts.XXXXXX")
WORK_DIR=$(mktemp -d "$TMP_ROOT/metric-summary-work.XXXXXX")
SOURCE_DIR="$WORK_DIR/repo"
SERVICE_LOG="$ARTIFACT_DIR/server.log"
SERVICE_PID=

cleanup() {
  local exit_code=$?
  trap - EXIT
  if [[ -n "$SERVICE_PID" ]]; then
    kill "$SERVICE_PID" 2>/dev/null || true
    wait "$SERVICE_PID" 2>/dev/null || true
  fi
  rm -rf "$WORK_DIR"
  if [[ "$exit_code" -eq 0 ]]; then
    printf '\n指标汇总冒烟通过，产物保留于：%s\n' "$ARTIFACT_DIR"
  else
    printf '\n指标汇总冒烟失败，诊断产物保留于：%s\n' "$ARTIFACT_DIR" >&2
    if [[ -s "$SERVICE_LOG" ]]; then
      tail -n 30 "$SERVICE_LOG" >&2
    fi
  fi
  exit "$exit_code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for command in python3 node npm tar; do
  if ! command -v "$command" >/dev/null 2>&1; then
    printf '缺少必需命令：%s\n' "$command" >&2
    exit 1
  fi
done
python3 -c 'import sys; assert sys.version_info >= (3, 11), "需要 Python 3.11+"'

export PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-"$HOME/.cache/ms-playwright"}
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
if ! compgen -G "$PLAYWRIGHT_BROWSERS_PATH/chromium-*" >/dev/null; then
  printf '找不到已缓存的 Playwright Chromium：%s；本脚本禁止安装浏览器。\n' "$PLAYWRIGHT_BROWSERS_PATH" >&2
  exit 1
fi

mkdir -p "$SOURCE_DIR" "$WORK_DIR/tmp" "$WORK_DIR/cache" "$WORK_DIR/pip-cache" "$WORK_DIR/npm-cache"
export TMPDIR="$WORK_DIR/tmp"
export XDG_CACHE_HOME="$WORK_DIR/cache"
export PIP_CACHE_DIR="$WORK_DIR/pip-cache"
export npm_config_cache="$WORK_DIR/npm-cache"
export PYTHONPYCACHEPREFIX="$WORK_DIR/pycache"
export PYTHONDONTWRITEBYTECODE=1
export PIP_DISABLE_PIP_VERSION_CHECK=1

printf '准备临时源码及隔离依赖；诊断目录：%s\n' "$ARTIFACT_DIR"
tar -C "$ROOT" --exclude=.git --exclude=node_modules --exclude=dist \
  --exclude='.venv*' --exclude=venv --exclude=.demo-data --exclude=.env \
  --exclude=__pycache__ --exclude='*.egg-info' --exclude=.pytest_cache \
  --exclude=.ruff_cache --exclude=.cache --exclude=.coverage -cf - . \
  | tar -C "$SOURCE_DIR" -xf -

python3 -m venv "$WORK_DIR/venv" >"$ARTIFACT_DIR/python-install.log" 2>&1
PYTHON="$WORK_DIR/venv/bin/python"
if ! "$PYTHON" -m pip install -e "$SOURCE_DIR[dev]" >>"$ARTIFACT_DIR/python-install.log" 2>&1; then
  tail -n 50 "$ARTIFACT_DIR/python-install.log" >&2
  exit 1
fi

if [[ -x "$ROOT/dashboard/node_modules/.bin/vite" && -d "$ROOT/dashboard/node_modules/playwright" ]]; then
  ln -s "$ROOT/dashboard/node_modules" "$SOURCE_DIR/dashboard/node_modules"
  printf '复用现有前端依赖；不安装浏览器。\n' >"$ARTIFACT_DIR/npm-install.log"
else
  printf '安装临时前端依赖（禁用安装脚本和浏览器下载）……\n'
  if ! (cd "$SOURCE_DIR/dashboard" && npm ci --ignore-scripts --include=optional) \
    >"$ARTIFACT_DIR/npm-install.log" 2>&1; then
    tail -n 50 "$ARTIFACT_DIR/npm-install.log" >&2
    exit 1
  fi
fi

printf '在临时源码中构建看板……\n'
if ! (cd "$SOURCE_DIR/dashboard" && NODE_OPTIONS=--max-old-space-size=2048 npm run build) \
  >"$ARTIFACT_DIR/build.log" 2>&1; then
  tail -n 50 "$ARTIFACT_DIR/build.log" >&2
  exit 1
fi

cat >"$ARTIFACT_DIR/orders.csv" <<'CSV'
订单号,地区,金额
1,华东,100
2,华东,50
3,华南,80
CSV
cat >"$ARTIFACT_DIR/customers.csv" <<'CSV'
订单号,客户
1,客户甲
2,客户乙
3,客户丙
CSV

printf '启动临时本地服务……\n'
(
  cd "$SOURCE_DIR"
  exec env WAREHOUSE_STUDIO_DATA="$WORK_DIR/service-data" PYTHONPATH="$SOURCE_DIR" \
    "$PYTHON" -m warehouse_demo --serve --host 127.0.0.1 --port 0
) >"$SERVICE_LOG" 2>&1 &
SERVICE_PID=$!

BASE_URL=
for attempt in $(seq 1 120); do
  if ! kill -0 "$SERVICE_PID" 2>/dev/null; then
    printf '本地服务启动失败。\n' >&2
    exit 1
  fi
  PORT=$(sed -nE 's/.*http:\/\/127\.0\.0\.1:([0-9]+)\/demo.*/\1/p' "$SERVICE_LOG" | head -n 1)
  if [[ -n "$PORT" ]] && "$PYTHON" - "$PORT" <<'PY'
import sys
from urllib.request import urlopen

try:
    with urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=1) as response:
        raise SystemExit(0 if response.status == 200 else 1)
except Exception:
    raise SystemExit(1)
PY
  then
    BASE_URL="http://127.0.0.1:$PORT"
    break
  fi
  sleep 0.25
done
if [[ -z "$BASE_URL" ]]; then
  printf '本地服务未能在限定时间内就绪。\n' >&2
  exit 1
fi

cat >"$ARTIFACT_DIR/browser-smoke.mjs" <<'NODE'
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const [rootDirectory, baseUrl, artifactDirectory] = process.argv.slice(2)
const require = createRequire(path.resolve(rootDirectory, 'dashboard', 'package.json'))
const { chromium } = require('playwright')
const browser = await chromium.launch({ headless: true, timeout: 30000 })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
page.setDefaultTimeout(20000)
page.setDefaultNavigationTimeout(30000)
const diagnostics = { pageErrors: [], consoleErrors: [], serverErrors: [], failedRequests: [] }
page.on('pageerror', error => diagnostics.pageErrors.push(error.message))
page.on('console', message => {
  if (message.type() === 'error') diagnostics.consoleErrors.push(message.text())
})
page.on('response', response => {
  if (response.status() >= 500) diagnostics.serverErrors.push(`${response.status()} ${response.url()}`)
})
page.on('requestfailed', request => diagnostics.failedRequests.push({ url: request.url(), error: request.failure() }))
const summaryColumns = ['地区', '金额合计', '记录数']
const detailColumns = ['订单号_left', '地区', '金额', '订单号_right', '客户']
const initialSummaryRows = [
  { 地区: '华东', 金额合计: 150, 记录数: 2 },
  { 地区: '华南', 金额合计: 80, 记录数: 1 },
]
const filteredSummaryRows = initialSummaryRows.slice(0, 1)
const initialDetailRows = [
  { 订单号_left: '1', 地区: '华东', 金额: '100', 订单号_right: '1', 客户: '客户甲' },
  { 订单号_left: '2', 地区: '华东', 金额: '50', 订单号_right: '2', 客户: '客户乙' },
  { 订单号_left: '3', 地区: '华南', 金额: '80', 订单号_right: '3', 客户: '客户丙' },
]
const normalize = (rows, columns) => rows.map(row => JSON.stringify(columns.map(column => String(row[column] ?? '')))).sort()
const previewRows = result => result.preview_rows ?? result.rows
const saveJson = (name, value) => writeFile(path.join(artifactDirectory, `${name}.json`), `${JSON.stringify(value, null, 2)}\n`)
const responseFor = endpoint => page.waitForResponse(response =>
  new URL(response.url()).pathname === endpoint && response.request().method() === 'POST',
)

async function postThroughPage(stage, endpoint, action) {
  const responsePromise = responseFor(endpoint)
  await action()
  const response = await responsePromise
  const payload = response.request().postDataJSON()
  await saveJson(`${stage}.request`, payload)
  const text = await response.text()
  await writeFile(path.join(artifactDirectory, `${stage}.response.txt`), text)
  assert.ok(response.ok(), `${stage} 失败：${response.status()} ${text}`)
  const result = JSON.parse(text)
  await saveJson(stage, result)
  return { result, payload }
}

async function downloadThroughPage(stage, endpoint, buttonName, extension) {
  const responsePromise = responseFor(endpoint)
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: buttonName, exact: true }).click()
  const response = await responsePromise
  const text = await response.text()
  assert.ok(response.ok(), `${stage} 下载失败：${response.status()} ${text}`)
  const payload = response.request().postDataJSON()
  await saveJson(`${stage}.request`, payload)
  const download = await downloadPromise
  const filename = path.join(artifactDirectory, `${stage}.${extension}`)
  await download.saveAs(filename)
  assert.equal(await download.failure(), null, `${stage} 浏览器下载失败`)
  const downloaded = await readFile(filename, 'utf8')
  assert.equal(downloaded, text, `${stage} 下载文件与真实响应不一致`)
  return { text: downloaded, payload }
}

async function assertTable(selector, columns, rows) {
  await page.waitForFunction(({ selector, columns, expectedRows }) => {
    const panel = document.querySelector(selector)
    if (!panel) return false
    const headings = [...panel.querySelectorAll('table thead th')].map(cell => cell.textContent.trim())
    const actualRows = [...panel.querySelectorAll('table tbody tr')].map(row =>
      JSON.stringify([...row.querySelectorAll('td')].map(cell => cell.textContent.trim())),
    ).sort()
    return JSON.stringify(headings) === JSON.stringify(columns)
      && JSON.stringify(actualRows) === JSON.stringify(expectedRows)
  }, { selector, columns, expectedRows: normalize(rows, columns) })
}

function assertResult(result, columns, rows, execution = false) {
  assert.deepEqual(result.columns, columns)
  assert.deepEqual(normalize(execution ? result.rows : previewRows(result), columns), normalize(rows, columns))
  assert.equal(result.stats.output_row_count, rows.length)
  if (execution) assert.equal(result.truncated, false)
}

try {
  await page.goto(`${baseUrl}/join-datasets`)
  const uploads = ['orders', 'customers'].map(name => page.waitForResponse(response => {
    if (new URL(response.url()).pathname !== '/api/demo/join/datasets' || response.request().method() !== 'POST') return false
    return response.request().postDataJSON().name === name
  }))
  await page.getByLabel('导入 CSV 数据表').setInputFiles([
    path.join(artifactDirectory, 'orders.csv'), path.join(artifactDirectory, 'customers.csv'),
  ])
  const datasets = await Promise.all(uploads.map(async promise => {
    const response = await promise
    assert.ok(response.ok(), `CSV 上传失败：${response.status()}`)
    return (await response.json()).dataset
  }))
  await saveJson('uploaded-datasets', datasets)
  const orders = datasets.find(dataset => dataset.name === 'orders.csv')
  const customers = datasets.find(dataset => dataset.name === 'customers.csv')
  assert.equal(orders?.row_count, 3)
  assert.equal(customers?.row_count, 3)
  const selections = page.locator('.selection-grid select')
  await selections.nth(0).locator(`option[value="${orders.id}"]`).waitFor({ state: 'attached' })
  await selections.nth(1).locator(`option[value="${customers.id}"]`).waitFor({ state: 'attached' })
  await selections.nth(0).selectOption(orders.id)
  await selections.nth(1).selectOption(customers.id)
  await selections.nth(2).selectOption('left')
  await page.locator('.key-row select').nth(0).selectOption('订单号')
  await page.locator('.key-row select').nth(1).selectOption('订单号')
  const previewButton = page.getByRole('button', { name: '预览关联结果', exact: true })
  const initialDetail = await postThroughPage('detail-initial', '/api/demo/join/preview', () => previewButton.click())
  assert.equal('summary' in initialDetail.payload, false)
  assertResult(initialDetail.result, detailColumns, initialDetailRows)
  await assertTable('.preview-panel', detailColumns, initialDetailRows)

  const settings = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: '关联设置', exact: true }) })
  const mode = settings.locator('select:has(option[value="summary"])')
  await mode.selectOption('summary')
  await settings.getByLabel('汇总分组字段').selectOption('地区')
  await settings.getByLabel('汇总求和字段').selectOption('金额')
  const initialSummary = await postThroughPage('summary-initial', '/api/demo/join/preview', () => previewButton.click())
  assert.deepEqual(initialSummary.payload.summary, { group_column: '地区', value_column: '金额' })
  assert.equal(initialSummary.payload.join_type, 'left')
  assert.deepEqual(initialSummary.payload.key_pairs, [{ left: '订单号', right: '订单号' }])
  assertResult(initialSummary.result, summaryColumns, initialSummaryRows)
  assert.equal(initialSummary.result.stats.joined_row_count, 3)
  await assertTable('.preview-panel', summaryColumns, initialSummaryRows)
  await page.locator('.preview-panel').screenshot({ path: path.join(artifactDirectory, 'summary-initial.png') })
  const initialSql = await downloadThroughPage('summary-initial', '/api/demo/join/export/sql', '下载可执行 SQL', 'sql')
  assert.deepEqual(initialSql.payload, initialSummary.payload)
  assert.equal(initialSql.text.trim(), initialSummary.result.sql.trim())

  const qualityPicker = page.getByLabel('质量检查数据表')
  if (await qualityPicker.inputValue() !== orders.id) {
    const presetsLoaded = page.waitForResponse(response =>
      new URL(response.url()).pathname === `/api/demo/join/datasets/${orders.id}/query-presets`
        && response.request().method() === 'GET',
    )
    await qualityPicker.selectOption(orders.id)
    assert.ok((await presetsLoaded).ok())
  }
  const presets = page.locator('.query-presets')
  await presets.getByLabel('方案名称', { exact: true }).fill('华东订单')
  const condition = presets.locator('.query-condition').first()
  const conditionFields = condition.locator('select')
  await conditionFields.nth(0).selectOption('地区')
  await conditionFields.nth(1).selectOption('eq')
  await condition.getByLabel('匹配值', { exact: true }).fill('华东')
  const saved = await postThroughPage('preset-saved', `/api/demo/join/datasets/${orders.id}/query-presets`, () =>
    presets.getByRole('button', { name: '保存为新方案', exact: true }).click(),
  )
  const preset = saved.result.preset ?? saved.result
  assert.ok(preset.id, '保存方案未返回 id')
  const applied = await postThroughPage('preset-applied', `/api/demo/join/datasets/${orders.id}/query-presets/${preset.id}/apply`, () =>
    presets.getByRole('button', { name: '应用方案', exact: true }).click(),
  )
  const filtered = applied.result.result ?? applied.result
  assert.equal(filtered.row_count, 2)
  await assertTable('.filtered-table', ['订单号', '地区', '金额'], [
    { 订单号: '1', 地区: '华东', 金额: '100' }, { 订单号: '2', 地区: '华东', 金额: '50' },
  ])
  const leftPreset = settings.getByLabel(/左表筛选方案/)
  if (await leftPreset.count()) {
    await leftPreset.selectOption(preset.id)
  } else {
    const presetSelect = settings.locator(`select:has(option[value="${preset.id}"])`)
    if (await presetSelect.count()) await presetSelect.first().selectOption(preset.id)
  }

  const summary = await postThroughPage('summary-filtered', '/api/demo/join/preview', () => previewButton.click())
  assert.deepEqual(summary.payload.summary, initialSummary.payload.summary)
  assert.deepEqual(summary.payload.query_presets, { left: preset.id })
  assertResult(summary.result, summaryColumns, filteredSummaryRows)
  assert.equal(summary.result.stats.joined_row_count, 2)
  await assertTable('.preview-panel', summaryColumns, filteredSummaryRows)
  await page.locator('.preview-panel').screenshot({ path: path.join(artifactDirectory, 'summary-filtered.png') })
  const summarySql = await downloadThroughPage('summary-filtered', '/api/demo/join/export/sql', '下载可执行 SQL', 'sql')
  assert.deepEqual(summarySql.payload, summary.payload)
  assert.equal(summarySql.text.trim(), summary.result.sql.trim())
  const summaryExecution = await postThroughPage('summary-execution', '/api/demo/join/execute', () =>
    page.getByRole('button', { name: '执行 SQL 并查看结果', exact: true }).click(),
  )
  assert.deepEqual(summaryExecution.payload, summary.payload)
  assertResult(summaryExecution.result, summaryColumns, filteredSummaryRows, true)
  assert.equal(summaryExecution.result.sql.trim(), summarySql.text.trim())
  await assertTable('.execution-panel', summaryColumns, filteredSummaryRows)
  await page.locator('.execution-panel').screenshot({ path: path.join(artifactDirectory, 'summary-execution.png') })

  await mode.selectOption('detail')
  const detail = await postThroughPage('detail-filtered', '/api/demo/join/preview', () => previewButton.click())
  assert.equal('summary' in detail.payload, false)
  assert.deepEqual(detail.payload.query_presets, summary.payload.query_presets)
  assertResult(detail.result, detailColumns, initialDetailRows.slice(0, 2))
  await assertTable('.preview-panel', detailColumns, initialDetailRows.slice(0, 2))
  const detailSql = await downloadThroughPage('detail-filtered', '/api/demo/join/export/sql', '下载可执行 SQL', 'sql')
  assert.deepEqual(detailSql.payload, detail.payload)
  assert.equal(detailSql.text.trim(), detail.result.sql.trim())
  const detailExecution = await postThroughPage('detail-execution', '/api/demo/join/execute', () =>
    page.getByRole('button', { name: '执行 SQL 并查看结果', exact: true }).click(),
  )
  assert.deepEqual(detailExecution.payload, detail.payload)
  assertResult(detailExecution.result, detailColumns, initialDetailRows.slice(0, 2), true)
  await assertTable('.execution-panel', detailColumns, initialDetailRows.slice(0, 2))
  const dictionary = await downloadThroughPage('detail-dictionary', '/api/demo/join/export/dictionary.md', '下载字段字典 Markdown', 'md')
  assert.deepEqual(dictionary.payload, detail.payload)
  for (const column of detailColumns) assert.ok(dictionary.text.includes(column), `字段字典缺少 ${column}`)
  assert.ok(!dictionary.text.includes('金额合计') && !dictionary.text.includes('记录数'), '明细字段字典残留汇总列')
  await page.locator('.preview-panel').screenshot({ path: path.join(artifactDirectory, 'detail-filtered.png') })
  assert.deepEqual(diagnostics.pageErrors, [], '页面出现 pageerror')
  assert.deepEqual(diagnostics.consoleErrors, [], '浏览器出现 console error')
  assert.deepEqual(diagnostics.serverErrors, [], '浏览器收到 5xx 响应')
  assert.deepEqual(diagnostics.failedRequests, [], '浏览器请求失败')
  console.log('Playwright 通过：真实上传、150/2 与 80/1 汇总、既有华东筛选、SQL 下载/执行、明细及字典回归。')
} catch (error) {
  await saveJson('browser-failure', { message: error.message, stack: error.stack, url: page.url() })
  await page.screenshot({ path: path.join(artifactDirectory, 'failure.png'), fullPage: true }).catch(() => {})
  throw error
} finally {
  await saveJson('browser-diagnostics', diagnostics)
  await browser.close()
}
NODE

printf '运行真实页面冒烟……\n'
node "$ARTIFACT_DIR/browser-smoke.mjs" "$SOURCE_DIR" "$BASE_URL" "$ARTIFACT_DIR" \
  2>&1 | tee "$ARTIFACT_DIR/browser.log"

printf '独立 SQLite 执行浏览器实际下载的 SQL 并对账……\n'
"$PYTHON" - "$ARTIFACT_DIR" <<'PY' 2>&1 | tee "$ARTIFACT_DIR/sqlite-verification.log"
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sqlite3
import sys

artifacts = Path(sys.argv[1])
database_path = artifacts / "independent-verification.sqlite"


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def normalized(rows, columns):
    return Counter(
        tuple("" if row.get(column) is None else str(row[column]) for column in columns)
        for row in rows
    )


expected_summary = [
    {"地区": "华东", "金额合计": 150, "记录数": 2},
    {"地区": "华南", "金额合计": 80, "记录数": 1},
]
expected_detail = [
    {"订单号_left": "1", "地区": "华东", "金额": "100", "订单号_right": "1", "客户": "客户甲"},
    {"订单号_left": "2", "地区": "华东", "金额": "50", "订单号_right": "2", "客户": "客户乙"},
]
checks = [
    ("summary-initial", None, expected_summary),
    ("summary-filtered", "summary-execution", expected_summary[:1]),
    ("detail-filtered", "detail-execution", expected_detail),
]
verification = {}
with sqlite3.connect(database_path) as database:
    for filename in ("orders.csv", "customers.csv"):
        with (artifacts / filename).open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            columns = reader.fieldnames or []
            rows = list(reader)
        database.execute(
            f"CREATE TABLE {quote(Path(filename).stem)} ("
            + ", ".join(f"{quote(column)} TEXT" for column in columns)
            + ")"
        )
        database.executemany(
            f"INSERT INTO {quote(Path(filename).stem)} VALUES ("
            + ", ".join("?" for column in columns)
            + ")",
            [tuple(row[column] for column in columns) for row in rows],
        )
    database.commit()
    database.execute("PRAGMA query_only = ON")
    for stage, execution_stage, expected in checks:
        sql = (artifacts / f"{stage}.sql").read_text(encoding="utf-8")
        assert re.match(r"\s*SELECT\b", sql, flags=re.IGNORECASE), stage
        preview = json.loads((artifacts / f"{stage}.json").read_text(encoding="utf-8"))
        cursor = database.execute(sql)
        columns = [description[0] for description in cursor.description]
        rows = [dict(zip(columns, values)) for values in cursor.fetchall()]
        assert columns == preview["columns"], (stage, columns)
        assert normalized(rows, columns) == normalized(expected, columns), (stage, rows)
        assert normalized(rows, columns) == normalized(preview.get("preview_rows", preview.get("rows")), columns), stage
        assert len(rows) == preview["stats"]["output_row_count"], stage
        assert sql.strip() == preview["sql"].strip(), stage
        if execution_stage:
            execution = json.loads((artifacts / f"{execution_stage}.json").read_text(encoding="utf-8"))
            assert columns == execution["columns"], stage
            assert normalized(rows, columns) == normalized(execution["rows"], columns), stage
            assert len(rows) == execution["stats"]["output_row_count"], stage
            assert sql.strip() == execution["sql"].strip(), stage
        verification[stage] = {"columns": columns, "row_count": len(rows), "rows": rows}
        print(f"{stage}：独立原始 CSV / SQLite 与网页预览、下载 SQL、执行结果一致（{len(rows)} 行）")
(artifacts / "independent-sql-results.json").write_text(
    json.dumps(verification, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
PY
