#!/usr/bin/env python3
"""通过真实 Studio 页面验证已保存模型的字段说明书及 Markdown 下载。"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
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

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
MODEL_NAME = "ods_orders"
MISSING_DESCRIPTION = "暂无字段说明（请补充）"

BROWSER_SOURCE = r"""
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { basename, join } from 'node:path'

const [baseUrl, root, fixturePath, temporary, artifacts] = process.argv.slice(2)
const require = createRequire(join(root, 'dashboard/package.json'))
const { chromium } = require('playwright')
const fixture = JSON.parse(await readFile(fixturePath, 'utf8'))
const browser = await chromium.launch({headless: true, downloadsPath: temporary})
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
  console.log('操作：打开真实 Studio 页面。')
  const panel = page.getByTestId('saved-model-dependencies-panel')
  const versionSelect = panel.getByLabel('模型版本')
  await page.waitForFunction(id => [...document.querySelectorAll(
    '[data-testid="saved-model-dependencies-panel"] select option',
  )].some(option => option.value === id), fixture.version_id)
  await versionSelect.selectOption(fixture.version_id)
  assert.equal(await versionSelect.inputValue(), fixture.version_id)

  const modelButton = panel.getByTestId('saved-model-dependency-model')
    .filter({hasText: fixture.model_name})
  await modelButton.waitFor()
  assert.equal(await modelButton.count(), 1)
  await modelButton.click()
  assert.equal(await modelButton.getAttribute('aria-pressed'), 'true')
  console.log(`操作：选择已保存版本 ${fixture.version_id}，点击模型 ${fixture.model_name}。`)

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
  console.log(`核对：${renderedRows.length} 个字段的名称、类型、说明及可用血缘入口全部匹配。`)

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
  console.log('下载：Markdown 文件名与完整正文匹配所选版本。')

  const screenshotPath = join(artifacts, 'model-data-dictionary.png')
  await dictionary.screenshot({path: screenshotPath})
  await panel.screenshot({path: join(artifacts, 'model-data-dictionary-selection.png')})
  assert.deepEqual(pageErrors, [], `pageerror ${JSON.stringify(pageErrors)}`)
  assert.deepEqual(consoleErrors, [], `console.error ${JSON.stringify(consoleErrors)}`)
  assert.deepEqual(serverErrors, [], `HTTP 5xx ${JSON.stringify(serverErrors)}`)

  const verificationPath = join(artifacts, 'model-data-dictionary-verification.json')
  const expectedFields = fixture.fields.map(field => ({
    name: field.name,
    type: field.type,
    description: field.description || fixture.missing_description,
  }))
  const actualFields = renderedRows.map(([name, type, description]) => ({
    name,
    type,
    description,
  }))
  await writeFile(verificationPath, JSON.stringify({
    version_id: fixture.version_id,
    model_name: fixture.model_name,
    expected_fields: expectedFields,
    actual_fields: actualFields,
    page_errors: pageErrors,
    console_errors: consoleErrors,
    server_errors: serverErrors,
  }, null, 2) + '\n')
  console.log(`MODEL_DATA_DICTIONARY_SCREENSHOT=${screenshotPath}`)
  console.log(`MODEL_DATA_DICTIONARY_VERIFICATION=${verificationPath}`)
  console.log('浏览器通过：已保存模型字段名、类型、说明、缺失说明提示及完整 Markdown 下载。')
} finally {
  await browser.close()
}
"""


def assert_readable_screenshot(path: Path) -> None:
    with Image.open(path) as screenshot:
        assert screenshot.format == "PNG", (path, screenshot.format)
        screenshot.verify()

    with Image.open(path) as screenshot:
        screenshot.load()
        assert screenshot.width >= 100 and screenshot.height >= 100, (
            path,
            screenshot.size,
        )
        colors = screenshot.convert("RGB").getcolors(maxcolors=256)
        assert colors is None or len(colors) >= 8, (path, "截图像素过于单一")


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


def write_cleanup(artifacts: Path, cleanup: dict) -> None:
    temporary = cleanup.get("temporary_directory")
    cleanup["temporary_directory_removed"] = bool(temporary) and not Path(temporary).exists()
    cleanup_path = artifacts / "cleanup.json"
    cleanup_path.write_text(
        json.dumps(cleanup, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"MODEL_DATA_DICTIONARY_CLEANUP={cleanup_path}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    options = parser.add_argument_group("选项")
    options.add_argument("-h", "--help", action="help", help="显示帮助信息并退出")
    options.add_argument(
        "--artifacts-dir", type=Path, metavar="目录",
        help="保留截图、字段核对摘要、Markdown、运行日志和清理结果的目录",
    )
    arguments = parser.parse_args()
    if not (ROOT / "dashboard/dist/index.html").is_file():
        raise RuntimeError(
            "缺少看板构建文件，请先执行 cd dashboard && npm ci --ignore-scripts --include=optional "
            "&& npm run build，再回到仓库根目录重试。"
        )

    artifacts = (
        arguments.artifacts_dir.resolve()
        if arguments.artifacts_dir else
        Path(tempfile.mkdtemp(prefix="model-data-dictionary-artifacts-")).resolve()
    )
    artifacts.mkdir(parents=True, exist_ok=True)
    print(f"MODEL_DATA_DICTIONARY_ARTIFACTS_DIR={artifacts}", flush=True)
    cleanup = {
        "server_pid": None,
        "server_returncode": None,
        "server_stopped": True,
        "browser_returncode": None,
    }
    with ExitStack() as resources:
        resources.callback(write_cleanup, artifacts, cleanup)
        temporary = resources.enter_context(tempfile.TemporaryDirectory(
            prefix="model-data-dictionary-smoke-", dir=os.environ.get("TMPDIR")
        ))
        temporary_path = Path(temporary).resolve()
        cleanup["temporary_directory"] = str(temporary_path)
        tables = {"orders": "order_id,amount\n1,42.5\n2,18.0\n"}

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["TMPDIR"] = str(temporary_path)
        environment["WAREHOUSE_STUDIO_DATA"] = str(temporary_path / "studio-data")
        server_log_path = artifacts / "studio-server.log"
        server_log = resources.enter_context(server_log_path.open("w", encoding="utf-8"))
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
        cleanup["server_pid"] = server.pid
        cleanup["server_stopped"] = False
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
            fixture_path = temporary_path / "fixture.json"
            fixture_path.write_text(
                json.dumps(fixture, ensure_ascii=False), encoding="utf-8"
            )

            stdout_path = artifacts / "browser.stdout.log"
            stderr_path = artifacts / "browser.stderr.log"
            with stdout_path.open("w", encoding="utf-8") as stdout_file, stderr_path.open(
                "w", encoding="utf-8"
            ) as stderr_file:
                try:
                    browser_result = subprocess.run(
                        [
                            "node",
                            "--input-type=module",
                            "-",
                            base_url,
                            str(ROOT),
                            str(fixture_path),
                            str(temporary_path),
                            str(artifacts),
                        ],
                        input=BROWSER_SOURCE,
                        text=True,
                        cwd=ROOT / "dashboard",
                        env=environment,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        check=True,
                        timeout=180,
                    )
                    cleanup["browser_returncode"] = browser_result.returncode
                except subprocess.CalledProcessError as error:
                    cleanup["browser_returncode"] = error.returncode
                    raise
                finally:
                    stdout_file.flush()
                    stderr_file.flush()
                    print(stdout_path.read_text(encoding="utf-8"), end="")
                    print(stderr_path.read_text(encoding="utf-8"), end="", file=sys.stderr)

            screenshot_path = artifacts / "model-data-dictionary.png"
            verification_path = artifacts / "model-data-dictionary-verification.json"
            assert screenshot_path.is_file() and screenshot_path.stat().st_size > 0
            assert_readable_screenshot(screenshot_path)
            assert_readable_screenshot(artifacts / "model-data-dictionary-selection.png")
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            expected_fields = [
                {
                    "name": field["name"],
                    "type": field["type"],
                    "description": field["description"] or MISSING_DESCRIPTION,
                }
                for field in fields
            ]
            assert verification == {
                "version_id": version_id,
                "model_name": MODEL_NAME,
                "expected_fields": expected_fields,
                "actual_fields": expected_fields,
                "page_errors": [],
                "console_errors": [],
                "server_errors": [],
            }, verification
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            server_log.flush()
            cleanup["server_returncode"] = server.poll()
            cleanup["server_stopped"] = server.poll() is not None
            if sys.exc_info()[0] is not None:
                print(
                    f"Studio 服务日志（{server_log_path}）：\n"
                    f"{server_log_path.read_text(encoding='utf-8')}",
                    file=sys.stderr,
                )

    assert cleanup["server_stopped"] and cleanup["temporary_directory_removed"], cleanup
    assert cleanup["browser_returncode"] == 0, cleanup
    print("PASS：模型字段说明书真实服务、浏览器截图、字段核对摘要与下载校验通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
