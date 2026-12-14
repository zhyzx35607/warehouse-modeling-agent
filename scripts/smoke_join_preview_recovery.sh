#!/usr/bin/env bash
set -Eeuo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TMP_ROOT=${TMPDIR:-/tmp}
ARTIFACT_DIR=${JOIN_PREVIEW_RECOVERY_ARTIFACT_DIR:-$(mktemp -d "$TMP_ROOT/join-preview-recovery.XXXXXX")}
mkdir -p "$ARTIFACT_DIR"
SERVICE_DATA_DIR=$(mktemp -d "$TMP_ROOT/join-preview-service.XXXXXX")
SERVICE_LOG="$ARTIFACT_DIR/server.log"
SERVICE_PID=

cleanup() {
  local exit_code=$?
  trap - EXIT
  if [[ -n "$SERVICE_PID" ]]; then
    kill "$SERVICE_PID" 2>/dev/null || true
    wait "$SERVICE_PID" 2>/dev/null || true
  fi
  rm -rf "$SERVICE_DATA_DIR"
  if [[ "$exit_code" -ne 0 ]]; then
    printf '恢复冒烟失败，诊断产物保留于：%s\n' "$ARTIFACT_DIR" >&2
  fi
  exit "$exit_code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for command in python3 node npm; do
  if ! command -v "$command" >/dev/null 2>&1; then
    printf '缺少必需命令：%s\n' "$command" >&2
    exit 1
  fi
done

if [[ ! -x "$ROOT/dashboard/node_modules/.bin/vite" || ! -d "$ROOT/dashboard/node_modules/playwright" ]]; then
  printf '需要已安装的 dashboard Vite 和 Playwright；此脚本不会安装依赖。\n' >&2
  exit 1
fi

PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-"$HOME/.cache/ms-playwright"}
export PLAYWRIGHT_BROWSERS_PATH
if ! compgen -G "$PLAYWRIGHT_BROWSERS_PATH/chromium-*" >/dev/null; then
  printf '找不到已安装的 Playwright Chromium：%s\n' "$PLAYWRIGHT_BROWSERS_PATH" >&2
  exit 1
fi

printf '构建看板（使用已安装依赖）……\n'
(cd "$ROOT/dashboard" && NODE_OPTIONS=--max-old-space-size=2048 npm run build)

cp "$ROOT/examples/join-workbench/customers.csv" "$ARTIFACT_DIR/customers.csv"
cp "$ROOT/examples/join-workbench/orders.csv" "$ARTIFACT_DIR/orders.csv"

printf '启动本地服务……\n'
WAREHOUSE_STUDIO_DATA="$SERVICE_DATA_DIR" PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" \
  python3 -m warehouse_demo --serve --host 127.0.0.1 --port 0 \
  >"$SERVICE_LOG" 2>&1 &
SERVICE_PID=$!

BASE_URL=
for attempt in $(seq 1 80); do
  if ! kill -0 "$SERVICE_PID" 2>/dev/null; then
    cat "$SERVICE_LOG" >&2
    printf '本地服务启动失败。\n' >&2
    exit 1
  fi
  PORT=$(sed -nE 's/.*http:\/\/127\.0\.0\.1:([0-9]+)\/demo.*/\1/p' "$SERVICE_LOG" | head -n 1)
  if [[ -n "$PORT" ]] && python3 - "$PORT" <<'PY'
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
  cat "$SERVICE_LOG" >&2
  printf '本地服务未能在限定时间内就绪。\n' >&2
  exit 1
fi

cat >"$ARTIFACT_DIR/browser-smoke.mjs" <<'NODE'
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'

const [rootDirectory, baseUrl, leftCsvPath, rightCsvPath, artifactDirectory] = process.argv.slice(2)
assert.ok(rootDirectory && baseUrl && leftCsvPath && rightCsvPath && artifactDirectory, '缺少 smoke 参数')
const require = createRequire(path.resolve(rootDirectory, 'dashboard', 'package.json'))
const { chromium } = require('playwright')
await mkdir(artifactDirectory, { recursive: true })

const browser = await chromium.launch({ headless: true, timeout: 30000 })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(15000)
  page.setDefaultNavigationTimeout(30000)
  const pageErrors = []
  const consoleErrors = []
  const serverErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })

  await page.goto(`${baseUrl}/join-datasets`)
  const uploadResponses = ['customers', 'orders'].map(name => page.waitForResponse(response => {
    if (!response.url().includes('/api/demo/join/datasets') || response.request().method() !== 'POST') return false
    return response.request().postDataJSON().name === name
  }))
  await page.getByLabel('导入 CSV 数据表').setInputFiles([leftCsvPath, rightCsvPath])
  const uploaded = await Promise.all(uploadResponses.map(async responsePromise => {
    const response = await responsePromise
    assert.ok(response.ok(), `CSV 上传失败：${response.status()}`)
    return (await response.json()).dataset
  }))
  const leftDataset = uploaded.find(dataset => dataset.name === 'customers.csv')
  const rightDataset = uploaded.find(dataset => dataset.name === 'orders.csv')
  assert.ok(leftDataset, '未从网页上传 customers.csv')
  assert.ok(rightDataset, '未从网页上传 orders.csv')
  assert.equal(leftDataset.row_count, 7)
  assert.equal(rightDataset.row_count, 8)

  const selections = page.locator('.selection-grid select')
  await selections.nth(0).locator(`option[value="${leftDataset.id}"]`).waitFor({ state: 'attached' })
  await selections.nth(1).locator(`option[value="${rightDataset.id}"]`).waitFor({ state: 'attached' })
  await selections.nth(0).selectOption(leftDataset.id)
  await selections.nth(1).selectOption(rightDataset.id)
  await selections.nth(2).selectOption('left')
  const keyRows = page.locator('.key-row')
  const firstKeyRow = keyRows.nth(0)
  await firstKeyRow.locator('select').nth(0).selectOption('tenant_id')
  await firstKeyRow.locator('select').nth(1).selectOption('tenant_id')
  await page.getByRole('button', { name: '添加字段' }).click()
  const secondKeyRow = keyRows.nth(1)
  await secondKeyRow.locator('select').nth(0).selectOption('customer_id')
  await secondKeyRow.locator('select').nth(1).selectOption('customer_id')
  assert.deepEqual(
    await keyRows.evaluateAll(rows => rows.map(row => [...row.querySelectorAll('select')].map(select => select.value))),
    [['tenant_id', 'tenant_id'], ['customer_id', 'customer_id']],
  )

  const previewResponsePromise = page.waitForResponse(response =>
    response.url().includes('/api/demo/join/preview') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: '预览关联结果' }).click()
  const previewResponse = await previewResponsePromise
  assert.ok(previewResponse.ok(), `关联预览失败：${previewResponse.status()}`)
  const preview = await previewResponse.json()
  const previewPayload = previewResponse.request().postDataJSON()
  await writeFile(path.join(artifactDirectory, 'preview.json'), `${JSON.stringify(preview, null, 2)}\n`)
  await writeFile(path.join(artifactDirectory, 'join-settings.json'), `${JSON.stringify(previewPayload, null, 2)}\n`)
  await writeFile(path.join(artifactDirectory, 'query.sql'), `${preview.sql.trim()}\n`)
  assert.deepEqual(previewPayload.key_pairs, [
    { left: 'tenant_id', right: 'tenant_id' },
    { left: 'customer_id', right: 'customer_id' },
  ])
  assert.equal(previewPayload.join_type, 'left')
  assert.equal(preview.stats.output_row_count, 11)
  assert.equal(preview.stats.matched_left_rows, 4)
  assert.equal(preview.stats.unmatched_left_rows, 3)
  assert.equal(preview.stats.matched_right_rows, 6)
  assert.equal(preview.stats.unmatched_right_rows, 2)
  assert.equal(preview.stats.many_to_many_key_groups, 1)
  assert.equal(preview.stats.missing_left_key_rows, 1)
  assert.equal(preview.stats.missing_right_key_rows, 1)
  assert.ok(preview.sql.trimStart().toLowerCase().startsWith('select'))

  const previewPanel = page.locator('.preview-panel')
  await previewPanel.waitFor()
  await previewPanel.screenshot({ path: path.join(artifactDirectory, 'preview.png') })
  assert.equal(await previewPanel.locator('tbody tr').count(), 11)

  const executionResponsePromise = page.waitForResponse(response =>
    response.url().includes('/api/demo/join/execute') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: '执行 SQL 并查看结果' }).click()
  const executionResponse = await executionResponsePromise
  assert.ok(executionResponse.ok(), `生成 SQL 执行失败：${executionResponse.status()}`)
  const execution = await executionResponse.json()
  await writeFile(path.join(artifactDirectory, 'execution.json'), `${JSON.stringify(execution, null, 2)}\n`)
  assert.equal(execution.stats.output_row_count, 11)
  assert.equal(execution.rows.length, 11)
  assert.equal(execution.truncated, false)
  assert.equal(execution.sql, preview.sql)
  const executionPanel = page.locator('.execution-panel')
  await executionPanel.waitFor()
  assert.equal(await executionPanel.locator('tbody tr').count(), 11)
  await executionPanel.screenshot({ path: path.join(artifactDirectory, 'execution.png') })

  assert.deepEqual(pageErrors, [], `页面脚本错误：${pageErrors.join('; ')}`)
  assert.deepEqual(consoleErrors, [], `浏览器控制台错误：${consoleErrors.join('; ')}`)
  assert.deepEqual(serverErrors, [], `服务端 5xx 响应：${serverErrors.join('; ')}`)
} finally {
  await browser.close()
}

console.log('Playwright 通过：真实上传两份 CSV，页面选择复合键并预览、执行关联 SQL。')
NODE

PLAYWRIGHT_BROWSERS_PATH="$PLAYWRIGHT_BROWSERS_PATH" node "$ARTIFACT_DIR/browser-smoke.mjs" \
  "$ROOT" "$BASE_URL" "$ARTIFACT_DIR/customers.csv" "$ARTIFACT_DIR/orders.csv" "$ARTIFACT_DIR"

python3 - "$ARTIFACT_DIR" <<'PY'
import csv
from collections import Counter
import json
from pathlib import Path
import re
import sqlite3
import sys

artifacts = Path(sys.argv[1])
preview = json.loads((artifacts / "preview.json").read_text(encoding="utf-8"))
execution = json.loads((artifacts / "execution.json").read_text(encoding="utf-8"))
sql = (artifacts / "query.sql").read_text(encoding="utf-8")
if not re.match(r"\s*SELECT\b", sql, flags=re.IGNORECASE):
    raise AssertionError("网页生成的查询不是 SELECT")

database_path = artifacts / "independent-verification.sqlite"
database_path.unlink(missing_ok=True)
database = sqlite3.connect(database_path)
try:
    for filename in ("customers.csv", "orders.csv"):
        table_name = Path(filename).stem
        with (artifacts / filename).open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            columns = reader.fieldnames or []
            rows = list(reader)
        quote = lambda value: '"' + value.replace('"', '""') + '"'
        database.execute(
            f"CREATE TABLE {quote(table_name)} "
            f"({', '.join(f'{quote(column)} TEXT' for column in columns)})"
        )
        placeholders = ", ".join("?" for _ in columns)
        database.executemany(
            f"INSERT INTO {quote(table_name)} VALUES ({placeholders})",
            [tuple(row[column] for column in columns) for row in rows],
        )

    database.execute("PRAGMA query_only = ON")
    cursor = database.execute(sql)
    columns = [description[0] for description in cursor.description or ()]
    rows = [dict(zip(columns, values)) for values in cursor.fetchall()]
finally:
    database.close()

def normalized(rows, column_names):
    return Counter(
        tuple("" if row.get(column) is None else str(row[column]) for column in column_names)
        for row in rows
    )

assert columns == preview["columns"] == execution["columns"], columns
assert len(rows) == preview["stats"]["output_row_count"] == execution["stats"]["output_row_count"] == 11
assert normalized(rows, columns) == normalized(preview["preview_rows"], columns)
assert normalized(rows, columns) == normalized(execution["rows"], columns)
(artifacts / "independent-sql-results.json").write_text(
    json.dumps({"columns": columns, "row_count": len(rows), "rows": rows}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(f"独立 SQLite 对账通过：{len(rows)} 行，结果见 {artifacts / 'independent-sql-results.json'}")
PY

printf '\n恢复冒烟通过。产物保留于：%s\n' "$ARTIFACT_DIR"
printf '服务日志：%s\n' "$SERVICE_LOG"
