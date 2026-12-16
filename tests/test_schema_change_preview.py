import json
from http.server import ThreadingHTTPServer
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from warehouse_demo import server, studio


@pytest.fixture
def schema_change_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'ROOT', tmp_path)
    data_directory = tmp_path / '.demo-data'
    monkeypatch.setenv('WAREHOUSE_STUDIO_DATA', str(data_directory))

    before = {
        'tables': [
            {
                'name': 'ods_orders',
                'layer': 'ODS',
                'source': 'orders',
                'columns': [
                    {'name': 'amount', 'type': 'INTEGER'},
                    {'name': 'obsolete', 'type': 'TEXT'},
                ],
            },
            {
                'name': 'dwd_orders',
                'layer': 'DWD',
                'source': 'ods_orders',
                'columns': [
                    {'name': 'amount', 'type': 'INTEGER', 'source_column': 'amount'},
                    {'name': 'obsolete', 'type': 'TEXT', 'source_column': 'obsolete'},
                ],
            },
            {
                'name': 'dws_orders',
                'layer': 'DWS',
                'source': 'dwd_orders',
                'columns': [
                    {'name': 'total_amount', 'type': 'INTEGER', 'source_column': 'amount', 'expression': 'sum'},
                    {'name': 'obsolete_copy', 'type': 'TEXT', 'source_column': 'obsolete'},
                ],
            },
        ]
    }
    after = {
        'tables': [
            {
                'name': 'ods_orders',
                'layer': 'ODS',
                'source': 'orders',
                'columns': [
                    {'name': 'amount', 'type': 'BIGINT'},
                    {'name': 'new_field', 'type': 'TEXT'},
                ],
            },
            {
                'name': 'dwd_orders',
                'layer': 'DWD',
                'source': 'ods_orders',
                'columns': [
                    {'name': 'amount', 'type': 'BIGINT', 'source_column': 'amount'},
                    {'name': 'new_field', 'type': 'TEXT', 'source_column': 'new_field'},
                ],
            },
            {
                'name': 'dws_orders',
                'layer': 'DWS',
                'source': 'dwd_orders',
                'columns': [
                    {'name': 'total_amount', 'type': 'BIGINT', 'source_column': 'amount', 'expression': 'sum'},
                    {'name': 'new_field_copy', 'type': 'TEXT', 'source_column': 'new_field'},
                ],
            },
        ]
    }
    before_id, after_id = 'a' * 32, 'b' * 32
    studio._persist_model_version(data_directory, before_id, before)
    studio._persist_model_version(data_directory, after_id, after)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{httpd.server_port}', before_id, after_id
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def post_json(api, path, payload):
    request = Request(
        api[0] + path,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.loads(response.read())


def test_saved_version_diff_and_column_impact_cover_schema_changes(schema_change_api):
    _, before_id, after_id = schema_change_api
    status, report = post_json(schema_change_api, '/api/demo/v2/model-diff', {
        'left_id': before_id,
        'right_id': after_id,
    })

    assert status == 200
    fields = {
        (change['table'], change['name']): change
        for change in report['diff']['fields']
    }
    assert fields[('ods_orders', 'new_field')]['change'] == 'added'
    assert fields[('ods_orders', 'obsolete')]['change'] == 'removed'
    amount_change = fields[('ods_orders', 'amount')]
    assert amount_change['change'] == 'modified'
    assert amount_change['changes']['type'] == {
        'before': 'INTEGER',
        'after': 'BIGINT',
    }

    impact_requests = (
        (after_id, 'new_field', 'added', {'dwd_orders.new_field', 'dws_orders.new_field_copy'}),
        (before_id, 'obsolete', 'removed', {'dwd_orders.obsolete', 'dws_orders.obsolete_copy'}),
        (before_id, 'amount', 'type_incompatible', {'dwd_orders.amount', 'dws_orders.total_amount'}),
    )
    for version_id, field, change, expected_assets in impact_requests:
        status, impact = post_json(schema_change_api, '/api/demo/v2/column-impact', {
            'version_id': version_id,
            'table': 'ods_orders',
            'field': field,
            'change': change,
            **({'new_type': 'BIGINT'} if change == 'type_incompatible' else {}),
        })
        assert status == 200
        assert impact['status'] == 'impacts'
        assert {asset['location'] for asset in impact['impacted_assets']} == expected_assets
