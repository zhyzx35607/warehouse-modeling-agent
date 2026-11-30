"""Transactional SQLite Type 2 dimensions with half-open validity intervals."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
import sqlite3


def instant(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError('A validity timestamp must be a string')
    time = datetime.fromisoformat(value)
    return time.replace(tzinfo=time.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat(timespec='microseconds')


class Dimension:
    """One dimension per database. Missing keys in a delta remain current."""

    def __init__(self, db: sqlite3.Connection, key: str):
        if not key or key in {'valid_from', 'valid_to', 'is_current', 'attribute_hash'}:
            raise ValueError('Invalid business key')
        self.db, self.key = db, key
        db.executescript("""
            CREATE TABLE IF NOT EXISTS dimension_metadata (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                key_field TEXT NOT NULL, schema_json TEXT, last_batch TEXT
            );
            CREATE TABLE IF NOT EXISTS dimension_history (
                business_key TEXT NOT NULL, attributes TEXT NOT NULL, attribute_hash TEXT NOT NULL,
                valid_from TEXT NOT NULL, valid_to TEXT, is_current INTEGER NOT NULL,
                PRIMARY KEY (business_key, valid_from),
                CHECK ((valid_to IS NULL AND is_current = 1)
                    OR (valid_to > valid_from AND is_current = 0))
            );
            CREATE UNIQUE INDEX IF NOT EXISTS current_dimension_key
                ON dimension_history(business_key) WHERE is_current = 1;
        """)
        with db:
            db.execute('INSERT OR IGNORE INTO dimension_metadata VALUES (1, ?, NULL, NULL)', (key,))
            if db.execute('SELECT key_field FROM dimension_metadata').fetchone()[0] != key:
                raise ValueError('Database already uses a different business key')

    def load_csv(self, content: str, at: str) -> dict:
        if not isinstance(content, str):
            raise ValueError('Batch csv must be text')
        at = instant(at)
        reader = csv.DictReader(StringIO(content.removeprefix('\ufeff')), strict=True)
        fields = reader.fieldnames or []
        if self.key not in fields or len(set(fields)) != len(fields) or any(
            not col or col in {'valid_from', 'valid_to', 'is_current', 'attribute_hash'} for col in fields
        ):
            raise ValueError('Invalid dimension CSV header')
        schema = json.dumps(sorted(fields))
        rows = {}
        try:
            for row in reader:
                if None in row or None in row.values() or not row[self.key].strip() or row[self.key] in rows:
                    raise ValueError('Malformed row or repeated/empty business key')
                rows[row[self.key]] = json.dumps(row, sort_keys=True, ensure_ascii=False)
        except csv.Error as exc:
            raise ValueError('Malformed dimension CSV') from exc
        counts = dict(inserted=0, changed=0, unchanged=0)
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            previous_schema, last = self.db.execute('SELECT schema_json, last_batch FROM dimension_metadata').fetchone()
            if previous_schema is not None and schema != previous_schema:
                raise ValueError('Dimension batch columns changed')
            if last and at < last:
                raise ValueError('Batches must be loaded in timestamp order')
            for key, attributes in rows.items():
                digest = sha256(attributes.encode()).hexdigest()
                current = self.db.execute(
                    'SELECT attribute_hash FROM dimension_history WHERE business_key=? AND is_current=1', (key,)
                ).fetchone()
                if current and current[0] == digest:
                    counts['unchanged'] += 1
                    continue
                if last == at:
                    raise ValueError('Replay at the last timestamp cannot add or change records')
                if current:
                    self.db.execute(
                        'UPDATE dimension_history SET valid_to=?, is_current=0 WHERE business_key=? AND is_current=1',
                        (at, key),
                    )
                self.db.execute('INSERT INTO dimension_history VALUES (?, ?, ?, ?, NULL, 1)', (key, attributes, digest, at))
                counts['changed' if current else 'inserted'] += 1
            self.db.execute('UPDATE dimension_metadata SET schema_json=?, last_batch=?', (schema, at))
        return counts

    def rows(self, as_of: str | None = None) -> list[dict]:
        where, args = '', ()
        if as_of is not None:
            at = instant(as_of)
            where, args = ' WHERE valid_from <= ? AND (valid_to IS NULL OR ? < valid_to)', (at, at)
        return [
            dict(json.loads(attrs), attribute_hash=digest, valid_from=start, valid_to=end, is_current=bool(current))
            for attrs, digest, start, end, current in self.db.execute(
                'SELECT attributes, attribute_hash, valid_from, valid_to, is_current FROM dimension_history'
                + where + ' ORDER BY business_key, valid_from', args
            )
        ]
