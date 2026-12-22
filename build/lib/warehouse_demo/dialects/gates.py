"""Conservative offline SQL policy. Queries with unproven aggregate JOIN grain are rejected."""

from __future__ import annotations

import re

_TOKEN = re.compile(
    r"/\*[\s\S]*?\*/|--[^\n]*|'(?:''|\\.|[^'])*'|\"(?:\"\"|[^\"])*\"|`(?:``|[^`])*`"
    r"|[^\W\d][\w$]*|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\s+|.",
    re.UNICODE,
)
_AGGREGATE = {"SUM", "AVG", "COUNT", "MIN", "MAX"}
_RESERVED = {
    "ALL", "ALTER", "AND", "ANY", "AS", "BETWEEN", "BY", "CASE", "CREATE", "CROSS", "DEFAULT", "DELETE",
    "DESC", "DISTINCT", "DROP", "ELSE", "END", "EXCEPT", "EXISTS", "FALSE", "FETCH", "FROM", "FULL",
    "GROUP", "HAVING", "IN", "INDEX", "INNER", "INSERT", "INTERSECT", "INTO", "IS", "JOIN", "KEY", "LEFT",
    "LIKE", "LIMIT", "NOT", "NULL", "OFFSET", "ON", "OR", "ORDER", "OUTER", "PRIMARY", "REFERENCES", "RETURNING",
    "RIGHT", "SELECT", "SET", "TABLE", "THEN", "TRUE", "UNION", "UNIQUE", "UPDATE", "USER", "USING",
    "VALUES", "WHEN", "WHERE", "WINDOW", "WITH",
}
_CLAUSES = {"WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "UNION", "EXCEPT", "INTERSECT", "WINDOW",
            "OFFSET", "FETCH", "QUALIFY", "RETURNING", ";", ")"}


def _tokens(sql):
    return [token for token in _TOKEN.findall(sql)
            if not token.isspace() and not token.startswith(("--", "/*"))]


def _upper(token):
    return token.upper() if token[0] not in "'\"`" else token


def _unquote(token):
    if token[0] in '"`' and token[-1] == token[0]:
        return token[1:-1].replace(token[0] * 2, token[0])
    return token


def _close(tokens, start):
    level = 0
    for i in range(start, len(tokens)):
        level += (tokens[i] == "(") - (tokens[i] == ")")
        if level == 0:
            return i
    return len(tokens)


def _segments(tokens, split=","):
    current, level = [], 0
    for token in tokens:
        level += (token == "(") - (token == ")")
        if token == split and level == 0:
            yield current
            current = []
        else:
            current.append(token)
    yield current


def _selects(tokens):
    for start, token in enumerate(tokens):
        if _upper(token) != "SELECT":
            continue
        level = 0
        for end in range(start + 1, len(tokens)):
            token = tokens[end]
            if level == 0 and _upper(token) in {")", ";", "UNION", "INTERSECT", "EXCEPT"}:
                break
            level += (token == "(") - (token == ")")
        else:
            end = len(tokens)
        yield tokens[start + 1:end]


def _top_level(tokens):
    level = 0
    for i, token in enumerate(tokens):
        if level == 0:
            yield i, _upper(token)
        level += (token == "(") - (token == ")")


def _guarded_divisor(tokens, i):
    while tokens[i:i+1] in (["("], ["+"], ["-"]):
        i += 1
    if i >= len(tokens):
        return False
    if re.fullmatch(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", tokens[i]):
        return float(tokens[i]) != 0 and tokens[i+1:i+2] not in (["+"], ["-"], ["*"], ["/"], ["%"])
    if _upper(tokens[i]) == "NULLIF" and tokens[i+1:i+2] == ["("]:
        end = _close(tokens, i + 1)
        return end < len(tokens) and tokens[end - 2:end] == [",", "0"]
    return False


def _right_join_safe(tokens, join_at, unique_keys):
    tail = tokens[join_at+1:]
    if not tail or tail[0] == "(":
        return False
    cursor = 1
    table = tail[0]
    while len(tail) > cursor + 1 and tail[cursor] == ".":
        table += "." + tail[cursor+1]
        cursor += 2
    alias = table.split(".")[-1]
    if cursor < len(tail) and _upper(tail[cursor]) == "AS":
        cursor += 1
    if cursor < len(tail) and _upper(tail[cursor]) not in {"ON", "USING"}:
        alias = tail[cursor]
        cursor += 1
    known = unique_keys.get(_unquote(table).casefold(), ())
    if not known or len(tail) <= cursor:
        return False
    keys = [set(_unquote(c).casefold() for c in key) for key in known]
    predicate = _upper(tail[cursor])
    if predicate == "USING" and tail[cursor+1:cursor+2] == ["("]:
        end = _close(tail, cursor+1)
        cols = set(_unquote(c).casefold() for c in tail[cursor+2:end] if c != ",")
    elif predicate == "ON":
        condition = tail[cursor+1:]
        end = next((i for i, token in _top_level(condition) if token in _CLAUSES | {"JOIN", "LEFT", "RIGHT", "INNER", "FULL", "CROSS"}),
                   len(condition))
        condition = condition[:end]
        if any(_upper(token) == "OR" for token in condition):
            return False
        cols = set()
        for i, token in enumerate(condition):
            if token != "=" or condition[i-2:i-1] != ["."] or condition[i+2:i+3] != ["."] or i < 3 or i + 3 >= len(condition):
                continue
            left, right = (_unquote(condition[idx]).casefold() for idx in (i - 3, i + 1))
            new = _unquote(alias).casefold()
            if left == new and right != new:
                cols.add(_unquote(condition[i-1]).casefold())
            elif right == new and left != new:
                cols.add(_unquote(condition[i+3]).casefold())
    else:
        return False
    return any(key and key <= cols for key in keys)


def validate_sql(sql: str, dialect: str = "sqlite", *, unique_keys=None) -> list[dict[str, str]]:
    """Return gate issues with stable codes. Provide known table key tuples to prove JOIN safety."""
    if not isinstance(sql, str):
        raise ValueError("SQL must be text")
    if not isinstance(dialect, str) or dialect.lower() not in {"sqlite", "postgresql", "doris", "duckdb"}:
        raise ValueError("Unknown SQL dialect")
    unique_keys = {name.casefold(): keys for name, keys in (unique_keys or {}).items()}
    tokens = _tokens(sql)
    issues = {}

    def add(code, message):
        issues.setdefault(code, {"code": code, "message": message})

    for query in _selects(tokens):
        top = list(_top_level(query))
        at = next((i for i, token in top if token in {"FROM", *_CLAUSES}), len(query))
        projection = query[:at]
        if projection and _upper(projection[0]) in {"ALL", "DISTINCT"}:
            projection = projection[1:]
        for part in _segments(projection):
            if part[:1] == ["*"] or any(part[i-1] == "." for i, token in enumerate(part) if token == "*" and i > 0):
                add("select_star", "List projected columns explicitly")
        aggregates = any(_upper(v) in _AGGREGATE and query[i+1:i+2] == ["("] for i, v in enumerate(query[:at]))
        if aggregates:
            joins = [i for i, token in top if token == "JOIN"]
            source_end = next((i for i, token in top if i > at and token in _CLAUSES), len(query))
            comma_join = any(token == "," and at < i < source_end for i, token in top)
            if comma_join or any(not _right_join_safe(query, i, unique_keys) for i in joins):
                add("fanout_join", "Aggregate before joining or prove the right side is unique at the join grain")
    for i, token in enumerate(tokens):
        upper = _upper(token)
        if token in {"/", "%"} and not _guarded_divisor(tokens, i + 1):
            add("unsafe_division", "Use a nonzero literal denominator or NULLIF(denominator, 0)")
        is_create = (i and upper == "TABLE" and _upper(tokens[i-1]) == "CREATE")
        if is_create and i + 1 < len(tokens):
            target = i + 1
            if [_upper(x) for x in tokens[target:target+3]] == ["IF", "NOT", "EXISTS"]:
                target += 3
            if target >= len(tokens):
                continue
            end_target = target
            while tokens[end_target+1:end_target+2] == ["."] and end_target + 2 < len(tokens):
                end_target += 2
            if any(_upper(tokens[p]) in _RESERVED for p in range(target, end_target + 1, 2)):
                add("reserved_identifier", "Quote SQL reserved identifiers")
            if tokens[end_target+1:end_target+2] == ["("]:
                end = _close(tokens, end_target+1)
                end_statement = next((j for j in range(end, len(tokens)) if tokens[j] == ";"), len(tokens))
                for part in _segments(tokens[end_target+2:end]):
                    if part and _upper(part[0]) in _RESERVED - {"PRIMARY", "UNIQUE", "CHECK", "CONSTRAINT", "FOREIGN", "KEY"}:
                        add("reserved_identifier", "Quote SQL reserved identifiers")
                if dialect.lower() == "doris":
                    suffix = [_upper(t) for t in tokens[end+1:end_statement]]
                    pos = next((j for j in range(len(suffix)) if suffix[j:j+4] == ["DISTRIBUTED", "BY", "HASH", "("]), None)
                    columns = {_unquote(part[0]).casefold() for part in _segments(tokens[end_target+2:end]) if part}
                    end_hash = _close(suffix, pos+3) if pos is not None else 0
                    expressions = list(_segments(suffix[pos+4:end_hash])) if pos is not None else []
                    if (not expressions or any(len(expr) != 1 or _unquote(expr[0]).casefold() not in columns for expr in expressions)
                            or end_hash >= len(suffix)):
                        add("missing_distribution_key", "Doris requires DISTRIBUTED BY HASH with declared columns")
    return list(issues.values())
