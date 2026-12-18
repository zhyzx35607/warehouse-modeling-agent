#!/usr/bin/env python3
"""Verify the saved-model field dictionary and Markdown download in Studio."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MODEL_NAME = "ods_orders"
MISSING_DESCRIPTION = "暂无字段说明（请补充）"

BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { basename, join } from 'node:path'

const [baseUrl, root, artifacts] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
const fixture = JSON.parse(await readFile(join(artifacts, 'fixture.json'), 'utf8'))
const browser = await chromium.launch({headless: true, downloadsPath: artifacts})
try {
  const context = await browser.newContext({baseURL: baseUrl, acceptDownloads: true})
  const page = await context.newPage()
  const pageErrors = [], consoleErrors = [], serverErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', response => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })

  await page.goto('/studio')
  await page.getByRole('heading', {name: '数仓建模工作台'}).waitFor()
  const panel = page.getByTestId('saved-model-dependencies-panel')
  const versionSelect = panel.getByLabel('模型版本')
  await page.waitForFunction(id => [...document.querySelectorAll(
    '[data-testid="saved-model-dependencies-panel"] select option',
  )].some(option => option.value === id), fixture.version_id)
  await versionSelect.selectOption(fixture.version_id)

  const modelButton = panel.getByTestId('saved-model-dependency-model')
    .filter({hasText: fixture.model_name})
  await modelButton.waitFor()
  assert.equal(await modelButton.count(), 1)
  await modelButton.click()

  const dictionary = panel.getByTestId('saved-model-field-dictionary')
  await dictionary.waitFor({state: 'visible'})
  const dictionaryTable = dictionary.getByTestId('saved-model-field-dictionary-table')
  const renderedRows = []
  const rows = await dictionaryTable.getByTestId('saved-model-dictionary-field').all()
  assert.equal(rows.length, fixture.fields.length, 'expected every saved-model field row')
  for (const [index, row] of rows.entries()) {
    const cells = await row.locator('th, td').allTextContents()
    assert.equal(cells.length, 4, 'expected field, type, description, and lineage columns')
    const lineageButton = row.getByTestId('saved-model-field-lineage')
    assert.equal(await lineageButton.count(), 1, 'expected one field-lineage entry per field')
    assert.equal(
      await lineageButton.getAttribute('aria-label'),
      `${fixture.model_name}.${fixture.fields[index].name} 查看字段血缘`,
    )
    assert.equal(await lineageButton.isDisabled(), false, 'expected field lineage entry to be enabled')
    renderedRows.push(cells.slice(0, 3).map(value => value.replace(/\s+/g, ' ').trim()))
  }
  assert.deepEqual(renderedRows, fixture.fields.map(field => [
    field.name,
    field.type,
    field.description || fixture.missing_description,
  ]))
  assert.equal(await dictionary.getByTestId('saved-model-field-description-missing').count(), 1)

  const downloadPromise = page.waitForEvent('download')
  await dictionary.getByTestId('saved-model-field-dictionary-download').click()
  const download = await downloadPromise
  assert.equal(
    download.suggestedFilename(),
    `${fixture.model_name}-v${fixture.version_id}-字段说明书.md`,
  )
  const markdownPath = join(artifacts, basename(download.suggestedFilename()))
  await download.saveAs(markdownPath)
  const markdown = await readFile(markdownPath, 'utf8')
  const expectedMarkdown = [
    `# ${fixture.model_name} 字段说明书`,
    '',
    `- 模型版本：${fixture.version_id}`,
    `- 模型层级：${fixture.layer || '未分层'}`,
    `- 来源：${fixture.source || '—'}`,
    '',
    '| 字段名 | 类型 | 字段说明 |',
    '| --- | --- | --- |',
    ...fixture.fields.map(field => (
      `| ${field.name} | ${field.type} | ${field.description || fixture.missing_description} |`
    )),
    '',
  ].join('\n')
  assert.equal(markdown, expectedMarkdown)

  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)
  console.log('浏览器通过：已保存模型字段名、类型、说明、缺失说明提示及完整 Markdown 下载。')
} finally {
  await browser.close()
}
"""


def request_json(url: str, payload: dict | None = None) -> dict:
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(
        url,
        data=body,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    try:
        response = urlopen(request, timeout=60)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        assert response.status == 200, (url, response.status, response_body[:1000])
    result = json.loads(response_body.decode("utf-8"))
    assert isinstance(result, dict), (url, result)
    return result


def main() -> int:
    if not (ROOT / "dashboard/dist/index.html").is_file():
        raise RuntimeError(
            "缺少看板构建文件，请先执行 cd dashboard && npm ci --ignore-scripts --include=optional "
            "&& npm run build，再回到仓库根目录重试。"
        )

    with tempfile.TemporaryDirectory(
        prefix="model-data-dictionary-smoke-", dir=os.environ.get("TMPDIR")
    ) as temporary:
        artifacts = Path(temporary)
        tables = {"orders": "order_id,amount\n1,42.5\n2,18.0\n"}

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["TMPDIR"] = temporary
        environment["WAREHOUSE_STUDIO_DATA"] = str(artifacts / "studio-data")
        server_log = (artifacts / "server.log").open("w", encoding="utf-8")
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "warehouse_demo",
                "--serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("看板服务意外退出")
                try:
                    health = request_json(f"{base_url}/health")
                    if health.get("status") == "ok":
                        break
                except (URLError, TimeoutError, json.JSONDecodeError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("看板服务未能启动")

            blueprint = request_json(
                f"{base_url}/api/demo/v2/profile", {"tables": tables}
            )["blueprint"]
            dictionary_table = next(
                (table for table in blueprint["tables"] if table["name"] == MODEL_NAME),
                None,
            )
            assert dictionary_table is not None, [table["name"] for table in blueprint["tables"]]
            assert len(dictionary_table["columns"]) >= 2, dictionary_table["columns"]
            dictionary_table["columns"][0]["description"] = "订单唯一标识"
            for key in ("description", "business_description", "comment"):
                dictionary_table["columns"][1].pop(key, None)

            compiled = request_json(
                f"{base_url}/api/demo/v2/compile",
                {"tables": tables, "blueprint": blueprint},
            )
            version_id = str(compiled["model_version"]["id"])
            fields = []
            for column in dictionary_table["columns"]:
                fields.append({
                    "name": column["name"],
                    "type": column.get("type") or column.get("data_type") or column.get("inferred_type") or "未标注",
                    "description": (
                        column.get("description")
                        or column.get("business_description")
                        or column.get("comment")
                        or ""
                    ).strip(),
                })
            assert fields[0]["description"] == "订单唯一标识", fields
            assert fields[1]["description"] == "", fields
            fixture = {
                "version_id": version_id,
                "model_name": MODEL_NAME,
                "layer": dictionary_table.get("layer"),
                "source": dictionary_table.get("source"),
                "fields": fields,
                "missing_description": MISSING_DESCRIPTION,
            }
            (artifacts / "fixture.json").write_text(
                json.dumps(fixture, ensure_ascii=False), encoding="utf-8"
            )

            try:
                subprocess.run(
                    ["node", "--input-type=module", "-", base_url, str(ROOT), temporary],
                    input=BROWSER_SOURCE,
                    text=True,
                    cwd=ROOT / "dashboard",
                    env=environment,
                    check=True,
                    timeout=180,
                )
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                server_log.flush()
                log = (artifacts / "server.log").read_text(encoding="utf-8")
                if log:
                    print(f"Studio 服务日志：\n{log}", file=sys.stderr)
                raise
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            server_log.close()

    print("PASS：模型字段说明书真实服务与浏览器下载校验通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
