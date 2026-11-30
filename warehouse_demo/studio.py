"""Transport-independent operations for the offline modeling studio."""
from base64 import b64decode
from binascii import Error
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from .column_lineage import edges
from .scd2 import Dimension

DIALECTS = ('sqlite', 'postgresql', 'doris', 'duckdb')
MAX_REQUEST = 16 * 1024 * 1024


def data_directory(root):
    return Path(os.environ.get('WAREHOUSE_STUDIO_DATA', root / '.demo-data'))


def dataset_from(payload):
    from .schema_profiler import profile_csv, profile_sqlite

    if {'tables', 'sqlite_base64'} & payload.keys() == {'tables'}:
        if not isinstance(payload['tables'], dict):
            raise ValueError('tables must map table names to CSV text')
        return profile_csv(payload['tables'])
    if {'tables', 'sqlite_base64'} & payload.keys() != {'sqlite_base64'}:
        raise ValueError('Provide one CSV or SQLite source')
    try:
        data = b64decode(payload['sqlite_base64'], validate=True)
    except (Error, TypeError, ValueError) as exc:
        raise ValueError('Invalid base64 SQLite upload') from exc
    if len(data) > 10 * 1024 * 1024 or not data.startswith(b'SQLite format 3\x00'):
        raise ValueError('Provide a SQLite database of at most 10 MiB')
    with TemporaryDirectory(prefix='warehouse-upload-') as temp:
        path = Path(temp) / 'upload.sqlite'
        path.write_bytes(data)
        try:
            return profile_sqlite(path)
        except sqlite3.Error as exc:
            raise ValueError('Could not read the SQLite upload') from exc


def blueprint_lineage(blueprint):
    graph = []
    for table in blueprint['tables']:
        source = table['source']
        groups = table.get('group_by', [])
        for column in table['columns']:
            name = column['name']
            origin = column.get('source_column', name)
            expression = column.get('expression')
            formula = f'{expression.upper()}({origin})' if expression else origin
            dependencies = [f'{source}.{origin}']
            if expression and groups:
                formula += ' GROUP BY ' + ', '.join(groups)
                dependencies.extend(f'{source}.{group}' for group in groups if group != origin)
            graph.extend(edges(f"{table['name']}.{name}", dependencies, formula))
    return graph


def operate(action, payload, output):
    if action == 'scd2':
        if set(payload) != {'key', 'batches', 'as_of'} or not isinstance(payload['key'], str):
            raise ValueError('Provide a key, batches and as_of')
        batches = payload['batches']
        if not isinstance(batches, list) or not 2 <= len(batches) <= 100:
            raise ValueError('Provide 2 to 100 batches')
        with closing(sqlite3.connect(':memory:')) as db:
            dim = Dimension(db, payload['key'])
            counts = []
            for batch in batches:
                if not isinstance(batch, dict) or set(batch) != {'csv', 'at'}:
                    raise ValueError('Each batch requires csv and at')
                counts.append(dim.load_csv(batch['csv'], batch['at']))
            return dict(batches=counts, history=dim.rows(), snapshot=dim.rows(payload['as_of']))
    if action not in {'profile', 'compile'}:
        raise ValueError('Unknown studio operation')
    allowed = {'tables', 'sqlite_base64'} | ({'blueprint'} if action == 'compile' else set())
    if set(payload) - allowed:
        raise ValueError('Unknown studio parameters')
    dataset = dataset_from(payload)
    if action == 'profile':
        return dict(profile=dataset.profile, blueprint=dataset.blueprint())
    from .dialects import compile_blueprint
    from .schema_profiler import materialize_sqlite

    blueprint = payload.get('blueprint')
    if not isinstance(blueprint, dict):
        raise ValueError('Provide the reviewed blueprint')
    sql = {dialect: compile_blueprint(blueprint, dialect) for dialect in DIALECTS}
    lineage = blueprint_lineage(blueprint)
    output = output / 'studio'
    output.mkdir(parents=True, exist_ok=True)
    identifier = uuid4().hex
    with TemporaryDirectory(dir=output) as temp:
        working = Path(temp) / 'warehouse.sqlite'
        counts = materialize_sqlite(dataset, blueprint, working)
        working.replace(output / (identifier + '.sqlite'))
    return dict(sql=sql, lineage=lineage, materialized=counts,
                download=f'/api/demo/v2/database/{identifier}')
