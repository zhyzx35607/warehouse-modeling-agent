"""通过本地应用运行示例模型并检查多结果集 Excel 导出。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]


def read_json(url: str) -> dict:
    with urlopen(url, timeout=15) as response:
        return json.load(response)


def read_json_response(request: Request) -> dict:
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')
        raise AssertionError(f'示例模型运行失败（HTTP {exc.code}）：{detail}') from exc


def main() -> None:
    app = subprocess.Popen(
        [sys.executable, '-m', 'warehouse_demo', '--serve', '--port', '0'],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    run_directory = None
    try:
        ready_line = app.stdout.readline() if app.stdout else ''
        match = re.search(r':(\d+)/demo(?:\s|$)', ready_line)
        if not match:
            raise RuntimeError(f'本地应用未能启动：{ready_line.strip()}')
        base_url = f'http://127.0.0.1:{match.group(1)}'

        health = read_json(base_url + '/health')
        assert health['status'] == 'ok', '本地应用健康检查失败'

        run_request = Request(
            base_url + '/api/demo/run',
            data=json.dumps({'orders': 12, 'seed': 4}).encode(),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        report = read_json_response(run_request)
        assert report['status'] == 'passed', '示例模型运行未通过'
        run_id = report['run_id']
        run_directory = ROOT / '.demo-data' / run_id

        tables = ['orders', 'dwd_order', 'ads_daily_sales']
        export_request = Request(
            f'{base_url}/api/demo/runs/{run_id}/export.xlsx',
            data=json.dumps({'tables': tables}).encode(),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with tempfile.TemporaryDirectory(
            prefix='warehouse-excel-export-', dir=os.environ.get('TMPDIR') or None
        ) as temp_directory:
            workbook_path = Path(temp_directory) / f'{run_id}.xlsx'
            with urlopen(export_request, timeout=15) as response:
                assert response.headers.get_content_type() == (
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                ), '导出响应不是 Excel 工作簿'
                assert response.headers.get_filename() == f'{run_id}.xlsx'
                workbook_path.write_bytes(response.read())
            assert workbook_path.is_file() and workbook_path.stat().st_size > 0

            workbook = load_workbook(workbook_path, data_only=True)
            try:
                assert workbook.sheetnames == tables, workbook.sheetnames
                for table in tables:
                    expected = read_json(
                        f'{base_url}/api/demo/runs/{run_id}/tables/{table}?limit=25'
                    )
                    sheet = workbook[table]
                    rows = sheet.iter_rows(values_only=True)
                    assert tuple(next(rows)) == tuple(expected['columns']), f'{table} 列标题不符'
                    assert all(
                        cell.comment and cell.comment.text.startswith('数据类型：')
                        for cell in sheet[1]
                    ), f'{table} 列标题缺少数据类型提示'
                    assert tuple(next(rows)) == tuple(expected['rows'][0]), f'{table} 首行数据不符'
                    assert sheet.max_row - 1 == expected['total'], f'{table} 结果行数不符'
            finally:
                workbook.close()
        print(f'PASS: 已运行 {run_id} 并打开 Excel 文件核对工作表、列标题和真实结果行')
    finally:
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait(timeout=5)
        if app.stdout:
            app.stdout.close()
        if run_directory is not None:
            shutil.rmtree(run_directory, ignore_errors=True)


if __name__ == '__main__':
    main()
