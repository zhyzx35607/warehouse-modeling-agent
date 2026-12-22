"""SQL renderers for the offline warehouse blueprint."""

from datetime import date, datetime
import re


def identifier(value, mark='"'):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError("SQL identifiers must be nonempty and contain no control characters")
    return mark + value.replace(mark, mark * 2) + mark


def literal(value):
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid SQL string literal")
    return "'" + value.replace("'", "''") + "'"


class Compiler:
    name = "base"
    mark = '"'
    types = {"integer": "BIGINT", "boolean": "BOOLEAN", "date": "DATE", "datetime": "TIMESTAMP",
             "text": "TEXT", "enum": "TEXT", "blob": "BLOB"}
    maximum_precision = 38

    def quote(self, name):
        return identifier(name, self.mark)

    def names(self, names):
        return ", ".join(map(self.quote, names))

    def column_type(self, column):
        value = column["type"]
        if value == "decimal":
            precision, scale = column.get("precision", 38), column.get("scale", 0)
            if type(precision) is not int or type(scale) is not int or not 0 <= scale <= precision or precision < 1:
                raise ValueError("Invalid decimal precision or scale")
            if precision > self.maximum_precision:
                raise ValueError(f"{self.name} cannot represent DECIMAL({precision},{scale})")
            return f"DECIMAL({precision},{scale})"
        if value not in self.types:
            raise ValueError(f"Unknown logical column type: {value}")
        return self.types[value]

    def constraint(self, rel):
        return (f"FOREIGN KEY ({self.names(rel['source_columns'])}) REFERENCES "
                f"{self.quote(rel['target_table'])} ({self.names(rel['target_columns'])})")

    def create(self, table, relationships):
        pk = table["primary_key"]
        defs = [
            f"{self.quote(col['name'])} {self.column_type(col)}"
            + (" NOT NULL" if col.get("nullable") is False or col["name"] in pk else "")
            for col in table["columns"]
        ]
        if pk:
            defs.append(f"PRIMARY KEY ({self.names(pk)})")
        defs.extend(self.constraint(rel) for rel in relationships)
        return f"CREATE TABLE {self.quote(table['name'])} (\n  " + ",\n  ".join(defs) + "\n)"

    def extras(self, table):
        return [
            f"CREATE INDEX {self.quote(table['name'] + '_idx_' + str(i))} ON "
            f"{self.quote(table['name'])} ({self.names(columns)})"
            for i, columns in enumerate(table.get("indexes", []), 1)
        ]

    def load(self, table):
        if table["layer"] == "ODS":
            return None
        target = self.names(col["name"] for col in table["columns"])
        projections = []
        for col in table["columns"]:
            expr = col.get("expression", "identity")
            if expr == "count":
                sql = "COUNT(*)"
            else:
                sql = self.quote(col.get("source_column", col["name"]))
                if expr != "identity":
                    sql = f"{expr.upper()}({sql})"
            projections.append(f"{sql} AS {self.quote(col['name'])}")
        group = f"\nGROUP BY {self.names(table['group_by'])}" if table["group_by"] else ""
        return (f"INSERT INTO {self.quote(table['name'])} ({target})\n"
                f"SELECT {', '.join(projections)}\nFROM {self.quote(table['source'])}{group}")


class SQLite(Compiler):
    name = "sqlite"
    types = {**Compiler.types, "integer": "INTEGER", "boolean": "INTEGER",
             "date": "TEXT", "datetime": "TEXT"}
    maximum_precision = 1000


class PostgreSQL(Compiler):
    name = "postgresql"
    types = {**Compiler.types, "blob": "BYTEA"}
    maximum_precision = 1000

    def create(self, table, relationships):
        ddl = super().create(table, relationships)
        part = table.get("partition")
        if part:
            if table["primary_key"] and part["column"] not in table["primary_key"]:
                raise ValueError("PostgreSQL partition column must be part of the primary key")
            ddl += f"\nPARTITION BY RANGE ({self.quote(part['column'])})"
        return ddl

    def extras(self, table):
        name = table["name"]
        part = table.get("partition")
        partitions = []
        if part:
            lower = "MINVALUE"
            for i, boundary in enumerate(part["boundaries"], 1):
                upper = literal(boundary)
                partitions.append(
                    f"CREATE TABLE {self.quote(name + '_p' + str(i))} PARTITION OF {self.quote(name)} "
                    f"FOR VALUES FROM ({lower}) TO ({upper})"
                )
                lower = upper
            partitions.append(f"CREATE TABLE {self.quote(name + '_p_default')} PARTITION OF {self.quote(name)} DEFAULT")
        return partitions + super().extras(table)


class DuckDB(Compiler):
    name = "duckdb"
    types = {**Compiler.types, "text": "VARCHAR", "enum": "VARCHAR"}


class Doris(Compiler):
    name = "doris"
    mark = "`"
    types = {**Compiler.types, "datetime": "DATETIMEV2(6)", "text": "STRING", "enum": "STRING",
             "blob": "STRING"}

    def string(self, value):
        return literal(value.replace("\\", "\\\\"))

    def column_type(self, column):
        if column["type"] in {"text", "enum"} and column.get("doris_key"):
            length = column.get("max_length", 255)
            if type(length) is not int or not 1 <= length <= 65533:
                raise ValueError("Doris text keys must fit in VARCHAR")
            return f"VARCHAR({max(length * 4, 4) if length <= 16383 else 65533})"
        return super().column_type(column)

    def create(self, table, relationships):
        if relationships:
            raise ValueError("Doris does not enforce foreign keys")
        names = [c["name"] for c in table["columns"]]
        config = table.get("doris", {})
        model = config.get("model", "DUPLICATE")
        if not isinstance(model, str) or model.upper() not in {"DUPLICATE", "UNIQUE", "AGGREGATE"}:
            raise ValueError("Invalid Doris key model")
        model = model.upper()
        keys = config.get("keys", table["primary_key"] or names[:1])
        if not isinstance(keys, list) or not keys or any(k not in names for k in keys) or len(set(keys)) != len(keys):
            raise ValueError("Doris key model requires distinct declared key columns")
        # Place model keys first in the physical schema; INSERT uses explicit columns.
        columns = {column["name"]: column for column in table["columns"]}
        distribution = config.get("distribution", [keys[0]])
        buckets = config.get("buckets", 8)
        if (not isinstance(distribution, list) or not distribution or any(k not in names for k in distribution)
                or len(set(distribution)) != len(distribution)):
            raise ValueError("Doris requires an explicit valid DISTRIBUTED BY HASH key")
        if model in {"UNIQUE", "AGGREGATE"} and not set(distribution) <= set(keys):
            raise ValueError("Doris UNIQUE and AGGREGATE distribution must use key columns")
        if type(buckets) is not int or not 1 <= buckets <= 4096:
            raise ValueError("Invalid Doris bucket count")
        part = table.get("partition")
        if part and model != "DUPLICATE" and part["column"] not in keys:
            raise ValueError("Doris UNIQUE and AGGREGATE partition column must be a key")
        comment = table.get("comment", "数仓模型")
        if not isinstance(comment, str) or not re.search(r"[\u3400-\u9fff]", comment):
            raise ValueError("Doris table comment must contain Chinese text")
        definitions = []
        for name in [*keys, *(name for name in names if name not in keys)]:
            col = columns[name]
            data_type = self.column_type({**col, "doris_key": name in keys or name in distribution})
            agg = col.get("doris_aggregation")
            if model == "AGGREGATE" and name not in keys:
                if agg not in ("SUM", "MIN", "MAX", "REPLACE", "REPLACE_IF_NOT_NULL"):
                    raise ValueError("Doris AGGREGATE model requires aggregation on every value column")
                if agg == "SUM" and col["type"] not in {"integer", "decimal"}:
                    raise ValueError("Doris SUM requires a numeric value column")
            elif agg is not None:
                raise ValueError("Doris aggregation is valid only on AGGREGATE model value columns")
            not_null = " NOT NULL" if col.get("nullable") is False or name in table["primary_key"] else ""
            col_comment = col.get("comment", f"字段：{name}")
            if not isinstance(col_comment, str) or not re.search(r"[\u3400-\u9fff]", col_comment):
                raise ValueError("Doris column comment must contain Chinese text")
            definitions.append(
                f"{self.quote(name)} {data_type}" + (f" {agg}" if agg else "") + not_null
                + f" COMMENT {self.string(col_comment)}"
            )
        partition = ""
        if part:
            definitions_part = [
                f"PARTITION p{i} VALUES LESS THAN ({self.string(b) if isinstance(b, str) else literal(b)})"
                for i, b in enumerate(part["boundaries"], 1)
            ]
            definitions_part.append("PARTITION p_max VALUES LESS THAN (MAXVALUE)")
            partition = (f"\nPARTITION BY RANGE ({self.quote(part['column'])}) (\n  "
                         + ",\n  ".join(definitions_part) + "\n)")
        return (f"CREATE TABLE {self.quote(table['name'])} (\n  " + ",\n  ".join(definitions) + "\n)"
                f"\nENGINE=OLAP\n{model} KEY ({self.names(keys)})\nCOMMENT {self.string(comment)}"
                f"{partition}\nDISTRIBUTED BY HASH ({self.names(distribution)}) BUCKETS {buckets}")

    def extras(self, table):
        return []


def validate_partition(table, columns):
    part = table.get("partition")
    if part is None:
        return
    if not isinstance(part, dict) or not isinstance(part.get("column"), str) or part["column"] not in columns:
        raise ValueError("Partition must reference a declared column")
    bounds = part.get("boundaries", [])
    if not isinstance(bounds, list) or not bounds:
        raise ValueError("Partition range requires explicit ascending boundaries")
    typ = columns[part["column"]]["type"]
    try:
        if typ == "integer" and all(type(bound) is int for bound in bounds):
            converted = bounds
        elif typ in {"date", "datetime"} and all(isinstance(bound, str) for bound in bounds):
            parser = date.fromisoformat if typ == "date" else datetime.fromisoformat
            converted = [parser(bound) for bound in bounds]
        else:
            raise ValueError("Partition requires integer, date or datetime boundaries matching the partition column")
        if any(left >= right for left, right in zip(converted, converted[1:])):
            raise ValueError("Partition boundaries must be strictly ascending")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid partition bounds: {exc}") from exc
