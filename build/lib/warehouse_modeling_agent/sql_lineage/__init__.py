"""Extract table and field lineage from the SELECT statements used by models.

The parser intentionally focuses on the common SQL used in the modeling UI:
SELECT lists, joins, CTEs, derived tables, aliases and expressions. It does not
claim to understand vendor-specific SQL syntax; an expression with no safely
resolvable source is returned with an empty ``sources`` list.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable


@dataclass(frozen=True)
class _Token:
    value: str
    kind: str
    start: int
    end: int
    quoted: bool = False

    @property
    def upper(self) -> str:
        return self.value.upper() if self.kind == "word" and not self.quoted else ""


_IDENT_START = re.compile(r"[A-Za-z_$\u0080-\uffff]")
_IDENT_PART = re.compile(r"[A-Za-z0-9_$\u0080-\uffff]")
_KEYWORDS = set("""
ALL AND ANY ARRAY AS ASC BETWEEN BY CASE CAST COLLATE CROSS CURRENT_DATE
CURRENT_TIME CURRENT_TIMESTAMP DESC DISTINCT ELSE END ESCAPE EXISTS FALSE FILTER
FIRST FOLLOWING FROM FULL GROUP HAVING ILIKE IN INNER INTERVAL IS JOIN LAST LATERAL
LEFT LIKE LIMIT NATURAL NOT NULL NULLS OFFSET ON OR ORDER OUTER OVER PARTITION
PRECEDING QUALIFY RANGE RECURSIVE RIGHT ROW ROWS SELECT THEN TRUE UNBOUNDED UNION
UNIQUE USING WHEN WHERE WINDOW WITH EXCEPT INTERSECT FETCH FOR SHARE OF
""".split())
_TYPE_WORDS = set("""
BIGINT BINARY BIT BOOL BOOLEAN CHAR CHARACTER DATE DATETIME DEC DECIMAL DOUBLE
FLOAT INT INTEGER JSON NUMERIC REAL SMALLINT TEXT TIME TIMESTAMP TINYINT UUID
VARCHAR VARBINARY
""".split())
_RELATION_WORDS = _KEYWORDS | {"AS", "ONLY", "TABLESAMPLE", "PIVOT", "UNPIVOT"}


def _tokenize(sql: str) -> list[_Token]:
    tokens: list[_Token] = []
    i, size = 0, len(sql)
    while i < size:
        char = sql[i]
        if char.isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            newline = sql.find("\n", i + 2)
            i = size if newline < 0 else newline + 1
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = size if end < 0 else end + 2
            continue
        start = i
        if char in "'\"`[":
            closing = "]" if char == "[" else char
            i += 1
            value: list[str] = []
            while i < size:
                if sql[i] == closing:
                    if i + 1 < size and sql[i + 1] == closing and closing != "]":
                        value.append(closing)
                        i += 2
                        continue
                    i += 1
                    break
                value.append(sql[i])
                i += 1
            tokens.append(_Token("".join(value), "string" if char == "'" else "word",
                                 start, i, char != "'"))
            continue
        if _IDENT_START.match(char):
            i += 1
            while i < size and _IDENT_PART.match(sql[i]):
                i += 1
            tokens.append(_Token(sql[start:i], "word", start, i))
            continue
        if char.isdigit():
            i += 1
            while i < size and (sql[i].isalnum() or sql[i] in "._"):
                i += 1
            tokens.append(_Token(sql[start:i], "number", start, i))
            continue
        if sql.startswith("::", i) or sql.startswith("<=", i) or sql.startswith(">=", i) \
                or sql.startswith("<>", i) or sql.startswith("!=", i) or sql.startswith("||", i):
            i += 2
            tokens.append(_Token(sql[start:i], "symbol", start, i))
            continue
        i += 1
        tokens.append(_Token(char, "symbol", start, i))
    return tokens


def _is_word(token: _Token, *words: str) -> bool:
    return token.kind == "word" and not token.quoted and token.upper in words


def _matching_paren(tokens: list[_Token], opening: int) -> int | None:
    depth = 0
    for index in range(opening, len(tokens)):
        token = tokens[index]
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth -= 1
            if depth == 0:
                return index
    return None


def _top_level_index(tokens: list[_Token], start: int, words: set[str]) -> int | None:
    depth = 0
    for index in range(start, len(tokens)):
        token = tokens[index]
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and token.upper in words:
            return index
    return None


def _split_top(tokens: list[_Token], separator: str = ",") -> list[list[_Token]]:
    parts: list[list[_Token]] = []
    depth, start = 0, 0
    for index, token in enumerate(tokens):
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and token.value == separator:
            parts.append(tokens[start:index])
            start = index + 1
    parts.append(tokens[start:])
    return parts


def _normalize(value: str) -> str:
    return value.casefold()


def _schema_index(schemas: Any) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    if not isinstance(schemas, dict):
        return result
    for table, value in schemas.items():
        columns: Any = value
        if isinstance(value, dict):
            columns = value.get("columns", value.get("fields", value.keys()))
        if isinstance(columns, dict):
            columns = columns.keys()
        names = []
        if isinstance(columns, (list, tuple, set, dict_keys_type())):
            for column in columns:
                if isinstance(column, dict):
                    name = column.get("name") or column.get("column")
                else:
                    name = column
                if isinstance(name, str) and name:
                    names.append(name)
        if isinstance(table, str) and names:
            result[_normalize(table)] = names
            result.setdefault(_normalize(table.rsplit(".", 1)[-1]), names)
    return result


def dict_keys_type():
    """Return dict_keys without importing a private runtime type."""
    return type({}.keys())


def _field_name(tokens: list[_Token], sql: str) -> tuple[list[_Token], str, str]:
    tokens = list(tokens)
    if not tokens:
        return tokens, "", ""
    alias = ""
    depth = 0
    as_index = None
    for index, token in enumerate(tokens):
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and _is_word(token, "AS"):
            as_index = index
    if as_index is not None and as_index == len(tokens) - 2 and tokens[-1].kind == "word":
        alias = tokens[-1].value
        tokens = tokens[:as_index]
    elif len(tokens) >= 2 and tokens[-1].kind == "word":
        previous = tokens[-2]
        preceding = tokens[-3] if len(tokens) >= 3 else None
        is_alias = (previous.value == ")" or previous.kind in {"string", "number"}
                    or (previous.kind == "word" and preceding is not None
                        and (preceding.value == "." or len(tokens) == 2))
                    or (previous.kind == "word" and any(t.value in
                        {"+", "-", "*", "/", "%", "=", "<", ">", "||"}
                        for t in tokens[:-1]))
                    or _is_word(previous, "END"))
        if is_alias and not _is_word(tokens[-1], *_KEYWORDS):
            alias = tokens[-1].value
            tokens = tokens[:-1]
    expression = sql[tokens[0].start:tokens[-1].end].strip() if tokens else ""
    if not alias:
        if len(tokens) >= 1 and tokens[-1].kind == "word":
            # A simple identifier or qualified identifier names its output field.
            if all(t.kind == "word" if i % 2 == 0 else t.value == "."
                   for i, t in enumerate(tokens)):
                alias = tokens[-1].value
        if not alias:
            alias = expression or "字段"
    return tokens, alias, expression


def _dedupe_sources(sources: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for source in sources:
        key = (_normalize(source["table"]), _normalize(source["column"]))
        if key not in seen:
            result.append({"table": source["table"], "column": source["column"]})
            seen.add(key)
    return result


def _parse_query(tokens: list[_Token], sql: str, schemas: dict[str, list[str]],
                 ctes: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Parse a query and include dependencies from scalar and predicate subqueries."""
    ctes = dict(ctes or {})
    result = _parse_query_body(tokens, sql, schemas, ctes)

    # The main FROM parser intentionally follows relation syntax. Also inspect
    # nested query parentheses anywhere in the statement (WHERE/ON/SELECT) so
    # their input tables remain visible as model dependencies.
    nested_tables = []
    index = 0
    while index < len(tokens):
        if tokens[index].value != "(":
            index += 1
            continue
        close = _matching_paren(tokens, index)
        if close is None:
            break
        nested = tokens[index + 1:close]
        while nested and nested[0].value == "(" and _matching_paren(nested, 0) == len(nested) - 1:
            nested = nested[1:-1]
        if nested and (_is_word(nested[0], "SELECT", "WITH", "INSERT")):
            parsed = _parse_query(nested, sql, schemas, ctes)
            nested_tables.extend(parsed["tables"])
        index = close + 1

    result["tables"] = _dedupe_tables([*result["tables"], *nested_tables])
    return result


def _parse_query_body(tokens: list[_Token], sql: str, schemas: dict[str, list[str]],
                      ctes: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    ctes = dict(ctes or {})
    if not tokens:
        return {"tables": [], "fields": []}
    if _is_word(tokens[0], "WITH"):
        index = 1
        if index < len(tokens) and _is_word(tokens[index], "RECURSIVE"):
            index += 1
        while index < len(tokens):
            if tokens[index].kind != "word":
                break
            name = tokens[index].value
            index += 1
            declared_columns: list[str] = []
            if index < len(tokens) and tokens[index].value == "(":
                close = _matching_paren(tokens, index)
                if close is None:
                    break
                declared_columns = [part[0].value for part in _split_top(tokens[index + 1:close])
                                    if part and part[0].kind == "word"]
                index = close + 1
            if index < len(tokens) and _is_word(tokens[index], "AS"):
                index += 1
            if index < len(tokens) and _is_word(tokens[index], "NOT"):
                index += 1
                if index < len(tokens) and _is_word(tokens[index], "MATERIALIZED"):
                    index += 1
            elif index < len(tokens) and _is_word(tokens[index], "MATERIALIZED"):
                index += 1
            if index >= len(tokens) or tokens[index].value != "(":
                break
            close = _matching_paren(tokens, index)
            if close is None:
                break
            cte = _parse_query(tokens[index + 1:close], sql, schemas, ctes)
            if declared_columns:
                fields = cte["fields"]
                cte["fields"] = [dict(field, name=declared_columns[pos])
                                  for pos, field in enumerate(fields)
                                  if pos < len(declared_columns)]
            ctes[_normalize(name)] = cte
            index = close + 1
            if index < len(tokens) and tokens[index].value == ",":
                index += 1
                continue
            break
        return _parse_query(tokens[index:], sql, schemas, ctes)

    # Model SQL is commonly stored as INSERT INTO target (...) SELECT ....
    # The destination table is not an input dependency, so parse only its
    # SELECT body here; analyze_sql applies the explicit destination names by
    # projection position after parsing.
    if _is_word(tokens[0], "INSERT"):
        select_index = _top_level_index(tokens, 1, {"SELECT"})
        return _parse_query(tokens[select_index:], sql, schemas, ctes) \
            if select_index is not None else {"tables": [], "fields": []}

    # A set operation combines sources by output position while retaining the
    # first branch's field names, as SQL does.
    branches: list[list[_Token]] = []
    depth, start = 0, 0
    for index, token in enumerate(tokens):
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and _is_word(token, "UNION", "INTERSECT", "EXCEPT"):
            branches.append(tokens[start:index])
            start = index + 1
            if start < len(tokens) and _is_word(tokens[start], "ALL", "DISTINCT"):
                start += 1
    if branches:
        branches.append(tokens[start:])
        parsed = [_parse_query(branch, sql, schemas, ctes) for branch in branches]
        first = parsed[0]
        first["tables"] = _dedupe_tables(table for part in parsed for table in part["tables"])
        for position, field in enumerate(first["fields"]):
            field["sources"] = _dedupe_sources(
                source for part in parsed for source in
                (part["fields"][position]["sources"] if position < len(part["fields"]) else [])
            )
            field["source_tables"] = _unique(source["table"] for source in field["sources"])
        return first

    select_index = _top_level_index(tokens, 0, {"SELECT"})
    if select_index is None:
        return {"tables": [], "fields": []}
    from_index = _top_level_index(tokens, select_index + 1, {"FROM"})
    projection_end = from_index if from_index is not None else len(tokens)
    # INTO is not part of the projection in SELECT INTO statements.
    into_index = _top_level_index(tokens, select_index + 1, {"INTO"})
    if into_index is not None and into_index < projection_end:
        projection_end = into_index
    projection = tokens[select_index + 1:projection_end]
    while projection and projection[0].value == "(":
        break
    if projection and _is_word(projection[0], "DISTINCT", "ALL"):
        projection = projection[1:]
    from_end = len(tokens)
    if from_index is not None:
        clause = _top_level_index(tokens, from_index + 1, {
            "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "OFFSET", "FETCH",
            "QUALIFY", "WINDOW", "UNION", "INTERSECT", "EXCEPT", "RETURNING",
        })
        if clause is not None:
            from_end = clause

    relations, tables = _relations(tokens[from_index + 1:from_end] if from_index is not None else [],
                                   sql, schemas, ctes)
    fields: list[dict[str, Any]] = []
    for item in _split_top(projection):
        if not item:
            continue
        expression_tokens, name, expression = _field_name(item, sql)
        if not expression_tokens:
            continue
        if _is_star(expression_tokens):
            expanded = _expand_star(expression_tokens, relations)
            if expanded:
                fields.extend(expanded)
            else:
                fields.append({"name": name, "expression": expression,
                               "sources": [], "source_tables": []})
            continue
        sources = _expression_sources(expression_tokens, relations, schemas)
        sources = _dedupe_sources(sources)
        source_tables = _unique(source["table"] for source in sources)
        if not sources and any(token.value == "*" for token in expression_tokens):
            # COUNT(*) depends on the input rows even though SQL identifies no
            # single source column for that dependency.
            source_tables = _unique(table["name"] for relation in relations
                                    for table in relation["tables"])
        fields.append({"name": name, "expression": expression, "sources": sources,
                       "source_tables": source_tables})
    return {"tables": tables, "fields": fields}


def _dedupe_tables(tables: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    result = []
    seen = set()
    for table in tables:
        key = _normalize(table["name"])
        if key not in seen:
            result.append({"name": table["name"], "alias": table.get("alias", table["name"])})
            seen.add(key)
    return result


def _unique(values: Iterable[str]) -> list[str]:
    result, seen = [], set()
    for value in values:
        key = _normalize(value)
        if key not in seen:
            result.append(value)
            seen.add(key)
    return result


def _insert_target_columns(tokens: list[_Token]) -> list[str]:
    """Read an explicit INSERT INTO target (column, ...) list, if present."""
    depth = 0
    insert_index = None
    for index, token in enumerate(tokens):
        if token.value == "(":
            depth += 1
        elif token.value == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and _is_word(token, "INSERT"):
            insert_index = index
            break
    if insert_index is None:
        return []
    into_index = _top_level_index(tokens, insert_index + 1, {"INTO"})
    if into_index is None:
        return []
    index = into_index + 1
    if index >= len(tokens) or not _identifier(tokens[index]):
        return []
    index += 1
    while index + 1 < len(tokens) and tokens[index].value == "." \
            and _identifier(tokens[index + 1]):
        index += 2
    if index >= len(tokens) or tokens[index].value != "(":
        return []
    close = _matching_paren(tokens, index)
    if close is None:
        return []
    columns = []
    for part in _split_top(tokens[index + 1:close]):
        if len(part) == 1 and _identifier(part[0]):
            columns.append(part[0].value)
        else:
            return []
    return columns


def _identifier(token: _Token) -> bool:
    return token.kind == "word"


def _relations(tokens: list[_Token], sql: str, schemas: dict[str, list[str]],
               ctes: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    relations: list[dict[str, Any]] = []
    tables: list[dict[str, str]] = []
    index, expect = 0, True
    while index < len(tokens):
        token = tokens[index]
        if expect:
            if _is_word(token, "LATERAL", "ONLY"):
                index += 1
                continue
            if token.value == "(":
                close = _matching_paren(tokens, index)
                if close is None:
                    break
                subquery = _parse_query(tokens[index + 1:close], sql, schemas, ctes)
                index = close + 1
                alias = ""
                if index < len(tokens) and _is_word(tokens[index], "AS"):
                    index += 1
                if index < len(tokens) and _identifier(tokens[index]) and not _is_relation_stop(tokens[index]):
                    alias = tokens[index].value
                    index += 1
                relations.append({"name": alias or "子查询", "alias": alias,
                                  "columns": { _normalize(f["name"]): f["sources"]
                                               for f in subquery["fields"]},
                                  "schema": [f["name"] for f in subquery["fields"]],
                                  "tables": subquery["tables"]})
                tables.extend(subquery["tables"])
                expect = False
                continue
            if not _identifier(token):
                index += 1
                if token.value == ",":
                    expect = True
                continue
            parts = [token.value]
            index += 1
            while index + 1 < len(tokens) and tokens[index].value == "." \
                    and _identifier(tokens[index + 1]):
                parts.append(tokens[index + 1].value)
                index += 2
            name = ".".join(parts)
            alias = name
            if index < len(tokens) and _is_word(tokens[index], "AS"):
                index += 1
                if index < len(tokens) and _identifier(tokens[index]):
                    alias = tokens[index].value
                    index += 1
            elif index < len(tokens) and _identifier(tokens[index]) \
                    and not _is_relation_stop(tokens[index]):
                alias = tokens[index].value
                index += 1

            cte = ctes.get(_normalize(name))
            if cte is not None:
                columns = {_normalize(f["name"]): f["sources"] for f in cte["fields"]}
                schema = [f["name"] for f in cte["fields"]]
                relation = {"name": name, "alias": alias, "columns": columns,
                            "schema": schema, "tables": cte["tables"], "derived": True}
                tables.extend(cte["tables"])
            else:
                relation = {"name": name, "alias": alias,
                            "columns": {}, "schema": _lookup_schema(schemas, name),
                            "tables": [{"name": name, "alias": alias}], "derived": False}
                tables.append({"name": name, "alias": alias})
            relations.append(relation)
            expect = False
            continue

        if token.value == ",":
            expect = True
            index += 1
            continue
        if _is_word(token, "JOIN"):
            expect = True
            index += 1
            continue
        index += 1
    return relations, _dedupe_tables(tables)


def _is_relation_stop(token: _Token) -> bool:
    return token.upper in _RELATION_WORDS


def _lookup_schema(schemas: dict[str, list[str]], table: str) -> list[str]:
    return schemas.get(_normalize(table), schemas.get(_normalize(table.rsplit(".", 1)[-1]), []))


def _is_star(tokens: list[_Token]) -> bool:
    return (len(tokens) == 1 and tokens[0].value == "*") or \
        (len(tokens) == 3 and tokens[0].kind == "word" and tokens[1].value == "."
         and tokens[2].value == "*")


def _expand_star(tokens: list[_Token], relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    selected = relations
    if len(tokens) == 3:
        selected = [r for r in relations if _normalize(r["alias"]) == _normalize(tokens[0].value)]
    fields = []
    for relation in selected:
        for column in relation["schema"]:
            sources = relation["columns"].get(_normalize(column))
            if sources is None and not relation.get("derived"):
                sources = [{"table": relation["name"], "column": column}]
            sources = _dedupe_sources(sources or [])
            fields.append({"name": column, "expression": f"{relation['alias']}.{column}",
                           "sources": sources,
                           "source_tables": _unique(source["table"] for source in sources)})
    return fields


def _expression_sources(tokens: list[_Token], relations: list[dict[str, Any]],
                        schemas: dict[str, list[str]]) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.kind != "word" or token.quoted is False and token.upper in _KEYWORDS | _TYPE_WORDS:
            i += 1
            continue
        if i + 1 < len(tokens) and tokens[i + 1].value == "(":
            i += 1
            continue  # function or CAST type
        if i > 0 and tokens[i - 1].value in {".", "::"}:
            i += 1
            continue
        if i + 1 < len(tokens) and tokens[i + 1].value == "." \
                and i + 2 < len(tokens) and tokens[i + 2].kind == "word":
            parts = [token.value]
            end = i
            while end + 2 < len(tokens) and tokens[end + 1].value == "." \
                    and tokens[end + 2].kind == "word":
                parts.append(tokens[end + 2].value)
                end += 2
            # A qualified function name (schema.function(...)) is not a
            # table-column reference.
            if end + 1 < len(tokens) and tokens[end + 1].value == "(":
                i = end + 1
                continue
            column = parts[-1]
            table_ref = ".".join(parts[:-1])
            if len(parts) == 2:
                matches = [r for r in relations
                           if _normalize(r["alias"]) == _normalize(table_ref)
                           or _normalize(r["name"]) == _normalize(table_ref)]
                if not matches:
                    # Some model SQL qualifies a table by its bare name even
                    # when FROM uses a database-qualified relation.
                    table_name = _normalize(table_ref.rsplit(".", 1)[-1])
                    matches = [r for r in relations
                               if _normalize(r["name"].rsplit(".", 1)[-1]) == table_name]
                relation = matches[0] if len(matches) == 1 else None
            else:
                matches = [r for r in relations
                           if _normalize(r["name"]) == _normalize(table_ref)
                           or _normalize(r["alias"]) == _normalize(table_ref)]
                if not matches:
                    # SQL engines often accept schema.table.column even when
                    # FROM uses a catalog.schema.table name. Resolve the table
                    # suffix only when it identifies a single relation.
                    table_name = _normalize(parts[-2])
                    matches = [r for r in relations
                               if _normalize(r["name"].rsplit(".", 1)[-1]) == table_name
                               or _normalize(r["alias"]) == table_name]
                relation = matches[0] if len(matches) == 1 else None
            if relation:
                sources.extend(_resolve_column(relation, column))
            elif _lookup_schema(schemas, table_ref):
                sources.append({"table": table_ref, "column": column})
            i = end + 1
            continue
        # Skip type names following :: and the type argument of CAST.
        if i > 0 and tokens[i - 1].value == "::":
            i += 1
            continue
        matching = []
        if relations:
            if len(relations) == 1:
                matching = relations
            else:
                matching = [r for r in relations
                            if any(_normalize(col) == _normalize(token.value) for col in r["schema"])]
        for relation in matching:
            sources.extend(_resolve_column(relation, token.value))
        i += 1
    return sources


def _resolve_column(relation: dict[str, Any], column: str) -> list[dict[str, str]]:
    key = _normalize(column)
    if relation.get("derived") or relation["columns"]:
        for name, sources in relation["columns"].items():
            if name == key:
                return list(sources)
    if relation["schema"] and not any(_normalize(name) == key for name in relation["schema"]):
        return []
    return [{"table": relation["name"], "column": column}]


def analyze_sql(sql: str, schemas: Any = None) -> dict[str, Any]:
    """Return input tables and each SELECT output field's recognized sources.

    ``schemas`` may map table names to column-name lists (or to a mapping with a
    ``columns`` list). Unqualified columns resolve only when a single table is
    available or the schema identifies a unique matching table.
    """
    if not isinstance(sql, str):
        raise TypeError("sql must be a string")
    indexed_schemas = _schema_index(schemas)
    tokens = _tokenize(sql)
    if tokens and tokens[-1].value == ";":
        tokens = tokens[:-1]
    target_columns = _insert_target_columns(tokens)
    result = _parse_query(tokens, sql, indexed_schemas)
    if target_columns:
        result["fields"] = [dict(field, name=target_columns[index])
                            if index < len(target_columns) else field
                            for index, field in enumerate(result["fields"])]
    result["tables"] = _dedupe_tables(result["tables"])
    return result


def parse_sql_lineage(sql: str, schemas: Any = None) -> dict[str, Any]:
    """Alias for :func:`analyze_sql`, named for callers that render lineage."""
    return analyze_sql(sql, schemas)


__all__ = ["analyze_sql", "parse_sql_lineage"]
