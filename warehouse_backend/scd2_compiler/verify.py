"""Integration workload for the SQLite SCD2 compiler.

The verifier deliberately uses a small Python timeline implementation as its
oracle. It exercises the public ``apply_changes`` entry point against an
in-memory SQLite database so callers can run it without external services.
"""

from __future__ import annotations

import argparse
import random
import sqlite3
import sys
from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence

from .engine import apply_changes
from .model import DimensionSpec


def _spec(name: str = "verification") -> DimensionSpec:
    return DimensionSpec(
        source_table=f"{name}_changes",
        history_table=f"{name}_history",
        business_keys=("business_key",),
        tracked_attributes=("value", "category"),
        effective_at="effective_at",
        source_order=("source_sequence",),
        tombstone_column="deleted_input",
        tombstone_value=True,
    )


def _state(row: Mapping[str, Any], spec: DimensionSpec) -> tuple[tuple[Any, ...], bool]:
    attributes = tuple(row[column] for column in spec.tracked_attributes)
    is_deleted = (
        spec.tombstone_column is not None
        and row.get(spec.tombstone_column) == spec.tombstone_value
    )
    return attributes, is_deleted


def _oracle(
    changes: Iterable[Mapping[str, Any]], spec: DimensionSpec
) -> list[dict[str, Any]]:
    """Build collapsed half-open timelines directly from source events."""
    events_by_position: dict[tuple[Any, ...], dict[tuple[Any, ...], Mapping[str, Any]]] = defaultdict(dict)
    order_states: dict[tuple[tuple[Any, ...], Any, tuple[Any, ...]], tuple[tuple[Any, ...], bool]] = {}

    for row in changes:
        business_key = tuple(row[column] for column in spec.business_keys)
        effective_at = row[spec.effective_at]
        source_order = tuple(row[column] for column in spec.source_order)
        position = business_key + (effective_at,)
        previous_state = order_states.get((business_key, effective_at, source_order))
        current_state = _state(row, spec)
        if previous_state is not None and previous_state != current_state:
            raise ValueError("ambiguous source ordering in Python oracle input")
        order_states[(business_key, effective_at, source_order)] = current_state
        events_by_position[position][source_order] = row

    timelines: dict[tuple[Any, ...], list[tuple[Any, tuple[tuple[Any, ...], bool]]]] = defaultdict(list)
    for position, by_order in events_by_position.items():
        business_key = position[:-1]
        effective_at = position[-1]
        winning_order = max(by_order)
        timelines[business_key].append(
            (effective_at, _state(by_order[winning_order], spec))
        )

    history: list[dict[str, Any]] = []
    for business_key, events in timelines.items():
        events.sort(key=lambda item: item[0])
        transitions: list[tuple[Any, tuple[tuple[Any, ...], bool]]] = []
        for effective_at, state in events:
            if not transitions or transitions[-1][1] != state:
                transitions.append((effective_at, state))

        for index, (valid_from, (attributes, is_deleted)) in enumerate(transitions):
            valid_to = transitions[index + 1][0] if index + 1 < len(transitions) else None
            row = dict(zip(spec.business_keys, business_key))
            row.update(zip(spec.tracked_attributes, attributes))
            row["valid_from"] = valid_from
            row["valid_to"] = valid_to
            row["is_deleted"] = int(is_deleted)
            history.append(row)

    history.sort(
        key=lambda row: tuple(row[column] for column in spec.business_keys)
        + (row["valid_from"],)
    )
    return history


def _history_signature(
    history: Sequence[Mapping[str, Any]], spec: DimensionSpec
) -> dict[tuple[Any, ...], tuple[Any, ...]]:
    result: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    identity_columns = spec.business_keys + ("valid_from",)
    value_columns = spec.tracked_attributes + ("valid_to", "is_deleted")
    for row in history:
        identity = tuple(row[column] for column in identity_columns)
        if identity in result:
            raise AssertionError(f"duplicate history identity {identity!r}")
        result[identity] = tuple(row[column] for column in value_columns)
    return result


def _assert_non_overlapping(
    history: Sequence[Mapping[str, Any]], spec: DimensionSpec
) -> None:
    by_key: dict[tuple[Any, ...], list[Mapping[str, Any]]] = defaultdict(list)
    for row in history:
        key = tuple(row[column] for column in spec.business_keys)
        by_key[key].append(row)

    for key, rows in by_key.items():
        rows.sort(key=lambda row: row["valid_from"])
        for index, row in enumerate(rows):
            valid_from = row["valid_from"]
            valid_to = row["valid_to"]
            if valid_to is not None and valid_to <= valid_from:
                raise AssertionError(f"invalid interval for {key!r}: {row!r}")
            if index + 1 < len(rows):
                next_start = rows[index + 1]["valid_from"]
                if valid_to != next_start:
                    raise AssertionError(
                        f"history intervals overlap or have a gap for {key!r}: "
                        f"{valid_to!r} != {next_start!r}"
                    )
            elif valid_to is not None:
                raise AssertionError(f"latest interval must be open for {key!r}: {row!r}")


def _assert_matches_oracle(
    connection: sqlite3.Connection,
    spec: DimensionSpec,
    changes: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    actual = apply_changes(connection, spec, changes)
    expected = _oracle(changes, spec)
    if _history_signature(actual, spec) != _history_signature(expected, spec):
        raise AssertionError(
            "generated history differs from the direct Python timeline oracle\n"
            f"actual:   {actual!r}\nexpected: {expected!r}"
        )
    _assert_non_overlapping(actual, spec)
    return [dict(row) for row in actual]


def _event(
    business_key: int,
    effective_at: int,
    source_sequence: int,
    value: Any,
    category: Any,
    deleted: bool = False,
) -> dict[str, Any]:
    return {
        "business_key": business_key,
        "effective_at": effective_at,
        "source_sequence": source_sequence,
        "value": value,
        "category": category,
        "deleted_input": deleted,
    }


def _run_random_workload(seed: int, keys: int, change_count: int, require_idempotence: bool) -> int:
    if keys < 1:
        raise ValueError("--keys must be at least 1")
    if change_count < 0:
        raise ValueError("--changes cannot be negative")

    generator = random.Random(seed)
    changes: list[dict[str, Any]] = []
    values = (None, "bronze", "silver", "gold")
    categories = (None, "retail", "wholesale")
    for source_sequence in range(change_count):
        changes.append(
            _event(
                business_key=generator.randrange(keys),
                effective_at=generator.randrange(max(1, change_count // 5)),
                source_sequence=source_sequence,
                value=generator.choice(values),
                category=generator.choice(categories),
                deleted=generator.random() < 0.08,
            )
        )

    # Deliver events in a deterministic but deliberately non-chronological order.
    generator.shuffle(changes)
    spec = _spec("random_workload")
    connection = sqlite3.connect(":memory:")
    try:
        batch_size = 37
        for start in range(0, len(changes), batch_size):
            apply_changes(connection, spec, changes[start : start + batch_size])

        actual = _assert_matches_oracle(connection, spec, changes)
        if require_idempotence:
            replayed = apply_changes(connection, spec, changes)
            if _history_signature(replayed, spec) != _history_signature(actual, spec):
                raise AssertionError("replaying an identical batch changed history")
            _assert_non_overlapping(replayed, spec)
    finally:
        connection.close()
    return len(changes)


def _scenario_late_arrival(require_idempotence: bool) -> int:
    spec = _spec("late_arrival")
    changes = [
        _event(1, 10, 1, "A", "retail"),
        _event(1, 20, 2, "A", "retail"),
        _event(1, 30, 3, "C", "wholesale"),
        _event(1, 20, 5, "D", "retail"),
        _event(2, 15, 6, "X", None),
        _event(2, 15, 7, "Y", None),
        _event(3, 5, 8, "stable", "retail"),
    ]
    connection = sqlite3.connect(":memory:")
    try:
        initial_batch = [*changes[:3], changes[6]]
        _assert_matches_oracle(connection, spec, initial_batch)
        # This batch replaces a collapsed equal-time event and adds another key.
        actual = apply_changes(connection, spec, changes[3:6])
        expected = _oracle(changes, spec)
        if _history_signature(actual, spec) != _history_signature(expected, spec):
            raise AssertionError("late-arriving event did not reconstruct the full timeline")
        _assert_non_overlapping(actual, spec)
        if require_idempotence:
            replayed = apply_changes(connection, spec, changes[3:6])
            if _history_signature(replayed, spec) != _history_signature(actual, spec):
                raise AssertionError("replaying late-arrival batch changed history")
    finally:
        connection.close()
    return len(changes)


def _scenario_duplicate_batch(require_idempotence: bool) -> int:
    spec = _spec("duplicate_batch")
    changes = [
        _event(1, 10, 1, "A", "retail"),
        _event(1, 20, 2, "A", "retail"),
        _event(1, 30, 3, "B", "wholesale"),
        _event(2, 10, 4, None, "retail"),
    ]
    connection = sqlite3.connect(":memory:")
    try:
        first = _assert_matches_oracle(connection, spec, changes)
        second = apply_changes(connection, spec, changes)
        if _history_signature(second, spec) != _history_signature(first, spec):
            raise AssertionError("duplicate batch changed history")
        _assert_non_overlapping(second, spec)
        if require_idempotence and _history_signature(first, spec) != _history_signature(second, spec):
            raise AssertionError("duplicate batch was not idempotent")
    finally:
        connection.close()
    return len(changes)


def _scenario_null_change(require_idempotence: bool) -> int:
    spec = _spec("null_change")
    changes = [
        _event(1, 10, 1, "present", "retail"),
        _event(1, 20, 2, None, "retail"),
        _event(1, 30, 3, None, "retail"),
        _event(1, 40, 4, "restored", "retail"),
        _event(2, 10, 5, None, None),
        _event(2, 20, 6, "filled", None),
    ]
    connection = sqlite3.connect(":memory:")
    try:
        actual = _assert_matches_oracle(connection, spec, changes)
        if require_idempotence:
            replayed = apply_changes(connection, spec, changes)
            if _history_signature(replayed, spec) != _history_signature(actual, spec):
                raise AssertionError("replaying null-valued changes changed history")
    finally:
        connection.close()
    return len(changes)


def _scenario_tombstone(require_idempotence: bool) -> int:
    spec = _spec("tombstone")
    changes = [
        _event(1, 10, 1, "active", "retail"),
        _event(1, 20, 2, "active", "retail", deleted=True),
        _event(1, 30, 3, "active", "retail", deleted=True),
        _event(1, 40, 4, "restored", "retail"),
        _event(2, 10, 5, None, None, deleted=True),
    ]
    connection = sqlite3.connect(":memory:")
    try:
        actual = _assert_matches_oracle(connection, spec, changes)
        if not any(row["is_deleted"] == 1 for row in actual):
            raise AssertionError("tombstone event was not represented in history")
        if require_idempotence:
            replayed = apply_changes(connection, spec, changes)
            if _history_signature(replayed, spec) != _history_signature(actual, spec):
                raise AssertionError("replaying tombstone changes changed history")
    finally:
        connection.close()
    return len(changes)


def _verify_ambiguous_order_rejected() -> None:
    spec = _spec("ambiguous_order")
    existing = [_event(1, 10, 7, "A", "retail")]
    conflicting = _event(1, 10, 7, "B", "retail")
    connection = sqlite3.connect(":memory:")
    try:
        before = _assert_matches_oracle(connection, spec, existing)
        try:
            apply_changes(connection, spec, [conflicting])
        except (ValueError, sqlite3.IntegrityError):
            if connection.in_transaction:
                raise AssertionError("ambiguous event left a transaction open")
        else:
            raise AssertionError("ambiguous source ordering was accepted")
        after = apply_changes(connection, spec, [])
        if _history_signature(after, spec) != _history_signature(before, spec):
            raise AssertionError("rejected ambiguous event changed existing history")
    finally:
        connection.close()


SCENARIOS = {
    "late-arrival": _scenario_late_arrival,
    "duplicate-batch": _scenario_duplicate_batch,
    "null-change": _scenario_null_change,
    "tombstone": _scenario_tombstone,
}


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify SQLite SCD2 generated histories against a Python oracle")
    parser.add_argument("--seed", type=int, default=731, help="random workload seed")
    parser.add_argument("--keys", type=int, default=100, help="business keys in random workload")
    parser.add_argument("--changes", type=int, default=3000, help="events in random workload")
    parser.add_argument(
        "--scenario",
        action="append",
        choices=tuple(SCENARIOS),
        help="run a focused behavioral scenario, can be repeated",
    )
    parser.add_argument(
        "--require-idempotence",
        action="store_true",
        help="replay batches and assert history remains byte-for-value equivalent",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        _verify_ambiguous_order_rejected()
        if args.scenario:
            counts = []
            for name in args.scenario:
                count = SCENARIOS[name](args.require_idempotence)
                counts.append((name, count))
            description = ", ".join(f"{name}={count}" for name, count in counts)
            print(f"SCD2 verification passed: {description}; ambiguous ordering rejected")
        else:
            count = _run_random_workload(args.seed, args.keys, args.changes, args.require_idempotence)
            print(
                "SCD2 verification passed: "
                f"seed={args.seed}, keys={args.keys}, changes={count}, "
                "oracle-equivalent, non-overlapping"
                + (", idempotent" if args.require_idempotence else "")
                + ", ambiguous ordering rejected"
            )
    except Exception as error:
        print(f"SCD2 verification failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
