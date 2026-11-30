"""Offline profiling and reviewed warehouse materialization for arbitrary input tables."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import io
from pathlib import Path
import re
import sqlite3

MAX_ROWS = 100_000
MAX_TABLES = 100
MAX_COLUMNS = 256
INT = re.compile(r"[+-]?(?:0|[1-9][0-9]*)\Z")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?\Z")


def _name(value):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError("Table and column names must be nonempty and contain no control characters")
    return value


def _check_names(names):
    if not names or len({name.casefold() for name in names}) != len(names):
        raise ValueError("Tables and columns must have distinct, nonempty names")


def _quoted(name):
    return '"' + _name(name).replace('"', '""') + '"'


def _words(name):
    return re.findall(r"[^\W_]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).casefold())


def _key_words(name):
    return [word for word in _words(name) if word not in {"id", "key", "code", "no"}]


def _singular(word):
    if word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _key_name(name):
    return any(token in {"id", "key", "code", "uuid"} for token in _words(name))


def _money_cents(name):
    words = _words(name)
    return words[-1:] in (["cents"], ["fen"], ["分"]) or name.endswith("分")


def _parse_date(value):
    if not re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
    except ValueError:
        return None


def _type_profile(name, values):
    if not values:
        return {"type": "text"}
    if all(type(value) is bytes for value in values):
        return {"type": "blob"}
    strings = [str(value) for value in values]
    if all(INT.fullmatch(value) and len(value) <= 20 and -(2**63) <= int(value) < 2**63 for value in strings):
        return {"type": "integer", "unit": "cents"} if _money_cents(name) else {"type": "integer"}
    if all(NUMBER.fullmatch(value) and not re.match(r"[+-]?0\d", value) and len(value) <= 128 for value in strings):
        nums = [Decimal(value) for value in strings]
        scale = max(0, *(-num.as_tuple().exponent for num in nums))
        integer = max(0, *(num.adjusted() + 1 for num in nums if num))
        return {"type": "decimal", "precision": max(integer + scale, 1), "scale": scale}
    dates = [_parse_date(value) for value in strings]
    if all(value is not None for value in dates):
        times = [value for value in dates if isinstance(value, datetime)]
        granularity = next((label for label, attr in (
            ("microsecond", "microsecond"), ("second", "second"), ("minute", "minute"), ("hour", "hour")
        ) if any(getattr(value, attr) for value in times)), "day")
        return {"type": "datetime" if times else "date", "time_granularity": granularity}
    if set(value.casefold() for value in strings) <= {"true", "false"}:
        return {"type": "boolean"}
    distinct = len(set(strings))
    return {"type": "enum" if 1 < distinct <= 32 and distinct * 2 <= len(values) else "text",
            "max_length": max(map(len, strings))}


def _display(value):
    return value.hex() if isinstance(value, bytes) else value


def _profile_column(name, source_values, declared_key):
    values = [value for value in source_values if value is not None]
    hints = _type_profile(name, values)
    if hints["type"] == "integer":
        canonical = [int(value) for value in values]
    elif hints["type"] == "decimal":
        canonical = [Decimal(str(value)) for value in values]
    else:
        canonical = values
    counts = Counter(canonical)
    unique = bool(values) and len(counts) == len(source_values)
    size = len(source_values)
    profile = {
        "name": name, **hints, "cardinality": len(counts), "null_count": size - len(values),
        "null_rate": round((size - len(values)) / size, 6) if size else 0,
        "uniqueness": round(len(counts) / len(values), 6) if values else 0,
        "primary_key_candidate": declared_key or unique,
        "distribution": [{"value": str(value) if isinstance(value, Decimal) else _display(value), "count": count}
                         for value, count in sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))[:10]],
    }
    if values and hints["type"] in {"integer", "decimal", "date", "datetime"}:
        lo, hi = min(canonical), max(canonical)
        profile.update(min=str(lo) if isinstance(lo, Decimal) else lo, max=str(hi) if isinstance(hi, Decimal) else hi)
    return profile, set(counts)


@dataclass
class _Table:
    columns: tuple[str, ...]
    rows: list[tuple]
    primary_key: tuple[str, ...] = ()
    foreign_keys: tuple[tuple, ...] = ()


@dataclass
class Dataset:
    """Source rows stay local; profile and blueprint can be serialized for review."""

    _tables: dict[str, _Table]
    profile: dict

    def blueprint(self):
        """Propose pass-through layers and one grain-safe rollup per measurable fact."""
        tables = []
        model_names = {}
        for table in self.profile["tables"]:
            name, kind = table["name"], table["kind"]
            columns = [{k: c[k] for k in ("name", "type", "precision", "scale", "max_length", "unit") if k in c}
                       for c in table["columns"]]
            pk = table["primary_key_columns"]
            if not pk and table["primary_key"]:
                pk = [table["primary_key"]]
            def add(layer, source, cols, keys=(), group_by=()):
                model_name = f"{layer.lower()}_{name}"
                tables.append({"name": model_name, "layer": layer, "source": source, "columns": cols,
                               "primary_key": list(keys), "group_by": list(group_by),
                               "comment": f"{layer} 层：{name}"})
                return model_name
            ods = add("ODS", name, columns, pk)
            layer = "DIM" if kind == "dimension" else "DWD"
            model_names[name] = add(layer, ods, columns, pk)
            if kind != "fact":
                continue
            rel_keys = {column for rel in self.profile["relationships"] if rel["source_table"] == name
                        for column in rel["source_columns"]}
            group_by = [c["name"] for c in columns if c["name"] in rel_keys or c["type"] == "date"]
            measures = [c for c in columns if c["type"] in {"integer", "decimal"} and c["name"] not in pk
                        and c["name"] not in group_by and not _key_name(c["name"])]
            rolled = [{**c, "expression": "identity"} for c in columns if c["name"] in group_by]
            used = {c["name"].casefold() for c in rolled}
            for column in measures:
                alias = f"sum_{column['name']}"
                while alias.casefold() in used:
                    alias = f"_{alias}"
                used.add(alias.casefold())
                rolled.append({**column, "name": alias, "source_column": column["name"], "expression": "sum"})
            alias = "row_count"
            while alias.casefold() in used:
                alias = f"_{alias}"
            rolled.append({"name": alias, "type": "integer", "expression": "count"})
            dws = add("DWS", model_names[name], rolled, group_by=group_by)
            ads = add("ADS", dws, [{k: v for k, v in c.items() if k not in {"expression", "source_column"}} for c in rolled])
            model_names[name] = ads
        relationships = [{**rel, "source_table": model_names[rel["source_table"]],
                          "target_table": model_names[rel["target_table"]]} for rel in self.profile["relationships"]]
        return {"tables": tables, "relationships": relationships}


def _similarity(source_col, target_col, target_table):
    source = tuple(map(_singular, _key_words(source_col)))
    target = tuple(map(_singular, _key_words(target_col)))
    table = tuple(map(_singular, _key_words(target_table)))
    if source and source == target:
        return 1.0
    if source and source == table:
        return 0.98
    if source and table and len(source) >= len(table) and source[-len(table):] == table and _key_name(source_col):
        return 0.9
    if source and source[-1:] == table[-1:] and _key_name(source_col):
        return 0.85
    return 0


def _profile(tables, threshold):
    _check_names(list(tables))
    if len(tables) > MAX_TABLES or not 0 < threshold <= 1:
        raise ValueError("Too many tables or invalid inclusion threshold")
    profiles, sets = {}, {}
    for name, table in tables.items():
        columns = []
        for i, column in enumerate(table.columns):
            p, sets[name, column] = _profile_column(column, [row[i] for row in table.rows],
                                                    table.primary_key == (column,))
            columns.append(p)
        candidates = [p["name"] for p in columns if p["primary_key_candidate"]]
        named_keys = [column for column in candidates if _key_name(column)]
        named_keys.sort(key=lambda column: (
            _words(column) != ["id"],
            -_similarity(column, "id", name),
            table.columns.index(column),
        ))
        key = table.primary_key[0] if len(table.primary_key) == 1 else None
        if not table.primary_key:
            key = next(iter(named_keys), candidates[0] if len(candidates) == 1 else None)
        profiles[name] = {"name": name, "row_count": len(table.rows), "columns": columns, "primary_key": key,
                          "primary_key_columns": list(table.primary_key or ((key,) if key else ()))}

    relationships = []
    for name, table in tables.items():
        declared_columns = set()
        for source_cols, target, target_cols in table.foreign_keys:
            if target not in tables:
                continue
            target_cols = tuple(target_cols) if all(target_cols) else tables[target].primary_key
            if len(source_cols) != len(target_cols) or not set(target_cols) <= set(tables[target].columns):
                continue
            source_idxs = [table.columns.index(c) for c in source_cols]
            target_idxs = [tables[target].columns.index(c) for c in target_cols]
            source_set = {tuple(row[i] for i in source_idxs) for row in table.rows if all(row[i] is not None for i in source_idxs)}
            target_set = {tuple(row[i] for i in target_idxs) for row in tables[target].rows}
            relationships.append(_relationship(name, source_cols, target, target_cols, 1,
                                               len(source_set & target_set) / len(source_set) if source_set else None, True))
            declared_columns.update(source_cols)
        possible = {}
        for col in table.columns:
            values = sets[name, col]
            if col in declared_columns or not values:
                continue
            choices = []
            for target, profile in profiles.items():
                if name == target or not profile["primary_key"]:
                    continue
                key = profile["primary_key"]
                similarity = _similarity(col, key, target)
                if not similarity:
                    continue
                parent = sets[target, key]
                coverage = len(values & parent) / len(values)
                if coverage >= threshold:
                    choices.append((coverage, similarity, target, key))
            if choices:
                ordered = sorted(choices, key=lambda item: (-item[0], -item[1], item[2], item[3]))
                coverage, similarity, target, key = ordered[0]
                # Two equally plausible parents cannot be distinguished without review.
                if len(ordered) == 1 or ordered[1][:2] != ordered[0][:2]:
                    possible[name, col] = (target, key, similarity, coverage)
        by_target = {}
        for (source_table, source_column), candidate in possible.items():
            by_target.setdefault((source_table, candidate[0]), []).append((source_column, candidate))
        for (source_table, target), matches in by_target.items():
            if len(matches) > 1 or any(
                other_source == source_table and other_target != target
                for other_source, other_target in by_target
            ):
                continue
            for col, (parent, key, similarity, coverage) in matches:
                relationships.append(_relationship(source_table, (col,), parent, (key,), similarity, coverage, False))

    for name, p in profiles.items():
        inbound = any(rel["target_table"] == name and rel["source_table"] != name for rel in relationships)
        outgoing = sum(rel["source_table"] == name and rel["target_table"] != name for rel in relationships)
        measures = any(c["type"] in {"integer", "decimal"} and c["name"] != p["primary_key"]
                       and not _key_name(c["name"]) for c in p["columns"])
        temporal = any(c["type"] in {"date", "datetime"} for c in p["columns"])
        fact = outgoing >= 2 or (outgoing and (measures or temporal)) or (measures and temporal and not inbound)
        p["kind"] = "fact" if fact else "dimension"
    return Dataset(tables, {"tables": list(profiles.values()), "relationships": relationships})


def _relationship(source, source_cols, target, target_cols, similarity, coverage, declared):
    return {"source_table": source, "source_column": source_cols[0], "source_columns": list(source_cols),
            "target_table": target, "target_column": target_cols[0], "target_columns": list(target_cols),
            "name_similarity": similarity, "inclusion": None if coverage is None else round(coverage, 6),
            "declared": declared}


def profile_csv(tables: Mapping[str, str], *, inclusion_threshold=0.95) -> Dataset:
    """Profile a mapping from table names (or CSV filenames) to CSV text."""
    if not isinstance(tables, Mapping) or not 0 < len(tables) <= MAX_TABLES:
        raise ValueError("Provide a mapping of CSV tables")
    normalized = {}
    try:
        for name, content in tables.items():
            if not isinstance(content, str):
                raise ValueError("CSV content must be text")
            name = _name(name)
            name = _name(name[:-4]) if name.lower().endswith(".csv") else name
            if name in normalized:
                raise ValueError("Duplicate CSV table name")
            reader = csv.reader(io.StringIO(content.removeprefix("\ufeff"), newline=""), strict=True)
            columns = tuple(map(_name, next(reader, ())))
            _check_names(columns)
            if len(columns) > MAX_COLUMNS:
                raise ValueError("Too many CSV columns")
            rows = []
            for row in reader:
                if not row:
                    continue
                if len(row) != len(columns):
                    raise ValueError(f"{name}: CSV row has a different width from its header")
                rows.append(tuple(value if value != "" else None for value in row))
                if len(rows) > MAX_ROWS:
                    raise ValueError("Too many CSV rows")
            normalized[name] = _Table(columns, rows)
    except csv.Error as exc:
        raise ValueError(f"Invalid CSV: {exc}") from exc
    return _profile(normalized, inclusion_threshold)


def profile_sqlite(path: str | Path, *, inclusion_threshold=0.95) -> Dataset:
    """Read an existing SQLite file without fixtures, views, or virtual tables."""
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        names = sorted(row[1] for row in connection.execute("PRAGMA main.table_list")
                       if row[2] == "table" and not row[1].startswith("sqlite_"))
        if not 0 < len(names) <= MAX_TABLES:
            raise ValueError("SQLite needs at least one user table and must not exceed the table limit")
        tables = {}
        for name in names:
            meta = list(connection.execute(f"PRAGMA main.table_info({_quoted(name)})"))
            columns = tuple(_name(row[1]) for row in meta)
            if len(columns) > MAX_COLUMNS:
                raise ValueError("Too many SQLite columns")
            primary_key = tuple(row[1] for row in sorted(meta, key=lambda row: row[5]) if row[5])
            keys = {}
            for fk in connection.execute(f"PRAGMA main.foreign_key_list({_quoted(name)})"):
                keys.setdefault(fk[0], []).append(fk)
            fk_groups = [[fk for fk in sorted(group, key=lambda row: row[1])] for group in keys.values()]
            fks = tuple((tuple(fk[3] for fk in group), group[0][2], tuple(fk[4] for fk in group)) for group in fk_groups)
            cols = ", ".join(map(_quoted, columns))
            rows = connection.execute(f"SELECT {cols} FROM main.{_quoted(name)} LIMIT ?", (MAX_ROWS + 1,)).fetchall()
            if len(rows) > MAX_ROWS:
                raise ValueError("Too many SQLite rows")
            tables[name] = _Table(columns, rows, primary_key, fks)
        return _profile(tables, inclusion_threshold)
    finally:
        connection.close()


def materialize_sqlite(dataset, blueprint, destination):
    """Create and populate the reviewed model in one transaction, returning row counts."""
    from .dialects import compile_blueprint_parts

    parts = compile_blueprint_parts(blueprint, "sqlite")
    owned = not isinstance(destination, sqlite3.Connection)
    con = sqlite3.connect(destination) if owned else destination
    try:
        con.execute("SAVEPOINT warehouse_model")
        counts = {}
        for table, ddl, load in parts:
            con.execute(ddl)
            name = _quoted(table["name"])
            if table["layer"].upper() == "ODS":
                if table["source"] not in dataset._tables:
                    raise ValueError(f"Unknown source: {table['source']}")
                source = dataset._tables[table["source"]]
                columns = [source.columns.index(col.get("source_column", col["name"])) for col in table["columns"]]
                target_cols = ", ".join(_quoted(col["name"]) for col in table["columns"])
                bind = ", ".join("?" for _ in columns)
                con.executemany(f"INSERT INTO {name} ({target_cols}) VALUES ({bind})",
                                (tuple(row[i] for i in columns) for row in source.rows))
            else:
                con.execute(load)
            counts[table["name"]] = con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        con.execute("RELEASE warehouse_model")
        return counts
    except Exception:
        con.execute("ROLLBACK TO warehouse_model")
        con.execute("RELEASE warehouse_model")
        raise
    finally:
        if owned:
            con.close()
