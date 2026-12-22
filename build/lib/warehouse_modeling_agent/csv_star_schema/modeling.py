"""Proposal rendering and DuckDB materialization for a single fact star."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

NUMERIC_TYPES = {
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "FLOAT",
    "DOUBLE",
    "DECIMAL",
}
DATE_TYPES = {"DATE", "TIMESTAMP", "DATETIME"}


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sql_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "_", value)


def _column(table: dict, name: str) -> dict | None:
    return next(
        (
            column
            for column in table["columns"]
            if column["name"].casefold() == name.casefold()
        ),
        None,
    )


def _key_candidates(table: dict) -> list[str]:
    keys = table["candidate_keys"]
    named = [
        key
        for key in keys
        if re.search(r"(?:^|_)(?:id|key|code|uuid|no)$", key.casefold())
    ]
    return named or keys


def _numeric_measures(table: dict, excluded: set[str]) -> list[str]:
    return [
        column["name"]
        for column in table["columns"]
        if column["type"].upper() in NUMERIC_TYPES
        and column["name"].casefold() not in {name.casefold() for name in excluded}
    ]


def build_proposal(
    profiles: list[dict],
    relationships: list[dict],
    relationship_warnings: list[str] | None = None,
) -> dict:
    """Choose one likely fact table and its directly referenced dimensions."""
    if not profiles:
        raise ValueError("Select at least one CSV table")
    by_name = {table["name"]: table for table in profiles}
    outgoing: dict[str, list[dict]] = defaultdict(list)
    for relationship in relationships:
        if (
            relationship["from_table"] in by_name
            and relationship["to_table"] in by_name
        ):
            outgoing[relationship["from_table"]].append(relationship)

    ranked = []
    for table in profiles:
        linked_columns = {
            rel["from_column"].casefold() for rel in outgoing[table["name"]]
        }
        measures = _numeric_measures(
            table, linked_columns | {key.casefold() for key in table["candidate_keys"]}
        )
        dates = [
            column
            for column in table["columns"]
            if column["type"].upper() in DATE_TYPES
        ]
        ranked.append(
            (
                len(outgoing[table["name"]]),
                len(measures),
                len(dates),
                table["row_count"],
                table,
            )
        )
    fact = max(ranked, key=lambda item: item[:4])[-1]
    fact_relationships = outgoing[fact["name"]]
    dimensions = []
    for relationship in fact_relationships:
        target = by_name[relationship["to_table"]]
        if target["name"] not in {dimension["table"] for dimension in dimensions}:
            dimensions.append(
                {
                    "table": target["name"],
                    "name": f"dim_{_sql_name(target['name'])}",
                    "key": relationship["to_column"],
                    "attributes": [
                        column["name"]
                        for column in target["columns"]
                        if column["name"].casefold()
                        != relationship["to_column"].casefold()
                    ],
                }
            )

    foreign_columns = {rel["from_column"].casefold() for rel in fact_relationships}
    date_columns = [
        column["name"]
        for column in fact["columns"]
        if column["type"].upper() in DATE_TYPES
    ]
    keys = _key_candidates(fact)
    measures = _numeric_measures(
        fact, foreign_columns | {key.casefold() for key in keys}
    )
    date_column = date_columns[0] if date_columns else None
    fact_name = f"fact_{_sql_name(fact['name'])}"

    warnings = list(relationship_warnings or [])
    if not fact_relationships:
        warnings.append(
            f"No unambiguous relationships leave {fact['name']} linked to another selected table; "
            "the proposed fact has no confirmed dimensions."
        )
    if not keys:
        warnings.append(
            f"{fact['name']} has no observed unique candidate key; confirm the proposed row grain before adoption."
        )
    else:
        warnings.append(
            "Candidate keys and links are based on the selected CSV rows; confirm them against source-system constraints."
        )
    if not measures:
        warnings.append(f"No numeric measures were identified in {fact['name']}.")

    grain_key = keys[0] if keys else None
    grain = (
        f"one row per {fact['name']}.{grain_key}"
        if grain_key
        else f"one row per {fact['name']} source row"
    )
    summary_lines = [
        "CSV-to-star-schema proposal",
        "Selected CSV profiles:",
    ]
    for table in profiles:
        observed_keys = {key.casefold() for key in table["candidate_keys"]}
        fields = ", ".join(
            f"{column['name']} {column['type']}"
            + (
                " (observed candidate key)"
                if column["name"].casefold() in observed_keys
                else ""
            )
            for column in table["columns"]
        )
        summary_lines.append(f"  {table['name']}: {table['row_count']} rows; {fields}")
    summary_lines.extend(
        [
            f"Fact: {fact_name} from {fact['name']} ({fact['row_count']} rows)",
            f"Proposed grain: {grain}",
            f"Candidate key(s): {', '.join(keys) if keys else 'none observed'}",
            f"Measures: {', '.join(measures) if measures else 'none identified'}",
            f"Dimensions: {', '.join(dimension['name'] for dimension in dimensions) if dimensions else 'none linked'}",
        ]
    )
    if date_column:
        summary_lines.append(
            f"Period dimension: dim_date from {fact['name']}.{date_column}"
        )
    summary_lines.append("Relationships:")
    summary_lines.extend(
        f"  {rel['from_table']}.{rel['from_column']} → {rel['to_table']}.{rel['to_column']} ({rel['confidence']})"
        for rel in fact_relationships
    )
    if not fact_relationships:
        summary_lines.append("  none asserted")
    if warnings:
        summary_lines.append("Warnings:")
        summary_lines.extend(f"  - {warning}" for warning in warnings)
    return {
        "fact_source": fact["name"],
        "fact_name": fact_name,
        "candidate_keys": keys,
        "grain": grain,
        "measures": measures,
        "dimensions": dimensions,
        "relationships": fact_relationships,
        "date_column": date_column,
        "warnings": warnings,
        "summary": "\n".join(summary_lines),
    }


def confirm_proposal(yes: bool = False) -> bool:
    """Require an explicit approval after displaying the proposed model."""
    if yes:
        return True
    try:
        answer = (
            input("Approve this one-fact star schema and execute it? [y/N] ")
            .strip()
            .casefold()
        )
    except EOFError:
        return False
    return answer in {"y", "yes"}


def _staging_sql(profiles: list[dict]) -> str:
    statements = ["-- DuckDB staging tables loaded from the selected local CSV files."]
    for table in profiles:
        type_map = ", ".join(
            f"{_literal(column['name'])}: {_literal(column['type'])}"
            for column in table["columns"]
        )
        statements.append(
            f"CREATE TABLE stg_{_sql_name(table['name'])} AS "
            f"SELECT * FROM read_csv_auto({_literal(table['path'])}, header = true, types = {{{type_map}}});"
        )
    return "\n\n".join(statements) + "\n"


def _star_sql(profiles: list[dict], proposal: dict) -> str:
    by_name = {table["name"]: table for table in profiles}
    fact = by_name[proposal["fact_source"]]
    statements = [
        "-- Dimension tables are pass-through source tables with observed natural keys."
    ]
    for dimension in proposal["dimensions"]:
        statements.append(
            f"CREATE TABLE {dimension['name']} AS "
            f"SELECT * FROM stg_{_sql_name(dimension['table'])};"
        )

    date_column = proposal["date_column"]
    if date_column:
        source_col = _identifier(date_column)
        statements.extend(
            [
                "-- A calendar dimension is derived from distinct dates in the selected fact source.",
                "CREATE TABLE dim_date AS",
                "SELECT DISTINCT",
                f"  CAST({source_col} AS DATE) AS full_date,",
                f"  CAST(strftime(CAST({source_col} AS DATE), '%Y%m%d') AS INTEGER) AS date_key,",
                f"  EXTRACT(year FROM CAST({source_col} AS DATE))::INTEGER AS year,",
                f"  EXTRACT(quarter FROM CAST({source_col} AS DATE))::INTEGER AS quarter,",
                f"  EXTRACT(month FROM CAST({source_col} AS DATE))::INTEGER AS month",
                f"FROM stg_{_sql_name(fact['name'])};",
            ]
        )

    projections = []
    for column in fact["columns"]:
        name = column["name"]
        ref = f"s.{_identifier(name)}"
        if date_column and name == date_column:
            projections.append(f"  CAST({ref} AS DATE) AS {_identifier(name)}")
        else:
            projections.append(f"  {ref}")
    statements.extend(
        [
            f"-- Grain: {proposal['grain']}",
            f"CREATE TABLE {proposal['fact_name']} AS",
            "SELECT",
            ",\n".join(projections),
            f"FROM stg_{_sql_name(fact['name'])} AS s;",
        ]
    )
    return "\n\n".join(statements) + "\n"


def _query_plan(profiles: list[dict], proposal: dict) -> list[tuple[str, str]]:
    by_name = {table["name"]: table for table in profiles}
    fact_alias = "f"
    joins = []
    for index, relationship in enumerate(proposal["relationships"]):
        dimension = next(
            item
            for item in proposal["dimensions"]
            if item["table"] == relationship["to_table"]
        )
        alias = f"d{index}"
        joins.append((dimension, relationship, alias))

    date_column = proposal["date_column"]
    date_join = (
        f" JOIN dim_date dd ON {fact_alias}.{_identifier(date_column)} = dd.full_date"
        if date_column
        else ""
    )
    date_select = "dd.year, dd.month" if date_column else "'all time' AS period"
    date_group = "dd.year, dd.month" if date_column else "period"

    category_dimension = None
    category_attribute = None
    for dimension, _, _ in joins:
        target = by_name[dimension["table"]]
        category = next(
            (
                column["name"]
                for column in target["columns"]
                if column["name"].casefold() in {"category", "product_category"}
            ),
            None,
        )
        if category:
            category_dimension = dimension
            category_attribute = category
            break
    chosen_dimension = category_dimension or (joins[0][0] if joins else None)
    chosen_join = next((item for item in joins if item[0] == chosen_dimension), None)
    if chosen_join:
        dimension, relationship, alias = chosen_join
        attr = category_attribute or next(
            (
                name
                for name in dimension["attributes"]
                if _column(by_name[dimension["table"]], name)["type"].upper()
                == "VARCHAR"
            ),
            dimension["key"],
        )
        category_expr = f"{alias}.{_identifier(attr)}"
        join_sql = f" JOIN {dimension['name']} {alias} ON {fact_alias}.{_identifier(relationship['from_column'])} = {alias}.{_identifier(relationship['to_column'])}"
        category_group = f"{category_expr}"
        category_title = attr
    else:
        category_expr = "'all'"
        join_sql = ""
        category_group = category_expr
        category_title = "category"

    amount = next(
        (
            name
            for name in proposal["measures"]
            if re.search(r"amount|sales|revenue|total", name, re.IGNORECASE)
        ),
        proposal["measures"][0] if proposal["measures"] else None,
    )
    measure_expr = f"SUM({fact_alias}.{_identifier(amount)})" if amount else "COUNT(*)"
    measure_name = amount or "row_count"
    first = (
        f"SELECT {date_select}, {category_expr} AS {_identifier(category_title)}, "
        f"{measure_expr} AS {_identifier(measure_name)}\nFROM {proposal['fact_name']} {fact_alias}"
        f"{date_join}{join_sql}\nGROUP BY {date_group}, {category_group}\nORDER BY {date_group}, {category_group}"
    )

    if joins:
        dimension, relationship, alias = next(
            (item for item in joins if "customer" in item[0]["table"].casefold()),
            joins[0],
        )
        target = by_name[dimension["table"]]
        attr = next(
            (
                column["name"]
                for column in target["columns"]
                if column["name"].casefold() == "region"
            ),
            next(
                (
                    column["name"]
                    for column in target["columns"]
                    if column["name"].casefold().endswith("_name")
                ),
                dimension["key"],
            ),
        )
        second = (
            f"SELECT {alias}.{_identifier(attr)} AS {_identifier(attr)}, {measure_expr} AS {_identifier(measure_name)}\n"
            f"FROM {proposal['fact_name']} {fact_alias}\n"
            f"JOIN {dimension['name']} {alias} ON {fact_alias}.{_identifier(relationship['from_column'])} = {alias}.{_identifier(relationship['to_column'])}\n"
            f"GROUP BY {alias}.{_identifier(attr)}\nORDER BY {measure_expr} DESC"
        )
        second_title = f"Sales by {attr}"
    else:
        second = f"SELECT {measure_expr} AS {_identifier(measure_name)}, COUNT(*) AS row_count FROM {proposal['fact_name']}"
        second_title = "Fact summary"

    product_dimension = next(
        (
            item
            for item in proposal["dimensions"]
            if "product" in item["table"].casefold()
        ),
        proposal["dimensions"][0] if proposal["dimensions"] else None,
    )
    if product_dimension:
        relationship = next(
            rel
            for rel in proposal["relationships"]
            if rel["to_table"] == product_dimension["table"]
        )
        target = by_name[product_dimension["table"]]
        label = next(
            (
                column["name"]
                for column in target["columns"]
                if column["name"].casefold() in {"product_name", "name"}
            ),
            product_dimension["key"],
        )
        third = (
            f"SELECT p.{_identifier(label)} AS {_identifier(label)}, {measure_expr} AS {_identifier(measure_name)}\n"
            f"FROM {proposal['fact_name']} {fact_alias}\n"
            f"JOIN {product_dimension['name']} p ON {fact_alias}.{_identifier(relationship['from_column'])} = p.{_identifier(relationship['to_column'])}\n"
            f"GROUP BY p.{_identifier(label)}\nORDER BY {measure_expr} DESC\nLIMIT 10"
        )
        third_title = f"Top {label} by {measure_name}"
    else:
        third = f"SELECT * FROM {proposal['fact_name']} LIMIT 10"
        third_title = "Fact rows"
    return [
        ("Sales by period and category", first),
        (second_title, second),
        (third_title, third),
    ]


def _diagram(proposal: dict) -> str:
    lines = ["flowchart LR", f'  F["{proposal["fact_name"]}<br/>{proposal["grain"]}"]']
    for index, relationship in enumerate(proposal["relationships"]):
        dimension = next(
            item
            for item in proposal["dimensions"]
            if item["table"] == relationship["to_table"]
        )
        attrs = ", ".join(dimension["attributes"][:4])
        label = f"{dimension['key']} candidate key" + (f"<br/>{attrs}" if attrs else "")
        node = f"D{index}"
        lines.append(f'  {node}["{dimension["name"]}<br/>{label}"]')
        lines.append(
            f'  F -->|"{relationship["from_column"]} → {relationship["to_column"]}"| {node}'
        )
    if proposal["date_column"]:
        lines.append('  DATE["dim_date<br/>full_date, year, quarter, month"]')
        lines.append(f'  F -->|"{proposal["date_column"]}"| DATE')
    if proposal["warnings"]:
        lines.append("  %% Review warnings:")
        lines.extend(
            "  %% " + warning.replace("\n", " ") for warning in proposal["warnings"]
        )
    return "\n".join(lines) + "\n"


def _readme(
    profiles: list[dict], proposal: dict, queries: list[tuple[str, str]]
) -> str:
    tables = ", ".join(
        f"`{table['name']}` ({table['row_count']} rows)" for table in profiles
    )
    profile_lines = "\n".join(
        f"- `{table['name']}` ({table['row_count']} rows): "
        + ", ".join(
            f"`{column['name']}` {column['type']}" for column in table["columns"]
        )
        for table in profiles
    )
    warnings = "\n".join(f"- {warning}" for warning in proposal["warnings"]) or "- None"
    query_list = "\n".join(
        f"{index}. **{title}** — see query {index} in `preview_queries.sql`."
        for index, (title, _) in enumerate(queries, 1)
    )
    dimensions = (
        ", ".join(f"`{dimension['name']}`" for dimension in proposal["dimensions"])
        or "none linked"
    )
    return f"""# DuckDB CSV star-schema preview

This preview was generated from {tables}. It contains one confirmed fact-table proposal and its directly linked dimensions.

## Source profiles

{profile_lines}

## Proposed model

- Fact: `{proposal["fact_name"]}`; grain: {proposal["grain"]}.
- Observed candidate key(s): {", ".join(f"`{key}`" for key in proposal["candidate_keys"]) or "none"}.
- Measures: {", ".join(f"`{name}`" for name in proposal["measures"]) or "none identified"}.
- Dimensions: {dimensions}.
- Date field: `{proposal["date_column"]}` (materialized as `dim_date`) if present.

## Review warnings

{warnings}

Candidate keys and relationships are inferred from observed CSV values. Review them before adopting this model.

## Preview queries

{query_list}

Run a query with Python:

```python
import duckdb
db = duckdb.connect("warehouse.duckdb", read_only=True)
print(db.sql("SELECT * FROM {proposal["fact_name"]} LIMIT 10").df())
```

## Files

- `staging.sql`: DuckDB SQL to load the selected source CSVs.
- `star_schema.sql`: the one fact table, its dimensions, and a derived calendar dimension when a date is present.
- `model.sql`: staging and star-schema SQL combined; this exact SQL was executed to create the database.
- `preview_queries.sql`: three queries for inspecting the modeled data.
- `relationships.mmd`: Mermaid relationship diagram.
- `warehouse.duckdb`: local queryable preview database.
"""


def run_preview(
    profiles: list[dict], proposal: dict, output: str | Path
) -> list[tuple[str, list[tuple]]]:
    """Write the model artifacts and execute the generated SQL into a local DuckDB file."""
    try:
        import duckdb
    except ImportError as exc:
        raise RuntimeError(
            "DuckDB is required; install the project dependencies with `pip install -e .`."
        ) from exc

    output = Path(output)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError(f"Output must be a new or empty directory: {output}")
    output.mkdir(parents=True, exist_ok=True)
    staging_sql = _staging_sql(profiles)
    star_sql = _star_sql(profiles, proposal)
    combined_sql = staging_sql + "\n" + star_sql
    queries = _query_plan(profiles, proposal)
    (output / "staging.sql").write_text(staging_sql, encoding="utf-8")
    (output / "star_schema.sql").write_text(star_sql, encoding="utf-8")
    (output / "model.sql").write_text(combined_sql, encoding="utf-8")
    (output / "preview_queries.sql").write_text(
        "\n\n".join(f"-- {title}\n{query};" for title, query in queries) + "\n",
        encoding="utf-8",
    )
    (output / "relationships.mmd").write_text(_diagram(proposal), encoding="utf-8")
    (output / "README.md").write_text(
        _readme(profiles, proposal, queries), encoding="utf-8"
    )

    database_path = output / "warehouse.duckdb"
    db = duckdb.connect(str(database_path))
    try:
        db.execute(combined_sql)
        results = [(title, db.execute(query).fetchall()) for title, query in queries]
    finally:
        db.close()
    return results
