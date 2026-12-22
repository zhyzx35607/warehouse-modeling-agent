"""Transport-independent operations for the offline modeling studio."""
from base64 import b64decode
from binascii import Error
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from .column_lineage import edges
from .scd2 import Dimension

DIALECTS = ('sqlite', 'postgresql', 'doris', 'duckdb')
MAX_REQUEST = 16 * 1024 * 1024
_VERSION_ID = re.compile(r'^[0-9a-f]{32}$')
_VERSION_FILE_LIMIT = 16 * 1024 * 1024
_MODEL_TEST_RESULTS_FILE_LIMIT = 2 * 1024 * 1024
_MODEL_TEST_RESULTS_REQUEST_LIMIT = _MODEL_TEST_RESULTS_FILE_LIMIT * 2 + 65536
_MODEL_TEST_RESULTS_LIMIT = 1000
_MODEL_TEST_STATUSES = {'passed', 'failed'}
_QUERY_PREVIEW_LIMIT = 100
_QUERY_PREVIEW_SQL_LIMIT = 48 * 1024
_QUERY_PREVIEW_REQUEST_LIMIT = 256 * 1024
_QUERY_PREVIEW_VALUE_LIMIT = 64 * 1024
_QUERY_PREVIEW_VM_STEPS = 2_000_000
_QUERY_IDENTIFIER = re.compile(r'(?:[^\W\d]|_)[\w$]*', re.UNICODE)
_EXPRESSION_TOKEN = re.compile(
    r'(?:[^\W\d]|_)[\w$]*|(?:\d+(?:\.\d*)?|\.\d+)|[()+\-*/%,.]',
    re.UNICODE,
)
_EXPRESSION_IDENTIFIER = re.compile(r'(?:[^\W\d]|_)[\w$]*\Z', re.UNICODE)


def data_directory(root):
    return Path(os.environ.get('WAREHOUSE_STUDIO_DATA', root / '.demo-data'))


def _versions_directory(data_directory):
    """Return the directory containing persisted model blueprint versions."""
    return Path(data_directory) / 'studio' / 'versions'


def _safe_versions_directory(directory):
    """Return whether the managed directory path is free of redirects.

    ``data_directory`` may itself be a symlink when callers configure a
    shared data root.  The ``studio`` and ``versions`` components are owned by
    this module, however, so following a symlink in either component could
    make model versions read from or written to an unrelated location.
    """
    return not directory.is_symlink() and not directory.parent.is_symlink()


def _version_path(data_directory, version_id):
    if not isinstance(version_id, str) or not _VERSION_ID.fullmatch(version_id):
        raise ValueError('Invalid model version ID')
    directory = _versions_directory(data_directory)
    if not _safe_versions_directory(directory):
        raise ValueError('Invalid model version path')
    path = directory / f'{version_id}.json'
    # Version IDs are allow-listed above. Keep this check in place so a future
    # change to the ID format cannot accidentally turn this into path traversal.
    if path.resolve().parent != directory.resolve():
        raise ValueError('Invalid model version path')
    return path


def _version_timestamp(path):
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(
        timespec='microseconds'
    ).replace('+00:00', 'Z')


def _blueprint_counts(blueprint):
    tables = blueprint.get('tables', []) if isinstance(blueprint, dict) else []
    table_count = len(tables) if isinstance(tables, list) else 0
    field_count = sum(
        len(table.get('columns') if 'columns' in table else table.get('fields', []))
        for table in tables
        if (
            isinstance(table, dict)
            and isinstance(
                table.get('columns') if 'columns' in table else table.get('fields', []),
                list,
            )
        )
    )
    return table_count, field_count


def _version_metadata(version_id, created_at, blueprint):
    table_count, field_count = _blueprint_counts(blueprint)
    return {
        'id': version_id,
        'created_at': created_at,
        'table_count': table_count,
        'field_count': field_count,
    }


def _read_version_record(path, version_id):
    if (
        not _safe_versions_directory(path.parent)
        or path.is_symlink()
        or not path.is_file()
        or path.resolve().parent != path.parent.resolve()
    ):
        raise FileNotFoundError('Model version not found')
    if path.stat().st_size > _VERSION_FILE_LIMIT:
        raise ValueError('Model version exceeds the read limit')
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('Model version is not valid JSON') from exc
    if not isinstance(record, dict):
        raise ValueError('Model version must be an object')

    # Versions written by this module use an envelope so list responses can
    # expose stable metadata without changing the reviewed blueprint shape.
    blueprint = record.get('blueprint')
    if isinstance(blueprint, dict):
        created_at = record.get('created_at')
        if not isinstance(created_at, str) or not created_at:
            created_at = _version_timestamp(path)
        metadata = _version_metadata(version_id, created_at, blueprint)
        return metadata, blueprint

    # Accept a direct blueprint as well. This keeps files produced by an early
    # development build readable and makes the on-disk format forward-compatible.
    if isinstance(record.get('tables'), list):
        created_at = _version_timestamp(path)
        return _version_metadata(version_id, created_at, record), record
    raise ValueError('Model version does not contain a blueprint')


def _serialize_model_version(version_id, blueprint, created_at=None):
    created_at = created_at or datetime.now(timezone.utc).isoformat(
        timespec='microseconds'
    ).replace('+00:00', 'Z')
    metadata = _version_metadata(version_id, created_at, blueprint)
    record = metadata | {'blueprint': blueprint}
    serialized = (
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + '\n'
    ).encode('utf-8')
    if len(serialized) > _VERSION_FILE_LIMIT:
        raise ValueError('Model version exceeds the read limit')
    return metadata, serialized


def _write_model_version(data_directory, version_id, metadata, serialized):
    path = _version_path(data_directory, version_id)
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f'.{version_id}.{uuid4().hex}.tmp'
    try:
        temporary.write_bytes(serialized)
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return metadata


def _persist_model_version(data_directory, version_id, blueprint, created_at=None):
    metadata, serialized = _serialize_model_version(version_id, blueprint, created_at)
    return _write_model_version(data_directory, version_id, metadata, serialized)


def list_model_versions(data_directory):
    """List persisted model versions, newest first.

    A partially written or manually corrupted file is ignored. The compile
    operation writes atomically, so this only affects files left by an
    interrupted external edit and must not make the list endpoint fail.
    """
    directory = _versions_directory(data_directory)
    if not _safe_versions_directory(directory) or not directory.is_dir():
        return []
    versions = []
    for path in directory.glob('*.json'):
        version_id = path.stem
        if not _VERSION_ID.fullmatch(version_id):
            continue
        try:
            metadata, _ = _read_version_record(path, version_id)
            versions.append((path.stat().st_mtime_ns, metadata))
        except (FileNotFoundError, OSError, ValueError, TypeError, KeyError):
            continue
    versions.sort(key=lambda item: (item[1]['created_at'], item[1]['id']), reverse=True)
    return [metadata for _, metadata in versions]


def read_model_version(data_directory, version_id):
    """Read one persisted blueprint by its version ID."""
    path = _version_path(data_directory, version_id)
    _, blueprint = _read_version_record(path, version_id)
    return blueprint


def get_model_version(data_directory, version_id):
    """Return the public metadata and blueprint for one model version."""
    path = _version_path(data_directory, version_id)
    return _read_version_record(path, version_id)


def _model_test_results_path(data_directory, version_id):
    if not isinstance(version_id, str) or not _VERSION_ID.fullmatch(version_id):
        raise ValueError('Invalid model version ID')
    directory = Path(data_directory) / 'studio' / 'model-test-results'
    if directory.is_symlink() or directory.parent.is_symlink():
        raise ValueError('Invalid model test results path')
    path = directory / f'{version_id}.json'
    if path.resolve().parent != directory.resolve():
        raise ValueError('Invalid model test results path')
    return path


def _validated_model_test_results(results):
    if not isinstance(results, list) or len(results) > _MODEL_TEST_RESULTS_LIMIT:
        raise ValueError('Model test results must be a bounded list')
    validated = []
    for result in results:
        if not isinstance(result, dict):
            raise ValueError('Model test result must be an object')
        name = result.get('name')
        status = result.get('status')
        failure_reason = result.get('failure_reason')
        executed_at = result.get('executed_at')
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValueError('Model test result name must be 1 to 256 characters')
        if status not in _MODEL_TEST_STATUSES:
            raise ValueError('Model test result status must be passed or failed')
        if failure_reason is not None and (
            not isinstance(failure_reason, str) or len(failure_reason) > 4096
        ):
            raise ValueError('Model test failure reason is invalid')
        if executed_at is not None and (
            not isinstance(executed_at, str) or len(executed_at) > 128
        ):
            raise ValueError('Model test execution time is invalid')
        validated.append({
            'name': name,
            'status': status,
            'failure_reason': failure_reason,
            'executed_at': executed_at,
        })
    return validated


def _model_names(blueprint):
    tables = blueprint.get('tables', []) if isinstance(blueprint, dict) else []
    return {
        table.get('name')
        for table in tables
        if isinstance(table, dict) and isinstance(table.get('name'), str)
    } if isinstance(tables, list) else set()


def _read_model_test_results_record(path, version_id):
    if path.is_symlink():
        raise ValueError('Model test results are not available')
    if not path.exists():
        return {'version_id': version_id, 'models': {}}
    directory = path.parent
    if (
        directory.is_symlink()
        or directory.parent.is_symlink()
        or not path.is_file()
        or path.resolve().parent != directory.resolve()
    ):
        raise ValueError('Model test results are not available')
    if path.stat().st_size > _MODEL_TEST_RESULTS_FILE_LIMIT:
        raise ValueError('Model test results exceed the read limit')
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('Model test results are not valid JSON') from exc
    if (
        not isinstance(record, dict)
        or record.get('version_id') != version_id
        or not isinstance(record.get('models'), dict)
    ):
        raise ValueError('Model test results do not match this model version')
    return record


def model_test_results(data_directory, version_id, model_name):
    """Read saved test records for one model without running tests."""
    if not isinstance(version_id, str) or not _VERSION_ID.fullmatch(version_id):
        raise ValueError('Invalid model version ID')
    if not isinstance(model_name, str) or not model_name:
        raise ValueError('Invalid model name')

    _, blueprint = get_model_version(data_directory, version_id)
    if model_name not in _model_names(blueprint):
        raise FileNotFoundError('Model not found')

    path = _model_test_results_path(data_directory, version_id)
    record = _read_model_test_results_record(path, version_id)
    results = record['models'].get(model_name, [])
    return _validated_model_test_results(results)


def save_model_test_results(data_directory, version_id, model_name, results):
    """Save the latest caller-provided test snapshot for one versioned model."""
    if not isinstance(version_id, str) or not _VERSION_ID.fullmatch(version_id):
        raise ValueError('Invalid model version ID')
    if not isinstance(model_name, str) or not model_name:
        raise ValueError('Invalid model name')
    validated_results = _validated_model_test_results(results)
    _, blueprint = get_model_version(data_directory, version_id)
    model_names = _model_names(blueprint)
    if model_name not in model_names:
        raise FileNotFoundError('Model not found')

    path = _model_test_results_path(data_directory, version_id)
    record = _read_model_test_results_record(path, version_id)
    saved_models = record['models']
    if any(name not in model_names for name in saved_models):
        raise ValueError('Model test results include an unknown model')
    saved_models = {
        name: _validated_model_test_results(model_results)
        for name, model_results in saved_models.items()
    }
    saved_models[model_name] = validated_results
    content = json.dumps(
        {'version_id': version_id, 'models': saved_models},
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')
    if len(content) > _MODEL_TEST_RESULTS_FILE_LIMIT:
        raise ValueError('Model test results exceed the write limit')

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError('Invalid model test results path')
    temporary_path = path.with_name(f'.{version_id}.{uuid4().hex}.tmp')
    try:
        with temporary_path.open('xb') as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return validated_results


def _query_tokens(sql):
    """Tokenize enough SQLite syntax to identify the outer SELECT statement."""
    tokens = []
    position = 0
    while position < len(sql):
        character = sql[position]
        if character.isspace():
            position += 1
            continue
        if sql.startswith('--', position):
            newline = sql.find('\n', position + 2)
            position = len(sql) if newline == -1 else newline + 1
            continue
        if sql.startswith('/*', position):
            closing = sql.find('*/', position + 2)
            if closing == -1:
                return None
            position = closing + 2
            continue

        if character in {"'", '"', '`', '['}:
            closing = ']' if character == '[' else character
            kind = 'string' if character == "'" else 'identifier'
            cursor = position + 1
            while cursor < len(sql):
                if sql[cursor] == closing:
                    if cursor + 1 < len(sql) and sql[cursor + 1] == closing:
                        cursor += 2
                        continue
                    break
                cursor += 1
            else:
                return None
            tokens.append((kind, None))
            position = cursor + 1
            continue

        match = _QUERY_IDENTIFIER.match(sql, position)
        if match:
            tokens.append(('word', match.group().upper()))
            position += len(match.group())
            continue

        tokens.append(('symbol', character))
        position += 1
    return tokens


def _query_parentheses_end(tokens, position):
    if position >= len(tokens) or tokens[position] != ('symbol', '('):
        return None
    depth = 0
    for index in range(position, len(tokens)):
        if tokens[index] == ('symbol', '('):
            depth += 1
        elif tokens[index] == ('symbol', ')'):
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def _is_select_query(sql):
    tokens = _query_tokens(sql)
    if not tokens or any(token == ('symbol', ';') for token in tokens):
        return False

    def is_word(position, word):
        return (
            position < len(tokens)
            and tokens[position] == ('word', word)
        )

    def is_identifier(position):
        return (
            position < len(tokens)
            and tokens[position][0] in {'word', 'identifier'}
        )

    if is_word(0, 'SELECT'):
        return True
    if not is_word(0, 'WITH'):
        return False

    position = 1
    if is_word(position, 'RECURSIVE'):
        position += 1
    while True:
        if not is_identifier(position):
            return False
        position += 1
        if position < len(tokens) and tokens[position] == ('symbol', '('):
            position = _query_parentheses_end(tokens, position)
            if position is None:
                return False
        if not is_word(position, 'AS'):
            return False
        position += 1
        if is_word(position, 'NOT'):
            position += 1
            if not is_word(position, 'MATERIALIZED'):
                return False
            position += 1
        elif is_word(position, 'MATERIALIZED'):
            position += 1

        position = _query_parentheses_end(tokens, position)
        if position is None:
            return False
        if position < len(tokens) and tokens[position] == ('symbol', ','):
            position += 1
            continue
        return is_word(position, 'SELECT')


def _materialized_database_path(data_directory, version_id):
    directory = Path(data_directory) / 'studio'
    path = directory / f'{version_id}.sqlite'
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or path.is_symlink()
        or not path.is_file()
        or path.resolve().parent != directory.resolve()
    ):
        raise FileNotFoundError('Materialized Studio data for this model was not found')
    return path


def preview_query(data_directory, payload):
    """Run a bounded, read-only SELECT against a saved model's local data."""
    if set(payload) - {'version_id', 'sql', 'limit'} or not {'version_id', 'sql'} <= set(payload):
        raise ValueError('Provide version_id and sql, with an optional limit')
    version_id = payload['version_id']
    sql = payload['sql']
    limit = payload.get('limit', _QUERY_PREVIEW_LIMIT)
    if not isinstance(version_id, str) or not _VERSION_ID.fullmatch(version_id):
        raise ValueError('Invalid model version ID')
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError('SQL must contain one SELECT query')
    try:
        sql_size = len(sql.encode('utf-8'))
    except UnicodeEncodeError as exc:
        raise ValueError('SQL must be valid UTF-8 text') from exc
    if sql_size > _QUERY_PREVIEW_SQL_LIMIT:
        raise ValueError('SQL exceeds the 48 KiB query limit')
    if type(limit) is not int or not 1 <= limit <= _QUERY_PREVIEW_LIMIT:
        raise ValueError('Query preview limit must be between 1 and 100')

    _, blueprint = get_model_version(data_directory, version_id)
    sql = sql.strip()
    if sql.endswith(';'):
        sql = sql[:-1].rstrip()
    if not _is_select_query(sql):
        raise ValueError('Only a single SELECT query is allowed')

    model_tables = {
        table['name'].casefold()
        for table in blueprint.get('tables', [])
        if isinstance(table, dict) and isinstance(table.get('name'), str)
    }
    path = _materialized_database_path(data_directory, version_id)
    connection = None
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA trusted_schema=OFF')
        if hasattr(connection, 'setlimit'):
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _QUERY_PREVIEW_VALUE_LIMIT)
        connection.execute('BEGIN')

        steps = 0

        def limit_query_work():
            nonlocal steps
            steps += 1
            return steps > _QUERY_PREVIEW_VM_STEPS // 1000

        def authorize(action, first, second, database, trigger):
            if action == sqlite3.SQLITE_READ:
                return (
                    sqlite3.SQLITE_OK
                    if database in {None, 'main'}
                    and isinstance(first, str)
                    and first.casefold() in model_tables
                    else sqlite3.SQLITE_DENY
                )
            if action == sqlite3.SQLITE_FUNCTION and (second or '').casefold() in {
                'load_extension', 'readfile', 'writefile',
            }:
                return sqlite3.SQLITE_DENY
            allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
            if hasattr(sqlite3, 'SQLITE_RECURSIVE'):
                allowed.add(sqlite3.SQLITE_RECURSIVE)
            return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

        connection.set_authorizer(authorize)
        connection.set_progress_handler(limit_query_work, 1000)
        query = f'SELECT * FROM ({sql}) AS _studio_query'
        total_count = connection.execute(
            f'SELECT COUNT(*) FROM ({sql}) AS _studio_query'
        ).fetchone()[0]
        steps = 0
        cursor = connection.execute(f'{query} LIMIT ?', (limit,))
        columns = [description[0] for description in cursor.description]
        rows = [
            [value.hex() if isinstance(value, bytes) else value for value in row]
            for row in cursor.fetchall()
        ]
    except sqlite3.Error as exc:
        error = str(exc)
        if 'interrupted' in error.casefold():
            detail = 'Query exceeded the local execution limit'
        elif 'not authorized' in error.casefold():
            detail = 'Query may read only tables in this saved model'
        else:
            detail = f'Query failed: {error}'
        raise ValueError(detail) from exc
    finally:
        if connection is not None:
            connection.close()

    returned_count = len(rows)
    return {
        'version_id': version_id,
        'columns': columns,
        'rows': rows,
        'total_count': total_count,
        'returned_count': returned_count,
        'truncated': total_count > returned_count,
        'message': 'Query returned no rows' if total_count == 0 else '',
    }


def compare_model_versions(data_directory, before, after):
    """Compare two saved blueprints with the deterministic model diff module."""
    if before == after:
        raise ValueError('Choose two different model versions')
    left = read_model_version(data_directory, before)
    right = read_model_version(data_directory, after)
    from .model_diff import compare_models

    return compare_models(left, right)


# These short aliases keep transport adapters independent of the storage
# naming while preserving the explicit public helper names above.
list_versions = list_model_versions
read_version = read_model_version
diff_versions = compare_model_versions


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


def _expression_references(expression):
    """Parse a conservative arithmetic subset and return field references.

    Each reference is ``(table, column)`` for qualified names or
    ``(None, column)`` for bare names. SQL syntax outside this subset remains
    unresolved instead of contributing guessed dependencies.
    """
    if not isinstance(expression, str) or not expression.strip():
        return None

    tokens = []
    position = 0
    for match in _EXPRESSION_TOKEN.finditer(expression):
        if expression[position:match.start()].strip():
            return None
        tokens.append(match.group())
        position = match.end()
    if expression[position:].strip() or not tokens:
        return None

    references = []
    index = 0
    wildcard_seen = False

    def parse_expression():
        nonlocal index
        if not parse_term():
            return False
        while index < len(tokens) and tokens[index] in {'+', '-'}:
            index += 1
            if not parse_term():
                return False
        return True

    def parse_term():
        nonlocal index
        if not parse_primary():
            return False
        while index < len(tokens) and tokens[index] in {'*', '/', '%'}:
            index += 1
            if not parse_primary():
                return False
        return True

    def parse_primary():
        nonlocal index, wildcard_seen
        if index >= len(tokens):
            return False

        token = tokens[index]
        if token in {'+', '-'}:
            index += 1
            return parse_primary()
        if token == '(':
            index += 1
            if not parse_expression() or index >= len(tokens) or tokens[index] != ')':
                return False
            index += 1
            return True
        if token[0].isdigit() or token.startswith('.') and token[1:].isdigit():
            index += 1
            return True
        if not _EXPRESSION_IDENTIFIER.fullmatch(token):
            return False

        index += 1
        if index < len(tokens) and tokens[index] == '.':
            index += 1
            if index >= len(tokens) or not _EXPRESSION_IDENTIFIER.fullmatch(tokens[index]):
                return False
            references.append((token, tokens[index]))
            index += 1
            return True
        if index < len(tokens) and tokens[index] == '(':
            function = token.upper()
            index += 1
            if index < len(tokens) and tokens[index] == '*':
                if function != 'COUNT':
                    return False
                wildcard_seen = True
                index += 1
                if index >= len(tokens) or tokens[index] != ')':
                    return False
            elif index < len(tokens) and tokens[index] != ')':
                distinct = (
                    function in {'COUNT', 'SUM', 'MIN', 'MAX', 'AVG'}
                    and tokens[index].upper() == 'DISTINCT'
                )
                if distinct:
                    index += 1
                    if index >= len(tokens) or tokens[index] == ')':
                        return False
                if not parse_expression():
                    return False
                if distinct:
                    if index < len(tokens) and tokens[index] == ',':
                        return False
                else:
                    while index < len(tokens) and tokens[index] == ',':
                        index += 1
                        if not parse_expression():
                            return False
            if index >= len(tokens) or tokens[index] != ')':
                return False
            index += 1
            return True
        if token.upper() not in {'NULL', 'TRUE', 'FALSE'}:
            references.append((None, token))
        return True

    if not parse_expression() or index != len(tokens):
        return None
    # COUNT(*) has no field-level dependency. If it is combined with named
    # references, emitting only those names would understate the expression's
    # inputs, so leave the full expression unresolved.
    if wildcard_seen and references:
        return None
    return references


def _lineage_table_fields(table):
    """Return a table's declared fields using either supported input name."""
    if 'columns' in table:
        return table.get('columns')
    return table.get('fields', [])


def blueprint_lineage_details(blueprint):
    """Return confirmed field edges and dependencies that cannot be resolved."""
    tables = blueprint.get('tables', []) if isinstance(blueprint, dict) else []
    if not isinstance(tables, list):
        tables = []
    table_by_name = {}
    duplicate_table_names = set()
    for table in tables:
        if not isinstance(table, dict):
            continue
        table_name = table.get('name')
        if not isinstance(table_name, str) or not table_name:
            continue
        if table_name in table_by_name:
            duplicate_table_names.add(table_name)
        else:
            table_by_name[table_name] = table
    graph, unresolved = [], []
    supported = {'identity', 'sum', 'min', 'max', 'avg', 'count'}

    for table in tables:
        if not isinstance(table, dict):
            continue
        source = table.get('source')
        columns = _lineage_table_fields(table)
        if not isinstance(columns, list):
            continue
        for column in columns:
            if not isinstance(column, dict) or not isinstance(column.get('name'), str):
                continue
            table_name = table.get('name')
            if not isinstance(table_name, str) or not table_name:
                continue
            target = f'{table_name}.{column["name"]}'
            expression = column.get('expression')
            operation = (
                'identity'
                if expression is None
                else expression.strip().lower() if isinstance(expression, str) else None
            )
            has_source_column = 'source_column' in column
            source_column = column.get('source_column')
            if (
                operation in {'identity', 'sum', 'min', 'max', 'avg', 'count'}
                and not has_source_column
            ):
                source_column = column['name']

            item = {
                'source': source,
                'source_column': source_column,
                'target': target,
                'expression': expression,
            }
            if operation not in supported:
                references = _expression_references(expression)
                if references is None or not any(table for table, _ in references):
                    unresolved.append(item | {'reason': 'unsupported_expression'})
                    continue

                dependencies = []
                seen_references = set()
                for reference_table, reference_column in references:
                    reference = (
                        f'{reference_table}.{reference_column}'
                        if reference_table is not None else reference_column
                    )
                    if reference in seen_references:
                        continue
                    seen_references.add(reference)
                    if reference_table is None:
                        unresolved.append(item | {
                            'reason': 'unqualified_source_column',
                            'reference': reference,
                        })
                        continue
                    if reference_table in duplicate_table_names:
                        unresolved.append(item | {
                            'reason': 'ambiguous_source_table',
                            'reference': reference,
                        })
                        continue
                    reference_source = table_by_name.get(reference_table)
                    if reference_source is None:
                        unresolved.append(item | {
                            'reason': 'unknown_source_table',
                            'reference': reference,
                        })
                        continue
                    reference_columns = _lineage_table_fields(reference_source)
                    matching_columns = [
                        candidate.get('name')
                        for candidate in reference_columns
                        if isinstance(candidate, dict)
                        and candidate.get('name') == reference_column
                    ] if isinstance(reference_columns, list) else []
                    if not matching_columns:
                        unresolved.append(item | {
                            'reason': 'unknown_source_column',
                            'reference': reference,
                        })
                        continue
                    if len(matching_columns) > 1:
                        unresolved.append(item | {
                            'reason': 'ambiguous_source_column',
                            'reference': reference,
                        })
                        continue
                    dependencies.append(reference)

                if dependencies:
                    graph.extend(edges(target, dependencies, expression))
                continue
            if operation == 'count':
                unresolved.append(item | {'reason': 'count_has_no_field_reference'})
                continue
            if operation not in {'identity', 'sum', 'min', 'max', 'avg'}:
                unresolved.append(item | {'reason': 'unsupported_expression'})
                continue
            layer = table.get('layer')
            if isinstance(layer, str):
                layer = layer.upper()
            if layer == 'ODS' and operation != 'identity':
                unresolved.append(item | {'reason': 'unsupported_expression'})
                continue
            if not isinstance(source, str) or not source:
                unresolved.append(item | {'reason': 'missing_source_table'})
                continue
            if not isinstance(source_column, str) or not source_column:
                unresolved.append(item | {'reason': 'missing_source_column'})
                continue

            if isinstance(source, str) and source in duplicate_table_names:
                unresolved.append(item | {'reason': 'ambiguous_source_table'})
                continue
            source_table = table_by_name.get(source)
            if source_table is not None:
                source_table_columns = _lineage_table_fields(source_table)
                source_columns = set()
                if isinstance(source_table_columns, list):
                    source_columns = {
                        candidate.get('name')
                        for candidate in source_table_columns
                        if isinstance(candidate, dict)
                        and isinstance(candidate.get('name'), str)
                    }
                if source_column not in source_columns:
                    unresolved.append(item | {'reason': 'unknown_source_column'})
                    continue
            elif layer != 'ODS':
                unresolved.append(item | {'reason': 'unknown_source_table'})
                continue

            group_by = table.get('group_by', [])
            if operation in {'sum', 'min', 'max', 'avg'}:
                if not isinstance(group_by, list) or any(
                    not isinstance(group, str) or not group for group in group_by
                ):
                    unresolved.append(item | {
                        'reason': 'invalid_group_by',
                        'group_by': group_by,
                    })
                    continue
                confirmed_groups = group_by
                if source_table is not None:
                    missing_groups = [
                        group for group in group_by if group not in source_columns
                    ]
                    if missing_groups:
                        unresolved.extend(
                            item | {
                                'reason': 'unknown_group_by_column',
                                'group_by_column': group,
                            }
                            for group in missing_groups
                        )
                        confirmed_groups = [
                            group for group in group_by if group in source_columns
                        ]

            formula = None
            dependencies = [f'{source}.{source_column}']
            if operation in {'sum', 'min', 'max', 'avg'}:
                formula = f'{operation.upper()}({source_column})'
                if group_by:
                    formula += ' GROUP BY ' + ', '.join(group_by)
                    dependencies.extend(
                        f'{source}.{group}'
                        for group in confirmed_groups
                        if group != source_column
                    )
            graph.extend(edges(target, dependencies, formula))

    return graph, unresolved


def blueprint_lineage(blueprint):
    return blueprint_lineage_details(blueprint)[0]


def operate(action, payload, output):
    if action == 'preview':
        if set(payload) != {'blueprint', 'dialect', 'model_name'}:
            raise ValueError('请提供 blueprint、目标 SQL 方言和模型名称')
        blueprint, dialect, model_name = payload['blueprint'], payload['dialect'], payload['model_name']
        if not isinstance(blueprint, dict) or not isinstance(dialect, str) or not isinstance(model_name, str):
            raise ValueError('blueprint 必须是对象，目标 SQL 方言和模型名称必须是文本')
        from .dialects import compile_model

        return {
            'dialect': dialect,
            'model_name': model_name,
            'sql': compile_model(blueprint, dialect, model_name),
        }
    if action == 'model-lineage-export':
        if set(payload) != {'blueprint'}:
            raise ValueError('请提供待导出的模型 blueprint')
        from warehouse_modeling_agent.model_lineage import export_mermaid

        return export_mermaid(payload['blueprint'])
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
    lineage, unresolved_lineage = blueprint_lineage_details(blueprint)
    data_root = Path(output)
    identifier = uuid4().hex
    model_version, serialized_version = _serialize_model_version(identifier, blueprint)
    output = data_root / 'studio'
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        working = Path(temp) / 'warehouse.sqlite'
        counts = materialize_sqlite(dataset, blueprint, working)
        working.replace(output / (identifier + '.sqlite'))
    _write_model_version(data_root, identifier, model_version, serialized_version)
    return dict(sql=sql, lineage=lineage, unresolved_lineage=unresolved_lineage,
                materialized=counts,
                download=f'/api/demo/v2/database/{identifier}',
                model_version=model_version)
