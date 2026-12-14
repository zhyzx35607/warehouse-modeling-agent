"""Interactive pivots over the offline lab's saved CSV datasets."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import io
import json
from pathlib import Path
import re
from uuid import uuid4

from warehouse_demo.join_workbench import get_dataset, list_datasets
from warehouse_modeling_agent.join_workbench.core import _read_csv

_IDENTIFIER = re.compile(r"^[a-f0-9]{32}$")
_AGGREGATIONS = {"sum", "avg", "count"}
_OPERATORS = {"eq", "neq", "contains", "gt", "gte", "lt", "lte"}
_MAX_FILTERS = 20


def datasets(data_directory: Path) -> list[dict]:
    return list_datasets(data_directory)


def columns(data_directory: Path, dataset_id: str) -> list[dict]:
    source = get_dataset(data_directory, dataset_id)
    names, rows = _read_csv(source["csv_text"], source["dataset"]["name"])
    numeric_names = _numeric_columns(names, rows)
    result = []
    for name in names:
        numeric = name in numeric_names
        result.append({"name": name, "type": "number" if numeric else "text", "numeric": numeric})
    return result


def query(data_directory: Path, payload: dict) -> dict:
    dataset_id, definition = _query_request(payload)
    source = get_dataset(data_directory, dataset_id)
    names, records = _read_csv(source["csv_text"], source["dataset"]["name"])
    definition = _validate_definition(definition, names, records)
    numeric_names = _numeric_columns(names, records)
    filtered = [row for row in records if _matches(row, definition["filters"], numeric_names)]
    row_field, column_field = definition["row"], definition["column"]
    measure, aggregation = definition["measure"], definition["aggregation"]

    grouped: dict[tuple[str | None, str | None], list[Decimal]] = {}
    row_values: dict[str | None, list[Decimal]] = {}
    column_values: dict[str | None, list[Decimal]] = {}
    all_values: list[Decimal] = []
    row_keys: set[str | None] = set()
    column_keys: set[str | None] = set()
    for record in filtered:
        row_value = record[row_field]
        row_key = row_value if row_value.strip() else None
        column_value = record[column_field] if column_field else ""
        column_key = column_value if column_value.strip() else None
        value = _decimal(record[measure]) if aggregation != "count" else None
        if aggregation == "count" or value is not None:
            grouped.setdefault((row_key, column_key), []).append(value if value is not None else Decimal(1))
            row_values.setdefault(row_key, []).append(value if value is not None else Decimal(1))
            if column_field:
                column_values.setdefault(column_key, []).append(value if value is not None else Decimal(1))
            all_values.append(value if value is not None else Decimal(1))
        row_keys.add(row_key)
        if column_field:
            column_keys.add(column_key)

    category_keys = sorted(column_keys, key=_sort_key) if column_field else []
    column_labels = _category_labels(column_keys)
    row_labels = _category_labels(row_keys)
    categories = [column_labels[key] for key in category_keys]
    output_rows = []
    for row_key in sorted(row_keys, key=_sort_key):
        cells = {}
        for category_key in category_keys:
            cells[column_labels[category_key]] = _aggregate(
                grouped.get((row_key, category_key), []), aggregation
            )
        output_rows.append({
            "row": row_labels[row_key],
            "values": cells,
            "total": _aggregate(row_values.get(row_key, []), aggregation),
        })
    totals = {
        "values": {
            column_labels[key]: _aggregate(column_values.get(key, []), aggregation)
            for key in category_keys
        },
        "total": _aggregate(all_values, aggregation),
    }
    sql = _build_sql(source["dataset"]["name"], definition, numeric_names)
    return {
        "dataset_id": dataset_id,
        "columns": categories,
        "rows": output_rows,
        "totals": totals,
        "grand_total": totals["total"],
        "sql": sql,
    }


def list_views(data_directory: Path, dataset_id: str) -> list[dict]:
    get_dataset(data_directory, dataset_id)
    views = []
    for path in _views_directory(data_directory).glob("*.json"):
        try:
            view = _read_view(path.stem, data_directory)
        except (FileNotFoundError, ValueError):
            continue
        if view["dataset_id"] == dataset_id:
            views.append({key: view[key] for key in ("id", "dataset_id", "name", "definition")})
    return sorted(views, key=lambda view: (view["name"].casefold(), view["id"]))


def get_view(data_directory: Path, view_id: str) -> dict:
    return _read_view(view_id, data_directory)


def save_view(data_directory: Path, payload: dict) -> dict:
    if not isinstance(payload, dict) or set(payload) - {"id", "dataset_id", "name", "definition"}:
        raise ValueError("Provide a dataset, view name and pivot definition")
    if not {"dataset_id", "name", "definition"} <= set(payload):
        raise ValueError("Provide a dataset, view name and pivot definition")
    dataset_id = payload["dataset_id"]
    source = get_dataset(data_directory, dataset_id)
    name = payload["name"]
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise ValueError("View name must be 1 to 100 characters")
    names, records = _read_csv(source["csv_text"], source["dataset"]["name"])
    definition = _validate_definition(payload["definition"], names, records)
    identifier = payload.get("id") or uuid4().hex
    if not isinstance(identifier, str) or not _IDENTIFIER.fullmatch(identifier):
        raise ValueError("Invalid pivot view ID")
    path = _view_path(identifier, data_directory)
    if path.exists():
        existing = _read_view(identifier, data_directory)
        if existing["dataset_id"] != dataset_id:
            raise ValueError("Pivot view does not belong to this dataset")
    view = {
        "id": identifier,
        "dataset_id": dataset_id,
        "name": name.strip(),
        "definition": definition,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{identifier}.{uuid4().hex}.tmp")
    temporary.write_text(json.dumps(view, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    return view


def export_csv(data_directory: Path, view_id: str) -> bytes:
    view = get_view(data_directory, view_id)
    result = query(data_directory, {"dataset_id": view["dataset_id"], **view["definition"]})
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow([
        _safe_csv_text(view["definition"]["row"]),
        *(_safe_csv_text(column) for column in result["columns"]),
        "Total",
    ])
    for row in result["rows"]:
        writer.writerow([
            _safe_csv_text(_category(row["row"])),
            *(row["values"].get(column, "") for column in result["columns"]),
            row["total"],
        ])
    writer.writerow(["Grand total", *(result["totals"]["values"].get(column, "") for column in result["columns"]), result["grand_total"]])
    return output.getvalue().encode("utf-8-sig")


def _build_sql(dataset_name: str, definition: dict, numeric_names: set[str]) -> str:
    table_name = dataset_name[:-4] if dataset_name.lower().endswith(".csv") else dataset_name
    row_expression = _sql_category_expression(definition["row"])
    group_expressions = [row_expression]
    select_expressions = [f'{row_expression} AS "row"']
    if definition["column"]:
        column_expression = _sql_category_expression(definition["column"])
        select_expressions.append(f'{column_expression} AS "column"')
        group_expressions.append(column_expression)

    if definition["aggregation"] == "count":
        aggregate_expression = 'COUNT(*) AS "value"'
    else:
        measure = _sql_identifier(definition["measure"])
        numeric_measure = f"CAST(NULLIF(TRIM({measure}), '') AS NUMERIC)"
        if definition["aggregation"] == "sum":
            aggregate_expression = f'COALESCE(SUM({numeric_measure}), 0) AS "value"'
        else:
            aggregate_expression = f'AVG({numeric_measure}) AS "value"'
    select_expressions.append(aggregate_expression)

    lines = [f"SELECT {', '.join(select_expressions)}", f"FROM {_sql_identifier(table_name)}"]
    conditions = [_sql_filter_expression(item, numeric_names) for item in definition["filters"]]
    if conditions:
        lines.append(f"WHERE {' AND '.join(conditions)}")
    group_by = ", ".join(group_expressions)
    lines.extend((f"GROUP BY {group_by}", f"ORDER BY {group_by};"))
    return "\n".join(lines)


def _sql_category_expression(field: str) -> str:
    identifier = _sql_identifier(field)
    return f"CASE WHEN TRIM(CAST({identifier} AS TEXT)) = '' THEN NULL ELSE CAST({identifier} AS TEXT) END"


def _sql_filter_expression(filter_: dict, numeric_names: set[str]) -> str:
    field = _sql_identifier(filter_["column"])
    operator = filter_["operator"]
    expected = filter_["value"]
    if operator in {"eq", "neq"}:
        sql_operator = "=" if operator == "eq" else "<>"
        return f"{field} {sql_operator} {_sql_literal(expected)}"
    if operator == "contains":
        return (
            f"instr(LOWER(CAST({field} AS TEXT)), "
            f"LOWER({_sql_literal(expected)})) > 0"
        )

    sql_operator = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[operator]
    expected_number = _decimal(expected)
    if expected_number is not None and filter_["column"] in numeric_names:
        left = f"CAST(NULLIF(TRIM({field}), '') AS NUMERIC)"
        right = str(expected_number)
    else:
        left = f"LOWER(CAST({field} AS TEXT))"
        right = f"LOWER({_sql_literal(expected)})"
    return f"{left} {sql_operator} {right}"


def _sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _query_request(payload: dict) -> tuple[str, dict]:
    if not isinstance(payload, dict) or set(payload) - {"dataset_id", "row", "column", "measure", "aggregation", "filters", "presentation"}:
        raise ValueError("Invalid pivot query parameters")
    dataset_id = payload.get("dataset_id")
    if not isinstance(dataset_id, str):
        raise ValueError("Choose a saved dataset")
    return dataset_id, {key: value for key, value in payload.items() if key != "dataset_id"}


def _validate_definition(definition: dict, names: list[str], records: list[dict[str, str]]) -> dict:
    allowed = {"row", "column", "measure", "aggregation", "filters", "presentation"}
    if not isinstance(definition, dict) or set(definition) - allowed:
        raise ValueError("Invalid pivot definition")
    row = definition.get("row")
    column = definition.get("column")
    measure = definition.get("measure")
    aggregation = definition.get("aggregation", "sum")
    presentation = definition.get("presentation", "table")
    filters = definition.get("filters", [])
    if not isinstance(row, str) or row not in names:
        raise ValueError("Choose a valid row field")
    if column is not None and (not isinstance(column, str) or column not in names or column == row):
        raise ValueError("Choose a different valid column field")
    if aggregation not in _AGGREGATIONS:
        raise ValueError("Aggregation must be sum, avg or count")
    if presentation not in {"table", "chart"}:
        raise ValueError("Presentation must be table or chart")
    if aggregation == "count":
        if measure not in (None, "") and (not isinstance(measure, str) or measure not in names):
            raise ValueError("Choose a valid measure field")
    elif not isinstance(measure, str) or measure not in names:
        raise ValueError("Choose a valid numeric measure field")
    elif not all(value.strip() == "" or _decimal(value) is not None for record in records for value in [record[measure]]):
        raise ValueError("Sum and average require a numeric measure field")
    if not isinstance(filters, list) or len(filters) > _MAX_FILTERS:
        raise ValueError(f"A pivot can have at most {_MAX_FILTERS} filters")
    normalized_filters = []
    for item in filters:
        if not isinstance(item, dict) or set(item) != {"column", "operator", "value"}:
            raise ValueError("Each filter needs a field, condition and value")
        if item["column"] not in names or item["operator"] not in _OPERATORS or not isinstance(item["value"], str):
            raise ValueError("Filter field, condition or value is invalid")
        normalized_filters.append({"column": item["column"], "operator": item["operator"], "value": item["value"]})
    return {
        "row": row,
        "column": column,
        "measure": measure or None,
        "aggregation": aggregation,
        "filters": normalized_filters,
        "presentation": presentation,
    }


def _matches(row: dict[str, str], filters: list[dict], numeric_names: set[str]) -> bool:
    for filter_ in filters:
        actual, expected, operator = row[filter_["column"]], filter_["value"], filter_["operator"]
        if operator == "eq" and actual != expected:
            return False
        if operator == "neq" and actual == expected:
            return False
        if operator == "contains" and expected.casefold() not in actual.casefold():
            return False
        if operator in {"gt", "gte", "lt", "lte"}:
            left, right = _decimal(actual), _decimal(expected)
            if filter_["column"] in numeric_names and left is not None and right is not None:
                left_value, right_value = left, right
            else:
                left_value, right_value = actual.casefold(), expected.casefold()
            if operator == "gt" and not left_value > right_value:
                return False
            if operator == "gte" and not left_value >= right_value:
                return False
            if operator == "lt" and not left_value < right_value:
                return False
            if operator == "lte" and not left_value <= right_value:
                return False
    return True


def _numeric_columns(names: list[str], records: list[dict[str, str]]) -> set[str]:
    numeric_names = set()
    for name in names:
        values = [record[name].strip() for record in records if record[name].strip()]
        if values and all(_decimal(value) is not None for value in values):
            numeric_names.add(name)
    return numeric_names


def _decimal(value: str) -> Decimal | None:
    try:
        number = Decimal(value.strip())
    except (AttributeError, InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _aggregate(values: list[Decimal], aggregation: str):
    if aggregation == "count":
        return len(values)
    total = sum(values, Decimal(0))
    value = total / len(values) if aggregation == "avg" and values else total
    if aggregation == "avg" and not values:
        return None
    if value == value.to_integral_value():
        return int(value)
    return format(value.normalize(), "f")


def _sort_key(value: str | None):
    number = _decimal(value) if value is not None else None
    return (value is None, 0, number) if number is not None else (value is None, 1, (value or "").casefold())


def _category(value: str | None) -> str:
    return value if value not in (None, "") else "(Missing)"


def _category_labels(values: set[str | None]) -> dict[str | None, str]:
    """Give blank categories a visible label without merging a literal label value."""
    labels = {value: value for value in values if value is not None}
    if None in values:
        missing_label = "(Missing)"
        while missing_label in labels.values():
            missing_label += " [empty]"
        labels[None] = missing_label
    return labels


def _safe_csv_text(value: str) -> str:
    text = str(value)
    formula = text.lstrip(" \t\r\n")
    if formula.startswith(("=", "+", "@")) or (formula.startswith("-") and _decimal(formula) is None):
        return "'" + text
    return text


def _views_directory(data_directory: Path) -> Path:
    return data_directory / "pivot-explorer" / "views"


def _view_path(view_id: str, data_directory: Path) -> Path:
    if not isinstance(view_id, str) or not _IDENTIFIER.fullmatch(view_id):
        raise ValueError("Invalid pivot view ID")
    return _views_directory(data_directory) / f"{view_id}.json"


def _read_view(view_id: str, data_directory: Path) -> dict:
    path = _view_path(view_id, data_directory)
    try:
        view = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FileNotFoundError("Pivot view not found") from exc
    if not isinstance(view, dict) or view.get("id") != view_id or not isinstance(view.get("dataset_id"), str):
        raise FileNotFoundError("Pivot view not found")
    return view
