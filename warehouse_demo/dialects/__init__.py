"""Deterministic blueprint compilation and cross-dialect SQL policy checks."""

from .compilers import SQLite, PostgreSQL, Doris, DuckDB, validate_partition
from .gates import validate_sql

DIALECTS = {"sqlite": SQLite, "postgresql": PostgreSQL, "doris": Doris, "duckdb": DuckDB}
_LAYER_SOURCES = {"DIM": {"ODS"}, "DWD": {"ODS", "DIM"}, "DWS": {"DWD"}, "ADS": {"DWS"}}
_NUMERIC = {"integer", "decimal"}


def _name_list(values, columns, label):
    if (not isinstance(values, list) or any(not isinstance(n, str) or n not in columns for n in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"{label} must contain distinct declared columns")
    return values


def _tables(blueprint, compiler):
    if not isinstance(blueprint, dict) or not isinstance(blueprint.get("tables"), list) or not blueprint["tables"]:
        raise ValueError("Blueprint needs a nonempty table list")
    tables, columns, names = {}, {}, set()
    for t in blueprint["tables"]:
        if not isinstance(t, dict) or not isinstance(t.get("columns"), list) or not t["columns"]:
            raise ValueError("Each blueprint table needs explicit columns")
        name = t.get("name")
        compiler.quote(name)
        if name.casefold() in names:
            raise ValueError("Duplicate blueprint table name")
        names.add(name.casefold())
        if t.get("layer") not in {"ODS", *_LAYER_SOURCES}:
            raise ValueError("Unknown warehouse layer")
        compiler.quote(t.get("source"))
        col_map, col_names = {}, set()
        for c in t["columns"]:
            if not isinstance(c, dict) or not isinstance(c.get("type"), str):
                raise ValueError("Each blueprint column needs a logical type")
            col = c.get("name")
            compiler.quote(col)
            if col.casefold() in col_names:
                raise ValueError("Duplicate blueprint column name")
            col_names.add(col.casefold())
            compiler.column_type(c)
            col_map[col] = c
        tables[name] = {**t, "primary_key": _name_list(t.get("primary_key", []), col_map, "Primary key"),
                        "group_by": t.get("group_by", [])}
        columns[name] = col_map
        indexes = t.get("indexes", [])
        if not isinstance(indexes, list) or any(not _name_list(i, col_map, "Index") for i in indexes):
            raise ValueError("Indexes require at least one declared column")
        validate_partition(t, col_map)
        if compiler.name == "doris" and not isinstance(t.get("doris", {}), dict):
            raise ValueError("Doris settings must be an object")
    dependencies = {name: set() for name in tables}
    for name, table in tables.items():
        src, layer = table["source"], table["layer"]
        if layer == "ODS":
            if table["group_by"] or any(c.get("expression", "identity") != "identity" for c in table["columns"]):
                raise ValueError("ODS loads must pass source columns through without aggregating")
            for c in table["columns"]:
                compiler.quote(c.get("source_column", c["name"]))
            continue
        if src not in tables or (tables[src]["layer"] not in _LAYER_SOURCES[layer] and not (layer == "DIM" and tables[src]["layer"] == "ODS")):
            raise ValueError(f"{name} has an invalid source layer or unknown source")
        dependencies[name].add(src)
        source_cols = columns[src]
        group = _name_list(table["group_by"], source_cols, "Grouping")
        aggregate, identities = False, []
        for col in table["columns"]:
            expr = col.get("expression", "identity")
            if expr not in ("identity", "sum", "count", "min", "max", "avg"):
                raise ValueError("Unknown column expression")
            if expr != "identity":
                aggregate = True
            if expr == "count":
                if col["type"] != "integer":
                    raise ValueError("Count must produce an integer")
                continue
            source_col = col.get("source_column", col["name"])
            if not isinstance(source_col, str) or source_col not in source_cols:
                raise ValueError(f"{name} projects an unknown source column")
            if expr in ("sum", "avg") and (source_cols[source_col]["type"] not in _NUMERIC or col["type"] not in _NUMERIC):
                raise ValueError("SUM and AVG require numeric source and result columns")
            if expr == "identity":
                identities.append(source_col)
        if (aggregate or group) and not set(identities) <= set(group):
            raise ValueError("Every non-aggregate projection must be in the declared grouping")
    return tables, columns, dependencies


def _relations(blueprint, tables, columns, dependencies):
    relationships = blueprint.get("relationships", [])
    if not isinstance(relationships, list):
        raise ValueError("Relationships must be a list")
    enforced = {name: [] for name in tables}
    for rel in relationships:
        if not isinstance(rel, dict):
            raise ValueError("Relationships must be objects")
        src, tgt = rel.get("source_table"), rel.get("target_table")
        if not isinstance(src, str) or not isinstance(tgt, str) or src not in tables or tgt not in tables:
            raise ValueError("Relationship endpoints must be blueprint tables")
        left = _name_list(rel.get("source_columns", [rel.get("source_column")]), columns[src], "Relationship source")
        right = _name_list(rel.get("target_columns", [rel.get("target_column")]), columns[tgt], "Relationship target")
        if not left or len(left) != len(right):
            raise ValueError("Relationship endpoints must have matching widths")
        if rel.get("enforce"):
            if right != tables[tgt]["primary_key"]:
                raise ValueError("Enforced relationship must reference its parent's complete primary key")
            enforced[src].append({**rel, "source_columns": left, "target_columns": right})
            if src != tgt:
                dependencies[src].add(tgt)
    return enforced


def _order(tables, dependencies):
    remaining = set(tables)
    while remaining:
        ready = [name for name in tables if name in remaining and not dependencies[name] & remaining]
        if not ready:
            raise ValueError("Blueprint contains a dependency cycle")
        for name in ready:
            yield name
        remaining.difference_update(ready)


def render_blueprint(blueprint, dialect):
    """Return validated CREATE, auxiliary DDL, and load statements in dependency order."""
    if not isinstance(dialect, str) or dialect.lower() not in DIALECTS:
        raise ValueError("Unknown dialect; choose sqlite, postgresql, doris or duckdb")
    compiler = DIALECTS[dialect.lower()]()
    tables, columns, dependencies = _tables(blueprint, compiler)
    enforced = _relations(blueprint, tables, columns, dependencies)
    result = []
    for name in _order(tables, dependencies):
        table = tables[name]
        ddl = compiler.create(table, enforced[name])
        extras = compiler.extras(table)
        load = compiler.load(table)
        for sql in [ddl, *extras, *([load] if load else [])]:
            violations = validate_sql(sql, compiler.name)
            if violations:
                raise ValueError(f"{name}: {', '.join(issue['code'] for issue in violations)}")
        result.append((table, ddl, extras, load))
    return result


def compile_blueprint_parts(blueprint, dialect):
    """Yield blueprint tables, CREATE SQL and optional derived-layer INSERT SQL."""
    return [(table, ddl, load) for table, ddl, _, load in render_blueprint(blueprint, dialect)]


def compile_model(blueprint, dialect, model_name):
    """Compile one named model to DDL and its optional load statement."""
    if not isinstance(model_name, str) or not model_name:
        raise ValueError("Model name must be nonempty text")
    models = [
        model for model in render_blueprint(blueprint, dialect)
        if model[0]["name"] == model_name
    ]
    if not models:
        raise ValueError(f"Unknown model: {model_name}")
    table, ddl, extras, load = models[0]
    prefix = (
        "-- Load the source data into this ODS table before running the INSERT statements.\n"
        if table["layer"] == "ODS" else ""
    )
    statements = [prefix + ddl, *extras]
    if load:
        statements.append(load)
    return "\n\n".join(statement + ";" for statement in statements) + "\n"


def compile_blueprint(blueprint, dialect):
    """Compile a blueprint to DDL and explicit-column DML. ODS rows are loaded separately."""
    statements = []
    loads = []
    for table, ddl, extras, load in render_blueprint(blueprint, dialect):
        prefix = "-- Load the source data into this ODS table before running the INSERT statements.\n" if table["layer"] == "ODS" else ""
        statements.extend([prefix + ddl, *extras])
        if load:
            loads.append(load)
    return "\n\n".join(statement + ";" for statement in [*statements, *loads]) + "\n"
