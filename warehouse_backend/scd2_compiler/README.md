# SQLite SCD2 compiler

This package compiles dimension specifications into SQLite history maintenance
SQL and provides a Python execution path for JSON batches.

## Specification

```json
{
  "source_table": "customer_changes",
  "history_table": "customer_history",
  "business_keys": ["customer_id"],
  "tracked_attributes": ["name", "segment"],
  "effective_at": "effective_at",
  "source_order": ["source_sequence"],
  "tombstone_column": "operation",
  "tombstone_value": "DELETE"
}
```

`source_order` is required. At an equal effective timestamp, its fields are
compared lexicographically in the declared order and the greatest tuple wins.
Rows with the same business key, effective timestamp, and precedence values
must describe the same tracked state and tombstone status. Conflicting rows are
rejected. Business keys, effective timestamps, and source-order values must be
non-null. Effective timestamps must be SQLite integers, reals, or text, with a
consistent numeric or text representation across the ledger. Normalized,
fixed-width UTC ISO-8601 text is appropriate for textual timestamps.

The history table contains the business keys, tracked attributes, `valid_from`,
`valid_to`, and `is_deleted`. Intervals are half-open, with `valid_to` set to
the next state transition and left `NULL` for the current state. A tombstone
event creates an `is_deleted = 1` state. Attribute comparisons treat `NULL`
values as equal. Consecutive identical attribute and deletion states collapse.

Raw events are retained in a private SQLite ledger so late arrivals can rebuild
the complete affected timelines, including precedence decisions for events
that were previously redundant. Reapplying a batch is idempotent.

## Commands

Compile a specification to a transactional SQL script:

```sh
python -m warehouse_backend.scd2_compiler compile dimension.json --output dimension.sql
```

The SQL script reads the batch from `source_table`. If `tombstone_column` is
configured, its staging statement has one `?` parameter for `tombstone_value`.
Use `compile_statements(spec)` to execute each statement with its bound
parameters through Python's SQLite API inside a transaction or savepoint.

Apply a JSON array of changes and print the complete current history:

```sh
python -m warehouse_backend.scd2_compiler execute dimension.json changes.json --database warehouse.sqlite
```

Omit `--database` to use an in-memory SQLite database. Each change object must
provide the configured key, tracked, effective-time, source-order, and optional
tombstone fields. Values are bound through SQLite parameters.

## Verification

```sh
python -m compileall -q warehouse_backend/scd2_compiler
python -m warehouse_backend.scd2_compiler.verify --seed 731 --keys 100 --changes 3000
python -m warehouse_backend.scd2_compiler.verify --scenario late-arrival --scenario duplicate-batch --scenario null-change --scenario tombstone --require-idempotence
```
