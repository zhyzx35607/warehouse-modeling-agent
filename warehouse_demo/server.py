"""Local warehouse lab: CSV import, immutable runs, previews, diagnostics and exports."""
from __future__ import annotations
import csv
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
import uuid
from zipfile import ZIP_DEFLATED, ZipFile
from .pipeline import run
from . import history, studio
from . import join_workbench
from . import pivot_explorer
from .column_lineage import ecommerce_lineage, trace_impact
from .model_dependencies import model_dependencies
from .sources import COLUMNS, MAX_SOURCE_BYTES, parse_sources
from .serialization import browser_safe
from warehouse_modeling_agent.revenue_drivers import analyze_csv, export_csv, export_html, preview_csv
from warehouse_modeling_agent.customer_segments import analyze_orders as analyze_customer_segments
from warehouse_modeling_agent.customer_segments import export_csv as export_customer_segments
from warehouse_modeling_agent.customer_segments import preview_csv as preview_customer_segments
from warehouse_modeling_agent.sample_cleaning import clean_csv
from warehouse_modeling_agent import column_profile
from warehouse_modeling_agent.value_mapping import (
    apply_value_mapping,
    common_column_values,
    preview_value_mapping,
)
from warehouse_modeling_agent.column_split_merge import (
    apply_merge,
    apply_split,
    preview_merge,
    preview_split,
)
from warehouse_modeling_agent.query_presets import (
    apply_preset,
    create_preset,
    delete_preset,
    list_presets,
    rename_preset,
)
from warehouse_modeling_agent.data_chart_export import build_chart_data
from warehouse_modeling_agent.group_summary import (
    export_csv as export_group_summary_csv,
    summarize_csv,
)

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_DIST = ROOT / 'dashboard' / 'dist'
DBT_SCAFFOLD_MAX_REQUEST_BYTES = MAX_SOURCE_BYTES * 2 + 65536


def _model_version_response(data_directory, version_id):
    metadata, blueprint = studio.get_model_version(data_directory, version_id)
    lineage, unresolved_lineage = studio.blueprint_lineage_details(blueprint)
    return {
        'version': metadata,
        'blueprint': blueprint,
        'lineage': lineage,
        'unresolved_lineage': unresolved_lineage,
    }


def _model_diff_response(data_directory, left_id, right_id):
    if left_id == right_id:
        raise ValueError('Choose two different model versions')
    left_metadata, _ = studio.get_model_version(data_directory, left_id)
    right_metadata, _ = studio.get_model_version(data_directory, right_id)
    return {
        'left': left_metadata,
        'right': right_metadata,
        'diff': studio.compare_model_versions(data_directory, left_id, right_id),
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DASHBOARD_DIST), **kwargs)

    def send_bytes(self, data, content_type, status=200, filename=None, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        if filename:
            try:
                filename.encode('ascii')
            except UnicodeEncodeError:
                fallback = re.sub(r'[^A-Za-z0-9._-]', '_', filename) or 'download'
                encoded_filename = quote(filename, safe='')
                disposition = (
                    f"attachment; filename*=UTF-8''{encoded_filename}; "
                    f'filename="{fallback}"'
                )
            else:
                disposition = f'attachment; filename="{filename}"'
            self.send_header('Content-Disposition', disposition)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, value, status=200, headers=None):
        return self.send_bytes(
            json.dumps(browser_safe(value), ensure_ascii=False).encode(),
            'application/json; charset=utf-8',
            status,
            headers=headers,
        )

    def do_GET(self):
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)
        try:
            if path == '/health':
                return self.send_json({'status': 'ok', 'mode': 'offline-demo', 'version': '0.2.0', 'summary': 'SQLite 本地数据实验室'})
            if path == '/api/demo/v2/lineage':
                return self.send_json({'lineage': ecommerce_lineage()})
            if path == '/api/demo/v2/model-diff':
                return self.send_json(
                    {'detail': 'Model diff requests must use POST'},
                    405,
                    headers={'Allow': 'POST'},
                )
            if path == '/api/demo/v2/model-dependencies':
                return self.send_json(
                    {'detail': 'Model dependency requests must use POST'},
                    405,
                    headers={'Allow': 'POST'},
                )
            if path == '/api/demo/v2/query-preview':
                return self.send_json(
                    {'detail': 'Query preview requests must use POST'},
                    405,
                    headers={'Allow': 'POST'},
                )
            if path == '/api/demo/v2/model-versions':
                return self.send_json({
                    'versions': studio.list_model_versions(studio.data_directory(ROOT)),
                })
            if path.startswith('/api/demo/v2/model-versions/'):
                suffix = path[len('/api/demo/v2/model-versions/'):]
                parts = suffix.split('/')
                if (
                    len(parts) == 4
                    and parts[1] == 'models'
                    and parts[3] == 'test-results'
                ):
                    version_id = unquote(parts[0])
                    if not re.fullmatch(r'[0-9a-f]{32}', version_id):
                        return self.send_json({'detail': 'Invalid model version ID'}, 400)
                    model_name = unquote(parts[2])
                    return self.send_json({
                        'version_id': version_id,
                        'model_name': model_name,
                        'test_results': studio.model_test_results(
                            studio.data_directory(ROOT), version_id, model_name
                        ),
                    })
                version_id = unquote(suffix)
                if not re.fullmatch(r'[0-9a-f]{32}', version_id):
                    return self.send_json({'detail': 'Invalid model version ID'}, 400)
                return self.send_json(
                    _model_version_response(studio.data_directory(ROOT), version_id)
                )
            if path.startswith('/api/demo/v2/model-diff/'):
                suffix = path[len('/api/demo/v2/model-diff/'):]
                if not suffix.endswith('.json'):
                    return self.send_json({'detail': 'Unknown model diff route'}, 404)
                parts = suffix[:-5].split('/')
                if len(parts) != 2 or any(
                    not re.fullmatch(r'[0-9a-f]{32}', unquote(part)) for part in parts
                ):
                    return self.send_json({'detail': 'Invalid model version ID'}, 400)
                report = _model_diff_response(
                    studio.data_directory(ROOT), *(unquote(part) for part in parts)
                )
                content = json.dumps(
                    browser_safe(report), ensure_ascii=False, indent=2
                ).encode('utf-8')
                return self.send_bytes(
                    content, 'application/json; charset=utf-8', filename='model-diff.json'
                )
            if path.startswith('/api/demo/v2/database/'):
                identifier = path.rsplit('/', 1)[-1]
                if not re.fullmatch('[a-f0-9]{32}', identifier):
                    raise ValueError('Invalid studio database ID')
                database = studio.data_directory(ROOT) / 'studio' / (identifier + '.sqlite')
                return self.send_bytes(database.read_bytes(), 'application/vnd.sqlite3', filename='warehouse.sqlite')
            if path == '/api/demo/info':
                return self.send_json({'mode': 'offline-demo', 'planner': 'deterministic', 'live_engine': False, 'csv_schema': COLUMNS})
            if path == '/api/demo/join/datasets':
                return self.send_json({'datasets': join_workbench.list_datasets(studio.data_directory(ROOT))})
            if path.startswith('/api/demo/data-chart/'):
                identifier = unquote(path[len('/api/demo/data-chart/'):])
                if not identifier or '/' in identifier:
                    return self.send_json({'detail': '数据表编号无效'}, 404)
                category_field = query.get('category', [''])[0]
                value_field = query.get('value', [''])[0]
                source = join_workbench.get_dataset(studio.data_directory(ROOT), identifier)
                try:
                    chart = build_chart_data(source['csv_text'], category_field, value_field)
                except (ValueError, TypeError) as error:
                    return self.send_json({'detail': str(error)}, 400)
                return self.send_json({
                    **chart,
                    'category_field': category_field,
                    'value_field': value_field,
                })
            if path == '/api/demo/join/examples':
                examples = join_workbench.load_examples(
                    studio.data_directory(ROOT), ROOT / 'examples' / 'join-workbench'
                )
                return self.send_json(examples)
            if path.startswith('/api/demo/join/datasets/'):
                parts = [unquote(part) for part in path[len('/api/demo/join/datasets/'):].split('/')]
                identifier = parts[0]
                if len(parts) == 1:
                    return self.send_json(join_workbench.get_dataset(studio.data_directory(ROOT), identifier))
                if len(parts) == 2 and parts[1] == 'query-presets':
                    data_directory = studio.data_directory(ROOT)
                    join_workbench.get_dataset(data_directory, identifier)
                    return self.send_json({'presets': list_presets(data_directory, identifier)})
                if len(parts) == 4 and parts[1] == 'query-presets' and parts[3] == 'export.csv':
                    data_directory = studio.data_directory(ROOT)
                    source = join_workbench.get_dataset(data_directory, identifier)
                    preset = next(
                        (item for item in list_presets(data_directory, identifier) if item.get('id') == parts[2]),
                        None,
                    )
                    if preset is None:
                        raise FileNotFoundError('Query preset not found')
                    result = apply_preset(source['csv_text'], preset)
                    return self.send_bytes(
                        result['csv'].encode('utf-8'),
                        'text/csv; charset=utf-8',
                        filename='filtered-results.csv',
                    )
                if len(parts) == 2 and parts[1] == 'quality':
                    source = join_workbench.get_dataset(studio.data_directory(ROOT), identifier)
                    preview = clean_csv(source['csv_text'])
                    return self.send_json({
                        'dataset': source['dataset'],
                        'quality': {**preview['quality'], 'source': source['dataset']['name']},
                        'profiles': column_profile.profile_columns(preview['columns'], preview['rows']),
                        'columns': preview['columns'],
                        'rows': preview['rows'][:100],
                        'row_count': preview['row_count'],
                        'truncated': preview['row_count'] > 100,
                    })
                if len(parts) == 3 and parts[1] == 'column-profile' and parts[2] in {'export.csv', 'export.md'}:
                    source = join_workbench.get_dataset(studio.data_directory(ROOT), identifier)
                    preview = clean_csv(source['csv_text'])
                    profiles = column_profile.profile_columns(preview['columns'], preview['rows'])
                    dataset_name = source['dataset']['name']
                    if parts[2] == 'export.csv':
                        content = column_profile.export_csv(profiles).encode('utf-8-sig')
                        return self.send_bytes(
                            content,
                            'text/csv; charset=utf-8',
                            filename=f'{dataset_name}-字段概览.csv',
                        )
                    content = column_profile.export_markdown(profiles, dataset_name, preview['row_count'])
                    return self.send_bytes(
                        content.encode('utf-8'),
                        'text/markdown; charset=utf-8',
                        filename=f'{dataset_name}-字段概览.md',
                    )
                if len(parts) == 4 and parts[1] == 'columns' and parts[3] == 'profile':
                    source = join_workbench.get_dataset(studio.data_directory(ROOT), identifier)
                    preview = clean_csv(source['csv_text'])
                    column = parts[2]
                    if column not in preview['columns']:
                        return self.send_json({'detail': '字段不存在'}, 404)
                    return self.send_json(column_profile.profile_values(
                        (row[column] for row in preview['rows']),
                        column_name=column,
                    ))
                if len(parts) == 4 and parts[1] == 'columns' and parts[3] == 'values':
                    source = join_workbench.get_dataset(studio.data_directory(ROOT), identifier)
                    return self.send_json({
                        'values': common_column_values(source['csv_text'], parts[2]),
                    })
                if len(parts) == 2 and parts[1] == 'csv':
                    metadata, content = join_workbench.dataset_csv(studio.data_directory(ROOT), identifier)
                    return self.send_bytes(
                        content, 'text/csv; charset=utf-8', filename=metadata['name']
                    )
                return self.send_json({'detail': 'Unknown route'}, 404)
            if path.startswith('/api/demo/data-dictionary/'):
                from warehouse_modeling_agent.column_dictionary import (
                    build_dictionary,
                    export_csv as export_dictionary_csv,
                    export_markdown,
                )

                parts = path[len('/api/demo/data-dictionary/'):].split('/')
                identifier = parts[0]
                if len(parts) == 1:
                    data_directory = studio.data_directory(ROOT)
                    source = join_workbench.get_dataset(data_directory, identifier)
                    _, metadata_path = join_workbench._paths(data_directory, identifier)
                    metadata = join_workbench._read_metadata(metadata_path)
                    dictionary = build_dictionary(
                        source['csv_text'], source['dataset'], metadata.get('field_notes')
                    )
                    return self.send_json(dictionary)
                if len(parts) == 2 and parts[1] in {'export.csv', 'export.md'}:
                    data_directory = studio.data_directory(ROOT)
                    source = join_workbench.get_dataset(data_directory, identifier)
                    _, metadata_path = join_workbench._paths(data_directory, identifier)
                    metadata = join_workbench._read_metadata(metadata_path)
                    dictionary = build_dictionary(
                        source['csv_text'], source['dataset'], metadata.get('field_notes')
                    )
                    if parts[1] == 'export.csv':
                        content = export_dictionary_csv(dictionary)
                        if isinstance(content, str):
                            content = content.encode('utf-8-sig')
                        return self.send_bytes(
                            content, 'text/csv; charset=utf-8', filename='data-dictionary.csv'
                        )
                    content = export_markdown(dictionary)
                    if isinstance(content, str):
                        content = content.encode('utf-8')
                    return self.send_bytes(
                        content, 'text/markdown; charset=utf-8', filename='data-dictionary.md'
                    )
                return self.send_json({'detail': 'Unknown route'}, 404)
            if path.startswith('/api/demo/dbt-scaffold/'):
                return self.send_json({'detail': 'dbt 草稿接口请使用 POST'}, 405)
            if path == '/api/demo/pivot/datasets':
                return self.send_json({'datasets': pivot_explorer.datasets(studio.data_directory(ROOT))})
            if path.startswith('/api/demo/pivot/datasets/'):
                parts = path[len('/api/demo/pivot/datasets/'):].split('/')
                if len(parts) == 2 and parts[1] == 'columns':
                    return self.send_json({
                        'columns': pivot_explorer.columns(studio.data_directory(ROOT), parts[0])
                    })
                return self.send_json({'detail': 'Unknown route'}, 404)
            if path == '/api/demo/pivot/views':
                dataset_id = query.get('dataset_id', [''])[0]
                return self.send_json({
                    'views': pivot_explorer.list_views(studio.data_directory(ROOT), dataset_id)
                })
            if path.startswith('/api/demo/pivot/views/'):
                parts = path[len('/api/demo/pivot/views/'):].split('/')
                if len(parts) == 1:
                    return self.send_json({'view': pivot_explorer.get_view(studio.data_directory(ROOT), parts[0])})
                if len(parts) == 2 and parts[1] == 'export.csv':
                    data = pivot_explorer.export_csv(studio.data_directory(ROOT), parts[0])
                    return self.send_bytes(data, 'text/csv; charset=utf-8', filename='pivot-result.csv')
                return self.send_json({'detail': 'Unknown route'}, 404)
            if path.startswith('/api/demo/conversion-funnels/'):
                return self.send_json({'detail': '转化漏斗接口请使用 POST'}, 405)
            if path.startswith('/api/demo/revenue-drivers/'):
                return self.send_json({'detail': 'Revenue driver requests must use POST'}, 405)
            if path.startswith('/api/demo/customer-segments/'):
                return self.send_json({'detail': 'Customer segment requests must use POST'}, 405)
            if path == '/api/demo/template.zip':
                return self.send_bytes(history.zip_template(), 'application/zip', filename='warehouse-csv-template.zip')
            if path == '/api/demo/runs':
                return self.send_json(history.list_runs(ROOT))
            if path == '/api/demo/compare':
                return self.send_json(history.compare_runs(ROOT, query.get('left', [''])[0], query.get('right', [''])[0]))
            if path.startswith('/api/demo/runs/'):
                parts = path[len('/api/demo/runs/'):].split('/')
                run_id = parts[0]
                if len(parts) == 1:
                    return self.send_json(history.get_run(ROOT, run_id))
                if len(parts) == 2 and parts[1] == 'export.zip':
                    return self.send_bytes(history.zip_artifacts(ROOT, run_id), 'application/zip', filename=f'{run_id}.zip')
                if len(parts) == 2 and parts[1] == 'export.xlsx':
                    return self.send_json({'detail': 'Excel export requires POST with a tables array'}, 405)
                if len(parts) == 3 and parts[1] == 'artifacts':
                    artifact = history.artifact_path(ROOT, run_id, parts[2])
                    return self.send_bytes(artifact.read_bytes(), 'application/octet-stream', filename=parts[2])
                if len(parts) == 3 and parts[1] == 'tables':
                    return self.send_json(history.preview_table(ROOT, run_id, parts[2], int(query.get('limit', ['25'])[0]), int(query.get('offset', ['0'])[0])))
                if len(parts) == 4 and parts[1] == 'tables' and parts[3] == 'quality':
                    return self.send_json(history.quality_table(ROOT, run_id, parts[2]))
                return self.send_json({'detail': 'Unknown route'}, 404)
            if path.startswith('/api/') or path.startswith('/ws'):
                return self.send_json({'detail': 'This endpoint requires the live server; offline lab supports /api/demo/* only.'}, 409)
            if not (DASHBOARD_DIST/'index.html').exists():
                return self.send_json({'detail': 'Build dashboard with npm ci && npm run build, or use CLI: python -m warehouse_demo'}, 503)
            if '.' not in path.rsplit('/', 1)[-1]:
                self.path = '/index.html'
            return super().do_GET()
        except FileNotFoundError:
            return self.send_json({'detail': '数据集或筛选方案不存在'}, 404)
        except (ValueError, TypeError):
            return self.send_json({'detail': 'Invalid run, artifact or query parameters'}, 400)
        except Exception:
            return self.send_json({'detail': 'Could not read the local run'}, 500)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                return self.send_json({'detail': 'Same-origin requests only'}, 403)
            model_test_results_parts = None
            model_versions_prefix = '/api/demo/v2/model-versions/'
            if path.startswith(model_versions_prefix):
                parts = path[len(model_versions_prefix):].split('/')
                if (
                    len(parts) == 4
                    and parts[1] == 'models'
                    and parts[3] == 'test-results'
                ):
                    model_test_results_parts = parts
            if (
                path == '/api/demo/v2/model-versions'
                or (path.startswith(model_versions_prefix) and model_test_results_parts is None)
                or path.startswith('/api/demo/v2/model-diff/')
            ):
                return self.send_json(
                    {'detail': 'Model version routes must use GET'},
                    405,
                    headers={'Allow': 'GET'},
                )
            size = int(self.headers.get('Content-Length', '0'))
            query_preview_request = path == '/api/demo/v2/query-preview'
            version_two = path in {
                '/api/demo/v2/profile', '/api/demo/v2/compile',
                '/api/demo/v2/preview',
                '/api/demo/v2/scd2', '/api/demo/v2/sql-lineage',
                '/api/demo/v2/model-lineage-export',
                '/api/demo/v2/model-dependencies',
            }
            column_impact_request = path == '/api/demo/v2/column-impact'
            model_diff_request = path == '/api/demo/v2/model-diff'
            join_workbench_request = path.startswith('/api/demo/join/')
            data_dictionary_request = path.startswith('/api/demo/data-dictionary/')
            dbt_scaffold_request = path.startswith('/api/demo/dbt-scaffold/')
            pivot_explorer_request = path.startswith('/api/demo/pivot/')
            group_summary_request = path.startswith('/api/demo/group-summary/')
            revenue_drivers = path.startswith('/api/demo/revenue-drivers/')
            inventory_analysis = path == '/api/demo/inventory-planner/analyze'
            customer_segments = path.startswith('/api/demo/customer-segments/')
            conversion_funnels = path.startswith('/api/demo/conversion-funnels/')
            cohort_analysis = path == '/api/demo/cohorts/analyze'
            retention_analysis = path == '/api/demo/retention-cohorts/analyze'
            revenue_analysis = path.startswith('/api/demo/revenue-drivers/')
            maximum = (
                studio._QUERY_PREVIEW_REQUEST_LIMIT
                if query_preview_request
                else studio._MODEL_TEST_RESULTS_REQUEST_LIMIT
                if model_test_results_parts
                else studio.MAX_REQUEST
                if version_two or model_diff_request or inventory_analysis or customer_segments or conversion_funnels or cohort_analysis or retention_analysis or revenue_analysis
                else 65536 if column_impact_request
                else MAX_SOURCE_BYTES * 2 + 65536 if path == '/api/demo/join/datasets'
                else 65536 if join_workbench_request or pivot_explorer_request or group_summary_request or data_dictionary_request
                else DBT_SCAFFOLD_MAX_REQUEST_BYTES if dbt_scaffold_request
                else MAX_SOURCE_BYTES * 2 if path == '/api/demo/import' else 4096
            )
            if not 0 <= size <= maximum:
                raise ValueError('Invalid request size')
            payload = json.loads(self.rfile.read(size) or '{}')
            if not isinstance(payload, dict):
                raise ValueError('Request body must be a JSON object')
            if model_test_results_parts:
                version_id = unquote(model_test_results_parts[0])
                if not re.fullmatch(r'[0-9a-f]{32}', version_id):
                    raise ValueError('Invalid model version ID')
                model_name = unquote(model_test_results_parts[2])
                if set(payload) != {'test_results'}:
                    raise ValueError('Provide test_results')
                results = studio.save_model_test_results(
                    studio.data_directory(ROOT),
                    version_id,
                    model_name,
                    payload['test_results'],
                )
                return self.send_json({
                    'version_id': version_id,
                    'model_name': model_name,
                    'test_results': results,
                })
            if query_preview_request:
                try:
                    result = studio.preview_query(studio.data_directory(ROOT), payload)
                except FileNotFoundError as exc:
                    return self.send_json({'detail': str(exc)}, 404)
                return self.send_json(result)
            if model_diff_request:
                if set(payload) == {'before', 'after'}:
                    payload = {'left_id': payload['before'], 'right_id': payload['after']}
                elif set(payload) != {'left_id', 'right_id'}:
                    raise ValueError('Provide left_id and right_id model version IDs')
                if any(
                    not isinstance(payload[key], str)
                    for key in ('left_id', 'right_id')
                ):
                    raise ValueError('Provide left_id and right_id model version IDs')
                if not all(
                    re.fullmatch(r'[0-9a-f]{32}', payload[key])
                    for key in ('left_id', 'right_id')
                ):
                    raise ValueError('Invalid model version ID')
                return self.send_json(_model_diff_response(
                    studio.data_directory(ROOT), payload['left_id'], payload['right_id']
                ))
            if path == '/api/demo/v2/model-dependencies':
                if set(payload) != {'blueprint', 'table'}:
                    raise ValueError('Provide blueprint and table')
                if not isinstance(payload['blueprint'], dict):
                    raise ValueError('blueprint must be a JSON object')
                if not isinstance(payload['table'], str) or not payload['table'].strip():
                    raise ValueError('table must be non-empty text')
                return self.send_json(model_dependencies(payload['blueprint'], payload['table']))
            if column_impact_request:
                change = payload.get('change')
                if change not in {'added', 'removed', 'renamed', 'type_incompatible'}:
                    raise ValueError('change must be added, removed, renamed or type_incompatible')
                expected = {'version_id', 'table', 'field', 'change'}
                if change == 'renamed':
                    expected.add('new_name')
                elif change == 'type_incompatible':
                    expected.add('new_type')
                if set(payload) != expected:
                    missing = expected - set(payload)
                    if missing:
                        raise ValueError(f"Provide {', '.join(sorted(missing))} for this column change")
                    raise ValueError('Provide the fields required for this column change')
                if not isinstance(payload['version_id'], str) or not re.fullmatch(
                    r'[0-9a-f]{32}', payload['version_id']
                ):
                    raise ValueError('Invalid model version ID')
                if any(
                    not isinstance(payload[key], str)
                    or not payload[key].strip()
                    or len(payload[key]) > 255
                    for key in ('table', 'field')
                ):
                    raise ValueError('table and field must be non-empty text of at most 255 characters')
                if change == 'renamed' and (
                    not isinstance(payload['new_name'], str)
                    or not payload['new_name'].strip()
                    or len(payload['new_name']) > 255
                ):
                    raise ValueError('new_name must be non-empty text of at most 255 characters')
                if change == 'type_incompatible' and (
                    not isinstance(payload['new_type'], str)
                    or not payload['new_type'].strip()
                    or len(payload['new_type']) > 255
                ):
                    raise ValueError('new_type must be non-empty text of at most 255 characters')

                data_directory = studio.data_directory(ROOT)
                _, blueprint = studio.get_model_version(data_directory, payload['version_id'])
                source_field = f"{payload['table']}.{payload['field']}"
                tables = blueprint.get('tables', []) if isinstance(blueprint, dict) else []
                field_exists = any(
                    table.get('name') == payload['table']
                    and any(
                        isinstance(column, dict) and column.get('name') == payload['field']
                        for column in (
                            table.get('columns')
                            if 'columns' in table else table.get('fields', [])
                        )
                    )
                    for table in tables
                    if (
                        isinstance(table, dict)
                        and isinstance(
                            table.get('columns')
                            if 'columns' in table else table.get('fields', []),
                            list,
                        )
                    )
                )
                response = {
                    'status': 'missing_field',
                    'source_field': source_field,
                    'change': change,
                    'impacted_assets': [],
                    'cycle_edges': [],
                }
                if not field_exists:
                    return self.send_json(response)

                trace = trace_impact(studio.blueprint_lineage(blueprint), source_field)
                response.update({
                    'status': (
                        'cycle' if trace['cycle'] else
                        'impacts' if trace['references'] else 'no_impact'
                    ),
                    'impacted_assets': trace['references'],
                    'cycle_edges': trace['cycle_edges'],
                })
                return self.send_json(response)
            if dbt_scaffold_request:
                from warehouse_modeling_agent.column_dictionary import build_dictionary
                from warehouse_modeling_agent.dbt_scaffold import generate_dbt_scaffold

                parts = path[len('/api/demo/dbt-scaffold/'):].split('/')
                if len(parts) not in {1, 2} or (
                    len(parts) == 2
                    and parts[1] not in {'download', 'preview', 'preview.csv'}
                ):
                    return self.send_json({'detail': 'Unknown dbt scaffold route'}, 404)
                dataset_id = parts[0]
                if not re.fullmatch(r'[a-f0-9]{32}', dataset_id):
                    raise ValueError('数据表编号无效')
                if len(parts) == 2 and parts[1] in {'preview', 'preview.csv'}:
                    if set(payload) - {'sql', 'limit'} or 'sql' not in payload:
                        raise ValueError('SQL 预览仅接受 SQL 和行数上限')
                    sql = payload['sql']
                    limit = payload.get('limit', 100)
                    if not isinstance(sql, str) or not sql.strip() or len(sql.encode('utf-8')) > 65536:
                        raise ValueError('SQL 必须是非空文本且不超过 64 KiB')
                    if type(limit) is not int or not 1 <= limit <= 100:
                        raise ValueError('预览行数必须是 1 到 100 之间的整数')
                    from warehouse_modeling_agent.sql_preview import preview_sql

                    source = join_workbench.get_dataset(studio.data_directory(ROOT), dataset_id)
                    result = preview_sql(
                        sql, {source['dataset']['name']: source['csv_text']}, limit=limit
                    )
                    if parts[1] == 'preview':
                        return self.send_json(result)
                    output = StringIO(newline='')
                    writer = csv.writer(output)
                    writer.writerow([column['name'] for column in result['columns']])
                    writer.writerows(result['rows'])
                    return self.send_bytes(
                        output.getvalue().encode('utf-8-sig'),
                        'text/csv; charset=utf-8',
                        filename='sql-preview.csv',
                    )
                if set(payload) - {'model_name', 'fields', 'primary_keys', 'sql', 'schema_yml'}:
                    raise ValueError('仅支持模型名称、字段、主键候选和生成文件内容')
                if not {'model_name', 'fields', 'primary_keys'} <= set(payload):
                    raise ValueError('请提供模型名称、字段和主键候选')
                if not isinstance(payload['model_name'], str) or not isinstance(payload['fields'], list):
                    raise ValueError('模型名称必须是文本，字段必须是列表')
                if not isinstance(payload['primary_keys'], list) or any(
                    not isinstance(column, str) for column in payload['primary_keys']
                ):
                    raise ValueError('主键候选必须是字段名列表')

                data_directory = studio.data_directory(ROOT)
                source = join_workbench.get_dataset(data_directory, dataset_id)
                _, metadata_path = join_workbench._paths(data_directory, dataset_id)
                metadata = join_workbench._read_metadata(metadata_path)
                dictionary = build_dictionary(
                    source['csv_text'], source['dataset'], metadata.get('field_notes')
                )
                dictionary_fields = {field['column']: field for field in dictionary['fields']}
                selected_fields = []
                seen_fields = set()
                for field in payload['fields']:
                    if not isinstance(field, dict) or set(field) - {'column', 'data_type', 'description'}:
                        raise ValueError('每个入模字段只能包含字段名、字段类型和业务说明')
                    column = field.get('column')
                    data_type = field.get('data_type')
                    if not isinstance(column, str) or column not in dictionary_fields:
                        raise ValueError(f'字段不属于当前数据表：{column}')
                    if column in seen_fields:
                        raise ValueError(f'入模字段重复：{column}')
                    if data_type not in {'boolean', 'integer', 'number', 'date', 'datetime', 'text'}:
                        raise ValueError(f'字段“{column}”的数据类型无效')
                    description = field.get('description', dictionary_fields[column]['description'])
                    if not isinstance(description, str) or len(description) > 1000:
                        raise ValueError(f'字段“{column}”的业务说明不能超过 1000 个字符')
                    selected_fields.append({
                        'column': column,
                        'data_type': data_type,
                        'description': description.strip(),
                    })
                    seen_fields.add(column)
                if not selected_fields:
                    raise ValueError('请至少选择一个入模字段')
                scaffold = generate_dbt_scaffold(
                    payload['model_name'],
                    selected_fields,
                    payload['primary_keys'],
                    source_name='imported_data',
                    source_schema='main',
                    source_table=Path(source['dataset']['name']).stem,
                )
                if len(parts) == 1:
                    if 'sql' in payload or 'schema_yml' in payload:
                        raise ValueError('生成预览不接受手动文件内容')
                    return self.send_json(scaffold)

                if ('sql' in payload) != ('schema_yml' in payload):
                    raise ValueError('下载编辑后的草稿时需同时提供 SQL 和 schema.yml')
                sql = payload.get('sql', scaffold['sql'])
                schema_yml = payload.get('schema_yml', scaffold['schema_yml'])
                if not isinstance(sql, str) or not isinstance(schema_yml, str):
                    raise ValueError('SQL 和 schema.yml 内容必须是文本')
                if len(sql.encode('utf-8')) + len(schema_yml.encode('utf-8')) > 1024 * 1024:
                    raise ValueError('草稿文件总大小不能超过 1 MiB')
                archive = BytesIO()
                with ZipFile(archive, 'w', ZIP_DEFLATED) as bundle:
                    bundle.writestr(f"models/{scaffold['model_name']}.sql", sql)
                    bundle.writestr('models/schema.yml', schema_yml)
                return self.send_bytes(
                    archive.getvalue(), 'application/zip',
                    filename=f"{scaffold['model_name']}.zip",
                )
            if join_workbench_request:
                data_directory = studio.data_directory(ROOT)
                if path == '/api/demo/join/datasets':
                    if set(payload) != {'name', 'csv_text'}:
                        raise ValueError('Provide a dataset name and CSV text')
                    return self.send_json(join_workbench.upload_dataset(
                        data_directory, payload['name'], payload['csv_text']
                    ))
                if path.startswith('/api/demo/join/datasets/'):
                    parts = [unquote(part) for part in path[len('/api/demo/join/datasets/'):].split('/')]
                    if len(parts) == 3 and parts[1] == 'column-split-merge':
                        action = parts[2]
                        if action not in {'preview', 'apply'}:
                            return self.send_json({'detail': 'Unknown column operation route'}, 404)
                        if payload.get('operation') == 'split':
                            expected = {'operation', 'column', 'delimiter', 'max_columns', 'new_columns'}
                            if set(payload) != expected:
                                raise ValueError('拆分操作需要字段、分隔符、拆分列数和新字段名称')
                            max_columns = payload['max_columns']
                            new_columns = payload['new_columns']
                            if type(max_columns) is not int or max_columns < 1:
                                raise ValueError('拆分列数必须为正整数')
                            if not isinstance(new_columns, list) or any(
                                not isinstance(name, str) for name in new_columns
                            ):
                                raise ValueError('新字段名称必须是字段名称列表')
                            if len(new_columns) != max_columns:
                                raise ValueError('新字段名称数量必须与拆分列数一致')
                        elif payload.get('operation') == 'merge':
                            expected = {'operation', 'columns', 'separator', 'new_column', 'skip_empty'}
                            if set(payload) != expected:
                                raise ValueError('拼接操作需要来源字段、连接文字、新字段名称和空值选项')
                            if not isinstance(payload['columns'], list) or any(
                                not isinstance(column, str) for column in payload['columns']
                            ):
                                raise ValueError('拼接字段必须是字段名称列表')
                        else:
                            raise ValueError('operation 必须是 split 或 merge')

                        source = join_workbench.get_dataset(data_directory, parts[0])
                        if payload['operation'] == 'split':
                            transform = apply_split if action == 'apply' else preview_split
                            result = transform(
                                source['csv_text'],
                                payload['column'],
                                payload['delimiter'],
                                payload['max_columns'],
                                payload['new_columns'],
                            )
                        else:
                            transform = apply_merge if action == 'apply' else preview_merge
                            result = transform(
                                source['csv_text'],
                                payload['columns'],
                                payload['separator'],
                                payload['new_column'],
                                payload['skip_empty'],
                            )
                        transformed_csv = result.pop('csv')
                        result.pop('rows')
                        result['operation'] = payload['operation']
                        if action == 'apply':
                            result['dataset'] = join_workbench.replace_dataset_csv(
                                data_directory, parts[0], transformed_csv
                            )
                        return self.send_json(result)
                    if len(parts) == 3 and parts[1] == 'value-mapping' and parts[2] in {'preview', 'apply'}:
                        if set(payload) != {'column', 'source_values', 'target_value'}:
                            raise ValueError('请提供字段、原取值列表和统一后的取值')
                        column = payload['column']
                        source_values = payload['source_values']
                        target_value = payload['target_value']
                        if not isinstance(column, str) or not column:
                            raise ValueError('请选择要统一取值的字段')
                        if not isinstance(source_values, list) or not source_values:
                            raise ValueError('请至少选择一个原取值')
                        if any(not isinstance(value, str) for value in source_values):
                            raise ValueError('原取值必须是文本')
                        if len(set(source_values)) != len(source_values):
                            raise ValueError('原取值不能重复')
                        if not isinstance(target_value, str) or not target_value.strip():
                            raise ValueError('统一后的取值不能为空')

                        source = join_workbench.get_dataset(data_directory, parts[0])
                        mapping = {value: target_value for value in source_values}
                        operation = (
                            preview_value_mapping(source['csv_text'], column, mapping)
                            if parts[2] == 'preview'
                            else apply_value_mapping(source['csv_text'], column, mapping)
                        )
                        response = {
                            'affected_rows': operation['affected_rows'],
                            'row_count': operation['row_count'],
                            'preview': operation['preview'],
                        }
                        if parts[2] == 'apply':
                            response['dataset'] = join_workbench.replace_dataset_csv(
                                data_directory, parts[0], operation['csv']
                            )
                        return self.send_json(response)
                    if len(parts) == 2 and parts[1] == 'query-presets':
                        if set(payload) != {'name', 'conditions'}:
                            raise ValueError('请提供筛选方案名称和条件')
                        join_workbench.get_dataset(data_directory, parts[0])
                        return self.send_json({'preset': create_preset(
                            data_directory, parts[0], payload['name'], payload['conditions']
                        )})
                    if len(parts) == 4 and parts[1] == 'query-presets':
                        dataset_id, preset_id, action = parts[0], parts[2], parts[3]
                        source = join_workbench.get_dataset(data_directory, dataset_id)
                        if action == 'rename':
                            if set(payload) != {'name'}:
                                raise ValueError('请提供新的筛选方案名称')
                            preset = rename_preset(data_directory, dataset_id, preset_id, payload['name'])
                            return self.send_json({'preset': preset})
                        if action == 'delete':
                            if payload:
                                raise ValueError('删除筛选方案不接受参数')
                            delete_preset(data_directory, dataset_id, preset_id)
                            return self.send_json({'deleted': True})
                        if action == 'apply':
                            if set(payload) - {'limit'}:
                                raise ValueError('筛选预览只接受行数上限')
                            limit = payload.get('limit', 100)
                            preset = next(
                                (item for item in list_presets(data_directory, dataset_id) if item.get('id') == preset_id),
                                None,
                            )
                            if preset is None:
                                raise FileNotFoundError('Query preset not found')
                            result = apply_preset(source['csv_text'], preset, preview_limit=limit)
                            result.pop('csv')
                            result['truncated'] = result['row_count'] > len(result['rows'])
                            return self.send_json(result)
                        return self.send_json({'detail': 'Unknown query preset action'}, 404)
                    if len(parts) != 2 or parts[1] not in {'clean-preview', 'clean.csv'}:
                        return self.send_json({'detail': '未知的样例清理接口'}, 404)
                    if set(payload) != {'rules'} or not isinstance(payload['rules'], list):
                        raise ValueError('请提供清理规则列表')
                    source = join_workbench.get_dataset(data_directory, parts[0])
                    result = clean_csv(source['csv_text'], payload['rules'])
                    if parts[1] == 'clean.csv':
                        return self.send_bytes(
                            result['csv'].encode('utf-8-sig'), 'text/csv; charset=utf-8',
                            filename='cleaned-sample.csv',
                        )
                    result.pop('csv')
                    result['rows'] = result['rows'][:100]
                    result['truncated'] = result['row_count'] > 100
                    return self.send_json(result)
                if path == '/api/demo/join/preview':
                    return self.send_json(join_workbench.preview_join(data_directory, payload))
                if path == '/api/demo/join/execute':
                    return self.send_json(join_workbench.execute_join(data_directory, payload))
                if path == '/api/demo/join/fanout':
                    return self.send_json(join_workbench.analyze_join_fanout(data_directory, payload))
                if path == '/api/demo/join/export/csv':
                    content = join_workbench.export_join_csv(data_directory, payload)
                    return self.send_bytes(
                        content.encode('utf-8'),
                        'text/csv; charset=utf-8',
                        filename='join-result.csv',
                    )
                if path == '/api/demo/join/export/sql':
                    content = join_workbench.export_join_sql(data_directory, payload)
                    return self.send_bytes(
                        content.encode('utf-8'),
                        'text/plain; charset=utf-8',
                        filename='join-result.sql',
                    )
                if path == '/api/demo/join/export/dictionary.md':
                    from warehouse_modeling_agent.column_dictionary import build_dictionary, export_markdown

                    csv_text = join_workbench.export_join_csv(data_directory, payload)
                    dictionary = build_dictionary(
                        csv_text,
                        {'id': 'join-result', 'name': '关联结果'},
                    )
                    content = export_markdown(dictionary)
                    return self.send_bytes(
                        content.encode('utf-8'),
                        'text/markdown; charset=utf-8',
                        filename='join-field-dictionary.md',
                    )
                if path == '/api/demo/join/save':
                    return self.send_json(join_workbench.save_join(data_directory, payload))
                return self.send_json({'detail': 'Unknown join workbench route'}, 404)
            if data_dictionary_request:
                from warehouse_modeling_agent.column_dictionary import build_dictionary, normalize_fields

                parts = path[len('/api/demo/data-dictionary/'):].split('/')
                if len(parts) == 2 and parts[1] in {'export.csv', 'export.md'}:
                    return self.send_json({'detail': '该数据字典接口只支持 GET'}, 405)
                if len(parts) != 1:
                    return self.send_json({'detail': 'Unknown route'}, 404)
                if set(payload) != {'fields'} or not isinstance(payload['fields'], list):
                    raise ValueError('Provide field notes as a list')
                data_directory = studio.data_directory(ROOT)
                source = join_workbench.get_dataset(data_directory, parts[0])
                _, metadata_path = join_workbench._paths(data_directory, parts[0])
                metadata = join_workbench._read_metadata(metadata_path)
                fields = normalize_fields(payload['fields'], source['dataset']['columns'])
                metadata['field_notes'] = fields
                temporary = metadata_path.with_name(f'{metadata_path.name}.{uuid.uuid4().hex}.tmp')
                temporary.write_text(json.dumps(metadata, ensure_ascii=False), encoding='utf-8')
                temporary.replace(metadata_path)
                return self.send_json(build_dictionary(source['csv_text'], source['dataset'], fields))
            if pivot_explorer_request:
                if path == '/api/demo/pivot/query':
                    return self.send_json(pivot_explorer.query(studio.data_directory(ROOT), payload))
                if path == '/api/demo/pivot/views':
                    return self.send_json({'view': pivot_explorer.save_view(studio.data_directory(ROOT), payload)})
                return self.send_json({'detail': 'Unknown pivot route'}, 404)
            if group_summary_request:
                allowed = {'dataset_id', 'group_field', 'stat_field', 'aggregation'}
                if set(payload) - allowed or not {'dataset_id', 'group_field', 'aggregation'} <= set(payload):
                    raise ValueError('请提供数据表、分组字段和聚合方式')
                dataset_id = payload['dataset_id']
                group_field = payload['group_field']
                stat_field = payload.get('stat_field')
                aggregation = payload['aggregation']
                if not isinstance(dataset_id, str) or not isinstance(group_field, str):
                    raise ValueError('数据表编号和分组字段必须是文本')
                if stat_field is not None and not isinstance(stat_field, str):
                    raise ValueError('统计字段必须是文本')
                data_directory = studio.data_directory(ROOT)
                dataset = join_workbench.get_dataset(data_directory, dataset_id)
                if path == '/api/demo/group-summary/query':
                    return self.send_json(summarize_csv(
                        dataset['csv_text'],
                        [group_field],
                        stat_field=stat_field,
                        aggregation=aggregation,
                    ))
                if path == '/api/demo/group-summary/export.csv':
                    content = export_group_summary_csv(
                        dataset['csv_text'],
                        [group_field],
                        stat_field=stat_field,
                        aggregation=aggregation,
                    )
                    return self.send_bytes(
                        content.encode('utf-8-sig'),
                        'text/csv; charset=utf-8',
                        filename='分组汇总.csv',
                    )
                return self.send_json({'detail': 'Unknown group summary route'}, 404)
            if revenue_drivers:
                csv_text = payload.get('csv')
                if not isinstance(csv_text, str) or len(csv_text.encode('utf-8')) > MAX_SOURCE_BYTES:
                    raise ValueError('CSV must be UTF-8 text no larger than 4 MiB')
                if path == '/api/demo/revenue-drivers/preview':
                    if set(payload) - {'csv', 'period_column'}:
                        raise ValueError('Preview accepts only csv and period_column')
                    period_column = payload.get('period_column')
                    if period_column is not None and not isinstance(period_column, str):
                        raise ValueError('period_column must be a string')
                    return self.send_json(preview_csv(csv_text, period_column))
                analysis_fields = {
                    'csv', 'amount_column', 'period_column', 'dimension_column',
                    'baseline_period', 'current_period',
                }
                if path not in {
                    '/api/demo/revenue-drivers/analyze',
                    '/api/demo/revenue-drivers/export/csv',
                    '/api/demo/revenue-drivers/export/html',
                } or set(payload) != analysis_fields:
                    return self.send_json({'detail': 'Unknown revenue driver operation or invalid fields'}, 404)
                arguments = (
                    csv_text,
                    payload['amount_column'],
                    payload['period_column'],
                    payload['dimension_column'],
                    payload['baseline_period'],
                    payload['current_period'],
                )
                if path.endswith('/export/csv'):
                    return self.send_bytes(
                        export_csv(*arguments).encode('utf-8'),
                        'text/csv; charset=utf-8',
                        filename='revenue-drivers.csv',
                    )
                if path.endswith('/export/html'):
                    return self.send_bytes(
                        export_html(*arguments).encode('utf-8'),
                        'text/html; charset=utf-8',
                        filename='revenue-drivers.html',
                    )
                return self.send_json(analyze_csv(*arguments))
            if inventory_analysis:
                allowed = {'sales_csv', 'stock_csv', 'mapping', 'target_cover_days', 'supplier_settings', 'sku_settings'}
                if set(payload) - allowed or not {'sales_csv', 'stock_csv', 'mapping'} <= set(payload):
                    raise ValueError('Provide sales and stock CSVs with column mappings')
                if not isinstance(payload['sales_csv'], str) or not isinstance(payload['stock_csv'], str):
                    raise ValueError('Sales and stock CSVs must be text')
                if len(payload['sales_csv'].encode('utf-8')) + len(payload['stock_csv'].encode('utf-8')) > MAX_SOURCE_BYTES:
                    raise ValueError('Sales and stock CSVs exceed 4 MiB total')
                if any(key in payload and not isinstance(payload[key], dict) for key in ('supplier_settings', 'sku_settings')):
                    raise ValueError('Supplier and SKU settings must be objects')
                mapping = payload['mapping']
                if not isinstance(mapping, dict):
                    raise ValueError('Column mapping must be an object')
                mapping_keys = {
                    'sales_sku': ('sales', 'sku'), 'sales_date': ('sales', 'date'),
                    'sales_quantity': ('sales', 'quantity'), 'stock_sku': ('stock', 'sku'),
                    'stock_on_hand': ('stock', 'on_hand'), 'stock_on_order': ('stock', 'on_order'),
                    'stock_supplier': ('stock', 'supplier'), 'stock_lead_time': ('stock', 'lead_time_days'),
                    'stock_pack_size': ('stock', 'pack_size'),
                }
                if set(mapping) - set(mapping_keys) or not {'sales_sku', 'sales_date', 'sales_quantity', 'stock_sku', 'stock_on_hand'} <= set(mapping):
                    raise ValueError('Map SKU, date, and quantity columns for sales, plus SKU and stock on hand')
                sales_columns, stock_columns = {}, {}
                for key, (source, name) in mapping_keys.items():
                    column = mapping.get(key)
                    if column is not None and column != '':
                        if not isinstance(column, str):
                            raise ValueError('Column mappings must be text')
                        (sales_columns if source == 'sales' else stock_columns)[name] = column
                from warehouse_modeling_agent.inventory_planner import analyze_inventory
                result = analyze_inventory(
                    payload['sales_csv'], payload['stock_csv'],
                    sales_columns=sales_columns, stock_columns=stock_columns,
                    target_cover_days=payload.get('target_cover_days', 30),
                    supplier_settings=payload.get('supplier_settings'),
                    sku_settings=payload.get('sku_settings'),
                )
                return self.send_json(result)
            if customer_segments:
                if path == '/api/demo/customer-segments/preview':
                    if set(payload) != {'csv_text'} or not isinstance(payload['csv_text'], str):
                        raise ValueError('Provide CSV text to preview')
                    return self.send_json(preview_customer_segments(payload['csv_text']))
                if path in {'/api/demo/customer-segments/analyze', '/api/demo/customer-segments/export/csv'}:
                    required = {
                        'csv_text', 'customer_column', 'order_column', 'date_column',
                        'value_column', 'analysis_date', 'recency_days',
                        'min_frequency', 'min_monetary_value',
                    }
                    export = path.endswith('/export/csv')
                    expected = required | ({'segment'} if export else set())
                    if not expected <= set(payload) or set(payload) - expected:
                        raise ValueError('Provide CSV text, four column mappings, an analysis date, and RFM thresholds')
                    if any(not isinstance(payload[key], str) for key in (
                        'csv_text', 'customer_column', 'order_column', 'date_column',
                        'value_column', 'analysis_date', 'min_monetary_value',
                    )):
                        raise ValueError('CSV text, mappings, date, and monetary threshold must be text')
                    options = (
                        payload['csv_text'], payload['customer_column'], payload['order_column'],
                        payload['date_column'], payload['value_column'], payload['analysis_date'],
                        payload['recency_days'], payload['min_frequency'], payload['min_monetary_value'],
                    )
                    if not export:
                        return self.send_json(analyze_customer_segments(*options))
                    if not isinstance(payload['segment'], str):
                        raise ValueError('Choose a customer segment to export')
                    content = export_customer_segments(*options[:6], payload['segment'], *options[6:])
                    slug = payload['segment'].lower().replace(' ', '-')
                    return self.send_bytes(content.encode('utf-8'), 'text/csv; charset=utf-8', filename=f'customer-segments-{slug}.csv')
                return self.send_json({'detail': 'Unknown customer segment route'}, 404)
            if conversion_funnels:
                action = path.removeprefix('/api/demo/conversion-funnels/')
                if action not in {'preview', 'analyze', 'export/csv', 'export/users.csv', 'export/sql'}:
                    return self.send_json({'detail': '未知的转化漏斗接口'}, 404)
                from warehouse_modeling_agent.event_funnel import (
                    analyze_csv as analyze_conversion_funnel,
                    export_csv as export_conversion_funnel,
                    export_sql as export_conversion_funnel_sql,
                    export_users_csv as export_conversion_funnel_users,
                    preview_csv as preview_conversion_funnel,
                )
                if action == 'preview':
                    if set(payload) - {'csv_text', 'event_column'} or not isinstance(payload.get('csv_text'), str):
                        raise ValueError('请提供 CSV 文本和可选事件列')
                    if len(payload['csv_text'].encode('utf-8')) > MAX_SOURCE_BYTES:
                        raise ValueError('CSV 不得超过 4 MiB')
                    event_column = payload.get('event_column')
                    if event_column is not None and not isinstance(event_column, str):
                        raise ValueError('事件列映射必须是文本')
                    return self.send_json(preview_conversion_funnel(payload['csv_text'], event_column))

                required_fields = {
                    'csv_text', 'user_column', 'event_column', 'timestamp_column',
                    'steps', 'window_hours', 'dimension_column',
                }
                if not required_fields <= set(payload) or set(payload) - (required_fields | {'source_name'}):
                    raise ValueError('请提供 CSV、用户/事件/时间列、漏斗步骤、转化窗口和可选分组列')
                csv_text = payload['csv_text']
                if not isinstance(csv_text, str) or len(csv_text.encode('utf-8')) > MAX_SOURCE_BYTES:
                    raise ValueError('CSV 不得超过 4 MiB')
                if any(not isinstance(payload[key], str) for key in (
                    'user_column', 'event_column', 'timestamp_column',
                )):
                    raise ValueError('用户、事件和时间列映射必须是文本')
                if (not isinstance(payload['steps'], list)
                        or any(not isinstance(step, str) for step in payload['steps'])):
                    raise ValueError('漏斗步骤必须是事件名列表')
                if not 2 <= len(payload['steps']) <= 5:
                    raise ValueError('漏斗步骤必须为二至五步')
                window_hours = payload['window_hours']
                if isinstance(window_hours, bool) or not isinstance(window_hours, (int, float)):
                    raise ValueError('转化窗口必须是小时数')
                dimension_column = payload['dimension_column']
                if dimension_column is not None and not isinstance(dimension_column, str):
                    raise ValueError('分组列必须是文本或空值')
                source_name = payload.get('source_name', 'events.csv')
                if not isinstance(source_name, str):
                    raise ValueError('文件名必须是文本')
                arguments = (
                    csv_text, payload['user_column'], payload['event_column'],
                    payload['timestamp_column'], payload['steps'], window_hours,
                    dimension_column, source_name,
                )
                if action == 'analyze':
                    return self.send_json(analyze_conversion_funnel(*arguments))
                if action == 'export/sql':
                    content = export_conversion_funnel_sql(*arguments[:7])
                    return self.send_bytes(
                        content.encode('utf-8'), 'text/plain; charset=utf-8',
                        filename='conversion-funnel.sql',
                    )
                result = analyze_conversion_funnel(*arguments)
                if action == 'export/users.csv':
                    content = export_conversion_funnel_users(result)
                    filename = 'conversion-funnel-users.csv'
                else:
                    content = export_conversion_funnel(result)
                    filename = 'conversion-funnel-summary.csv'
                return self.send_bytes(
                    content.encode('utf-8-sig'), 'text/csv; charset=utf-8',
                    filename=filename,
                )
            if cohort_analysis:
                if not {'csv_text', 'customer_column', 'date_column', 'value_column'} <= set(payload) or set(payload) - {'csv_text', 'customer_column', 'date_column', 'value_column', 'source_name'}:
                    raise ValueError('Provide CSV text and customer, date and value column mappings')
                if (not isinstance(payload['csv_text'], str)
                        or not isinstance(payload['customer_column'], str)
                        or not isinstance(payload['date_column'], str)
                        or payload['value_column'] is not None and not isinstance(payload['value_column'], str)
                        or not isinstance(payload.get('source_name', 'orders.csv'), str)):
                    raise ValueError('CSV and column mappings must be text; value column may be empty')
                from warehouse_modeling_agent.cohort_explorer import analyze_orders
                try:
                    result = analyze_orders(
                        payload['csv_text'], payload['customer_column'], payload['date_column'], payload['value_column'],
                        source_name=payload.get('source_name', 'orders.csv'),
                    )
                except ValueError:
                    raise
                except Exception as exc:
                    import duckdb
                    if isinstance(exc, duckdb.Error):
                        raise ValueError('Check the selected columns and CSV formatting.') from exc
                    raise
                return self.send_json(result)
            if retention_analysis:
                allowed = {
                    'csv_text', 'user_column', 'signup_column', 'timestamp_column',
                    'event_column', 'new_user_event', 'return_event', 'period',
                    'timezone_name', 'source_name',
                }
                required = {'csv_text', 'user_column', 'timestamp_column'}
                if not required <= set(payload) or set(payload) - allowed:
                    raise ValueError('Provide CSV text and user and timestamp column mappings')
                if (not isinstance(payload['csv_text'], str)
                        or not isinstance(payload['user_column'], str)
                        or not isinstance(payload['timestamp_column'], str)
                        or ('signup_column' in payload and not isinstance(payload['signup_column'], str))
                        or any(key in payload and not isinstance(payload[key], str)
                               for key in ('event_column', 'new_user_event', 'return_event'))
                        or not isinstance(payload.get('period', 'week'), str)
                        or not isinstance(payload.get('timezone_name', 'UTC'), str)
                        or not isinstance(payload.get('source_name', 'activity.csv'), str)):
                    raise ValueError('CSV, column mappings, period, timezone and source name must be text')
                from warehouse_modeling_agent.retention_cohorts import analyze_csv as analyze_retention_csv
                return self.send_json(analyze_retention_csv(
                    payload['csv_text'], payload['user_column'], payload['timestamp_column'],
                    period=payload.get('period', 'week'), timezone_name=payload.get('timezone_name', 'UTC'),
                    source_name=payload.get('source_name', 'activity.csv'),
                    signup_column=payload.get('signup_column'),
                    event_column=payload.get('event_column'),
                    new_user_event=payload.get('new_user_event'),
                    return_event=payload.get('return_event'),
                ))
            if revenue_analysis:
                action = path.removeprefix('/api/demo/revenue-drivers/')
                if action not in {'preview', 'analyze', 'export/csv', 'export/html'}:
                    return self.send_json({'detail': 'Unknown route'}, 404)
                if action == 'preview':
                    if set(payload) - {'csv', 'period_column'} or not isinstance(payload.get('csv'), str):
                        raise ValueError('Provide CSV text and an optional period column')
                    if 'period_column' in payload and not isinstance(payload['period_column'], str):
                        raise ValueError('Period column must be text')
                    return self.send_json(preview_csv(payload['csv'], payload.get('period_column')))

                fields = (
                    'csv', 'amount_column', 'period_column', 'dimension_column',
                    'baseline_period', 'current_period',
                )
                if set(payload) != set(fields) or any(not isinstance(payload[field], str) for field in fields):
                    raise ValueError('Provide CSV, amount, period and dimension columns and two periods')
                options = tuple(payload[field] for field in fields)
                if action == 'analyze':
                    return self.send_json(analyze_csv(*options))
                if action == 'export/csv':
                    content = export_csv(*options)
                    return self.send_bytes(
                        content.encode('utf-8'), 'text/csv; charset=utf-8',
                        filename='revenue-drivers.csv',
                    )
                content = export_html(*options)
                return self.send_bytes(
                    content.encode('utf-8'), 'text/html; charset=utf-8',
                    filename='revenue-drivers.html',
                )
            if version_two:
                if path == '/api/demo/v2/sql-lineage':
                    if set(payload) - {'sql', 'schemas'} or not isinstance(payload.get('sql'), str):
                        raise ValueError('请提供 SQL 文本和可选的输入表字段结构')
                    sql = payload['sql']
                    if not sql.strip() or len(sql.encode('utf-8')) > 1024 * 1024:
                        raise ValueError('SQL 不能为空且不能超过 1 MiB')
                    schemas = payload.get('schemas', {})
                    if not isinstance(schemas, dict):
                        raise ValueError('输入表字段结构必须是对象')
                    from warehouse_modeling_agent.sql_lineage import analyze_sql
                    return self.send_json(analyze_sql(sql, schemas))
                result = studio.operate(path.rsplit('/', 1)[-1], payload, studio.data_directory(ROOT))
                return self.send_json(result)
            parts = path.split('/')
            if len(parts) == 6 and parts[1:4] == ['api', 'demo', 'runs'] and parts[5] == 'export.xlsx':
                if set(payload) != {'tables'}:
                    raise ValueError('Excel export accepts a tables array')
                content = history.export_tables_xlsx(ROOT, parts[4], payload['tables'])
                return self.send_bytes(
                    content,
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    filename=f'{parts[4]}.xlsx',
                )
            if len(parts) == 6 and parts[1:4] == ['api', 'demo', 'runs'] and parts[5] == 'diagnose':
                if payload:
                    raise ValueError('Diagnosis takes no parameters')
                return self.send_json(history.revalidate(ROOT, parts[4]))
            if path not in {'/api/demo/run', '/api/demo/import'}:
                return self.send_json({'detail': 'Unknown route'}, 404)
            tables = None
            if path == '/api/demo/import':
                if set(payload) != {'tables'}:
                    raise ValueError('CSV import accepts only tables')
                tables = payload['tables']
                parse_sources(tables)
                orders, seed = 120, 7
            else:
                if set(payload) - {'orders', 'seed'}:
                    raise ValueError('Only orders and seed fields are accepted')
                orders, seed = payload.get('orders', 120), payload.get('seed', 7)
                if type(orders) is not int or type(seed) is not int:
                    raise ValueError('orders and seed must be JSON integers')
                if not 1 <= orders <= 10000:
                    raise ValueError('orders must be between 1 and 10000')
            output = ROOT/'.demo-data'/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
            report = run(output, orders, seed, **({'source_tables': tables} if tables is not None else {}))
            report.update(output=str(output.relative_to(ROOT)), run_id=output.name)
            return self.send_json(report, 200 if report['status'] == 'passed' else 422)
        except FileNotFoundError:
            return self.send_json({'detail': 'Run not found'}, 404)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as exc:
            return self.send_json({'detail': str(exc)}, 400)
        except Exception:
            return self.send_json({'detail': 'Demo execution failed; no successful report was returned'}, 500)

    def do_DELETE(self):
        path = urlparse(self.path).path
        try:
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                return self.send_json({'detail': 'Same-origin requests only'}, 403)
            parts = [unquote(part) for part in path.split('/')]
            if len(parts) != 8 or parts[:5] != ['', 'api', 'demo', 'join', 'datasets']:
                return self.send_json({'detail': 'Unknown route'}, 404)
            dataset_id, collection, preset_id = parts[5:8]
            if collection != 'query-presets' or not dataset_id or not preset_id:
                return self.send_json({'detail': 'Unknown route'}, 404)
            data_directory = studio.data_directory(ROOT)
            join_workbench.get_dataset(data_directory, dataset_id)
            delete_preset(data_directory, dataset_id, preset_id)
            return self.send_json({'deleted': True})
        except FileNotFoundError:
            return self.send_json({'detail': 'Run or artifact not found'}, 404)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as exc:
            return self.send_json({'detail': str(exc)}, 400)
        except Exception:
            return self.send_json({'detail': '删除筛选方案失败'}, 500)


def serve(port=8000, host='127.0.0.1'):
    server = ThreadingHTTPServer((host, port), Handler)
    print(f'数据实验室：http://127.0.0.1:{server.server_port}/demo', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
