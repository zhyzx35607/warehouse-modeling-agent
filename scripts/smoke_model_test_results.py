#!/usr/bin/env python3
"""Exercise saved model test results through the real Studio browser UI."""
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
from urllib.parse import quote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
FAILED_MODEL = '订单/汇总'


def request_json(url: str, payload: dict | None = None) -> dict:
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = Request(
        url,
        data=body,
        headers=headers,
        method='POST' if payload is not None else 'GET',
    )
    try:
        response = urlopen(request, timeout=60)
    except HTTPError as error:
        response = error
    with response:
        response_body = response.read()
        assert response.status == 200, (url, response.status, response_body[:1000])
    result = json.loads(response_body.decode('utf-8'))
    assert isinstance(result, dict), (url, result)
    return result


def main() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix='model-test-results-smoke-') as temporary:
        data_directory = Path(temporary) / 'studio-data'
        environment = os.environ.copy()
        environment['WAREHOUSE_STUDIO_DATA'] = str(data_directory)
        server = subprocess.Popen(
            [
                sys.executable, '-m', 'warehouse_demo', '--serve',
                '--host', '127.0.0.1', '--port', str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base_url = f'http://127.0.0.1:{port}'
        try:
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError('看板服务意外退出')
                try:
                    request_json(f'{base_url}/health')
                    break
                except (URLError, TimeoutError, json.JSONDecodeError):
                    time.sleep(0.1)
            else:
                raise RuntimeError('看板服务未能启动')

            tables = {'records': 'id,amount,category\n1,10,alpha\n2,20,beta\n'}
            blueprint = request_json(
                f'{base_url}/api/demo/v2/profile', {'tables': tables}
            )['blueprint']
            assert len(blueprint['tables']) >= 2, blueprint['tables']
            original_model = blueprint['tables'][0]['name']
            blueprint['tables'][0]['name'] = FAILED_MODEL
            for table in blueprint['tables']:
                if table.get('source') == original_model:
                    table['source'] = FAILED_MODEL
            for relationship in blueprint.get('relationships', []):
                for key in ('source_table', 'target_table'):
                    if relationship.get(key) == original_model:
                        relationship[key] = FAILED_MODEL
            empty_model = blueprint['tables'][1]['name']
            assert empty_model != FAILED_MODEL
            version = request_json(
                f'{base_url}/api/demo/v2/compile',
                {'tables': tables, 'blueprint': blueprint},
            )['model_version']
            version_id = version['id']

            failed_results = [{
                'name': 'not_null_id',
                'status': 'failed',
                'failure_reason': '发现 1 条记录的 id 为空',
                'executed_at': '2026-12-17T12:00:00Z',
            }]
            encoded_model = quote(FAILED_MODEL, safe='')
            test_results_url = (
                f'{base_url}/api/demo/v2/model-versions/{version_id}'
                f'/models/{encoded_model}/test-results'
            )
            saved_results = request_json(
                test_results_url, {'test_results': failed_results}
            )
            assert saved_results == {
                'version_id': version_id,
                'model_name': FAILED_MODEL,
                'test_results': failed_results,
            }, saved_results

            for model, expected in ((FAILED_MODEL, failed_results), (empty_model, [])):
                encoded_model = quote(model, safe='')
                result = request_json(
                    f'{base_url}/api/demo/v2/model-versions/{version_id}'
                    f'/models/{encoded_model}/test-results'
                )
                assert result == {
                    'version_id': version_id,
                    'model_name': model,
                    'test_results': expected,
                }, result

            browser = subprocess.run(
                [
                    'node', str(ROOT / 'scripts' / 'smoke_model_test_results_browser.mjs'),
                    base_url, version_id, FAILED_MODEL, empty_model,
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            if browser.stdout:
                print(browser.stdout, end='')
            if browser.stderr:
                print(browser.stderr, end='', file=sys.stderr)
            if browser.returncode:
                raise RuntimeError(f'模型测试结果浏览器实跑失败，退出码 {browser.returncode}')
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()

    print('模型测试结果 smoke 校验通过：真实服务 API 与 /studio 失败及空结果 UI 均正确。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
